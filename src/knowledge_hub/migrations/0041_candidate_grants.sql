-- 0041: grants for the evaluation of a candidate (plan 163, 3.3 and 3.9).
--
-- A candidate is a text of a document that is not its active one: the rendition of an enhancement, or a
-- native result that kh.rendition_ready holds beside a chosen text (a held native replacement). Its index
-- lives only in kh.staged_chunks. An administrator lets one named person evaluate the ready build of one
-- candidate for at most 168 hours; nobody else reads those rows, and no hub key or administrator identity
-- ever matches a grant.
--
-- * kh.candidate_grant_put / kh.candidate_grant_revoke (kh_migrator, audited): grant or end a grant. A
--   grant names a ready build of a candidate (kh.is_candidate) of a published document and of its present
--   group. Putting it again for the same person renews it.
-- * kh.is_candidate(rendition) (internal): passed or degraded, not the active text, never rejected by a
--   person, and of the original of the published revision. A candidate of an older original, or one that
--   a person rejected, is no longer evaluated, whatever grant names it.
-- * kh.staged_visible(build) (kh_app, the select policy of kh.staged_chunks): true only when the build is
--   ready and of the document's present group, its rendition is a candidate, the document is published,
--   the caller's groups read that group in this zone, and the caller is a person (principal type
--   claude_client, kh.sub 'u:' || email) with an unexpired grant of the build. Fails closed: any missing
--   row or setting gives false. A move, a withdrawal and a purge delete the builds with their rows and
--   grants (0036); the group and state checks hold also without that.
-- * kh.candidate_findings(rendition) (kh_app, kh_review): the single checks of the assessment that counts
--   for the rendition, for a person with a visible grant of one of its builds or, through the kh_review
--   login, for an approver of the document's policy in a zone that serves its group. Anyone else gets null, as for an
--   unknown id.
-- * kh.candidate_evaluated(builds) (kh_app): writes the audit event candidate_evaluated for each named
--   build the caller may see, and nothing else; returns their number.

-- ---------------------------------------------------------------------------
-- What may be evaluated.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.is_candidate(p_rendition uuid) RETURNS boolean
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT coalesce((
        SELECT rn.state IN ('passed', 'degraded')
               AND d.active_rendition IS DISTINCT FROM rn.id
               AND rn.sha256 = rev.sha256
               AND NOT kh.text_rejected(rn.id)
          FROM kh.renditions rn
          JOIN kh.documents d ON d.id = rn.document_id
          JOIN kh.document_revisions rev ON rev.id = d.published_revision AND rev.document_id = d.id
         WHERE rn.id = p_rendition), false)
$$;
REVOKE EXECUTE ON FUNCTION kh.is_candidate(uuid) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- Grants (kh_migrator).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.candidate_grant_put(p_build uuid, p_email text, p_hours int, p_by text) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_email text := lower(btrim(coalesce(p_email, '')));
    r       record;
    v_until timestamptz;
BEGIN
    IF coalesce(btrim(p_by), '') = '' THEN
        RAISE EXCEPTION 'the person who grants is required' USING ERRCODE = '22023';
    END IF;
    IF v_email !~ '^[^@[:space:]]+@[^@[:space:]]+$' THEN
        RAISE EXCEPTION 'a grant names the e-mail address of one person' USING ERRCODE = '22023';
    END IF;
    IF p_hours IS NULL OR p_hours < 1 OR p_hours > 168 THEN
        RAISE EXCEPTION 'a grant lasts from 1 to 168 hours' USING ERRCODE = '22023';
    END IF;
    SELECT b.id, b.state, b.audience, b.rendition_id, d.id AS document_id, d.state AS dstate,
           d.audience AS daudience, d.policy, d.active_rendition, rn.state AS rstate, rn.origin
      INTO r
      FROM kh.index_builds b
      JOIN kh.documents d ON d.id = b.document_id
      JOIN kh.renditions rn ON rn.id = b.rendition_id
     WHERE b.id = p_build
       FOR SHARE OF b, d;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('ok', false, 'code', 'not_found');
    END IF;
    IF r.dstate <> 'published' THEN
        RETURN jsonb_build_object('ok', false, 'code', 'document_not_published');
    END IF;
    IF r.state <> 'ready' THEN
        RETURN jsonb_build_object('ok', false, 'code', 'build_not_ready', 'state', r.state);
    END IF;
    IF r.audience <> r.daudience THEN
        RETURN jsonb_build_object('ok', false, 'code', 'build_group_changed');
    END IF;
    IF NOT kh.is_candidate(r.rendition_id) THEN
        RETURN jsonb_build_object('ok', false, 'code', 'not_candidate', 'state', r.rstate);
    END IF;
    v_until := now() + make_interval(hours => p_hours);
    INSERT INTO kh.candidate_grants (build_id, email, granted_by, expires_at)
    VALUES (r.id, v_email, btrim(p_by), v_until)
    ON CONFLICT (build_id, email)
        DO UPDATE SET granted_by = EXCLUDED.granted_by, expires_at = EXCLUDED.expires_at;
    PERFORM kh.audit_put('candidate_grant', 'build:' || r.id, r.policy,
                         jsonb_build_object('document', r.document_id, 'rendition', r.rendition_id,
                                            'origin', r.origin, 'email', v_email, 'hours', p_hours,
                                            'expires_at', v_until, 'by', btrim(p_by)));
    RETURN jsonb_build_object('ok', true, 'code', 'granted', 'build', r.id, 'email', v_email,
                              'expires_at', v_until);
