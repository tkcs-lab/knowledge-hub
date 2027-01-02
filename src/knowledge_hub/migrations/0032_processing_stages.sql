-- 0032: stored results of the processing stages (plan 163, 3.3): kh.recognitions, kh.assessments and
-- kh.required_checks, the stage columns of kh.renditions and the processing columns of kh.policies.
--
-- kh_app reads a rendition only when it is the document's active one or has ever been active
-- (first_active_at), so a held native replacement is as invisible as an enhanced candidate. A recognition
-- and an assessment are read only for the active rendition. kh_review reaches all of it through definers
-- of later migrations; kh_bi and PUBLIC get nothing.

-- ---------------------------------------------------------------------------
-- Recognitions: one row per attempt.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.recognitions (
    id            uuid PRIMARY KEY,                 -- the identity of the attempt
    document_id   uuid NOT NULL REFERENCES kh.documents (id) ON DELETE CASCADE,
    sha256        text NOT NULL,                    -- the original
    fingerprint   text NOT NULL,                    -- the recognition configuration only (3.4)
    attempt       int NOT NULL CHECK (attempt >= 0),
    job_id        bigint NULL,                      -- null for an enhancement (its lease is its own)
    kind          text NOT NULL CHECK (kind IN ('native', 'enhanced', 'legacy')),
    profile       text NOT NULL,
    effective     jsonb NOT NULL DEFAULT '{}',      -- redacted effective configuration
    versions      jsonb NOT NULL DEFAULT '{}',
    state         text NOT NULL DEFAULT 'running'
                  CHECK (state IN ('running', 'succeeded', 'partial', 'failed', 'abandoned')),
    pages         jsonb NOT NULL DEFAULT '[]',      -- per page outcome, numbers only
    diagnostics   jsonb NOT NULL DEFAULT '{}',      -- never content
    artifacts     jsonb NOT NULL DEFAULT '{}',      -- document: the native Docling JSON
    native_sha256 text NULL,
    result_id     text NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz NULL,
    UNIQUE (document_id, sha256, fingerprint, attempt)
);
CREATE UNIQUE INDEX recognitions_one_running ON kh.recognitions (document_id, sha256, fingerprint)
    WHERE state = 'running';

-- ---------------------------------------------------------------------------
-- Renditions: the derived result of one recognition (null for old rows).
-- ---------------------------------------------------------------------------

ALTER TABLE kh.renditions
    ADD COLUMN recognition_id      uuid NULL REFERENCES kh.recognitions (id),  -- no cascade: renditions go first
    ADD COLUMN derived_fingerprint text NULL,
    ADD COLUMN derivation_id       text NULL,
    ADD COLUMN first_active_at     timestamptz NULL,
    ADD COLUMN origin              text NOT NULL DEFAULT 'native' CHECK (origin IN ('native', 'enhanced'));
CREATE INDEX renditions_recognition_idx ON kh.renditions (recognition_id) WHERE recognition_id IS NOT NULL;

-- Old rows (3.3): the active one, every superseded one, and for a retired revision whose original has
-- neither, the newest usable one that the history showed until now. Done before the trigger exists.
UPDATE kh.renditions r SET first_active_at = coalesce(r.finished_at, r.created_at)
 WHERE r.state = 'superseded'
    OR EXISTS (SELECT 1 FROM kh.documents d WHERE d.active_rendition = r.id);
UPDATE kh.renditions r SET first_active_at = coalesce(r.finished_at, r.created_at)
  FROM (SELECT DISTINCT ON (n.document_id, n.sha256) n.id
          FROM kh.renditions n
          JOIN kh.document_revisions v
            ON v.document_id = n.document_id AND v.sha256 = n.sha256
           AND v.state = 'retired' AND v.published_authority IS NOT NULL
         WHERE n.state IN ('passed', 'degraded')
           AND n.artifacts -> 'markdown' ->> 'key' IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM kh.renditions o
                            WHERE o.document_id = n.document_id AND o.sha256 = n.sha256
                              AND o.first_active_at IS NOT NULL)
         ORDER BY n.document_id, n.sha256, n.finished_at DESC NULLS LAST, n.id) pick
 WHERE r.id = pick.id;

