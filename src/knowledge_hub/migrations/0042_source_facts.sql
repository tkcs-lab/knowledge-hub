-- 0042: the source facts of the further conditions (plan 163, 3.17, 3.3 and 3.9).
--
-- source_text_layer and no_form_controls of a policy's auto_requires read stored source facts: versioned
-- statements about the original, measured from it by the converter's evidence stage, bound to the exact
-- recognition result and original, and stored by the hub (kh_indexer) in the transaction of the assessment.
-- They are not checks: they add nothing to the verdict of an assessment and are never shown as a finding.
--
-- * kh.fact_versions (fact, version): the current version of each fact; written by migrations only.
-- * kh.source_facts: one row per document, recognition result, original, fact and version; insert only.
--   kh.source_facts_guard refuses every update, and a delete while the recognition and the document still
--   exist (the row goes with its recognition or its document, whichever cascade comes first); an insert
--   only when the recognition exists, is of the row's document, is succeeded or partial, its result_id and
--   original (sha256) are those of the row, and fact and version are a row of kh.fact_versions.
-- * Rights (3.3): kh_indexer selects and inserts kh.source_facts and selects kh.fact_versions; kh_app
--   selects a fact only when the active rendition of its (readable) document has a recognition with the
--   fact's result_id and the fact's original; kh_review, kh_bi and PUBLIC get nothing.
-- * kh.auto_eligibility: copied from its newest definition (0038; 0039 to 0041 only call it), with only the
--   branch of source_text_layer and no_form_controls replaced (see its head).

-- ---------------------------------------------------------------------------
-- The current version of each fact: written by migrations only.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.fact_versions (
    fact    text PRIMARY KEY,
    version int NOT NULL CHECK (version >= 1)
);
INSERT INTO kh.fact_versions (fact, version) VALUES ('source_text_layer', 1), ('no_form_controls', 1);

-- ---------------------------------------------------------------------------
-- Source facts: insert only.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.source_facts (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id    uuid NOT NULL REFERENCES kh.documents (id) ON DELETE CASCADE,
    recognition_id uuid NOT NULL REFERENCES kh.recognitions (id) ON DELETE CASCADE,
    result_id      text NOT NULL,
    sha256         text NOT NULL,                   -- the original
    fact           text NOT NULL,
    version        int NOT NULL CHECK (version >= 1),
    state          text NOT NULL CHECK (state IN ('confirmed', 'disproven', 'unknown', 'not_applicable')),
    reason         text NULL CHECK (reason IS NULL OR reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    pages          jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(pages) = 'array'),
    numbers        jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(numbers) = 'array'),
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, result_id, sha256, fact, version)
);
CREATE INDEX source_facts_recognition_idx ON kh.source_facts (recognition_id);

-- A fact names the result and original of its recognition; it is never updated and is deleted only with
-- its recognition or its document (the cascade runs after the parent row is gone).
CREATE FUNCTION kh.source_facts_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    rec kh.recognitions%ROWTYPE;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'a source fact cannot change' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN
        IF EXISTS (SELECT 1 FROM kh.recognitions WHERE id = OLD.recognition_id)
           AND EXISTS (SELECT 1 FROM kh.documents WHERE id = OLD.document_id) THEN
            RAISE EXCEPTION 'a source fact is deleted only with its recognition' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    SELECT * INTO rec FROM kh.recognitions WHERE id = NEW.recognition_id;
    IF rec.id IS NULL
       OR rec.document_id IS DISTINCT FROM NEW.document_id
       OR rec.state NOT IN ('succeeded', 'partial')
       OR rec.result_id IS NULL OR rec.result_id IS DISTINCT FROM NEW.result_id
       OR rec.sha256 IS DISTINCT FROM NEW.sha256
       OR NOT EXISTS (SELECT 1 FROM kh.fact_versions v WHERE v.fact = NEW.fact AND v.version = NEW.version) THEN
        RAISE EXCEPTION 'the source fact does not name the result and original of a finished recognition of its document, or a current fact'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
REVOKE EXECUTE ON FUNCTION kh.source_facts_guard() FROM PUBLIC;
CREATE TRIGGER source_facts_guard BEFORE INSERT OR UPDATE OR DELETE ON kh.source_facts
    FOR EACH ROW EXECUTE FUNCTION kh.source_facts_guard();

