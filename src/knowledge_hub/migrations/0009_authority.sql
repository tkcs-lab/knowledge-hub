-- 0009: authority categories (plan 109, 3.2 and 3.4): kh.authority, authority columns kept in step with tier.

CREATE TABLE kh.authority (
    name        text PRIMARY KEY CHECK (name ~ '^[a-z][a-z0-9_-]{0,30}$'),
    rank        int NOT NULL UNIQUE,
    weight      float8 NOT NULL CHECK (weight > 0),
    description text NOT NULL DEFAULT ''
);
INSERT INTO kh.authority (name, rank, weight) VALUES
    ('authoritative', 3, 1.0), ('reference', 2, 0.7), ('unverified', 1, 0.4);

ALTER TABLE kh.authority ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.authority FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.authority FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT ON kh.authority TO kh_app, kh_indexer;
CREATE POLICY kh_app_select ON kh.authority FOR SELECT TO kh_app USING (true);
CREATE POLICY kh_indexer_select ON kh.authority FOR SELECT TO kh_indexer USING (true);

-- Tier mapping: T0 -> authoritative, T0a -> reference, T3 -> unverified.
ALTER TABLE kh.documents ADD COLUMN authority text REFERENCES kh.authority (name);
UPDATE kh.documents
   SET authority = CASE tier WHEN 'T0' THEN 'authoritative' ELSE 'reference' END;
ALTER TABLE kh.documents ALTER COLUMN authority SET NOT NULL;

ALTER TABLE kh.records
    ADD COLUMN authority text NOT NULL DEFAULT 'unverified' REFERENCES kh.authority (name);

ALTER TABLE kh.chunks ADD COLUMN authority text REFERENCES kh.authority (name);
UPDATE kh.chunks
   SET authority = CASE tier WHEN 'T0' THEN 'authoritative' WHEN 'T0a' THEN 'reference' ELSE 'unverified' END;
ALTER TABLE kh.chunks ALTER COLUMN authority SET NOT NULL;

-- tier and authority of a document move together. A category without a tier (anything but
-- authoritative and reference) leaves tier as it is.
CREATE FUNCTION kh.tier_authority_sync() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    from_tier text := CASE NEW.tier WHEN 'T0' THEN 'authoritative' ELSE 'reference' END;
    from_auth text := CASE NEW.authority WHEN 'authoritative' THEN 'T0' WHEN 'reference' THEN 'T0a' END;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.authority IS NULL THEN
            NEW.authority := from_tier;
        END IF;
    ELSE
        IF NEW.tier IS DISTINCT FROM OLD.tier AND NEW.authority IS NOT DISTINCT FROM OLD.authority THEN
            NEW.authority := from_tier;
        ELSIF NEW.authority IS DISTINCT FROM OLD.authority AND NEW.tier IS NOT DISTINCT FROM OLD.tier
              AND from_auth IS NOT NULL THEN
            NEW.tier := from_auth;
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER tier_authority_sync BEFORE INSERT OR UPDATE ON kh.documents
    FOR EACH ROW EXECUTE FUNCTION kh.tier_authority_sync();

-- Chunk triggers: the version in force is 0004's; both now carry authority.
CREATE OR REPLACE FUNCTION kh.chunks_inherit_owner() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    IF NEW.document_id IS NOT NULL THEN
        SELECT 'doc:' || d.id, d.tier, d.authority, d.audience, d.labels, d.stale, d.indexed_at
          INTO NEW.owner_key, NEW.tier, NEW.authority, NEW.audience, NEW.labels, NEW.stale, NEW.owner_created_at
          FROM kh.documents d WHERE d.id = NEW.document_id;
    ELSIF NEW.record_id IS NOT NULL THEN
        SELECT 'rec:' || r.id, 'T3', r.authority, r.audience, r.labels, false, r.ingested_at
          INTO NEW.owner_key, NEW.tier, NEW.authority, NEW.audience, NEW.labels, NEW.stale, NEW.owner_created_at
          FROM kh.records r WHERE r.id = NEW.record_id;
    END IF;
    -- No owner row: the supplied values stay and the FK or CHECK rejects the chunk.
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION kh.owner_propagate_to_chunks() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    UPDATE kh.chunks
       SET audience = NEW.audience, labels = NEW.labels, stale = NEW.stale, tier = NEW.tier,
           authority = NEW.authority
     WHERE document_id = NEW.id;
    RETURN NULL;
END $$;

DROP TRIGGER owner_propagate_to_chunks ON kh.documents;
CREATE TRIGGER owner_propagate_to_chunks AFTER UPDATE OF audience, labels, stale, tier, authority ON kh.documents
    FOR EACH ROW EXECUTE FUNCTION kh.owner_propagate_to_chunks();

REVOKE EXECUTE ON FUNCTION kh.tier_authority_sync() FROM PUBLIC;

ALTER TABLE kh.groups ALTER COLUMN repo DROP NOT NULL;
