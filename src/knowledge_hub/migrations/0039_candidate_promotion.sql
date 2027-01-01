-- 0039: promotion, rejection and rollback of a text (plan 163, 3.7 and 3.9).
--
-- An enhanced rendition never activates through kh.rendition_ready. Four definers act on a text and its
-- index, each through kh.activate_build, each taking the document's advisory lock before its row, and each
-- writing kh.promotions and the audit log:
--
-- * kh.promote_candidate (kh_review): an approver of the document's policy, in a zone that serves the
--   group, makes the candidate they reviewed the document's text. They name the rendition, the build, the
--   assessment, the revision and its digest that the page showed them; anything else is refused with P0K12
--   and changes nothing. The revision is the published one (the text is activated, nothing is published)
--   or the newest pending one on it (it is published with this text, with the authority the person chose,
--   up to the policy's maximum; P0K10 above it). The text must be passed, or degraded with the accept
--   decision (p_accept, which records the approver in accepted_by as kh.publish_revision does), have the
--   figures of the text check, be of the revision's original and never have been rejected; an enhanced one
--   also needs its recognition in state succeeded and a derivation, a native one with a recognition the
--   same recognition state. A failed, queued, running or superseded one is never promoted (P0K15). A native
--   rendition is taken only for the published original: that is the new native result that
--   kh.rendition_ready holds with promoted_text_active; only this definer takes a native one without a
--   recognition row (legacy-v1). The assessment named must be the one that counts now
--   (kh.counting_assessment) and name the rendition's derivation; a text with a derivation needs one. The
--   build must be finished, of the document's group and of the present index identity, with all its
--   staged rows, and for a text with a derivation its chunk hash must give that derivation
--   (kh.derivation_hash, as kh.auto_eligibility recomputes it). Without any such build of the rendition
--   the definer queues build_index and answers awaiting_index.
-- * kh.reject_candidate (kh_review): the same person refuses a text that is not active; the evidence is
--   kept. A rejected text is never promoted, never a rollback target and never repeated automatically.
-- * kh.rollback_rendition (kh_review): the same person returns the published original to an earlier text
--   of it: one that was active before (first_active_at), has the figures of the text check, was never
--   rejected and is not failed, queued or running. A superseded one comes back in the state its quality
--   says (as a restore by the worker sets it). Build and assessment are checked as for a promotion; without
--   a fitting build the definer queues a rebuild from the stored chunks and answers awaiting_index.
-- * kh.promote_candidate_auto(rendition) (kh_indexer): takes only the rendition. It promotes an enhanced
--   rendition that is not active only when the document's policy says promotion: auto,
--   kh.auto_eligibility returns an empty list and, for a pending revision (the newest one, on the published
--   one), kh.publication_rule asks for no person. The conditions are those of kh.auto_eligibility and are
--   never repeated here; the codes added here are promotion_review (the policy wants a person),
--   not_enhanced, already_active, outdated (the original is neither published nor the newest pending one
--   on the published revision) and the reason of kh.publication_rule (review_required, policy_changed,
--   submitter_revoked). Otherwise it answers held with every unmet code and audits candidate_held. On
--   success the promotion row keeps the evidence it read (the empty list of kh.auto_eligibility, the
--   policy, the assessment and its single check outcomes, the recognition, the build and the rule).
--
-- kh.rendition_ready (from 0035) also holds, with the reason promoted_text_active, a rendition of the same
-- original as the active one when that active text is enhanced or was made active by a promotion or a
-- rollback: a rederived, reconverted or restored native result never replaces it; an approver takes it with
-- kh.promote_candidate. A metadata-only revision keeps publishing with the active text.
--
-- kh.revision_view (from 0035) returns the candidate: the newest passed or degraded rendition of the
-- revision's original that is neither the shown text (processing) nor active nor rejected; an enhanced one,
-- or also a native one when the shown text is the active one (the held native result after a promotion).
-- It carries the ids a decision needs: rendition, derivation, assessment and build. The shown text does
-- not change when a candidate finishes.

-- ---------------------------------------------------------------------------
-- Internal helpers.
-- ---------------------------------------------------------------------------

-- The caller is an approver of the policy and the zone serves the group.
CREATE FUNCTION kh.person_may_decide(p_audience text, p_policy text) RETURNS boolean
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT coalesce(kh.zone_allows(p_audience) AND kh.caller_sub() LIKE 'u:%'
                    AND EXISTS (SELECT 1 FROM kh.policies p JOIN kh.approvers a ON a.audience = p.approver_group
                                 WHERE p.name = p_policy AND a.email = lower(substr(kh.caller_sub(), 3))),
                    false)
$$;
REVOKE EXECUTE ON FUNCTION kh.person_may_decide(text, text) FROM PUBLIC;

-- The build may become the index of this text now: of the rendition, finished, of the document's group and
-- of the present index identity, with all its staged rows; for a text with a derivation its chunk hash
-- gives that derivation. A text without a derivation must be native.
CREATE FUNCTION kh.build_fits_text(p_rendition uuid, p_build uuid) RETURNS boolean
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT coalesce((
        SELECT b.rendition_id = rn.id AND b.document_id = rn.document_id
               AND b.state IN ('ready', 'active', 'retired')
               AND b.audience = d.audience
               AND b.fingerprint = kh.index_fingerprint()
               AND b.chunks IS NOT NULL
               AND b.chunks = (SELECT count(*) FROM kh.staged_chunks s WHERE s.build_id = b.id)
               AND CASE WHEN rn.derivation_id IS NULL THEN rn.origin = 'native'
                        ELSE rn.derivation_id = kh.derivation_hash(rec.result_id, rn.derived_fingerprint,
                                                                   rn.artifacts -> 'markdown' ->> 'sha256',
                                                                   b.chunks_sha256) END
          FROM kh.index_builds b
          JOIN kh.renditions rn ON rn.id = p_rendition
          JOIN kh.documents d ON d.id = rn.document_id
          LEFT JOIN kh.recognitions rec ON rec.id = rn.recognition_id
         WHERE b.id = p_build), false)
$$;
REVOKE EXECUTE ON FUNCTION kh.build_fits_text(uuid, uuid) FROM PUBLIC;

-- The newest build of the rendition that fits its text (the active one first); null without one.
CREATE FUNCTION kh.text_build(p_rendition uuid) RETURNS uuid
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT b.id FROM kh.index_builds b
     WHERE b.rendition_id = p_rendition AND kh.build_fits_text(p_rendition, b.id)
     ORDER BY (b.state = 'active') DESC, b.created_at DESC, b.id DESC LIMIT 1
$$;
REVOKE EXECUTE ON FUNCTION kh.text_build(uuid) FROM PUBLIC;

-- A person rejected this text.
CREATE FUNCTION kh.text_rejected(p_rendition uuid) RETURNS boolean
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT EXISTS (SELECT 1 FROM kh.promotions p JOIN kh.renditions rn ON rn.id = p_rendition
                    WHERE p.document_id = rn.document_id AND p.action = 'reject' AND p.to_rendition = rn.id)
$$;
REVOKE EXECUTE ON FUNCTION kh.text_rejected(uuid) FROM PUBLIC;

-- The active text of the document was made active by a person's or the rule's choice: it is enhanced, or a
-- promotion or a rollback activated it.
CREATE FUNCTION kh.chosen_text_active(p_doc uuid) RETURNS boolean
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT coalesce((
        SELECT x.origin = 'enhanced'
               OR EXISTS (SELECT 1 FROM kh.promotions p
                           WHERE p.document_id = d.id AND p.to_rendition = x.id
                             AND p.action IN ('promote', 'rollback'))
          FROM kh.documents d JOIN kh.renditions x ON x.id = d.active_rendition
         WHERE d.id = p_doc), false)
$$;
REVOKE EXECUTE ON FUNCTION kh.chosen_text_active(uuid) FROM PUBLIC;

-- Switch the document to the text and its build under the published revision: the previous active
-- rendition is superseded. The caller holds the document's locks and has published p_rev. Returns the
-- previous active rendition.
CREATE FUNCTION kh.switch_text(p_doc uuid, p_rev uuid, p_rendition uuid, p_build uuid) RETURNS uuid
    LANGUAGE plpgsql VOLATILE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_prev uuid;
BEGIN
    SELECT active_rendition INTO v_prev FROM kh.documents WHERE id = p_doc;
    UPDATE kh.renditions SET state = 'superseded'
     WHERE id = v_prev AND id <> p_rendition AND state IN ('passed', 'degraded');
    UPDATE kh.documents SET active_rendition = p_rendition WHERE id = p_doc;
    PERFORM kh.activate_build(p_doc, p_rev, p_build);
    RETURN v_prev;
END $$;
REVOKE EXECUTE ON FUNCTION kh.switch_text(uuid, uuid, uuid, uuid) FROM PUBLIC;

-- The revision a person saw, for a text of original p_sha: the published one, or the newest pending one on
-- the published revision; its digest must be the one shown. P0K12 otherwise. The caller holds the locks.
CREATE FUNCTION kh.shown_revision(p_doc uuid, p_rev uuid, p_digest text, p_sha text)
    RETURNS kh.document_revisions
    LANGUAGE plpgsql STABLE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    d kh.documents%ROWTYPE;
    r kh.document_revisions%ROWTYPE;
BEGIN
    SELECT * INTO STRICT d FROM kh.documents WHERE id = p_doc;
    SELECT * INTO r FROM kh.document_revisions WHERE id = p_rev;
    IF r.id IS NULL OR r.document_id <> d.id OR r.sha256 IS DISTINCT FROM p_sha
       OR p_digest IS NULL OR p_digest IS DISTINCT FROM r.digest THEN
        RAISE EXCEPTION 'the proposal does not match its digest' USING ERRCODE = 'P0K12';
    END IF;
    IF NOT ((r.state = 'published' AND r.id = d.published_revision)
            OR (r.state = 'pending' AND r.base_revision IS NOT DISTINCT FROM d.published_revision
                AND r.id = (SELECT v.id FROM kh.document_revisions v
                             WHERE v.document_id = d.id AND v.state = 'pending'
                             ORDER BY v.created_at DESC, v.id DESC LIMIT 1))) THEN
        RAISE EXCEPTION 'the original is no longer the published or the newest pending one'
            USING ERRCODE = 'P0K12';
    END IF;
    RETURN r;
END $$;
REVOKE EXECUTE ON FUNCTION kh.shown_revision(uuid, uuid, text, text) FROM PUBLIC;

-- Lock the document of a rendition (advisory lock first, then the row) for a person: P0K13 unless the
-- caller may decide on it, P0K12 when it was withdrawn.
CREATE FUNCTION kh.lock_for_person(p_rendition uuid) RETURNS kh.documents
    LANGUAGE plpgsql VOLATILE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    not_found constant text := 'rendition not found';
    v_doc uuid;
    d     kh.documents%ROWTYPE;
BEGIN
    SELECT document_id INTO v_doc FROM kh.renditions WHERE id = p_rendition;
    IF NOT FOUND THEN
        RAISE EXCEPTION '%', not_found USING ERRCODE = 'P0K13';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_doc));
    SELECT * INTO d FROM kh.documents WHERE id = v_doc FOR UPDATE;
    IF d.id IS NULL OR NOT kh.person_may_decide(d.audience, d.policy) THEN
        RAISE EXCEPTION '%', not_found USING ERRCODE = 'P0K13';
    END IF;
    IF d.state = 'withdrawn' THEN
        RAISE EXCEPTION 'document was withdrawn' USING ERRCODE = 'P0K12';
    END IF;
    RETURN d;
