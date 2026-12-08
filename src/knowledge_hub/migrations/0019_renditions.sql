-- 0019: renditions, uploads, chunk locators and revision publish rule columns (plan 111, 3.3).

CREATE TABLE kh.renditions (
    id            uuid PRIMARY KEY,
    document_id   uuid NOT NULL REFERENCES kh.documents (id) ON DELETE CASCADE,
    sha256        text NOT NULL,                 -- the original's content hash
    config_hash   text NOT NULL,                 -- sha256 of the canonical JSON of {config, converter info}
    processor     text NOT NULL CHECK (processor IN ('docling')),
    versions      jsonb NOT NULL DEFAULT '{}',   -- converter /v1/info
    config        jsonb NOT NULL DEFAULT '{}',   -- ocr_lang, max_pages, max_tokens, document_timeout, contract
    state         text NOT NULL DEFAULT 'queued'
                  CHECK (state IN ('queued','running','passed','degraded','failed','superseded')),
    accepted_by   text NULL,                     -- approver email when a degraded rendition was accepted
    job_id        bigint NULL,                   -- kh.index_jobs id of the conversion that owns it
    quality       jsonb NOT NULL DEFAULT '{}',
    diagnostics   jsonb NOT NULL DEFAULT '{}',   -- never content
    artifacts     jsonb NOT NULL DEFAULT '{}',
    created_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz NULL,
    UNIQUE (document_id, sha256, config_hash)
);

CREATE TABLE kh.uploads (
    id            uuid PRIMARY KEY,
    key_sub       text NOT NULL,            -- key:<id>, from kh.caller_sub()
    policy        text NOT NULL REFERENCES kh.policies (name) ON DELETE CASCADE,
    audience      text NOT NULL,
    blob_key      text NOT NULL,            -- docs/_in/<upload id>/<sha256>
    sha256        text NOT NULL,
    size          bigint NOT NULL,
    content_type  text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz NOT NULL,
    consumed_at   timestamptz NULL,
    revision_id   uuid NULL
);

ALTER TABLE kh.renditions ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.renditions FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.renditions FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE, DELETE ON kh.renditions TO kh_indexer;
CREATE POLICY kh_indexer_all ON kh.renditions FOR ALL TO kh_indexer USING (true) WITH CHECK (true);
-- kh_app reads the renditions of the documents it can see; the documents policy does the filtering.
GRANT SELECT ON kh.renditions TO kh_app;
CREATE POLICY kh_app_select ON kh.renditions FOR SELECT TO kh_app
    USING (EXISTS (SELECT 1 FROM kh.documents d WHERE d.id = document_id));
-- No kh_review grant: reads go through definers.

ALTER TABLE kh.uploads ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.uploads FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.uploads FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT ON kh.uploads TO kh_app;
CREATE POLICY kh_app_select ON kh.uploads FOR SELECT TO kh_app USING (key_sub = kh.caller_sub());
CREATE POLICY kh_app_insert ON kh.uploads FOR INSERT TO kh_app
    WITH CHECK (key_sub = kh.caller_sub() AND kh.can_read(audience) AND kh.caller_type() = 'n8n_workflow');
GRANT SELECT, DELETE ON kh.uploads TO kh_indexer;
CREATE POLICY kh_indexer_select ON kh.uploads FOR SELECT TO kh_indexer USING (true);
CREATE POLICY kh_indexer_delete ON kh.uploads FOR DELETE TO kh_indexer USING (true);

ALTER TABLE kh.documents
    ADD COLUMN active_rendition uuid NULL REFERENCES kh.renditions (id) ON DELETE SET NULL;

ALTER TABLE kh.chunks
    ADD COLUMN rendition_id uuid NULL REFERENCES kh.renditions (id) ON DELETE CASCADE,
    ADD COLUMN page_from int NULL,
    ADD COLUMN page_to int NULL,
    ADD COLUMN locator jsonb NOT NULL DEFAULT '{}';

-- Both are set at insert only; the immutability trigger of 0011 compares whole rows, so they are covered.
ALTER TABLE kh.document_revisions
    ADD COLUMN publish_rule text NOT NULL DEFAULT 'none'
        CHECK (publish_rule IN ('none', 'now', 'reduced', 'pending')),
    ADD COLUMN publish_authority text NULL REFERENCES kh.authority (name);

CREATE FUNCTION kh.is_processed_type(p text) RETURNS boolean
    LANGUAGE sql IMMUTABLE
    AS $$ SELECT p NOT IN ('text/markdown', 'text/plain') $$;
REVOKE EXECUTE ON FUNCTION kh.is_processed_type(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.is_processed_type(text) TO kh_app, kh_indexer, kh_review;
