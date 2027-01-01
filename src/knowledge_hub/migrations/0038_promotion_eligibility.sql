-- 0038: the fixed conditions of an automatic promotion and a person's verification (plan 163, 3.9).
-- Nothing calls these functions yet; the promotion definers (p28, p28b) do.
--
-- kh.auto_eligibility(rendition) (internal, no role may execute it) returns the codes of every unmet
-- condition: the nine fixed ones of 3.9 first, in the order of its table, then one per entry of the
-- policy's auto_requires, in the order of the list. An empty array means "nothing speaks against it", never
-- "correct". A missing, unknown or null value is an unmet condition. It reads the single checks of the
-- assessment, kh.required_checks, the recognitions, the build and kh.promotions; never the state of
-- kh.enhancements. How each condition is decided from stored rows:
--
-- * recognition_incomplete: the rendition's recognition is succeeded and every page of its page list
--   (which must not be empty) has the outcome ok; limit (cut by the token limit), repetition, skipped and any
--   other outcome is incomplete.
-- * not_passed: the rendition is passed and has the figures of the text check (quality.metrics.text_integrity).
-- * The assessment that counts is the newest row of the newest quality version of the rendition (as
--   kh.assessment_outcome). Without one, every condition about it is unmet.
-- * evidence_missing: the assessment names the rendition's derivation_id, and each check that
--   kh.required_checks names for its quality version, the content type of the original (every revision of
--   the original must agree on it) and the pipeline (vlm for an enhanced recognition, else the pipeline of
--   its effective configuration) appears in its checks and ran: every entry of that check has an outcome other
--   than not_run. An unknown content type or pipeline, or no row, is unmet.
-- * evidence_stale: the assessment is of the newest quality version in kh.required_checks; it names the
--   recognition, result and stored chunk file (the hash of its bytes,
--   renditions.artifacts.chunks.sha256, as kh.assessments_guard) of the rendition; the build that would be
--   shown (kh.fitting_build) exists and belongs to the rendition AND to its derivation; and its
--   compared_result_id is the result_id of the newest succeeded native attempt of the same document and
--   original (null = null when there is none; the missing reading itself is difference_unresolved). An
--   assessment of another derivation is evidence_missing, so it is not counted twice.
--   The chunk identity of the build: kh.index_builds.chunks_sha256 is a content hash of the chunks
--   (fingerprints.chunks_sha256), the same hash that is an input of derivation_id. The derivation is
--   recomputed here from the recognition's result_id, the rendition's derived fingerprint, the hash of its
--   stored Markdown and the build's content hash (kh.derivation_hash, equal to fingerprints.derivation_id),
--   and must equal the rendition's derivation_id. So the build embedded the text of this derivation; the two
--   chunk hashes (file bytes and content) are never compared with each other. The build's staged rows must
--   also be as many as it counted.
-- * finding_open: no check other than cross_recognition has a finding (an outcome uncertain, failed,
--   unavailable or unknown, or a locator that is not marked resolved on any outcome but not_run); the single
--   checks are read, not only the stored outcome. A stored outcome other than clear that no other condition
--   explains (no required check missing, no difference) is a finding too.
-- * difference_unresolved: a succeeded native reading of the same document and original exists, the
--   assessment compared one of them (compared_result_id names a succeeded native attempt), and every entry of
--   cross_recognition passed with each of its locators marked resolved. The findings of cross_recognition
--   are reported here and not as finding_open, so each fault gives one code; together both are "no check has
--   a finding".
-- * verification_required: the document's policy exists and does not require verification.
-- * person_decided: no kh.promotions row of the document rejects or rolls back this rendition, or a result of
--   the same original and recognition fingerprint (by the row's own copy, or by the recognition of the
--   rendition it names), and none accepts a native text of the same original instead (accept_native,
--   override). A row that lost its copy of the original counts against every result.
-- * outdated: the document is not withdrawn and the original is that of its published revision or of its
--   newest pending revision.
--
-- auto_requires: recognitions_agree is met when difference_unresolved is met and every cross_recognition
-- entry has no locator at all. source_text_layer and no_form_controls have no stored fact yet: no row says
-- that every page had a readable text layer or that a document has no form control (the checks pass both
-- when there is none and when all agree), so they are always unmet. An unknown name gives
-- unknown_requirement:<name>.
--
-- kh.verify_rendition (kh_review) stores that a person compared one exact text with the original: only an
-- approver of the document's policy in a zone that serves the group, for the derivation, the assessment and
-- the revision digest that the page showed them; every open finding of that assessment must be in
-- accepted_findings. It writes kh.verifications and the audit log (rendition_verified).
--
-- kh.is_verified(rendition) (internal) is true when a verification of this document names the rendition's
-- derivation_id and no assessment of that derivation made at or after it (other than the one it named) has a
-- finding that it did not accept. A passed conversion, a clear assessment, an approval, a promotion or a
-- verification of another derivation or document never counts. kh.open_findings(checks) (internal) lists
-- the findings of an assessment, one per unresolved locator.