END $$;
REVOKE EXECUTE ON FUNCTION kh.lock_for_person(uuid) FROM PUBLIC;

-- The assessment a person saw must be the one that counts now and name the text's derivation; a text with
-- a derivation needs one (P0K15 without). Returns it, or null for a text without a derivation.
CREATE FUNCTION kh.shown_assessment(p_rendition uuid, p_assessment uuid) RETURNS kh.assessments
    LANGUAGE plpgsql STABLE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    rn kh.renditions%ROWTYPE;
    a  kh.assessments%ROWTYPE;
BEGIN
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF p_assessment IS DISTINCT FROM kh.counting_assessment(rn.id) THEN
        RAISE EXCEPTION 'the assessment is not the one that counts' USING ERRCODE = 'P0K12';
    END IF;
    IF p_assessment IS NULL THEN
        IF rn.derivation_id IS NOT NULL THEN
            RAISE EXCEPTION 'the text has no assessment' USING ERRCODE = 'P0K15';
        END IF;
        RETURN a;
    END IF;
    SELECT * INTO STRICT a FROM kh.assessments WHERE id = p_assessment;
    IF rn.derivation_id IS NULL OR a.derivation_id IS DISTINCT FROM rn.derivation_id THEN
        RAISE EXCEPTION 'the assessment is not of this text' USING ERRCODE = 'P0K12';
    END IF;
    RETURN a;