END $$;
REVOKE EXECUTE ON FUNCTION kh.candidate_grant_put(uuid, text, int, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.candidate_grant_put(uuid, text, int, text) TO kh_migrator;

CREATE FUNCTION kh.candidate_grant_revoke(p_build uuid, p_email text, p_by text) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_email text := lower(btrim(coalesce(p_email, '')));
    v_doc   uuid;
    v_pol   text;
BEGIN
    IF coalesce(btrim(p_by), '') = '' THEN
        RAISE EXCEPTION 'the person who revokes is required' USING ERRCODE = '22023';
    END IF;
    DELETE FROM kh.candidate_grants g WHERE g.build_id = p_build AND g.email = v_email;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('ok', false, 'code', 'not_found');
    END IF;
    SELECT d.id, d.policy INTO v_doc, v_pol
      FROM kh.index_builds b JOIN kh.documents d ON d.id = b.document_id WHERE b.id = p_build;
    PERFORM kh.audit_put('candidate_grant_revoke', 'build:' || p_build, v_pol,
                         jsonb_build_object('document', v_doc, 'email', v_email, 'by', btrim(p_by)));
    RETURN jsonb_build_object('ok', true, 'code', 'revoked', 'build', p_build, 'email', v_email);
END $$;
REVOKE EXECUTE ON FUNCTION kh.candidate_grant_revoke(uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.candidate_grant_revoke(uuid, text, text) TO kh_migrator;

-- ---------------------------------------------------------------------------
-- Visibility of staged rows (kh_app).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.staged_visible(p_build uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT coalesce((
        SELECT kh.caller_sub() LIKE 'u:_%'
               AND kh.caller_type() = 'claude_client'
               AND b.state = 'ready'
               AND d.state = 'published'
               AND b.audience = d.audience
               AND kh.can_read(d.audience)
               AND kh.zone_allows(d.audience)
               AND kh.is_candidate(b.rendition_id)
               AND EXISTS (SELECT 1 FROM kh.candidate_grants g
                            WHERE g.build_id = b.id
                              AND g.email = substr(kh.caller_sub(), 3)
                              AND g.expires_at > now())
          FROM kh.index_builds b
          JOIN kh.documents d ON d.id = b.document_id
         WHERE b.id = p_build), false)
$$;
REVOKE EXECUTE ON FUNCTION kh.staged_visible(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.staged_visible(uuid) TO kh_app;

GRANT SELECT ON kh.staged_chunks TO kh_app;
CREATE POLICY kh_app_select ON kh.staged_chunks FOR SELECT TO kh_app USING (kh.staged_visible(build_id));

-- ---------------------------------------------------------------------------
-- Findings of a candidate (kh_app for a grantee, kh_review for an approver).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.candidate_findings(p_rendition uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    r   record;
    a   kh.assessments%ROWTYPE;
    v_a uuid;
BEGIN
    SELECT rn.id, rn.origin, rn.derivation_id, d.state AS dstate, d.audience, d.policy INTO r
      FROM kh.renditions rn JOIN kh.documents d ON d.id = rn.document_id
     WHERE rn.id = p_rendition;
    IF NOT FOUND OR r.dstate = 'withdrawn' THEN
        RETURN NULL;
    END IF;
    -- the approver only through the review role's own login, never through a reader's connection
    IF NOT ((session_user = 'kh_review' AND kh.caller_type() = 'reviewer'
             AND kh.person_may_decide(r.audience, r.policy))
            OR EXISTS (SELECT 1 FROM kh.index_builds b
                        WHERE b.rendition_id = r.id AND kh.staged_visible(b.id))) THEN
        RETURN NULL;                                -- looks like an unknown rendition
    END IF;
    v_a := kh.counting_assessment(r.id);
    IF v_a IS NULL THEN
        RETURN jsonb_build_object('rendition', r.id, 'origin', r.origin, 'derivation_id', r.derivation_id,
                                  'assessment', NULL, 'outcome', 'not_assessed', 'checks', '[]'::jsonb,
                                  'open_findings', '[]'::jsonb);
    END IF;
    SELECT * INTO a FROM kh.assessments WHERE id = v_a;
    RETURN jsonb_build_object('rendition', r.id, 'origin', r.origin, 'derivation_id', r.derivation_id,
                              'assessment', a.id, 'quality_version', a.quality_version,
                              'outcome', a.outcome, 'applicable', to_jsonb(a.applicable),
                              'checks', a.checks, 'open_findings', kh.open_findings(a.checks),
                              'assessed_at', a.created_at);
END $$;
REVOKE EXECUTE ON FUNCTION kh.candidate_findings(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.candidate_findings(uuid) TO kh_app, kh_review;

-- ---------------------------------------------------------------------------
-- Audit of an evaluation (kh_app).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.candidate_evaluated(p_builds uuid[], p_surface text) RETURNS int
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    r   record;
    v_n int := 0;
BEGIN
    FOR r IN SELECT b.id, b.document_id, b.rendition_id, d.policy
               FROM kh.index_builds b JOIN kh.documents d ON d.id = b.document_id
              WHERE b.id = ANY (coalesce(p_builds, '{}'::uuid[])) AND kh.staged_visible(b.id)
              ORDER BY b.id
    LOOP
        PERFORM kh.audit_put('candidate_evaluated', 'build:' || r.id, r.policy,
                             jsonb_build_object('document', r.document_id, 'rendition', r.rendition_id,
                                                'surface', left(coalesce(p_surface, ''), 40)));
        v_n := v_n + 1;
    END LOOP;
    RETURN v_n;
END $$;
REVOKE EXECUTE ON FUNCTION kh.candidate_evaluated(uuid[], text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.candidate_evaluated(uuid[], text) TO kh_app;
