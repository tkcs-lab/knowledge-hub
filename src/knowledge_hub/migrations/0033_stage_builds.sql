-- 0033: the stored results of index building and the tables of the enhancement queue, promotion,
-- verification, candidate grants and profile state (plan 163, 3.3 and 3.8), and the job kinds
-- build_index and validate_profiles.
--
-- Rights follow the table of 3.3. kh_indexer writes builds, staged chunks, enhancement rows, the index
-- identity and the profile state; it only reads promotions, verifications, grants and the queue control,
-- which definers of later migrations write. kh_app gets no right on any of these tables yet: its select
-- policy on kh.staged_chunks comes with kh.staged_visible (0041). kh_review reaches them through definers
-- of later migrations; kh_bi and PUBLIC get nothing.

-- ---------------------------------------------------------------------------
-- Builds: the index of one rendition for one group and index identity.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.index_builds (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id     uuid NOT NULL REFERENCES kh.documents (id) ON DELETE CASCADE,
    rendition_id    uuid NOT NULL REFERENCES kh.renditions (id) ON DELETE CASCADE,
    fingerprint     text NOT NULL,                  -- the index fingerprint (3.4)
    audience        text NOT NULL,                  -- the group the build was made for
    embedded        boolean NOT NULL,               -- whether the group may be embedded
    embedding_model text NULL,
    dimension       int NULL CHECK (dimension > 0),
    chunks          int NULL CHECK (chunks >= 0),   -- the number of staged rows
    chunks_sha256   text NULL,
    state           text NOT NULL DEFAULT 'building'
                    CHECK (state IN ('building', 'ready', 'active', 'retired', 'failed')),
    job_id          bigint NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    activated_at    timestamptz NULL,
    UNIQUE (rendition_id, fingerprint, audience, embedded)
);
CREATE UNIQUE INDEX index_builds_one_active ON kh.index_builds (document_id) WHERE state = 'active';
CREATE INDEX index_builds_document_idx ON kh.index_builds (document_id);

-- ---------------------------------------------------------------------------
-- Staged chunks: the chunks of a build, written once. The owner columns of kh.chunks (owner key,
-- authority, audience, labels, stale, created time) come from the document by trigger when activation
-- copies the rows, and the revision is the published one at that moment, so a build stores neither.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.staged_chunks (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    build_id        uuid NOT NULL REFERENCES kh.index_builds (id) ON DELETE CASCADE,
    document_id     uuid NOT NULL REFERENCES kh.documents (id) ON DELETE CASCADE,
    ordinal         int NOT NULL,
    heading_path    text NOT NULL DEFAULT '',
    text            text NOT NULL,
    content_sha     text NOT NULL,
    embedding       vector(1024),
    embedding_model text,
    embed_sha256    text NOT NULL,                  -- the hash of the exact string that was embedded
    tsv             tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(heading_path, '') || ' ' || text)) STORED,
    page_from       int NULL,
    page_to         int NULL,
    locator         jsonb NOT NULL DEFAULT '{}',
    UNIQUE (build_id, ordinal)
);
CREATE INDEX staged_chunks_document_idx ON kh.staged_chunks (document_id);
CREATE INDEX staged_chunks_tsv_idx ON kh.staged_chunks USING gin (tsv);

