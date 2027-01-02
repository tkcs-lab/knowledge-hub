-- 0037: the durable queue of the second recognition (plan 163, 3.8, 3.14 and 3.15).
--
-- kh.enhancements and kh.enhancement_control exist since 0033. This migration adds what the queue needs
-- beyond them and the definers that change it:
--
-- * kh.enhancements.upstream_at: when a run was last set to an unconfirmed upstream request.
-- * kh.enhancement_control: draining (drain claims nothing, like pause, but is its own statement) and the
--   acknowledgement of unconfirmed upstream requests (a person's note, no measurement).
-- * kh.enhancement_request (kh_indexer and kh_migrator): idempotent by document, original and recognition
--   fingerprint. Refuses for a withdrawn document, a policy that is off and, by hand, while admission is
--   off. An automatic request that finds admission off or the queue full is answered and leaves a row
--   not_queued; a request by hand leaves no row when it is refused.
-- * kh.enhancement_admit_refused (kh_indexer and kh_migrator): not_queued to queued, oldest first, while
--   admission is on and there is room.
-- * kh.enhancement_reap (kh_indexer and kh_migrator): a run whose lease ended more than 120 seconds ago
--   goes back to queued with upstream unconfirmed and converter_child unknown, also while paused.
-- * kh.enhancement_control_set and kh.enhancement_probe_put (kh_migrator only), each with an audit event.
--
-- The state of the queue decides no publication; these functions never touch a document's text.

ALTER TABLE kh.enhancements ADD COLUMN upstream_at timestamptz NULL;

ALTER TABLE kh.enhancement_control
    ADD COLUMN draining        boolean NOT NULL DEFAULT false,
    ADD COLUMN acknowledged_at timestamptz NULL,
    ADD COLUMN acknowledged_by text NULL;

-- ---------------------------------------------------------------------------
-- kh.enhancement_request
-- ---------------------------------------------------------------------------

-- p_origin: 'automatic' (a job found the policy asks for it) or 'manual' (a person asked).
-- Answers {result, id, state}: result is queued, exists, queue_full or admission_off for an answer that
-- gives a row; refused_<why> (no row) for a refusal: document_not_found, document_withdrawn, policy_off.
CREATE FUNCTION kh.enhancement_request(
    p_doc uuid, p_sha256 text, p_fingerprint text, p_origin text, p_by text, p_max_queued int
) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    d    record;
    v_mode text;
    e    record;
    ctl  record;
    v_n  int;
    v_id uuid;
BEGIN
    IF p_origin NOT IN ('automatic', 'manual') THEN
        RAISE EXCEPTION 'origin must be automatic or manual' USING ERRCODE = '22023';
    END IF;
    IF p_sha256 IS NULL OR p_fingerprint IS NULL OR coalesce(p_by, '') = '' THEN
        RAISE EXCEPTION 'sha256, fingerprint and requester are required' USING ERRCODE = '22023';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('doc:' || p_doc::text));
    PERFORM pg_advisory_xact_lock(hashtext('enhancement:queue'));
    SELECT id, state, policy INTO d FROM kh.documents WHERE id = p_doc;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('result', 'refused_document_not_found');
    END IF;
    IF d.state = 'withdrawn' THEN
        RETURN jsonb_build_object('result', 'refused_document_withdrawn');
    END IF;
    SELECT enhancement INTO v_mode FROM kh.policies WHERE name = d.policy;
    IF v_mode IS NULL OR v_mode = 'off' OR (p_origin = 'automatic' AND v_mode <> 'automatic') THEN
        RETURN jsonb_build_object('result', 'refused_policy_off');
    END IF;
    SELECT id, state INTO e FROM kh.enhancements
     WHERE document_id = p_doc AND sha256 = p_sha256 AND fingerprint = p_fingerprint;
    IF FOUND THEN
        RETURN jsonb_build_object('result', 'exists', 'id', e.id, 'state', e.state);
    END IF;
    SELECT admission INTO ctl FROM kh.enhancement_control;
    IF NOT ctl.admission THEN
        IF p_origin = 'manual' THEN
            RETURN jsonb_build_object('result', 'admission_off');
        END IF;
        INSERT INTO kh.enhancements (document_id, sha256, fingerprint, state, reason, requested_by)
        VALUES (p_doc, p_sha256, p_fingerprint, 'not_queued', 'admission_off', p_by) RETURNING id INTO v_id;
        RETURN jsonb_build_object('result', 'admission_off', 'id', v_id, 'state', 'not_queued');
    END IF;
    IF p_origin = 'automatic' THEN
        SELECT count(*) INTO v_n FROM kh.enhancements WHERE state IN ('queued', 'running', 'waiting_runtime');
        IF v_n >= p_max_queued THEN
            INSERT INTO kh.enhancements (document_id, sha256, fingerprint, state, reason, requested_by)
            VALUES (p_doc, p_sha256, p_fingerprint, 'not_queued', 'queue_full', p_by) RETURNING id INTO v_id;
            RETURN jsonb_build_object('result', 'queue_full', 'id', v_id, 'state', 'not_queued');
        END IF;
    END IF;
    INSERT INTO kh.enhancements (document_id, sha256, fingerprint, state, requested_by)
    VALUES (p_doc, p_sha256, p_fingerprint, 'queued', p_by) RETURNING id INTO v_id;
    IF p_origin = 'manual' THEN
        PERFORM kh.audit_put('enhancement_requested', 'doc:' || p_doc, d.policy,
                             jsonb_build_object('enhancement', v_id, 'sha256', p_sha256));
    END IF;
    RETURN jsonb_build_object('result', 'queued', 'id', v_id, 'state', 'queued');
