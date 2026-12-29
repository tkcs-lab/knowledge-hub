-- 0029: the object deletion queue (plan 157, 3.1). A database trigger queues the stored files of every
-- deleted revision and document; the caller deletes them afterwards and retries what failed.

CREATE TABLE kh.object_deletions (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind         text NOT NULL CHECK (kind IN ('key', 'prefix')),
    value        text NOT NULL,
    document_id  uuid NULL,
    queued_at    timestamptz NOT NULL DEFAULT now(),
    attempts     int NOT NULL DEFAULT 0,
    last_error   text NOT NULL DEFAULT '',
    CHECK ((kind = 'prefix' AND document_id IS NOT NULL AND value = 'derived/' || document_id || '/')
        OR (kind = 'key' AND value <> '')),
    UNIQUE (kind, value)
);

REVOKE ALL ON kh.object_deletions FROM PUBLIC;
ALTER TABLE kh.object_deletions ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.object_deletions FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.object_deletions FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE, DELETE ON kh.object_deletions TO kh_indexer;
CREATE POLICY kh_indexer_all ON kh.object_deletions FOR ALL TO kh_indexer USING (true) WITH CHECK (true);

CREATE FUNCTION kh.queue_revision_blob() RETURNS trigger
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    IF OLD.blob_key <> '' THEN
        INSERT INTO kh.object_deletions (kind, value, document_id)
        VALUES ('key', OLD.blob_key, OLD.document_id)
        ON CONFLICT DO NOTHING;
    END IF;
    RETURN NULL;
END $$;
REVOKE EXECUTE ON FUNCTION kh.queue_revision_blob() FROM PUBLIC;

CREATE FUNCTION kh.queue_document_derived() RETURNS trigger
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    INSERT INTO kh.object_deletions (kind, value, document_id)
    VALUES ('prefix', 'derived/' || OLD.id || '/', OLD.id)
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END $$;
REVOKE EXECUTE ON FUNCTION kh.queue_document_derived() FROM PUBLIC;

CREATE TRIGGER queue_revision_blob AFTER DELETE ON kh.document_revisions
    FOR EACH ROW EXECUTE FUNCTION kh.queue_revision_blob();
CREATE TRIGGER queue_document_derived AFTER DELETE ON kh.documents
    FOR EACH ROW EXECUTE FUNCTION kh.queue_document_derived();

CREATE INDEX chunks_record_idx ON kh.chunks (record_id) WHERE record_id IS NOT NULL;
CREATE INDEX chunks_document_idx ON kh.chunks (document_id) WHERE document_id IS NOT NULL;
CREATE INDEX chunks_revision_idx ON kh.chunks (revision_id) WHERE revision_id IS NOT NULL;
CREATE INDEX chunks_rendition_idx ON kh.chunks (rendition_id) WHERE rendition_id IS NOT NULL;
CREATE INDEX documents_active_rendition_idx ON kh.documents (active_rendition)
    WHERE active_rendition IS NOT NULL;