-- ---------------------------------------------------------------------------
-- Rights (3.3 and 3.17).
-- ---------------------------------------------------------------------------

REVOKE ALL ON kh.source_facts, kh.fact_versions FROM PUBLIC;

ALTER TABLE kh.fact_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.fact_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.fact_versions FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT ON kh.fact_versions TO kh_indexer;
CREATE POLICY kh_indexer_select ON kh.fact_versions FOR SELECT TO kh_indexer USING (true);

ALTER TABLE kh.source_facts ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.source_facts FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.source_facts FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT, INSERT ON kh.source_facts TO kh_indexer;
CREATE POLICY kh_indexer_select ON kh.source_facts FOR SELECT TO kh_indexer USING (true);
CREATE POLICY kh_indexer_insert ON kh.source_facts FOR INSERT TO kh_indexer WITH CHECK (true);
GRANT SELECT ON kh.source_facts TO kh_app;
CREATE POLICY kh_app_select ON kh.source_facts FOR SELECT TO kh_app
    USING (EXISTS (SELECT 1 FROM kh.documents d
                     JOIN kh.renditions r ON r.id = d.active_rendition
                     JOIN kh.recognitions c ON c.id = r.recognition_id
                    WHERE d.id = source_facts.document_id
                      AND c.result_id = source_facts.result_id
                      AND c.sha256 = source_facts.sha256
                      AND r.sha256 = source_facts.sha256));

-- ---------------------------------------------------------------------------
-- kh.auto_eligibility: the unmet conditions of an automatic promotion (copied from 0038).
--
-- Only the further conditions source_text_layer and no_form_controls changed: each is met only when a row of
-- kh.source_facts exists with the rendition's document, the result_id of the rendition's recognition, the
-- rendition's original, the fact, the version that kh.fact_versions names for it, and the state confirmed.
-- disproven, unknown, not_applicable, no row, a row of another result (another attempt), of another
-- document with the same original or of an older version are unmet, and so are a rendition without a
-- recognition and a recognition without a result; the code stays the name of the condition. Every result
-- stored before 0042 has no fact and stays unmet until kh processing reassess collects the facts. Every other
-- condition is decided as the head of 0038 says.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.auto_eligibility(p_rendition uuid) RETURNS text[]
    LANGUAGE plpgsql STABLE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    fixed constant text[] := ARRAY['recognition_incomplete', 'not_passed', 'evidence_missing', 'evidence_stale',
                                   'finding_open', 'difference_unresolved', 'verification_required',
                                   'person_decided', 'outdated'];
    rn        kh.renditions%ROWTYPE;
    rec       kh.recognitions%ROWTYPE;
    d         kh.documents%ROWTYPE;
    pol       kh.policies%ROWTYPE;
    a         kh.assessments%ROWTYPE;
    b         kh.index_builds%ROWTYPE;
    v_out     text[] := '{}';
    v_ct      text;
    v_pipe    text;
    v_req     text[];
    v_newest  text;
    v_build   uuid;
    v_staged  int;
    v_missing boolean := true;      -- evidence_missing unmet
    v_diff    boolean := true;      -- difference_unresolved unmet
    v_name    text;