END $$;
REVOKE EXECUTE ON FUNCTION kh.enhancement_request(uuid, text, text, text, text, int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.enhancement_request(uuid, text, text, text, text, int) TO kh_indexer, kh_migrator;

-- ---------------------------------------------------------------------------
-- kh.enhancement_admit_refused: not_queued to queued, oldest first, while admission is on and there is room.
-- Only refused requests come back this way. A row whose document is withdrawn or whose policy is off by now
-- is cancelled instead. Answers the number of rows queued.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.enhancement_admit_refused(p_max_queued int) RETURNS int
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    r     record;
    v_room int;
    v_n   int := 0;
    v_on  boolean;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('enhancement:queue'));
    SELECT admission INTO v_on FROM kh.enhancement_control;
    IF NOT v_on THEN
        RETURN 0;
    END IF;
    SELECT p_max_queued - count(*) INTO v_room FROM kh.enhancements
     WHERE state IN ('queued', 'running', 'waiting_runtime');
    FOR r IN
        SELECT e.id, d.state AS dstate, coalesce(p.enhancement, 'off') AS mode
          FROM kh.enhancements e
          JOIN kh.documents d ON d.id = e.document_id
          LEFT JOIN kh.policies p ON p.name = d.policy
         WHERE e.state = 'not_queued'
         ORDER BY e.created_at, e.id
           FOR UPDATE OF e SKIP LOCKED
    LOOP
        IF r.dstate = 'withdrawn' OR r.mode = 'off' THEN
            UPDATE kh.enhancements SET state = 'cancelled',
                   reason = CASE WHEN r.dstate = 'withdrawn' THEN 'withdrawn' ELSE 'policy_off' END,
                   updated_at = now()
             WHERE id = r.id;
            CONTINUE;
        END IF;
        EXIT WHEN v_room <= 0;
        UPDATE kh.enhancements SET state = 'queued', reason = NULL, not_before = now(), updated_at = now()
         WHERE id = r.id;
        v_room := v_room - 1;
        v_n := v_n + 1;
    END LOOP;
    RETURN v_n;