-- ---------------------------------------------------------------------------
-- Assessments: insert only; the newest row of the newest quality version counts.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.assessments (
    id                 uuid PRIMARY KEY,
    rendition_id       uuid NOT NULL REFERENCES kh.renditions (id) ON DELETE CASCADE,
    recognition_id     uuid NOT NULL REFERENCES kh.recognitions (id),
    result_id          text NOT NULL,
    derivation_id      text NOT NULL,
    chunks_sha256      text NOT NULL,               -- the exact texts that were checked
    compared_result_id text NULL,                   -- the native result cross_recognition read
    quality_version    int NOT NULL CHECK (quality_version >= 1),
    applicable         text[] NOT NULL,
    outcome            text NOT NULL CHECK (outcome IN ('clear', 'uncertain', 'failed')),
    checks             jsonb NOT NULL DEFAULT '[]', -- {check, version, outcome, reason, locators}
    created_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE NULLS NOT DISTINCT (rendition_id, quality_version, compared_result_id)
);
CREATE INDEX assessments_recognition_idx ON kh.assessments (recognition_id);

-- ---------------------------------------------------------------------------
-- Required checks: written by migrations only. A worker cannot leave one out unseen.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.required_checks (
    quality_version int NOT NULL CHECK (quality_version >= 1),
    content_type    text NOT NULL,
    pipeline        text NOT NULL,
    checks          text[] NOT NULL CHECK (cardinality(checks) > 0),
    PRIMARY KEY (quality_version, content_type, pipeline)
);