BEGIN
    SELECT * INTO rn FROM kh.renditions WHERE id = p_rendition;
    IF NOT FOUND THEN
        RETURN fixed;
    END IF;
    SELECT * INTO d FROM kh.documents WHERE id = rn.document_id;
    IF rn.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    IF d.id IS NOT NULL THEN
        SELECT * INTO pol FROM kh.policies WHERE name = d.policy;
    END IF;
    SELECT * INTO a FROM kh.assessments WHERE id = kh.counting_assessment(rn.id);

    -- recognition_incomplete
    IF rec.id IS NULL OR rec.state IS DISTINCT FROM 'succeeded'
       OR jsonb_typeof(rec.pages) IS DISTINCT FROM 'array' OR jsonb_array_length(rec.pages) = 0
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(rec.pages) p(v)
                   WHERE p.v ->> 'outcome' IS DISTINCT FROM 'ok') THEN
        v_out := array_append(v_out, 'recognition_incomplete');
    END IF;

    -- not_passed
    IF rn.state IS DISTINCT FROM 'passed'
       OR jsonb_typeof(rn.quality #> '{metrics,text_integrity}') IS DISTINCT FROM 'object' THEN
        v_out := array_append(v_out, 'not_passed');
    END IF;

    -- evidence_missing
    IF a.id IS NOT NULL AND rn.derivation_id IS NOT NULL AND a.derivation_id = rn.derivation_id
       AND rec.id IS NOT NULL AND jsonb_typeof(a.checks) = 'array' THEN
        SELECT CASE WHEN count(DISTINCT v.content_type) = 1 THEN min(v.content_type) END INTO v_ct
          FROM kh.document_revisions v WHERE v.document_id = rn.document_id AND v.sha256 = rn.sha256;
        v_pipe := CASE WHEN rec.kind = 'enhanced' THEN 'vlm' ELSE rec.effective ->> 'pipeline' END;
        SELECT q.checks INTO v_req FROM kh.required_checks q
         WHERE q.quality_version = a.quality_version AND q.content_type = v_ct AND q.pipeline = v_pipe;
        IF v_req IS NOT NULL AND NOT EXISTS (
               SELECT 1 FROM unnest(v_req) r(name)
                WHERE NOT EXISTS (SELECT 1 FROM jsonb_array_elements(a.checks) c(v) WHERE c.v ->> 'check' = r.name)
                   OR EXISTS (SELECT 1 FROM jsonb_array_elements(a.checks) c(v)
                               WHERE c.v ->> 'check' = r.name
                                 AND (c.v ->> 'outcome' IS NULL
                                      OR c.v ->> 'outcome' NOT IN ('pass', 'uncertain', 'failed', 'unavailable')))) THEN
            v_missing := false;
        END IF;
    END IF;
    IF v_missing THEN
        v_out := array_append(v_out, 'evidence_missing');
    END IF;

    -- evidence_stale
    SELECT n.result_id INTO v_newest FROM kh.recognitions n
     WHERE n.document_id = rn.document_id AND n.sha256 = rn.sha256 AND n.kind = 'native' AND n.state = 'succeeded'
     ORDER BY n.finished_at DESC NULLS LAST, n.created_at DESC, n.id LIMIT 1;
    v_build := kh.fitting_build(rn.id);
    IF v_build IS NOT NULL THEN
        SELECT * INTO b FROM kh.index_builds WHERE id = v_build;
        SELECT count(*) INTO v_staged FROM kh.staged_chunks WHERE build_id = v_build;
    END IF;
    IF a.id IS NULL OR rec.id IS NULL OR b.id IS NULL
       OR a.quality_version IS DISTINCT FROM (SELECT max(q.quality_version) FROM kh.required_checks q)
       OR a.recognition_id IS DISTINCT FROM rn.recognition_id
       OR rec.result_id IS NULL OR a.result_id IS DISTINCT FROM rec.result_id
       OR rn.derivation_id IS NULL
       OR rn.artifacts -> 'chunks' ->> 'sha256' IS NULL
       OR a.chunks_sha256 IS DISTINCT FROM rn.artifacts -> 'chunks' ->> 'sha256'
       OR b.rendition_id IS DISTINCT FROM rn.id
       OR b.chunks IS NULL OR v_staged IS DISTINCT FROM b.chunks
       OR kh.derivation_hash(rec.result_id, rn.derived_fingerprint, rn.artifacts -> 'markdown' ->> 'sha256',
                             b.chunks_sha256) IS DISTINCT FROM rn.derivation_id
       OR a.compared_result_id IS DISTINCT FROM v_newest THEN
        v_out := array_append(v_out, 'evidence_stale');
    END IF;

    -- difference_unresolved (computed before finding_open, which needs it)
    IF a.id IS NOT NULL AND jsonb_typeof(a.checks) = 'array' AND a.compared_result_id IS NOT NULL
       AND EXISTS (SELECT 1 FROM kh.recognitions n
                    WHERE n.document_id = rn.document_id AND n.sha256 = rn.sha256 AND n.kind = 'native'
                      AND n.state = 'succeeded' AND n.result_id = a.compared_result_id)
       AND EXISTS (SELECT 1 FROM jsonb_array_elements(a.checks) c(v) WHERE c.v ->> 'check' = 'cross_recognition')
       AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(a.checks) c(v)
                        WHERE c.v ->> 'check' = 'cross_recognition'
                          AND c.v ->> 'outcome' IS DISTINCT FROM 'pass')
       AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(kh.open_findings(a.checks)) f(v)
                        WHERE f.v ->> 'check' = 'cross_recognition') THEN
        v_diff := false;
    END IF;

    -- finding_open
    IF a.id IS NULL
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(kh.open_findings(a.checks)) f(v)
                   WHERE f.v ->> 'check' IS DISTINCT FROM 'cross_recognition')
       OR (a.outcome IS DISTINCT FROM 'clear' AND NOT v_missing AND NOT v_diff) THEN
        v_out := array_append(v_out, 'finding_open');
    END IF;

    IF v_diff THEN
        v_out := array_append(v_out, 'difference_unresolved');
    END IF;

    -- verification_required
    IF pol.name IS NULL OR pol.verification IS DISTINCT FROM 'none' THEN
        v_out := array_append(v_out, 'verification_required');
    END IF;

    -- person_decided
    IF rec.id IS NULL OR EXISTS (
           SELECT 1 FROM kh.promotions p
            WHERE p.document_id = rn.document_id
              AND ((p.action IN ('reject', 'rollback')
                    AND (p.from_rendition = rn.id
                         OR (p.action = 'reject' AND p.to_rendition = rn.id)
                         OR p.sha256 IS NULL
                         OR (p.sha256 = rn.sha256 AND (p.fingerprint IS NULL OR p.fingerprint = rec.fingerprint))
                         OR EXISTS (SELECT 1 FROM kh.renditions x JOIN kh.recognitions y ON y.id = x.recognition_id
                                     WHERE x.id IN (p.from_rendition,
                                                    CASE WHEN p.action = 'reject' THEN p.to_rendition END)
                                       AND y.sha256 = rn.sha256 AND y.fingerprint = rec.fingerprint)))
                   OR (p.action IN ('accept_native', 'override')
                       AND (p.sha256 IS NULL OR p.sha256 = rn.sha256)))) THEN
        v_out := array_append(v_out, 'person_decided');
    END IF;

    -- outdated
    IF d.id IS NULL OR d.state = 'withdrawn'
       OR NOT (rn.sha256 IS NOT DISTINCT FROM (SELECT v.sha256 FROM kh.document_revisions v
                                                WHERE v.id = d.published_revision AND v.state = 'published')
               OR rn.sha256 IS NOT DISTINCT FROM (SELECT v.sha256 FROM kh.document_revisions v
                                                   WHERE v.document_id = d.id AND v.state = 'pending'
                                                   ORDER BY v.created_at DESC, v.id DESC LIMIT 1)) THEN
        v_out := array_append(v_out, 'outdated');
    END IF;

    -- the further conditions of the policy: they only add
    FOREACH v_name IN ARRAY coalesce(pol.auto_requires, '{}'::text[]) LOOP
        IF v_name = 'recognitions_agree' THEN
            IF v_diff OR EXISTS (
                   SELECT 1 FROM jsonb_array_elements(a.checks) c(v)
                    WHERE c.v ->> 'check' = 'cross_recognition'
                      AND (jsonb_typeof(c.v -> 'locators') IS DISTINCT FROM 'array'
                           OR jsonb_array_length(c.v -> 'locators') > 0)) THEN
                v_out := array_append(v_out, v_name);
            END IF;
        ELSIF v_name IN ('source_text_layer', 'no_form_controls') THEN
            -- met only by a confirmed fact of the current version for exactly this document, result and original
            IF rec.id IS NULL OR rec.result_id IS NULL OR rn.sha256 IS NULL OR NOT EXISTS (
                   SELECT 1 FROM kh.source_facts f
                     JOIN kh.fact_versions fv ON fv.fact = f.fact AND fv.version = f.version
                    WHERE f.document_id = rn.document_id AND f.result_id = rec.result_id
                      AND f.sha256 = rn.sha256 AND f.fact = v_name AND f.state = 'confirmed') THEN
                v_out := array_append(v_out, v_name);
            END IF;
        ELSE
            v_out := array_append(v_out, 'unknown_requirement:' || coalesce(v_name, 'null'));
        END IF;
    END LOOP;
    RETURN v_out;
END $$;
REVOKE EXECUTE ON FUNCTION kh.auto_eligibility(uuid) FROM PUBLIC;