END $$;
REVOKE EXECUTE ON FUNCTION kh.enhancement_admit_refused(int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.enhancement_admit_refused(int) TO kh_indexer, kh_migrator;

-- ---------------------------------------------------------------------------
-- kh.enhancement_reap: a run that lost its worker.
-- ---------------------------------------------------------------------------

-- A running row whose lease ended more than p_grace seconds ago goes back to queued (to failed when that
-- was its last attempt) with upstream unconfirmed and converter_child unknown. A cancelled row that still
-- holds a lease of that age loses it and gets the same two marks. Answers the number of rows changed.
CREATE FUNCTION kh.enhancement_reap(p_max_attempts int, p_grace int DEFAULT 120) RETURNS int
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_n int;
    v_m int;
BEGIN
    UPDATE kh.enhancements
       SET state = CASE WHEN attempts + 1 >= p_max_attempts THEN 'failed' ELSE 'queued' END,
           attempts = attempts + 1, reason = 'lease_lost', lease_until = NULL, lease_token = NULL,
           upstream = 'unconfirmed', upstream_at = now(), converter_child = 'unknown',
           not_before = now(), updated_at = now()
     WHERE state = 'running' AND lease_until < now() - make_interval(secs => p_grace);
    GET DIAGNOSTICS v_n = ROW_COUNT;
    UPDATE kh.enhancements
       SET lease_until = NULL, lease_token = NULL, upstream = 'unconfirmed', upstream_at = now(),
           converter_child = 'unknown', updated_at = now()
     WHERE state = 'cancelled' AND lease_until IS NOT NULL
       AND lease_until < now() - make_interval(secs => p_grace);
    GET DIAGNOSTICS v_m = ROW_COUNT;
    RETURN v_n + v_m;
END $$;
REVOKE EXECUTE ON FUNCTION kh.enhancement_reap(int, int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.enhancement_reap(int, int) TO kh_indexer, kh_migrator;

-- ---------------------------------------------------------------------------
-- kh.enhancement_control_set (kh_migrator): admission, pause, drain, resume, cancel, retry and the
-- acknowledgement of unconfirmed upstream requests. Answers {ok, code, ...}; each applied change is audited.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.enhancement_control_set(p_action text, p_target uuid, p_by text, p_note text DEFAULT '')
    RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    r     record;
    ctl   record;
    v_n   int;
    v_pol text;
BEGIN
    IF coalesce(p_by, '') = '' THEN
        RAISE EXCEPTION 'the person who acts is required' USING ERRCODE = '22023';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtext('enhancement:queue'));
    IF p_action IN ('admission_on', 'admission_off') THEN
        UPDATE kh.enhancement_control SET admission = (p_action = 'admission_on'), updated_by = p_by,
               updated_at = now();
    ELSIF p_action = 'pause' THEN
        UPDATE kh.enhancement_control SET paused = true, updated_by = p_by, updated_at = now();
    ELSIF p_action = 'drain' THEN
        UPDATE kh.enhancement_control SET draining = true, updated_by = p_by, updated_at = now();
    ELSIF p_action = 'resume' THEN
        UPDATE kh.enhancement_control SET paused = false, draining = false, updated_by = p_by,
               updated_at = now();
    ELSIF p_action = 'acknowledge_upstream' THEN
        SELECT count(*) INTO v_n FROM kh.enhancements e, kh.enhancement_control c
         WHERE e.upstream = 'unconfirmed' AND (c.acknowledged_at IS NULL OR e.upstream_at > c.acknowledged_at);
        UPDATE kh.enhancement_control SET acknowledged_at = now(), acknowledged_by = p_by,
               note = coalesce(p_note, ''), updated_by = p_by, updated_at = now();
        PERFORM kh.audit_put('enhancement_acknowledge_upstream', 'enhancement', NULL,
                             jsonb_build_object('runs', v_n, 'note', coalesce(p_note, ''),
                                                'statement', 'a person looked at the model server; no measurement'));
        RETURN jsonb_build_object('ok', true, 'code', 'acknowledged', 'runs', v_n);
    ELSIF p_action IN ('cancel', 'retry') THEN
        IF p_target IS NULL THEN
            RAISE EXCEPTION '% needs a row', p_action USING ERRCODE = '22023';
        END IF;
        SELECT e.id, e.state, e.lease_until, e.document_id, d.state AS dstate, d.policy INTO r
          FROM kh.enhancements e JOIN kh.documents d ON d.id = e.document_id
         WHERE e.id = p_target FOR UPDATE OF e;
        IF NOT FOUND THEN
            RETURN jsonb_build_object('ok', false, 'code', 'not_found');
        END IF;
        v_pol := r.policy;
        IF p_action = 'cancel' THEN
            IF r.state NOT IN ('not_queued', 'queued', 'running', 'waiting_runtime') THEN
                RETURN jsonb_build_object('ok', false, 'code', 'not_cancellable', 'state', r.state);
            END IF;
            -- a running row keeps lease_until and lease_token: its worker ends them through finish
            UPDATE kh.enhancements SET state = 'cancelled', reason = 'cancelled', updated_at = now()
             WHERE id = r.id;
        ELSE
            IF r.state NOT IN ('failed', 'cancelled') THEN
                RETURN jsonb_build_object('ok', false, 'code', 'not_retryable', 'state', r.state);
            END IF;
            IF r.lease_until IS NOT NULL THEN
                RETURN jsonb_build_object('ok', false, 'code', 'still_running');
            END IF;
            IF r.dstate = 'withdrawn' THEN
                RETURN jsonb_build_object('ok', false, 'code', 'document_withdrawn');
            END IF;
            SELECT admission INTO ctl FROM kh.enhancement_control;
            IF NOT ctl.admission THEN
                RETURN jsonb_build_object('ok', false, 'code', 'admission_off');
            END IF;
            UPDATE kh.enhancements SET state = 'queued', attempts = 0, reason = NULL, not_before = now(),
                   updated_at = now()
             WHERE id = r.id;
        END IF;
        PERFORM kh.audit_put('enhancement_' || p_action, 'enhancement:' || r.id, v_pol,
                             jsonb_build_object('document', r.document_id, 'from', r.state));
        RETURN jsonb_build_object('ok', true, 'code', p_action, 'id', r.id);
    ELSE
        RAISE EXCEPTION 'unknown action %', p_action USING ERRCODE = '22023';
    END IF;
    PERFORM kh.audit_put('enhancement_' || p_action, 'enhancement', NULL, '{}'::jsonb);
    RETURN jsonb_build_object('ok', true, 'code', p_action);
END $$;
REVOKE EXECUTE ON FUNCTION kh.enhancement_control_set(text, uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.enhancement_control_set(text, uuid, text, text) TO kh_migrator;

-- ---------------------------------------------------------------------------
-- kh.enhancement_probe_put (kh_migrator): the stored result of the conformance probe (3.10).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.enhancement_probe_put(p_probe jsonb) RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    IF p_probe IS NULL OR jsonb_typeof(p_probe) <> 'object' THEN
        RAISE EXCEPTION 'the probe result is a JSON object' USING ERRCODE = '22023';
    END IF;
    UPDATE kh.enhancement_control SET probe = p_probe, updated_at = now();
    PERFORM kh.audit_put('enhancement_probe', 'enhancement', NULL,
                         jsonb_build_object('passed', p_probe -> 'passed', 'code', p_probe -> 'code'));
END $$;
REVOKE EXECUTE ON FUNCTION kh.enhancement_probe_put(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.enhancement_probe_put(jsonb) TO kh_migrator;
