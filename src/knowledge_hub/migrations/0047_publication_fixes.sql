-- 0047: two corrections of the publication functions (review findings F8 and F35 of PR #164).
--
-- F8. kh.publish_with_override chose the path by the origin of the text: a pending revision with a native text
-- was a publication, anything else a promotion. A metadata-only revision (a new title or labels, the same
-- original) reuses the document's active text, which after a promotion is an enhanced one; the override then
-- took the promotion path, which refuses a text that is already active, and no override could publish it.
-- Now a pending revision whose text is the document's active one is a publication too, as kh.publish_revision
-- already accepts for it (origin enhanced only as the active text). Nothing else changes: the same checks,
-- the same promotion row and audit event.
--
-- F35. kh.rollback_targets (from 0045) left out every earlier text that a strict rule of the policy holds,
-- so the review API could not offer the rollback that only an override may make (kh.publish_with_override
-- takes the rollback path for such a text). Now such a text is listed too, with "hold_reasons": the codes an
-- override must name (the list kh.check_hold compares for a rollback). An empty list means that an ordinary
-- rollback accepts it. Every other condition of 0045 stays, and so does the answer for anyone who may not
-- decide: null. The answer holds ids, the origin word, one timestamp and reason codes, never a text.

CREATE OR REPLACE FUNCTION kh.publish_with_override(p_revision uuid, p_digest text, p_rendition uuid, p_build uuid,
                                         p_assessment uuid, p_authority text, p_accept boolean,
                                         p_unmet text[], p_reason text) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    who      text := kh.caller_sub();
    d        kh.documents%ROWTYPE;
    rn       kh.renditions%ROWTYPE;
    rec      kh.recognitions%ROWTYPE;
    r        kh.document_revisions%ROWTYPE;
    a        kh.assessments%ROWTYPE;
    v_path   text;
    v_unmet  text[];
    v_prev   uuid;
    v_prev_b uuid;
    v_build  uuid;
    v_res    jsonb;
    v_id     uuid;
BEGIN
    -- an approver of the policy in a zone that serves the group (P0K13), under the document's locks
    d := kh.lock_for_person(p_rendition);
    PERFORM kh.check_override_right(d.policy, p_reason);
    IF p_unmet IS NULL OR cardinality(p_unmet) = 0 THEN
        RAISE EXCEPTION 'an override names the unmet requirements it sets aside' USING ERRCODE = '22023';
    END IF;
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF rn.recognition_id IS NOT NULL THEN
        SELECT * INTO rec FROM kh.recognitions WHERE id = rn.recognition_id;
    END IF;
    SELECT * INTO r FROM kh.document_revisions WHERE id = p_revision;
    IF r.id IS NULL OR r.document_id <> d.id OR r.sha256 IS DISTINCT FROM rn.sha256
       OR r.state NOT IN ('pending', 'published') OR NOT coalesce(kh.is_processed_type(r.content_type), true) THEN
        RAISE EXCEPTION 'the proposal does not match its digest' USING ERRCODE = 'P0K12';
    END IF;
    IF r.state = 'pending' AND (rn.origin = 'native' OR rn.id = d.active_rendition) THEN
        v_path := 'publish';     -- a new original's native text, or the active text a metadata-only one reuses
    ELSIF r.state = 'published' AND rn.id IS DISTINCT FROM d.active_rendition AND rn.first_active_at IS NOT NULL THEN
        v_path := 'rollback';
    ELSE
        v_path := 'promote';
    END IF;
    -- the list the person saw must be the present one; the decision below checks it again
    v_unmet := kh.check_hold(rn.id, r.content_type, p_unmet, v_path = 'rollback');
    v_prev := d.active_rendition;
    SELECT id INTO v_prev_b FROM kh.index_builds WHERE document_id = d.id AND state = 'active';

    -- every other check stays: those of the decision the override stands for
    IF v_path = 'publish' THEN
        v_res := kh.publish_revision_as(p_revision, p_digest, p_authority, p_rendition, p_accept, p_unmet);
    ELSIF v_path = 'rollback' THEN
        v_res := kh.rollback_rendition_as(p_rendition, p_build, p_assessment, p_revision, p_digest, p_reason,
                                          p_unmet);
    ELSE
        v_res := kh.promote_candidate_as(p_rendition, p_build, p_assessment, p_revision, p_digest, p_authority,
                                         p_accept, p_unmet);
    END IF;
    IF v_res ->> 'action' = 'awaiting_index' THEN
        RETURN v_res;      -- nothing changed; the build was queued
    END IF;

    SELECT id INTO v_build FROM kh.index_builds WHERE document_id = d.id AND state = 'active';
    SELECT * INTO a FROM kh.assessments WHERE id = kh.counting_assessment(rn.id);
    INSERT INTO kh.promotions (document_id, action, from_rendition, to_rendition, from_build, to_build,
                               assessment_id, sha256, fingerprint, derivation_id, person, reason, evidence,
                               created_at)
    VALUES (d.id, 'override', v_prev, rn.id, v_prev_b, v_build, a.id, rn.sha256, rec.fingerprint,
            rn.derivation_id, lower(substr(who, 3)), btrim(p_reason),
            jsonb_build_object('unmet', to_jsonb(v_unmet), 'path', v_path, 'revision', r.id,
                               'digest', r.digest, 'origin', rn.origin, 'state', rn.state,
                               'override_approvers', (SELECT override_approvers FROM kh.policies
                                                       WHERE name = d.policy),
                               'assessment', a.id, 'outcome', a.outcome, 'quality_version', a.quality_version,
                               'checks', kh.check_outcomes(a.checks)),
            clock_timestamp())
    RETURNING id INTO v_id;
    PERFORM kh.audit_put('publication_overridden', 'doc:' || d.id, d.policy,
        jsonb_build_object('promotion', v_id, 'requirements', to_jsonb(v_unmet), 'person', lower(substr(who, 3)),
                           'reason', btrim(p_reason), 'derivation_id', rn.derivation_id, 'rendition', rn.id,
                           'revision', r.id, 'path', v_path));
    RETURN jsonb_build_object('action', 'overridden', 'document_id', d.id, 'rendition', rn.id,
                              'revision', r.id, 'published', r.state = 'pending', 'path', v_path,
                              'unmet', to_jsonb(v_unmet), 'promotion', v_id);
END $$;


CREATE OR REPLACE FUNCTION kh.rollback_targets(p_revision uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT CASE WHEN NOT kh.person_may_decide(d.audience, d.policy) OR kh.caller_type() IS DISTINCT FROM 'reviewer'
                THEN NULL
                ELSE coalesce((
        SELECT jsonb_agg(jsonb_build_object('rendition', t.id, 'build', t.build, 'assessment', t.assessment,
                                            'origin', t.origin, 'first_active_at', t.first_active_at,
                                            'hold_reasons', to_jsonb(t.holds))
                         ORDER BY t.first_active_at DESC, t.id)
          FROM (SELECT rn.id, rn.origin, rn.first_active_at, kh.text_build(rn.id) AS build,
                       kh.counting_assessment(rn.id) AS assessment,
                       coalesce(kh.hold_reasons(rn.id, r.content_type, true), '{}') AS holds
                  FROM kh.renditions rn
                  LEFT JOIN kh.recognitions rec ON rec.id = rn.recognition_id
                 WHERE rn.document_id = d.id AND rn.sha256 = r.sha256
                   AND rn.id <> d.active_rendition
                   AND rn.state IN ('passed', 'degraded', 'superseded')
                   AND rn.first_active_at IS NOT NULL
                   AND jsonb_typeof(rn.quality #> '{metrics,text_integrity}') = 'object'
                   AND NOT (rn.recognition_id IS NULL AND rn.origin <> 'native')
                   AND NOT (rn.recognition_id IS NOT NULL AND rec.state IS DISTINCT FROM 'succeeded')
                   AND NOT (rn.origin = 'enhanced' AND rn.derivation_id IS NULL)
                   AND NOT kh.text_rejected(rn.id)) t
         WHERE t.build IS NOT NULL), '[]'::jsonb) END
      FROM kh.document_revisions r
      JOIN kh.documents d ON d.id = r.document_id AND d.published_revision = r.id
     WHERE r.id = p_revision AND r.state = 'published' AND d.state <> 'withdrawn'
       AND d.active_rendition IS NOT NULL
$$;