END $$;
REVOKE EXECUTE ON FUNCTION kh.shown_assessment(uuid, uuid) FROM PUBLIC;

-- The single check outcomes of an assessment, without locators or reasons.
CREATE FUNCTION kh.check_outcomes(p_checks jsonb) RETURNS jsonb
    LANGUAGE sql IMMUTABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT CASE WHEN jsonb_typeof(p_checks) = 'array' THEN coalesce((
        SELECT jsonb_agg(jsonb_build_object('check', c.v -> 'check', 'version', c.v -> 'version',
                                            'outcome', c.v -> 'outcome') ORDER BY n)
          FROM jsonb_array_elements(p_checks) WITH ORDINALITY AS c(v, n)), '[]'::jsonb) END
$$;
REVOKE EXECUTE ON FUNCTION kh.check_outcomes(jsonb) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- kh.promote_candidate (kh_review).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.promote_candidate(p_rendition uuid, p_build uuid, p_assessment uuid, p_revision uuid,
                                     p_digest text, p_authority text, p_accept boolean) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    who        text := kh.caller_sub();
    d          kh.documents%ROWTYPE;
    pol        kh.policies%ROWTYPE;
    rn         kh.renditions%ROWTYPE;
    rec        kh.recognitions%ROWTYPE;
    r          kh.document_revisions%ROWTYPE;
    a          kh.assessments%ROWTYPE;
    v_pending  boolean;
    v_auth     text;
    v_prev     uuid;
    v_prev_b   uuid;
    v_accepted boolean := false;
    v_elig     text[];
    v_id       uuid;
