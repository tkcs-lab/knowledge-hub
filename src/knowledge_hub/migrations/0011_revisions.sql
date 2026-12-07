-- 0011: document identity, states and kh.document_revisions (plan 109, 3.4, 3.6 and 3.7).
-- The new identity columns are NULLable and `state` defaults to 'published' until 0017, so the
-- Git path's inserts keep working and stay visible to kh_app.

-- ---------------------------------------------------------------------------
-- Documents: identity, policy, state; the Git-only columns become optional.
-- ---------------------------------------------------------------------------

ALTER TABLE kh.documents
    ADD COLUMN source             text,
    ADD COLUMN source_ref         text,
    ADD COLUMN policy             text,
    ADD COLUMN published_revision uuid,
    ADD COLUMN source_url         text,
    ADD COLUMN withdrawn_at       timestamptz,
    ADD COLUMN state              text NOT NULL DEFAULT 'published'
        CONSTRAINT documents_state_check CHECK (state IN ('draft', 'published', 'withdrawn'));

ALTER TABLE kh.documents
    ALTER COLUMN repo DROP NOT NULL,
    ALTER COLUMN path DROP NOT NULL,
    ALTER COLUMN commit_sha DROP NOT NULL,
    ALTER COLUMN blob_sha DROP NOT NULL;

UPDATE kh.documents SET source = 'legacy', source_ref = id::text;

ALTER TABLE kh.documents ADD CONSTRAINT documents_identity_key UNIQUE (audience, source, source_ref);

-- ---------------------------------------------------------------------------
-- Revisions: immutable content, mutable decision fields.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.document_revisions (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id         uuid NOT NULL REFERENCES kh.documents (id) ON DELETE CASCADE,
    number              int NOT NULL,
    blob_key            text NOT NULL,
    sha256              text,
    size                int,
    content_type        text,
    title               text,
    labels              text[],
    review_by           date,
    supersedes          text[],
    derived_from        text[],
    authority           text,
    base_revision       uuid,
    source_revision     text NOT NULL DEFAULT '',
    source_url          text NOT NULL DEFAULT '',
    policy              text NOT NULL,
    digest              text NOT NULL,
    submitted_by_sub    text,
    submitted_by_type   text,
    summary             text NOT NULL DEFAULT '',
    created_at          timestamptz NOT NULL DEFAULT now(),
    state               text CHECK (state IN
        ('pending', 'changes_requested', 'rejected', 'stale', 'published', 'retired')),
    decided_by          text,
    decided_at          timestamptz,
    decision_note       text,
    published_authority text,
    UNIQUE (document_id, number)
);

-- Only the decision fields may change. Compared as whole rows so a column added later is covered.
CREATE FUNCTION kh.document_revisions_immutable() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    decision constant text[] := ARRAY['state', 'decided_by', 'decided_at', 'decision_note', 'published_authority'];
BEGIN
    IF (to_jsonb(NEW) - decision) IS DISTINCT FROM (to_jsonb(OLD) - decision) THEN
        RAISE EXCEPTION 'revision content cannot change' USING ERRCODE = 'P0K14';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER document_revisions_immutable BEFORE UPDATE ON kh.document_revisions
    FOR EACH ROW EXECUTE FUNCTION kh.document_revisions_immutable();

ALTER TABLE kh.document_revisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.document_revisions FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.document_revisions FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE, DELETE ON kh.document_revisions TO kh_indexer;
CREATE POLICY kh_indexer_all ON kh.document_revisions FOR ALL TO kh_indexer USING (true) WITH CHECK (true);
-- No kh_app grant: reads go through definers (0012).

ALTER TABLE kh.chunks
    ADD COLUMN revision_id uuid REFERENCES kh.document_revisions (id) ON DELETE CASCADE;

-- ---------------------------------------------------------------------------
-- kh_app sees published documents only.
-- ---------------------------------------------------------------------------

DROP POLICY kh_app_select ON kh.documents;
CREATE POLICY kh_app_select ON kh.documents FOR SELECT TO kh_app
    USING (kh.can_read(audience) AND state = 'published');

-- The successor lookup of 0008 only accepts a published document.
CREATE OR REPLACE FUNCTION kh.mark_record_outdated(rec uuid, flag boolean, successor text, note text)
    RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    rec_aud  text;
    succ_aud text;
    who      text := kh.caller_sub();
BEGIN
    SELECT audience INTO rec_aud FROM kh.records WHERE id = rec FOR NO KEY UPDATE;
    IF rec_aud IS NULL OR who IS NULL OR NOT kh.can_read(rec_aud) THEN
        RETURN NULL;                       -- missing, hidden and anonymous answer the same
    END IF;
    IF EXISTS (SELECT 1 FROM kh.records WHERE id = rec AND dataset_row <> '') THEN
        RAISE EXCEPTION 'record mirrors a dataset row' USING ERRCODE = 'P0K0B';
    END IF;
    IF EXISTS (SELECT 1 FROM kh.records WHERE id = rec AND outdated_reason = 'purge') THEN
        RAISE EXCEPTION 'record is being purged' USING ERRCODE = 'P0K0F';
    END IF;
    IF flag AND successor <> '' THEN
        IF successor !~ '^(doc|rec):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
           OR successor = 'rec:' || rec::text THEN
            RAISE EXCEPTION 'replaced_by is invalid' USING ERRCODE = 'P0K07';
        END IF;
        IF left(successor, 3) = 'doc' THEN
            SELECT audience INTO succ_aud FROM kh.documents
             WHERE id = substr(successor, 5)::uuid AND state = 'published';
        ELSE
            SELECT audience INTO succ_aud FROM kh.records WHERE id = substr(successor, 5)::uuid FOR KEY SHARE;
        END IF;
        IF succ_aud IS DISTINCT FROM rec_aud THEN   -- missing and other-group answer the same
            RAISE EXCEPTION 'replaced_by is invalid' USING ERRCODE = 'P0K07';
        END IF;
    END IF;
    UPDATE kh.records
       SET outdated      = flag,
           outdated_at   = CASE WHEN flag THEN now() ELSE NULL END,
           outdated_by   = CASE WHEN flag THEN who ELSE '' END,
           outdated_note = CASE WHEN flag THEN note ELSE '' END,
           replaced_by   = CASE WHEN flag THEN successor ELSE '' END,
           outdated_reason = ''
     WHERE id = rec;
    RETURN true;
END $$;