-- ---------------------------------------------------------------------------
-- Internal helpers.
-- ---------------------------------------------------------------------------

-- fingerprints.derivation_id: canonical JSON (sorted keys, no spaces) of kind derivation, hashed with SHA-256.
-- Null when any part is null.
CREATE FUNCTION kh.derivation_hash(p_result text, p_derived text, p_markdown text, p_chunks text) RETURNS text
    LANGUAGE sql IMMUTABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT CASE WHEN num_nulls(p_result, p_derived, p_markdown, p_chunks) = 0 THEN
        encode(sha256(convert_to(
            '{"chunks":' || to_json(p_chunks)::text
            || ',"derived":' || to_json(p_derived)::text
            || ',"kind":"derivation","markdown":' || to_json(p_markdown)::text
            || ',"result":' || to_json(p_result)::text || '}', 'UTF8')), 'hex') END
$$;
REVOKE EXECUTE ON FUNCTION kh.derivation_hash(text, text, text, text) FROM PUBLIC;

-- The findings of the checks of one assessment: one object {check, reason, page, box} per locator that is
-- not marked resolved, on any outcome but not_run; a check with a finding outcome (anything but pass and
-- not_run, unknown ones included) and no such locator gives one object with the check's reason. Checks that
-- are not a list give one finding (checks_unreadable).
CREATE FUNCTION kh.open_findings(p_checks jsonb) RETURNS jsonb
    LANGUAGE sql IMMUTABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT CASE WHEN jsonb_typeof(p_checks) IS DISTINCT FROM 'array' THEN
                     jsonb_build_array(jsonb_build_object('check', NULL, 'reason', 'checks_unreadable',
                                                          'page', NULL, 'box', NULL))
           ELSE coalesce((
        SELECT jsonb_agg(f ORDER BY n, m)
          FROM (SELECT c.n, l.m,
                       jsonb_build_object('check', c.v -> 'check', 'reason', l.v -> 'reason',
                                          'page', l.v -> 'page', 'box', l.v -> 'box') AS f
                  FROM jsonb_array_elements(p_checks) WITH ORDINALITY AS c(v, n)
                  CROSS JOIN LATERAL jsonb_array_elements(
                      CASE WHEN jsonb_typeof(c.v -> 'locators') = 'array' THEN c.v -> 'locators'
                           ELSE '[]'::jsonb END) WITH ORDINALITY AS l(v, m)
                 WHERE c.v ->> 'outcome' IS DISTINCT FROM 'not_run'
                   AND (l.v -> 'resolved') IS DISTINCT FROM 'true'::jsonb
                UNION ALL
                SELECT c.n, 0,
                       jsonb_build_object('check', c.v -> 'check', 'reason', c.v -> 'reason',
                                          'page', NULL, 'box', NULL)
                  FROM jsonb_array_elements(p_checks) WITH ORDINALITY AS c(v, n)
                 WHERE (c.v ->> 'outcome' IS NULL OR c.v ->> 'outcome' NOT IN ('pass', 'not_run'))
                   AND NOT EXISTS (
                        SELECT 1 FROM jsonb_array_elements(
                                   CASE WHEN jsonb_typeof(c.v -> 'locators') = 'array' THEN c.v -> 'locators'
                                        ELSE '[]'::jsonb END) l(v)
                         WHERE (l.v -> 'resolved') IS DISTINCT FROM 'true'::jsonb)) x), '[]'::jsonb) END