BEGIN
    d := kh.lock_for_person(p_rendition);
    -- read again under the document lock
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF rn.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    r := kh.shown_revision(d.id, p_revision, p_digest, rn.sha256);
    v_pending := r.state = 'pending';
    IF rn.id IS NOT DISTINCT FROM d.active_rendition THEN
        RAISE EXCEPTION 'the text is already active' USING ERRCODE = 'P0K12';
    END IF;
    IF rn.state NOT IN ('passed', 'degraded')
       OR (rn.state = 'degraded' AND NOT coalesce(p_accept, false))
       OR jsonb_typeof(rn.quality #> '{metrics,text_integrity}') IS DISTINCT FROM 'object'
       OR (rn.recognition_id IS NULL AND rn.origin <> 'native')
       OR (rn.recognition_id IS NOT NULL AND rec.state IS DISTINCT FROM 'succeeded')
       OR (rn.origin = 'enhanced' AND rn.derivation_id IS NULL)
       OR (rn.origin = 'native' AND v_pending)          -- an approver approves a pending native text
       OR kh.text_rejected(rn.id) THEN
        RAISE EXCEPTION 'the text is not usable' USING ERRCODE = 'P0K15';
    END IF;
    a := kh.shown_assessment(rn.id, p_assessment);
    IF p_build IS NULL OR NOT kh.build_fits_text(rn.id, p_build) THEN
        IF kh.text_build(rn.id) IS NULL THEN
            PERFORM kh.queue_build(d.id, rn.id);
            RETURN jsonb_build_object('action', 'awaiting_index', 'document_id', d.id, 'rendition', rn.id);
        END IF;
        RAISE EXCEPTION 'the index is not the one that was shown' USING ERRCODE = 'P0K12';
    END IF;

    -- kept as evidence, read before anything changes; it decides nothing for a person
    v_elig := kh.auto_eligibility(rn.id);
    SELECT id INTO v_prev_b FROM kh.index_builds WHERE document_id = d.id AND state = 'active';
    IF rn.state = 'degraded' THEN
        UPDATE kh.renditions SET accepted_by = substr(who, 3) WHERE id = rn.id;
        v_accepted := true;
    END IF;
    IF v_pending THEN
        -- a publication: the checks of kh.publish_revision for the revision the person saw
        r := kh.revision_for_decision(r.id, p_digest);
        SELECT * INTO pol FROM kh.policies WHERE name = r.policy;
        v_auth := coalesce(nullif(p_authority, ''), r.authority);
        IF pol.name IS NULL OR kh.authority_rank(v_auth) IS NULL
           OR kh.authority_rank(v_auth) > kh.authority_rank(pol.max_authority) THEN
            RAISE EXCEPTION 'no ingestion policy permits this authority' USING ERRCODE = 'P0K10';
        END IF;
        PERFORM kh.revision_make_published(r.id, v_auth, who);
        v_prev := kh.switch_text(d.id, r.id, rn.id, p_build);
        PERFORM kh.audit_put('published', 'doc:' || d.id, r.policy,
            jsonb_build_object('revision', r.id, 'number', r.number, 'authority', v_auth,
                               'submitter', r.submitted_by_sub, 'approver', who, 'rendition', rn.id,
                               'accepted_degraded', v_accepted, 'promotion', true));
    ELSE
        v_prev := kh.switch_text(d.id, r.id, rn.id, p_build);
    END IF;

    INSERT INTO kh.promotions (document_id, action, from_rendition, to_rendition, from_build, to_build,
                               assessment_id, sha256, fingerprint, derivation_id, person, evidence)
    VALUES (d.id, 'promote', v_prev, rn.id, v_prev_b, p_build, a.id, rn.sha256, rec.fingerprint,
            rn.derivation_id, lower(substr(who, 3)),
            jsonb_build_object('revision', r.id, 'digest', r.digest, 'published', v_pending,
                               'authority', v_auth, 'origin', rn.origin, 'state', rn.state,
                               'accepted_degraded', v_accepted, 'assessment', a.id,
                               'outcome', a.outcome, 'quality_version', a.quality_version,
                               'checks', kh.check_outcomes(a.checks),
                               'eligibility', to_jsonb(v_elig)))
    RETURNING id INTO v_id;
    PERFORM kh.audit_put('rendition_promoted', 'doc:' || d.id, d.policy,
        jsonb_build_object('promotion', v_id, 'rendition', rn.id, 'previous', v_prev, 'build', p_build,
                           'assessment', a.id, 'revision', r.id, 'origin', rn.origin,
                           'accepted_degraded', v_accepted, 'rule', NULL));
    RETURN jsonb_build_object('action', 'promoted', 'document_id', d.id, 'rendition', rn.id,
                              'previous', v_prev, 'build', p_build, 'revision', r.id,
                              'published', v_pending, 'authority', v_auth, 'promotion', v_id);
END $$;
REVOKE EXECUTE ON FUNCTION kh.promote_candidate(uuid, uuid, uuid, uuid, text, text, boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.promote_candidate(uuid, uuid, uuid, uuid, text, text, boolean) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.reject_candidate (kh_review).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.reject_candidate(p_rendition uuid, p_revision uuid, p_digest text, p_reason text)
    RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    who  text := kh.caller_sub();
    d    kh.documents%ROWTYPE;
    rn   kh.renditions%ROWTYPE;
    rec  kh.recognitions%ROWTYPE;
    r    kh.document_revisions%ROWTYPE;
    a    kh.assessments%ROWTYPE;
    v_id uuid;
BEGIN
    d := kh.lock_for_person(p_rendition);
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF rn.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    r := kh.shown_revision(d.id, p_revision, p_digest, rn.sha256);
    IF rn.id IS NOT DISTINCT FROM d.active_rendition THEN
        RAISE EXCEPTION 'the active text is rolled back, not rejected' USING ERRCODE = 'P0K12';
    END IF;
    IF rn.state IN ('queued', 'running') THEN
        RAISE EXCEPTION 'the text is not finished' USING ERRCODE = 'P0K15';
    END IF;
    IF kh.text_rejected(rn.id) THEN
        RAISE EXCEPTION 'the text was already rejected' USING ERRCODE = 'P0K12';
    END IF;
    SELECT * INTO a FROM kh.assessments WHERE id = kh.counting_assessment(rn.id);
    INSERT INTO kh.promotions (document_id, action, to_rendition, assessment_id, sha256, fingerprint,
                               derivation_id, person, reason, evidence)
    VALUES (d.id, 'reject', rn.id, a.id, rn.sha256, rec.fingerprint, rn.derivation_id, lower(substr(who, 3)),
            nullif(p_reason, ''),
            jsonb_build_object('revision', r.id, 'digest', r.digest, 'origin', rn.origin, 'state', rn.state,
                               'assessment', a.id, 'outcome', a.outcome, 'quality_version', a.quality_version,
                               'checks', kh.check_outcomes(a.checks)))
    RETURNING id INTO v_id;
    PERFORM kh.audit_put('candidate_rejected', 'doc:' || d.id, d.policy,
        jsonb_build_object('promotion', v_id, 'rendition', rn.id, 'revision', r.id, 'origin', rn.origin));
    RETURN jsonb_build_object('action', 'rejected', 'document_id', d.id, 'rendition', rn.id,
                              'revision', r.id, 'promotion', v_id);
END $$;
REVOKE EXECUTE ON FUNCTION kh.reject_candidate(uuid, uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.reject_candidate(uuid, uuid, text, text) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.rollback_rendition (kh_review).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.rollback_rendition(p_rendition uuid, p_build uuid, p_assessment uuid, p_revision uuid,
                                      p_digest text, p_reason text) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    who      text := kh.caller_sub();
    d        kh.documents%ROWTYPE;
    rn       kh.renditions%ROWTYPE;
    rec      kh.recognitions%ROWTYPE;
    cur      kh.renditions%ROWTYPE;
    cur_rec  kh.recognitions%ROWTYPE;
    r        kh.document_revisions%ROWTYPE;
    a        kh.assessments%ROWTYPE;
    v_prev   uuid;
    v_prev_b uuid;
    v_id     uuid;
BEGIN
    d := kh.lock_for_person(p_rendition);
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF rn.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    r := kh.shown_revision(d.id, p_revision, p_digest, rn.sha256);
    IF r.state <> 'published' THEN
        RAISE EXCEPTION 'a rollback returns to a text of the published original' USING ERRCODE = 'P0K12';
    END IF;
    IF d.active_rendition IS NULL OR rn.id = d.active_rendition THEN
        RAISE EXCEPTION 'the text is already active' USING ERRCODE = 'P0K12';
    END IF;
    IF rn.state NOT IN ('passed', 'degraded', 'superseded')
       OR rn.first_active_at IS NULL
       OR jsonb_typeof(rn.quality #> '{metrics,text_integrity}') IS DISTINCT FROM 'object'
       OR (rn.recognition_id IS NULL AND rn.origin <> 'native')
       OR (rn.recognition_id IS NOT NULL AND rec.state IS DISTINCT FROM 'succeeded')
       OR (rn.origin = 'enhanced' AND rn.derivation_id IS NULL)
       OR kh.text_rejected(rn.id) THEN
        RAISE EXCEPTION 'the text is not usable' USING ERRCODE = 'P0K15';
    END IF;
    IF p_assessment IS DISTINCT FROM kh.counting_assessment(rn.id) THEN
        RAISE EXCEPTION 'the assessment is not the one that counts' USING ERRCODE = 'P0K12';
    END IF;
    IF p_assessment IS NOT NULL THEN
        a := kh.shown_assessment(rn.id, p_assessment);
    END IF;
    IF p_build IS NULL OR NOT kh.build_fits_text(rn.id, p_build) THEN
        IF kh.text_build(rn.id) IS NULL THEN
            -- rebuilt from the stored chunks; refused until it is ready
            PERFORM kh.queue_build(d.id, rn.id);
            RETURN jsonb_build_object('action', 'awaiting_index', 'document_id', d.id, 'rendition', rn.id);
        END IF;
        RAISE EXCEPTION 'the index is not the one that was shown' USING ERRCODE = 'P0K12';
    END IF;

    SELECT * INTO cur FROM kh.renditions WHERE id = d.active_rendition;
    IF cur.recognition_id IS NOT NULL THEN
        SELECT * INTO cur_rec FROM kh.recognitions WHERE id = cur.recognition_id;
    END IF;
    SELECT id INTO v_prev_b FROM kh.index_builds WHERE document_id = d.id AND state = 'active';
    -- a superseded text comes back in the state its quality says
    UPDATE kh.renditions
       SET state = CASE WHEN quality ->> 'state' IN ('passed', 'degraded') THEN quality ->> 'state'
                        WHEN jsonb_typeof(quality -> 'reasons') = 'array'
                             AND jsonb_array_length(quality -> 'reasons') > 0 THEN 'degraded'
                        ELSE 'passed' END
     WHERE id = rn.id AND state = 'superseded';
    v_prev := kh.switch_text(d.id, r.id, rn.id, p_build);

    -- the row names the original and the recognition fingerprint of the text that was rolled back, so the
    -- automatic rule never repeats it (kh.auto_eligibility, person_decided)
    INSERT INTO kh.promotions (document_id, action, from_rendition, to_rendition, from_build, to_build,
                               assessment_id, sha256, fingerprint, derivation_id, person, reason, evidence)
    VALUES (d.id, 'rollback', v_prev, rn.id, v_prev_b, p_build, a.id, cur.sha256, cur_rec.fingerprint,
            cur.derivation_id, lower(substr(who, 3)), nullif(p_reason, ''),
            jsonb_build_object('revision', r.id, 'digest', r.digest, 'target', rn.id,
                               'target_origin', rn.origin, 'target_derivation_id', rn.derivation_id,
                               'target_fingerprint', rec.fingerprint, 'previous_origin', cur.origin,
                               'assessment', a.id, 'outcome', a.outcome))
    RETURNING id INTO v_id;
    PERFORM kh.audit_put('rendition_rolled_back', 'doc:' || d.id, d.policy,
        jsonb_build_object('promotion', v_id, 'rendition', rn.id, 'previous', v_prev, 'build', p_build,
                           'revision', r.id));
    RETURN jsonb_build_object('action', 'rolled_back', 'document_id', d.id, 'rendition', rn.id,
                              'previous', v_prev, 'build', p_build, 'revision', r.id, 'promotion', v_id);
END $$;
REVOKE EXECUTE ON FUNCTION kh.rollback_rendition(uuid, uuid, uuid, uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.rollback_rendition(uuid, uuid, uuid, uuid, text, text) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.promote_candidate_auto (kh_indexer).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.promote_candidate_auto(p_rendition uuid) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    rn        kh.renditions%ROWTYPE;
    rec       kh.recognitions%ROWTYPE;
    d         kh.documents%ROWTYPE;
    pol       kh.policies%ROWTYPE;
    rpol      kh.policies%ROWTYPE;
    pub       kh.document_revisions%ROWTYPE;
    n         kh.document_revisions%ROWTYPE;
    a         kh.assessments%ROWTYPE;
    v_doc     uuid;
    v_elig    text[];
    v_unmet   text[] := '{}';
    v_rule    jsonb;
    v_target  uuid;
    v_pending boolean := false;
    v_build   uuid;
    v_prev    uuid;
    v_prev_b  uuid;
    v_id      uuid;
    v_restore uuid;
    v_restore_number int;
BEGIN
    SELECT document_id INTO v_doc FROM kh.renditions WHERE id = p_rendition;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'rendition not found' USING ERRCODE = 'P0K13';
    END IF;
    -- the advisory lock first, then the row (3.7)
    PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_doc));
    SELECT * INTO STRICT d FROM kh.documents WHERE id = v_doc FOR UPDATE;
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF rn.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    SELECT * INTO pol FROM kh.policies WHERE name = d.policy;
    IF rn.id IS NOT DISTINCT FROM d.active_rendition THEN
        RETURN jsonb_build_object('action', 'none', 'rendition', rn.id, 'unmet', jsonb_build_array('already_active'));
    END IF;

    IF pol.name IS NULL OR pol.promotion IS DISTINCT FROM 'auto' THEN
        v_unmet := array_append(v_unmet, 'promotion_review');
    END IF;
    IF rn.origin IS DISTINCT FROM 'enhanced' THEN
        v_unmet := array_append(v_unmet, 'not_enhanced');
    END IF;
    -- the fixed conditions and the policy's further ones: only this list decides them
    v_elig := coalesce(kh.auto_eligibility(rn.id), ARRAY['eligibility_unknown']);
    v_unmet := v_unmet || v_elig;

    -- the revision: the published one of the same original (an activation), else the newest pending one on
    -- the published revision (a publication, under the publication rules of kh.rendition_ready)
    IF d.state <> 'withdrawn' THEN
        SELECT * INTO pub FROM kh.document_revisions WHERE id = d.published_revision AND state = 'published';
    END IF;
    IF pub.id IS NOT NULL AND pub.sha256 = rn.sha256 THEN
        v_target := pub.id;
    ELSE
        IF d.state <> 'withdrawn' THEN
            SELECT * INTO n FROM kh.document_revisions
             WHERE document_id = d.id AND state = 'pending' ORDER BY created_at DESC, id DESC LIMIT 1;
        END IF;
        IF n.id IS NOT NULL AND n.sha256 = rn.sha256
           AND n.base_revision IS NOT DISTINCT FROM d.published_revision THEN
            v_target := n.id;
            v_pending := true;
            v_rule := kh.publication_rule(n.id);
            IF v_rule ->> 'reason' IS NOT NULL THEN
                v_unmet := array_append(v_unmet, v_rule ->> 'reason');
            END IF;
        ELSIF NOT ('outdated' = ANY (v_unmet)) THEN
            v_unmet := array_append(v_unmet, 'outdated');
        END IF;
    END IF;

    IF cardinality(v_unmet) > 0 THEN
        PERFORM kh.audit_put('candidate_held', 'doc:' || d.id, d.policy,
            jsonb_build_object('rendition', rn.id, 'unmet', to_jsonb(v_unmet)));
        RETURN jsonb_build_object('action', 'held', 'rendition', rn.id, 'unmet', to_jsonb(v_unmet));
    END IF;

    v_build := kh.fitting_build(rn.id);
    IF v_build IS NULL THEN
        PERFORM kh.queue_build(d.id, rn.id);
        RETURN jsonb_build_object('action', 'awaiting_index', 'rendition', rn.id, 'unmet', '[]'::jsonb);
    END IF;
    SELECT * INTO a FROM kh.assessments WHERE id = kh.counting_assessment(rn.id);
    SELECT id INTO v_prev_b FROM kh.index_builds WHERE document_id = d.id AND state = 'active';

    IF v_pending THEN
        PERFORM kh.revision_make_published(n.id, n.publish_authority, NULL);
        v_prev := kh.switch_text(d.id, n.id, rn.id, v_build);
        PERFORM kh.audit_put('published', 'doc:' || d.id, n.policy,
            jsonb_build_object('revision', n.id, 'number', n.number, 'authority', n.publish_authority,
                               'submitter', n.submitted_by_sub, 'approver', NULL, 'rendition', rn.id,
                               'rule', n.publish_rule, 'promotion', 'auto'));
        IF n.publish_authority IS DISTINCT FROM n.authority THEN
            -- as kh.rendition_ready: a pending revision with the same content restores the requested authority
            SELECT * INTO STRICT rpol FROM kh.policies WHERE name = n.policy;
            v_restore := gen_random_uuid();
            SELECT coalesce(max(number), 0) + 1 INTO v_restore_number
              FROM kh.document_revisions WHERE document_id = d.id;
            INSERT INTO kh.document_revisions (id, document_id, number, blob_key, sha256, size, content_type,
                title, labels, review_by, supersedes, derived_from, authority, base_revision, source_revision,
                source_url, policy, digest, submitted_by_sub, submitted_by_type, summary, state, publish_rule)
            VALUES (v_restore, d.id, v_restore_number, n.blob_key, n.sha256, n.size, n.content_type, n.title,
                n.labels, n.review_by, n.supersedes, n.derived_from, n.authority, n.id, n.source_revision,
                n.source_url, n.policy,
                kh.revision_digest(n.sha256, n.content_type, rpol.kind, n.title, n.labels, n.review_by,
                                   n.supersedes, n.derived_from, n.authority, n.id, n.policy, d.id),
                n.submitted_by_sub, n.submitted_by_type, 'restores authority ' || n.authority, 'pending',
                'pending');
            PERFORM kh.audit_put('submitted', 'doc:' || d.id, n.policy,
                jsonb_build_object('revision', v_restore, 'number', v_restore_number, 'operation', 'update',
                                   'rule', 'pending', 'restores', n.authority));
        END IF;
    ELSE
        v_prev := kh.switch_text(d.id, pub.id, rn.id, v_build);
    END IF;

    INSERT INTO kh.promotions (document_id, action, from_rendition, to_rendition, from_build, to_build,
                               assessment_id, sha256, fingerprint, derivation_id, rule, evidence)
    VALUES (d.id, 'promote', v_prev, rn.id, v_prev_b, v_build, a.id, rn.sha256, rec.fingerprint,
            rn.derivation_id, 'auto',
            jsonb_build_object(
                'eligibility', to_jsonb(v_elig),
                'policy', jsonb_build_object('name', pol.name, 'promotion', pol.promotion,
                                             'auto_requires', to_jsonb(pol.auto_requires),
                                             'verification', pol.verification),
                'assessment', jsonb_build_object('id', a.id, 'quality_version', a.quality_version,
                                                 'outcome', a.outcome, 'compared_result_id', a.compared_result_id,
                                                 'checks', kh.check_outcomes(a.checks)),
                'recognition', jsonb_build_object('id', rec.id, 'result_id', rec.result_id, 'state', rec.state,
                                                  'pages', jsonb_array_length(rec.pages)),
                'build', v_build, 'revision', v_target, 'published', v_pending,
                'publication_rule', v_rule))
    RETURNING id INTO v_id;
    PERFORM kh.audit_put('rendition_promoted', 'doc:' || d.id, d.policy,
        jsonb_build_object('promotion', v_id, 'rendition', rn.id, 'previous', v_prev, 'build', v_build,
                           'assessment', a.id, 'revision', v_target, 'origin', rn.origin, 'rule', 'auto'));
    RETURN jsonb_build_object('action', 'promoted', 'rendition', rn.id, 'previous', v_prev, 'build', v_build,
                              'revision', v_target, 'published', v_pending, 'promotion', v_id,
                              'restore_revision_id', v_restore, 'unmet', '[]'::jsonb);
END $$;
REVOKE EXECUTE ON FUNCTION kh.promote_candidate_auto(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.promote_candidate_auto(uuid) TO kh_indexer;

-- ---------------------------------------------------------------------------
-- kh.rendition_ready, from 0035: a chosen text of the same original is never replaced.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.rendition_ready(p_rendition uuid) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    rn        kh.renditions%ROWTYPE;
    d         kh.documents%ROWTYPE;
    n         kh.document_revisions%ROWTYPE;
    pub       kh.document_revisions%ROWTYPE;
    pol       kh.policies%ROWTYPE;
    v_doc     uuid;
    v_restore uuid;
    v_restore_number int;
    v_held    text;
    v_build   uuid;
    v_pub_same boolean := false;
BEGIN
    SELECT document_id INTO v_doc FROM kh.renditions WHERE id = p_rendition;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'rendition not found' USING ERRCODE = 'P0K13';
    END IF;
    -- the advisory lock first, then the row (3.7)
    PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_doc));
    SELECT * INTO STRICT d FROM kh.documents WHERE id = v_doc FOR UPDATE;
    -- read again under the document lock
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF d.state = 'withdrawn' THEN
        RETURN jsonb_build_object('action', 'none');
    END IF;
    -- an enhanced result is published only as the active rendition (3.9); a promotion activates it
    IF rn.origin = 'enhanced' AND rn.id IS DISTINCT FROM d.active_rendition THEN
        RETURN jsonb_build_object('action', 'none');
    END IF;

    IF rn.state = 'degraded' THEN
        PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, d.policy,
            jsonb_build_object('rendition', rn.id, 'reasons', coalesce(rn.quality -> 'reasons', '[]'::jsonb)));
        RETURN jsonb_build_object('action', 'held');
    ELSIF rn.state = 'failed' THEN
        PERFORM kh.audit_put('rendition_failed', 'doc:' || d.id, d.policy,
            jsonb_build_object('rendition', rn.id, 'reasons', coalesce(rn.quality -> 'reasons', '[]'::jsonb)));
        RETURN jsonb_build_object('action', 'failed');
    ELSIF rn.state <> 'passed' THEN
        RETURN jsonb_build_object('action', 'none');     -- queued, running or superseded
    END IF;

    -- passed, but an extraction without the figures of the text check publishes and activates nothing
    IF rn.quality #> '{metrics,text_integrity}' IS NULL THEN
        PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, d.policy,
            jsonb_build_object('rendition', rn.id, 'reason', 'not_checked'));
        RETURN jsonb_build_object('action', 'held');
    END IF;

    -- a text that a promotion or a rollback made active is not replaced by another text of the same
    -- original: an approver takes this one with kh.promote_candidate (3.7)
    IF d.active_rendition IS NOT NULL AND rn.id <> d.active_rendition
       AND rn.sha256 IS NOT DISTINCT FROM (SELECT x.sha256 FROM kh.renditions x WHERE x.id = d.active_rendition)
       AND kh.chosen_text_active(d.id) THEN
        PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, d.policy,
            jsonb_build_object('rendition', rn.id, 'reason', 'promoted_text_active',
                               'active', d.active_rendition));
        RETURN jsonb_build_object('action', 'held', 'reason', 'promoted_text_active');
    END IF;

    -- the rendition is of the published content (a reprocessing): a pending update of other content does
    -- not stop its activation below
    IF d.published_revision IS NOT NULL THEN
        SELECT (sha256 IS NOT DISTINCT FROM rn.sha256) INTO v_pub_same
          FROM kh.document_revisions WHERE id = d.published_revision;
    END IF;

    -- passed: the newest pending revision that the policy would publish on its own
    SELECT * INTO n FROM kh.document_revisions
     WHERE document_id = d.id AND state = 'pending'
       AND base_revision IS NOT DISTINCT FROM d.published_revision
       AND publish_rule IN ('now', 'reduced')
     ORDER BY created_at DESC, id DESC LIMIT 1;
    IF FOUND AND NOT (v_pub_same AND n.sha256 IS DISTINCT FROM rn.sha256) THEN
        IF n.sha256 IS DISTINCT FROM rn.sha256 THEN
            -- the rendition belongs to an older pending revision that a newer upload replaced
            UPDATE kh.document_revisions
               SET state = 'stale', decided_at = now()
             WHERE document_id = d.id AND state = 'pending' AND id <> n.id
               AND sha256 = rn.sha256 AND publish_rule IN ('now', 'reduced')
               AND base_revision IS NOT DISTINCT FROM d.published_revision;
            RETURN jsonb_build_object('action', 'none');
        END IF;
        -- the publication checks of 0028, shared with the automatic promotion (kh.publication_rule)
        v_held := kh.publication_rule(n.id) ->> 'reason';
        IF v_held IS NOT NULL THEN
            PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, n.policy,
                jsonb_build_object('rendition', rn.id, 'revision', n.id, 'reason', v_held));
            RETURN jsonb_build_object('action', 'held');
        END IF;

        -- the index of this text must be ready: a metadata-only revision reuses the active build
        v_build := kh.fitting_build(rn.id);
        IF v_build IS NULL THEN
            PERFORM kh.queue_build(d.id, rn.id);
            RETURN jsonb_build_object('action', 'awaiting_index', 'revision', n.id);
        END IF;

        SELECT * INTO STRICT pol FROM kh.policies WHERE name = n.policy;
        PERFORM kh.revision_make_published(n.id, n.publish_authority, NULL);
        UPDATE kh.renditions SET state = 'superseded'
         WHERE id = d.active_rendition AND id <> rn.id AND state IN ('passed', 'degraded');
        UPDATE kh.documents SET active_rendition = rn.id WHERE id = d.id;
        PERFORM kh.activate_build(d.id, n.id, v_build);
        PERFORM kh.audit_put('published', 'doc:' || d.id, n.policy,
            jsonb_build_object('revision', n.id, 'number', n.number, 'authority', n.publish_authority,
                               'submitter', n.submitted_by_sub, 'approver', NULL,
                               'rendition', rn.id, 'rule', n.publish_rule));
        IF n.publish_authority IS DISTINCT FROM n.authority THEN
            -- a pending revision with the same content restores the requested authority; it shares the
            -- content and so reuses this rendition and its build
            v_restore := gen_random_uuid();
            SELECT coalesce(max(number), 0) + 1 INTO v_restore_number
              FROM kh.document_revisions WHERE document_id = d.id;
            INSERT INTO kh.document_revisions (id, document_id, number, blob_key, sha256, size, content_type,
                title, labels, review_by, supersedes, derived_from, authority, base_revision, source_revision,
                source_url, policy, digest, submitted_by_sub, submitted_by_type, summary, state, publish_rule)
            VALUES (v_restore, d.id, v_restore_number, n.blob_key, n.sha256, n.size, n.content_type, n.title,
                n.labels, n.review_by, n.supersedes, n.derived_from, n.authority, n.id, n.source_revision,
                n.source_url, n.policy,
                kh.revision_digest(n.sha256, n.content_type, pol.kind, n.title, n.labels, n.review_by,
                                   n.supersedes, n.derived_from, n.authority, n.id, n.policy, d.id),
                n.submitted_by_sub, n.submitted_by_type, 'restores authority ' || n.authority, 'pending',
                'pending');
            PERFORM kh.audit_put('submitted', 'doc:' || d.id, n.policy,
                jsonb_build_object('revision', v_restore, 'number', v_restore_number, 'operation', 'update',
                                   'rule', 'pending', 'restores', n.authority));
        END IF;
        RETURN jsonb_build_object('action', 'published', 'revision', n.id, 'restore_revision_id', v_restore);
    END IF;

    -- no such revision: a reprocessing of the published content activates the new rendition
    IF d.published_revision IS NOT NULL THEN
        SELECT * INTO STRICT pub FROM kh.document_revisions WHERE id = d.published_revision;
        IF pub.sha256 IS NOT DISTINCT FROM rn.sha256 AND d.active_rendition IS DISTINCT FROM rn.id THEN
            v_build := kh.fitting_build(rn.id);
            IF v_build IS NULL THEN
                PERFORM kh.queue_build(d.id, rn.id);
                RETURN jsonb_build_object('action', 'awaiting_index', 'revision', pub.id);
            END IF;
            UPDATE kh.renditions SET state = 'superseded'
             WHERE id = d.active_rendition AND state IN ('passed', 'degraded');
            UPDATE kh.documents SET active_rendition = rn.id WHERE id = d.id;
            PERFORM kh.activate_build(d.id, pub.id, v_build);
            PERFORM kh.audit_put('rendition_activated', 'doc:' || d.id, pub.policy,
                jsonb_build_object('rendition', rn.id, 'previous', d.active_rendition));
            RETURN jsonb_build_object('action', 'activated', 'revision', pub.id);
        END IF;
    END IF;
    RETURN jsonb_build_object('action', 'none');