-- Quality version 1 (3.9). A check applies where the format can hold what it measures: the page
-- geometry, text layer and words of table_text_coverage, table_alignment and text_agreement come from a
-- PDF; control_state reads form fields and drawn marks, so a PDF and a picture; cross_recognition needs
-- a second reading, so the vlm pipeline. Docling converts the Office formats and HTML with its simple
-- pipeline. The five derived checks apply everywhere.
WITH sets (name, checks) AS (
    VALUES
    ('derived', ARRAY['derived_tables', 'derived_headings', 'derived_unknown_header', 'derived_coverage',
                      'derived_doubt']),
    ('pdf', ARRAY['table_text_coverage', 'table_header', 'table_groups', 'table_boundary',
                  'table_alignment', 'control_state', 'label_value', 'text_agreement', 'heading_scope']),
    ('picture', ARRAY['table_header', 'table_groups', 'table_boundary', 'control_state', 'label_value',
                      'heading_scope']),
    ('structured', ARRAY['table_header', 'table_groups', 'table_boundary', 'label_value',
                         'heading_scope'])
), rows (content_type, pipeline, base, compare) AS (
    VALUES
    ('application/pdf', 'standard', 'pdf', false),
    ('application/pdf', 'vlm', 'pdf', true),
    ('image/png', 'standard', 'picture', false),
    ('image/png', 'vlm', 'picture', true),
    ('image/jpeg', 'standard', 'picture', false),
    ('image/jpeg', 'vlm', 'picture', true),
    ('image/tiff', 'standard', 'picture', false),
    ('image/tiff', 'vlm', 'picture', true),
    ('application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'simple', 'structured', false),
    ('application/vnd.openxmlformats-officedocument.presentationml.presentation', 'simple', 'structured', false),
    ('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'simple', 'structured', false),
    ('text/html', 'simple', 'structured', false)
)
INSERT INTO kh.required_checks (quality_version, content_type, pipeline, checks)
SELECT 1, r.content_type, r.pipeline,
       b.checks || CASE WHEN r.compare THEN ARRAY['cross_recognition'] ELSE ARRAY[]::text[] END || d.checks
  FROM rows r JOIN sets b ON b.name = r.base JOIN sets d ON d.name = 'derived';

-- ---------------------------------------------------------------------------
-- Policies: processing and enhancement (3.3, 3.8), written by kh setup from kh.yaml.
-- ---------------------------------------------------------------------------

ALTER TABLE kh.policies
    ADD COLUMN processing          text NULL,
    ADD COLUMN enhancement         text NOT NULL DEFAULT 'off'
                                   CHECK (enhancement IN ('off', 'on_request', 'automatic')),
    ADD COLUMN enhancement_profile text NULL,
    ADD COLUMN provisional         text NOT NULL DEFAULT 'hold' CHECK (provisional IN ('hold', 'allow')),
    ADD COLUMN verification        text NOT NULL DEFAULT 'none' CHECK (verification IN ('none', 'required')),
    ADD COLUMN override_approvers  text NULL,
    ADD COLUMN promotion           text NOT NULL DEFAULT 'review' CHECK (promotion IN ('review', 'auto')),
    ADD COLUMN auto_requires       text[] NOT NULL DEFAULT '{}';

-- ---------------------------------------------------------------------------
-- Triggers. The functions are definers so that they read the rows whatever the caller may see.
-- ---------------------------------------------------------------------------

-- A finished recognition cannot change.
CREATE FUNCTION kh.recognitions_frozen() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    IF OLD.state <> 'running' THEN
        RAISE EXCEPTION 'a finished recognition cannot change' USING ERRCODE = 'P0K14';
    END IF;
    RETURN NEW;
END $$;
REVOKE EXECUTE ON FUNCTION kh.recognitions_frozen() FROM PUBLIC;
CREATE TRIGGER recognitions_frozen BEFORE UPDATE ON kh.recognitions
    FOR EACH ROW EXECUTE FUNCTION kh.recognitions_frozen();

-- origin comes from the kind of the recognition, never from the caller; the recognition must be of the
-- same document and original. first_active_at is written only by kh.documents_first_active (below):
-- a caller's value is replaced by the stored one.
CREATE FUNCTION kh.renditions_stage() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    rec kh.recognitions%ROWTYPE;
BEGIN
    NEW.origin := 'native';
    IF NEW.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = NEW.recognition_id;
        IF NOT FOUND OR rec.document_id <> NEW.document_id OR rec.sha256 <> NEW.sha256 THEN
            RAISE EXCEPTION 'the recognition is not of this document and original' USING ERRCODE = '23514';
        END IF;
        IF rec.kind = 'enhanced' THEN
            NEW.origin := 'enhanced';
        END IF;
    END IF;
    IF pg_trigger_depth() < 2 THEN
        IF TG_OP = 'INSERT' THEN
            NEW.first_active_at := NULL;
        ELSE
            NEW.first_active_at := OLD.first_active_at;
        END IF;
    END IF;
    RETURN NEW;
END $$;
REVOKE EXECUTE ON FUNCTION kh.renditions_stage() FROM PUBLIC;
CREATE TRIGGER renditions_stage BEFORE INSERT OR UPDATE ON kh.renditions
    FOR EACH ROW EXECUTE FUNCTION kh.renditions_stage();

-- first_active_at is set when kh.documents.active_rendition first names the row, whichever definer does it.
CREATE FUNCTION kh.documents_first_active() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    IF NEW.active_rendition IS NOT NULL
       AND (TG_OP = 'INSERT' OR NEW.active_rendition IS DISTINCT FROM OLD.active_rendition) THEN
        UPDATE kh.renditions SET first_active_at = now()
         WHERE id = NEW.active_rendition AND first_active_at IS NULL;
    END IF;
    RETURN NULL;
END $$;
REVOKE EXECUTE ON FUNCTION kh.documents_first_active() FROM PUBLIC;
CREATE TRIGGER documents_first_active AFTER INSERT OR UPDATE OF active_rendition ON kh.documents
    FOR EACH ROW EXECUTE FUNCTION kh.documents_first_active();

-- An assessment names the result, derivation and chunk file of its rendition; it is never updated and is
-- deleted only with its rendition (the cascade runs after the rendition is gone).
CREATE FUNCTION kh.assessments_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    rn  kh.renditions%ROWTYPE;
    rec kh.recognitions%ROWTYPE;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'an assessment cannot change' USING ERRCODE = 'P0K14';
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF EXISTS (SELECT 1 FROM kh.renditions WHERE id = OLD.rendition_id) THEN
            RAISE EXCEPTION 'an assessment is deleted only with its rendition' USING ERRCODE = 'P0K14';
        END IF;
        RETURN OLD;
    END IF;
    SELECT * INTO rn FROM kh.renditions WHERE id = NEW.rendition_id;
    IF FOUND THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    IF rn.id IS NULL OR rec.id IS NULL
       OR NEW.recognition_id IS DISTINCT FROM rn.recognition_id
       OR NEW.result_id IS DISTINCT FROM rec.result_id
       OR NEW.derivation_id IS DISTINCT FROM rn.derivation_id
       OR NEW.chunks_sha256 IS DISTINCT FROM rn.artifacts -> 'chunks' ->> 'sha256' THEN
        RAISE EXCEPTION 'the assessment does not name the result, derivation and chunks of its rendition'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
REVOKE EXECUTE ON FUNCTION kh.assessments_guard() FROM PUBLIC;
CREATE TRIGGER assessments_guard BEFORE INSERT OR UPDATE OR DELETE ON kh.assessments
    FOR EACH ROW EXECUTE FUNCTION kh.assessments_guard();

-- ---------------------------------------------------------------------------
-- Rights (3.3).
-- ---------------------------------------------------------------------------

REVOKE ALL ON kh.recognitions, kh.assessments, kh.required_checks FROM PUBLIC;

ALTER TABLE kh.recognitions ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.recognitions FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.recognitions FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE, DELETE ON kh.recognitions TO kh_indexer;
CREATE POLICY kh_indexer_all ON kh.recognitions FOR ALL TO kh_indexer USING (true) WITH CHECK (true);
GRANT SELECT ON kh.recognitions TO kh_app;
CREATE POLICY kh_app_select ON kh.recognitions FOR SELECT TO kh_app
    USING (EXISTS (SELECT 1 FROM kh.documents d JOIN kh.renditions r ON r.id = d.active_rendition
                    WHERE d.id = recognitions.document_id AND r.recognition_id = recognitions.id));

ALTER TABLE kh.assessments ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.assessments FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.assessments FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT ON kh.assessments TO kh_indexer;
CREATE POLICY kh_indexer_select ON kh.assessments FOR SELECT TO kh_indexer USING (true);
CREATE POLICY kh_indexer_insert ON kh.assessments FOR INSERT TO kh_indexer WITH CHECK (true);
GRANT SELECT ON kh.assessments TO kh_app;
CREATE POLICY kh_app_select ON kh.assessments FOR SELECT TO kh_app
    USING (EXISTS (SELECT 1 FROM kh.documents d WHERE d.active_rendition = assessments.rendition_id));

ALTER TABLE kh.required_checks ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.required_checks FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.required_checks FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT ON kh.required_checks TO kh_indexer;
CREATE POLICY kh_indexer_select ON kh.required_checks FOR SELECT TO kh_indexer USING (true);

-- kh_app: a rendition of a readable document only when it is the active one or has been active.
ALTER POLICY kh_app_select ON kh.renditions
    USING (EXISTS (SELECT 1 FROM kh.documents d
                    WHERE d.id = renditions.document_id
                      AND (d.active_rendition = renditions.id OR renditions.first_active_at IS NOT NULL)));