-- ---------------------------------------------------------------------------
-- Index identity: one row, written by the worker before its first job.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.index_identity (
    id             boolean PRIMARY KEY DEFAULT true CHECK (id),
    provider       text NOT NULL,
    model          text NOT NULL,
    dimension      int NOT NULL CHECK (dimension > 0),
    schema_version int NOT NULL CHECK (schema_version >= 1),
    updated_at     timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- Enhancements: one row per document, original and recognition fingerprint (3.8).
-- ---------------------------------------------------------------------------

CREATE TABLE kh.enhancements (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id     uuid NOT NULL REFERENCES kh.documents (id) ON DELETE CASCADE,
    sha256          text NOT NULL,                  -- the original
    fingerprint     text NOT NULL,                  -- the recognition fingerprint of the enhancement profile
    state           text NOT NULL DEFAULT 'queued'
                    CHECK (state IN ('not_queued', 'queued', 'running', 'waiting_runtime', 'succeeded',
                                     'failed', 'cancelled')),
    attempts        int NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    not_before      timestamptz NOT NULL DEFAULT now(),
    lease_until     timestamptz NULL,
    lease_token     uuid NULL,
    reason          text NULL,
    requested_by    text NOT NULL,
    upstream        text NOT NULL DEFAULT 'not_contacted'
                    CHECK (upstream IN ('not_contacted', 'completed', 'unconfirmed')),
    converter_child text NULL CHECK (converter_child IN ('terminated', 'unknown')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, sha256, fingerprint)
);
CREATE INDEX enhancements_queue_idx ON kh.enhancements (state, not_before);

-- One row: admission, pause and the stored result of the conformance probe (3.8, 3.10).
CREATE TABLE kh.enhancement_control (
    id         boolean PRIMARY KEY DEFAULT true CHECK (id),
    admission  boolean NOT NULL DEFAULT true,
    paused     boolean NOT NULL DEFAULT false,
    note       text NOT NULL DEFAULT '',
    updated_by text NULL,
    probe      jsonb NOT NULL DEFAULT '{}',         -- passed, code, configuration_hash, route_hash, checked_at
    updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO kh.enhancement_control (id) VALUES (true);

-- ---------------------------------------------------------------------------
-- Promotions and verifications: append-only, with a foreign key to the document only. The ids of
-- renditions, builds and assessments are plain values with their own copy of the original's hash, the
-- recognition fingerprint and the derivation, so a cleanup never fails on them.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.promotions (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id    uuid NOT NULL REFERENCES kh.documents (id) ON DELETE CASCADE,
    action         text NOT NULL CHECK (action IN ('promote', 'reject', 'rollback', 'override', 'accept_native')),
    from_rendition uuid NULL,
    to_rendition   uuid NULL,
    from_build     uuid NULL,
    to_build       uuid NULL,
    assessment_id  uuid NULL,
    sha256         text NULL,                       -- the original
    fingerprint    text NULL,                       -- the recognition fingerprint
    derivation_id  text NULL,
    rule           text NULL,                       -- the automatic rule, or
    person         text NULL,                       -- the person who decided
    reason         text NULL,
    evidence       jsonb NOT NULL DEFAULT '{}',     -- the evidence snapshot
    created_at     timestamptz NOT NULL DEFAULT now(),
    CHECK (num_nonnulls(rule, person) >= 1)
);
CREATE INDEX promotions_document_idx ON kh.promotions (document_id, created_at);

CREATE TABLE kh.verifications (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id       uuid NOT NULL REFERENCES kh.documents (id) ON DELETE CASCADE,
    rendition_id      uuid NOT NULL,
    derivation_id     text NOT NULL,
    assessment_id     uuid NULL,
    sha256            text NOT NULL,                -- the original
    fingerprint       text NULL,                    -- the recognition fingerprint (null for a legacy text)
    revision_digest   text NOT NULL,
    person            text NOT NULL,
    accepted_findings jsonb NOT NULL DEFAULT '[]',
    note              text NOT NULL DEFAULT '',
    created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX verifications_document_idx ON kh.verifications (document_id, derivation_id);

-- ---------------------------------------------------------------------------
-- Candidate grants: one person may evaluate one build until the grant expires (3.9).
-- ---------------------------------------------------------------------------

CREATE TABLE kh.candidate_grants (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    build_id   uuid NOT NULL REFERENCES kh.index_builds (id) ON DELETE CASCADE,
    email      text NOT NULL CHECK (email <> '' AND email = lower(email)),
    granted_by text NOT NULL,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (build_id, email)
);

-- ---------------------------------------------------------------------------
-- Profile state: per profile and content type the problems, the redacted effective configuration and the
-- fingerprints, and one row with the catalogue; written by the hub at start and by validate_profiles.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.profile_state (
    kind                    text NOT NULL CHECK (kind IN ('profile', 'catalog')),
    profile                 text NOT NULL DEFAULT '',
    content_type            text NOT NULL DEFAULT '',
    converter               text NULL CHECK (converter IN ('native', 'enhancement')),
    problems                jsonb NOT NULL DEFAULT '[]',
    effective               jsonb NOT NULL DEFAULT '{}',
    recognition_fingerprint text NULL,
    derived_fingerprint     text NULL,
    catalog                 jsonb NULL,
    updated_at              timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, profile, content_type),
    CHECK ((kind = 'profile') = (profile <> '' AND content_type <> '')),
    CHECK ((kind = 'catalog') = (catalog IS NOT NULL))
);
CREATE UNIQUE INDEX profile_state_one_catalog ON kh.profile_state (kind) WHERE kind = 'catalog';

-- ---------------------------------------------------------------------------
-- Job kinds.
-- ---------------------------------------------------------------------------

ALTER TABLE kh.index_jobs DROP CONSTRAINT index_jobs_kind_check;
ALTER TABLE kh.index_jobs ADD CONSTRAINT index_jobs_kind_check
    CHECK (kind IN ('embed_record', 'dataset_refresh', 'index_document', 'process_revision', 'build_index',
                    'validate_profiles'));

-- ---------------------------------------------------------------------------
-- Triggers. The functions are definers so that they read the rows whatever the caller may see.
-- ---------------------------------------------------------------------------

-- A build belongs to a rendition of its own document. Once it left building (ready, active, retired) its
-- content is fixed: it never goes back to building or failed, and what it was built from and of does not
-- change, so its staged rows cannot be rewritten by reopening it.
CREATE FUNCTION kh.index_builds_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.rendition_id IS DISTINCT FROM OLD.rendition_id
       OR NEW.document_id IS DISTINCT FROM OLD.document_id THEN
        IF NOT EXISTS (SELECT 1 FROM kh.renditions
                        WHERE id = NEW.rendition_id AND document_id = NEW.document_id) THEN
            RAISE EXCEPTION 'the rendition is not of this document' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.state IN ('ready', 'active', 'retired') THEN
        IF NEW.state IN ('building', 'failed')
           OR (NEW.document_id, NEW.rendition_id, NEW.fingerprint, NEW.audience, NEW.embedded,
               NEW.embedding_model, NEW.dimension, NEW.chunks, NEW.chunks_sha256)
              IS DISTINCT FROM
              (OLD.document_id, OLD.rendition_id, OLD.fingerprint, OLD.audience, OLD.embedded,
               OLD.embedding_model, OLD.dimension, OLD.chunks, OLD.chunks_sha256) THEN
            RAISE EXCEPTION 'a finished build cannot change' USING ERRCODE = 'P0K14';
        END IF;
    END IF;
    RETURN NEW;
END $$;
REVOKE EXECUTE ON FUNCTION kh.index_builds_guard() FROM PUBLIC;
CREATE TRIGGER index_builds_guard BEFORE INSERT OR UPDATE ON kh.index_builds
    FOR EACH ROW EXECUTE FUNCTION kh.index_builds_guard();

-- A staged row is written only while its build is building (or failed, so that a retry can clear it), and
-- only for the build's document. After the build is ready, active or retired the rows go only with the
-- build or the document: the cascade runs after that row is gone. The build row is locked FOR SHARE, so a row cannot
-- slip in while another transaction marks the build ready.
CREATE FUNCTION kh.staged_chunks_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    b kh.index_builds%ROWTYPE;
BEGIN
    IF TG_OP = 'DELETE' AND NOT EXISTS (SELECT 1 FROM kh.documents WHERE id = OLD.document_id) THEN
        RETURN OLD;                                 -- the cascade of a deleted document
    END IF;
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT * INTO b FROM kh.index_builds WHERE id = OLD.build_id FOR SHARE;
        IF FOUND AND b.state NOT IN ('building', 'failed') THEN
            RAISE EXCEPTION 'the chunks of a finished build go only with the build' USING ERRCODE = 'P0K14';
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
    END IF;
    SELECT * INTO b FROM kh.index_builds WHERE id = NEW.build_id FOR SHARE;
    IF FOUND AND b.state NOT IN ('building', 'failed') THEN
        RAISE EXCEPTION 'the chunks of a finished build go only with the build' USING ERRCODE = 'P0K14';
    END IF;
    IF FOUND AND b.document_id <> NEW.document_id THEN
        RAISE EXCEPTION 'a staged chunk is of the document of its build' USING ERRCODE = '23514';
    END IF;
    -- No build row: the foreign key rejects the chunk.
    RETURN NEW;
END $$;
REVOKE EXECUTE ON FUNCTION kh.staged_chunks_guard() FROM PUBLIC;
CREATE TRIGGER staged_chunks_guard BEFORE INSERT OR UPDATE OR DELETE ON kh.staged_chunks
    FOR EACH ROW EXECUTE FUNCTION kh.staged_chunks_guard();

-- Promotions and verifications are append-only: never updated, deleted only with their document.
CREATE FUNCTION kh.append_only_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'P0K14';
    END IF;
    IF EXISTS (SELECT 1 FROM kh.documents WHERE id = OLD.document_id) THEN
        RAISE EXCEPTION '% is deleted only with its document', TG_TABLE_NAME USING ERRCODE = 'P0K14';
    END IF;
    RETURN OLD;
END $$;
REVOKE EXECUTE ON FUNCTION kh.append_only_guard() FROM PUBLIC;
CREATE TRIGGER promotions_append_only BEFORE UPDATE OR DELETE ON kh.promotions
    FOR EACH ROW EXECUTE FUNCTION kh.append_only_guard();
CREATE TRIGGER verifications_append_only BEFORE UPDATE OR DELETE ON kh.verifications
    FOR EACH ROW EXECUTE FUNCTION kh.append_only_guard();

-- ---------------------------------------------------------------------------
-- Rights (3.3).
-- ---------------------------------------------------------------------------

REVOKE ALL ON kh.index_builds, kh.staged_chunks, kh.index_identity, kh.enhancements, kh.enhancement_control,
              kh.promotions, kh.verifications, kh.candidate_grants, kh.profile_state FROM PUBLIC;

ALTER TABLE kh.index_builds ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.index_builds FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.index_builds FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE, DELETE ON kh.index_builds TO kh_indexer;
CREATE POLICY kh_indexer_all ON kh.index_builds FOR ALL TO kh_indexer USING (true) WITH CHECK (true);

ALTER TABLE kh.staged_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.staged_chunks FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.staged_chunks FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE, DELETE ON kh.staged_chunks TO kh_indexer;
CREATE POLICY kh_indexer_all ON kh.staged_chunks FOR ALL TO kh_indexer USING (true) WITH CHECK (true);

ALTER TABLE kh.enhancements ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.enhancements FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.enhancements FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE, DELETE ON kh.enhancements TO kh_indexer;
CREATE POLICY kh_indexer_all ON kh.enhancements FOR ALL TO kh_indexer USING (true) WITH CHECK (true);

ALTER TABLE kh.profile_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.profile_state FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.profile_state FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE, DELETE ON kh.profile_state TO kh_indexer;
CREATE POLICY kh_indexer_all ON kh.profile_state FOR ALL TO kh_indexer USING (true) WITH CHECK (true);

ALTER TABLE kh.index_identity ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.index_identity FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.index_identity FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE ON kh.index_identity TO kh_indexer;
CREATE POLICY kh_indexer_select ON kh.index_identity FOR SELECT TO kh_indexer USING (true);
CREATE POLICY kh_indexer_insert ON kh.index_identity FOR INSERT TO kh_indexer WITH CHECK (true);
CREATE POLICY kh_indexer_update ON kh.index_identity FOR UPDATE TO kh_indexer USING (true) WITH CHECK (true);

-- Written by definers or migrations only: kh_indexer reads.
ALTER TABLE kh.promotions ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.promotions FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.promotions FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT ON kh.promotions TO kh_indexer;
CREATE POLICY kh_indexer_select ON kh.promotions FOR SELECT TO kh_indexer USING (true);

ALTER TABLE kh.verifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.verifications FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.verifications FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT ON kh.verifications TO kh_indexer;
CREATE POLICY kh_indexer_select ON kh.verifications FOR SELECT TO kh_indexer USING (true);

-- Written by migrator definers only: kh_indexer reads.
ALTER TABLE kh.candidate_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.candidate_grants FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.candidate_grants FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT ON kh.candidate_grants TO kh_indexer;
CREATE POLICY kh_indexer_select ON kh.candidate_grants FOR SELECT TO kh_indexer USING (true);

ALTER TABLE kh.enhancement_control ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.enhancement_control FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.enhancement_control FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT ON kh.enhancement_control TO kh_indexer;
CREATE POLICY kh_indexer_select ON kh.enhancement_control FOR SELECT TO kh_indexer USING (true);