$$;
REVOKE EXECUTE ON FUNCTION kh.open_findings(jsonb) FROM PUBLIC;

-- The assessment that counts for a rendition: the newest row of the newest quality version.
CREATE FUNCTION kh.counting_assessment(p_rendition uuid) RETURNS uuid
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT a.id FROM kh.assessments a WHERE a.rendition_id = p_rendition
     ORDER BY a.quality_version DESC, a.created_at DESC, a.id DESC LIMIT 1
$$;
REVOKE EXECUTE ON FUNCTION kh.counting_assessment(uuid) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- kh.auto_eligibility: the unmet conditions of an automatic promotion.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.auto_eligibility(p_rendition uuid) RETURNS text[]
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
            v_out := array_append(v_out, v_name);     -- no stored fact can meet it yet
        ELSE
            v_out := array_append(v_out, 'unknown_requirement:' || coalesce(v_name, 'null'));
        END IF;
    END LOOP;
    RETURN v_out;
END $$;
REVOKE EXECUTE ON FUNCTION kh.auto_eligibility(uuid) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- kh.is_verified: a person compared this exact text with the original.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.is_verified(p_rendition uuid) RETURNS boolean
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT coalesce((
        SELECT EXISTS (
            SELECT 1 FROM kh.verifications v
             WHERE v.document_id = rn.document_id AND v.derivation_id = rn.derivation_id
               AND NOT EXISTS (
                    SELECT 1 FROM kh.assessments a JOIN kh.renditions x ON x.id = a.rendition_id
                     WHERE x.document_id = rn.document_id AND a.derivation_id = rn.derivation_id
                       AND a.created_at >= v.created_at AND a.id IS DISTINCT FROM v.assessment_id
                       AND EXISTS (SELECT 1 FROM jsonb_array_elements(kh.open_findings(a.checks)) f(o)
                                    WHERE NOT EXISTS (
                                        SELECT 1 FROM jsonb_array_elements(
                                                   CASE WHEN jsonb_typeof(v.accepted_findings) = 'array'
                                                        THEN v.accepted_findings ELSE '[]'::jsonb END) e(o)
                                         WHERE e.o = f.o))))
          FROM kh.renditions rn
         WHERE rn.id = p_rendition AND rn.derivation_id IS NOT NULL), false)
$$;
REVOKE EXECUTE ON FUNCTION kh.is_verified(uuid) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- kh.verify_rendition (kh_review).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.verify_rendition(p_rendition uuid, p_derivation text, p_assessment uuid, p_revision uuid,
                                    p_digest text, p_accepted jsonb, p_note text) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    not_found constant text := 'rendition not found';
    who    text := kh.caller_sub();
    v_doc  uuid;
    d      kh.documents%ROWTYPE;
    pol    kh.policies%ROWTYPE;
    rn     kh.renditions%ROWTYPE;
    rec    kh.recognitions%ROWTYPE;
    r      kh.document_revisions%ROWTYPE;
    a      kh.assessments%ROWTYPE;
    v_open jsonb := '[]'::jsonb;
    v_id   uuid;