END $$;
REVOKE EXECUTE ON FUNCTION kh.rendition_ready(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.rendition_ready(uuid) TO kh_indexer;

-- ---------------------------------------------------------------------------
-- kh.revision_view, from 0035: the candidate.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.revision_view(p_rev uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT jsonb_build_object(
               'id', r.id, 'document_id', r.document_id, 'number', r.number, 'state', r.state,
               'blob_key', r.blob_key, 'sha256', r.sha256, 'size', r.size, 'content_type', r.content_type,
               'title', r.title, 'labels', r.labels, 'review_by', r.review_by, 'supersedes', r.supersedes,
               'derived_from', r.derived_from, 'authority', r.authority, 'base_revision', r.base_revision,
               'source_revision', r.source_revision, 'source_url', r.source_url, 'policy', r.policy,
               'digest', r.digest, 'submitted_by_sub', r.submitted_by_sub,
               'submitted_by_type', r.submitted_by_type, 'summary', r.summary, 'created_at', r.created_at,
               'decided_by', r.decided_by, 'decided_at', r.decided_at, 'decision_note', r.decision_note,
               'published_authority', r.published_authority,
               'audience', d.audience, 'source', d.source, 'source_ref', d.source_ref,
               'document_state', d.state, 'document_authority', d.authority,
               'published_revision', d.published_revision,
               'max_authority', p.max_authority, 'approver_group', p.approver_group,
               'processing', CASE WHEN n.id IS NULL THEN NULL ELSE jsonb_build_object(
                                  'rendition', n.id, 'state', n.state, 'quality', n.quality,
                                  'reasons', coalesce(n.quality -> 'reasons', '[]'::jsonb),
                                  'markdown_key', n.artifacts -> 'markdown' ->> 'key',
                                  'markdown_sha256', n.artifacts -> 'markdown' ->> 'sha256',
                                  'origin', n.origin) END,
               'assessment', kh.assessment_outcome(n.id),
               'index_ready', CASE WHEN kh.is_processed_type(r.content_type)
                                   THEN n.id IS NOT NULL AND kh.fitting_build(n.id) IS NOT NULL END,
               'hold_reason', NULL,
               'candidate', CASE WHEN c.id IS NULL THEN NULL ELSE jsonb_build_object(
                                  'rendition', c.id, 'origin', c.origin, 'state', c.state, 'quality', c.quality,
                                  'reasons', coalesce(c.quality -> 'reasons', '[]'::jsonb),
                                  'markdown_key', c.artifacts -> 'markdown' ->> 'key',
                                  'markdown_sha256', c.artifacts -> 'markdown' ->> 'sha256',
                                  'derivation_id', c.derivation_id,
                                  'assessment_id', kh.counting_assessment(c.id),
                                  'assessment', kh.assessment_outcome(c.id),
                                  'build', kh.text_build(c.id),
                                  'index_ready', kh.text_build(c.id) IS NOT NULL) END)
      FROM kh.document_revisions r
      JOIN kh.documents d ON d.id = r.document_id
      JOIN kh.policies p ON p.name = r.policy
      -- the active rendition when it is of this original, else the newest native one (3.9)
      LEFT JOIN LATERAL (
            SELECT x.* FROM kh.renditions x
             WHERE x.document_id = r.document_id AND x.sha256 = r.sha256
               AND (x.origin = 'native' OR x.id = d.active_rendition)
             ORDER BY (x.id = d.active_rendition) DESC, x.created_at DESC, x.id DESC
             LIMIT 1) n ON true
      -- the candidate: never the shown text, the active one or a rejected one (3.7, 3.9)
      LEFT JOIN LATERAL (
            SELECT x.* FROM kh.renditions x
             WHERE x.document_id = r.document_id AND x.sha256 = r.sha256
               AND x.state IN ('passed', 'degraded')
               AND x.id IS DISTINCT FROM d.active_rendition
               AND x.id IS DISTINCT FROM n.id
               AND (x.origin = 'enhanced' OR n.id IS NOT DISTINCT FROM d.active_rendition)
               AND NOT EXISTS (SELECT 1 FROM kh.promotions q
                                WHERE q.document_id = x.document_id AND q.action = 'reject'
                                  AND q.to_rendition = x.id)
             ORDER BY x.created_at DESC, x.id DESC
             LIMIT 1) c ON true
     WHERE r.id = p_rev
       AND kh.zone_allows(d.audience)
       AND kh.caller_sub() LIKE 'u:%'
       AND EXISTS (SELECT 1 FROM kh.approvers a
                    WHERE a.audience = p.approver_group AND a.email = lower(substr(kh.caller_sub(), 3)))
$$;