BEGIN
    SELECT document_id INTO v_doc FROM kh.renditions WHERE id = p_rendition;
    IF NOT FOUND THEN
        RAISE EXCEPTION '%', not_found USING ERRCODE = 'P0K13';
    END IF;
    -- the advisory lock first, then the row (3.7)
    PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_doc));
    SELECT * INTO d FROM kh.documents WHERE id = v_doc FOR UPDATE;
    IF FOUND THEN
        SELECT * INTO pol FROM kh.policies WHERE name = d.policy;
    END IF;
    IF d.id IS NULL OR pol.name IS NULL OR NOT kh.zone_allows(d.audience)
       OR who IS NULL OR who NOT LIKE 'u:%'
       OR NOT EXISTS (SELECT 1 FROM kh.approvers x
                       WHERE x.audience = pol.approver_group AND x.email = lower(substr(who, 3))) THEN
        RAISE EXCEPTION '%', not_found USING ERRCODE = 'P0K13';
    END IF;
    IF d.state = 'withdrawn' THEN
        RAISE EXCEPTION 'document was withdrawn' USING ERRCODE = 'P0K12';
    END IF;
    -- read again under the document lock
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF rn.state NOT IN ('passed', 'degraded') OR rn.derivation_id IS NULL
       OR p_derivation IS NULL OR p_derivation IS DISTINCT FROM rn.derivation_id THEN
        RAISE EXCEPTION 'the text is not the one that was shown' USING ERRCODE = 'P0K12';
    END IF;
    SELECT * INTO r FROM kh.document_revisions WHERE id = p_revision;
    IF NOT FOUND OR r.document_id <> d.id OR r.sha256 IS DISTINCT FROM rn.sha256
       OR r.state NOT IN ('pending', 'published')
       OR p_digest IS NULL OR p_digest IS DISTINCT FROM r.digest THEN
        RAISE EXCEPTION 'the proposal does not match its digest' USING ERRCODE = 'P0K12';
    END IF;
    -- the assessment shown must be the one that counts now; none only when the text has none
    IF p_assessment IS DISTINCT FROM kh.counting_assessment(rn.id) THEN
        RAISE EXCEPTION 'the assessment is not the one that counts' USING ERRCODE = 'P0K12';
    END IF;
    IF p_assessment IS NOT NULL THEN
        SELECT * INTO STRICT a FROM kh.assessments WHERE id = p_assessment;
        IF a.derivation_id IS DISTINCT FROM rn.derivation_id THEN
            RAISE EXCEPTION 'the assessment is not of this text' USING ERRCODE = 'P0K12';
        END IF;
        v_open := kh.open_findings(a.checks);
    END IF;
    IF p_accepted IS NULL OR jsonb_typeof(p_accepted) <> 'array' THEN
        RAISE EXCEPTION 'accepted_findings must be a JSON array' USING ERRCODE = '22023';
    END IF;
    -- every open finding, one by one and exactly
    IF EXISTS (SELECT 1 FROM jsonb_array_elements(v_open) f(o)
                WHERE NOT EXISTS (SELECT 1 FROM jsonb_array_elements(p_accepted) e(o) WHERE e.o = f.o)) THEN
        RAISE EXCEPTION 'every open finding must be accepted' USING ERRCODE = 'P0K12';
    END IF;
    IF rn.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    INSERT INTO kh.verifications (document_id, rendition_id, derivation_id, assessment_id, sha256, fingerprint,
                                  revision_digest, person, accepted_findings, note)
    VALUES (d.id, rn.id, rn.derivation_id, p_assessment, rn.sha256, rec.fingerprint, r.digest,
            lower(substr(who, 3)), p_accepted, coalesce(p_note, ''))
    RETURNING id INTO v_id;
    PERFORM kh.audit_put('rendition_verified', 'doc:' || d.id, d.policy,
        jsonb_build_object('verification', v_id, 'rendition', rn.id, 'derivation_id', rn.derivation_id,
                           'assessment', p_assessment, 'revision', r.id,
                           'accepted_findings', jsonb_array_length(v_open)));
    RETURN jsonb_build_object('verification', v_id, 'document_id', d.id, 'rendition', rn.id,
                              'derivation_id', rn.derivation_id);
END $$;
REVOKE EXECUTE ON FUNCTION kh.verify_rendition(uuid, text, uuid, uuid, text, jsonb, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.verify_rendition(uuid, text, uuid, uuid, text, jsonb, text) TO kh_review;
