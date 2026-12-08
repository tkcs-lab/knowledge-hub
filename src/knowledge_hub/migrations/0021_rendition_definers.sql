-- 0021: the rendition definers (plan 111, 3.4): kh.rendition_ready (kh_indexer), the five-argument
-- kh.publish_revision (kh_review), the three-argument kh.publish_revision refusing a processed revision,
-- and kh.revision_view / kh.published_revision with the rendition fields.
--
-- SQLSTATE P0K15 'the extraction is not usable': a processed revision cannot be published without a
-- usable rendition of its own content. Publication always goes through kh.revision_make_published.
-- Audit actions: published (detail with rendition), rendition_activated, rendition_held, rendition_failed.

-- ---------------------------------------------------------------------------
-- kh.rendition_ready (kh_indexer): the process job reports a rendition's final state.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.rendition_ready(p_rendition uuid) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    rn        kh.renditions%ROWTYPE;
    d         kh.documents%ROWTYPE;
    n         kh.document_revisions%ROWTYPE;
    pub       kh.document_revisions%ROWTYPE;
    pol       kh.policies%ROWTYPE;
    v_restore uuid;
    v_restore_number int;
    v_reasons jsonb;
BEGIN
    SELECT document_id INTO rn.document_id FROM kh.renditions WHERE id = p_rendition;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'rendition not found' USING ERRCODE = 'P0K13';
    END IF;
    SELECT * INTO STRICT d FROM kh.documents WHERE id = rn.document_id FOR UPDATE;
    PERFORM pg_advisory_xact_lock(hashtext('doc:' || d.id));
    -- read again under the document lock
    SELECT * INTO STRICT rn FROM kh.renditions WHERE id = p_rendition;
    IF d.state = 'withdrawn' THEN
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

    -- passed: the newest pending revision that the policy would publish on its own
    SELECT * INTO n FROM kh.document_revisions
     WHERE document_id = d.id AND state = 'pending'
       AND base_revision IS NOT DISTINCT FROM d.published_revision
       AND publish_rule IN ('now', 'reduced')
     ORDER BY created_at DESC, id DESC LIMIT 1;
    IF FOUND THEN
        IF n.sha256 IS DISTINCT FROM rn.sha256 THEN
            -- the rendition belongs to an older pending revision that a newer upload replaced
            UPDATE kh.document_revisions
               SET state = 'stale', decided_at = now()
             WHERE document_id = d.id AND state = 'pending' AND id <> n.id
               AND sha256 = rn.sha256 AND publish_rule IN ('now', 'reduced')
               AND base_revision IS NOT DISTINCT FROM d.published_revision;
            RETURN jsonb_build_object('action', 'none');
        END IF;
        -- the stored rule is re-checked: the policy must still exist for the document's group
        SELECT * INTO pol FROM kh.policies WHERE name = n.policy;
        IF NOT FOUND OR pol.audience IS DISTINCT FROM d.audience
           OR NOT EXISTS (SELECT 1 FROM kh.groups g WHERE g.name = d.audience) THEN
            PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, n.policy,
                jsonb_build_object('rendition', rn.id, 'revision', n.id, 'reason', 'policy_changed'));
            RETURN jsonb_build_object('action', 'held');
        END IF;

        PERFORM kh.revision_make_published(n.id, n.publish_authority, NULL);
        UPDATE kh.documents SET active_rendition = rn.id WHERE id = d.id;
        INSERT INTO kh.index_jobs (kind, payload)
        VALUES ('index_document', jsonb_build_object('revision_id', n.id, 'rendition_id', rn.id));
        PERFORM kh.audit_put('published', 'doc:' || d.id, n.policy,
            jsonb_build_object('revision', n.id, 'number', n.number, 'authority', n.publish_authority,
                               'submitter', n.submitted_by_sub, 'approver', NULL,
                               'rendition', rn.id, 'rule', n.publish_rule));
        IF n.publish_authority IS DISTINCT FROM n.authority THEN
            -- a pending revision with the same content restores the requested authority; it shares the
            -- content and so reuses this rendition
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
            UPDATE kh.renditions SET state = 'superseded'
             WHERE id = d.active_rendition AND state = 'passed';
            UPDATE kh.documents SET active_rendition = rn.id WHERE id = d.id;
            INSERT INTO kh.index_jobs (kind, payload)
            VALUES ('index_document', jsonb_build_object('revision_id', pub.id, 'rendition_id', rn.id));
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
-- kh.publish_revision, five arguments (kh_review): an approver publishes a pending revision; a processed
-- revision needs a usable rendition of its own content (passed, or degraded when the approver accepts it).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.publish_revision(p_rev uuid, p_digest text, p_authority text, p_rendition uuid,
                                    p_accept_degraded boolean) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    r      kh.document_revisions%ROWTYPE;
    pol    kh.policies%ROWTYPE;
    d      kh.documents%ROWTYPE;
    rn     kh.renditions%ROWTYPE;
    v_auth text;
    done   jsonb;
    v_processed boolean;
    v_accepted  boolean := false;
BEGIN
    r := kh.revision_for_decision(p_rev, p_digest);
    SELECT * INTO STRICT pol FROM kh.policies WHERE name = r.policy;
    SELECT * INTO STRICT d FROM kh.documents WHERE id = r.document_id;
    IF d.state = 'withdrawn' OR r.base_revision IS DISTINCT FROM d.published_revision THEN
        RAISE EXCEPTION 'the document changed since this proposal' USING ERRCODE = 'P0K12';
    END IF;
    v_auth := coalesce(nullif(p_authority, ''), r.authority);
    IF kh.authority_rank(v_auth) IS NULL
       OR kh.authority_rank(v_auth) > kh.authority_rank(pol.max_authority) THEN
        RAISE EXCEPTION 'no ingestion policy permits this authority' USING ERRCODE = 'P0K10';
    END IF;

    v_processed := kh.is_processed_type(r.content_type);
    IF v_processed THEN
        SELECT * INTO rn FROM kh.renditions
         WHERE id = p_rendition AND document_id = r.document_id AND sha256 = r.sha256
           AND (state = 'passed' OR (state = 'degraded' AND coalesce(p_accept_degraded, false)));
        IF NOT FOUND THEN
            RAISE EXCEPTION 'the extraction is not usable' USING ERRCODE = 'P0K15';
        END IF;
        IF rn.state = 'degraded' THEN
            UPDATE kh.renditions SET accepted_by = substr(kh.caller_sub(), 3) WHERE id = rn.id;
            v_accepted := true;
        END IF;
    END IF;

    done := kh.revision_make_published(r.id, v_auth, kh.caller_sub());
    IF v_processed THEN
        UPDATE kh.documents SET active_rendition = rn.id WHERE id = r.document_id;
        INSERT INTO kh.index_jobs (kind, payload)
        VALUES ('index_document', jsonb_build_object('revision_id', r.id, 'rendition_id', rn.id));
        PERFORM kh.audit_put('published', 'doc:' || r.document_id, r.policy,
            jsonb_build_object('revision', r.id, 'number', r.number, 'authority', v_auth,
                               'submitter', r.submitted_by_sub, 'approver', kh.caller_sub(),
                               'rendition', rn.id, 'accepted_degraded', v_accepted));
    ELSE
        INSERT INTO kh.index_jobs (kind, payload)
        VALUES ('index_document', jsonb_build_object('revision_id', r.id));
        PERFORM kh.audit_put('published', 'doc:' || r.document_id, r.policy,
            jsonb_build_object('revision', r.id, 'number', r.number, 'authority', v_auth,
                               'submitter', r.submitted_by_sub, 'approver', kh.caller_sub()));
    END IF;
    RETURN jsonb_build_object('document_id', r.document_id, 'revision_id', r.id, 'number', r.number,
                              'state', 'published', 'authority', v_auth,
                              'previous_revision', done -> 'previous', 'stale', done -> 'stale');
END $$;
REVOKE EXECUTE ON FUNCTION kh.publish_revision(uuid, text, text, uuid, boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.publish_revision(uuid, text, text, uuid, boolean) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.publish_revision, three arguments (copied from 0013): a processed revision is refused, so it can
-- never be published without a rendition.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.publish_revision(p_rev uuid, p_digest text, p_authority text) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    r      kh.document_revisions%ROWTYPE;
    pol    kh.policies%ROWTYPE;
    d      kh.documents%ROWTYPE;
    v_auth text;
    done   jsonb;
BEGIN
    r := kh.revision_for_decision(p_rev, p_digest);
    IF kh.is_processed_type(r.content_type) THEN
        RAISE EXCEPTION 'the extraction is not usable' USING ERRCODE = 'P0K15';
    END IF;
    SELECT * INTO STRICT pol FROM kh.policies WHERE name = r.policy;
    SELECT * INTO STRICT d FROM kh.documents WHERE id = r.document_id;
    IF d.state = 'withdrawn' OR r.base_revision IS DISTINCT FROM d.published_revision THEN
        RAISE EXCEPTION 'the document changed since this proposal' USING ERRCODE = 'P0K12';
    END IF;
    v_auth := coalesce(nullif(p_authority, ''), r.authority);
    IF kh.authority_rank(v_auth) IS NULL
       OR kh.authority_rank(v_auth) > kh.authority_rank(pol.max_authority) THEN
        RAISE EXCEPTION 'no ingestion policy permits this authority' USING ERRCODE = 'P0K10';
    END IF;

    done := kh.revision_make_published(r.id, v_auth, kh.caller_sub());
    INSERT INTO kh.index_jobs (kind, payload)
    VALUES ('index_document', jsonb_build_object('revision_id', r.id));
    PERFORM kh.audit_put('published', 'doc:' || r.document_id, r.policy,
        jsonb_build_object('revision', r.id, 'number', r.number, 'authority', v_auth,
                           'submitter', r.submitted_by_sub, 'approver', kh.caller_sub()));
    RETURN jsonb_build_object('document_id', r.document_id, 'revision_id', r.id, 'number', r.number,
                              'state', 'published', 'authority', v_auth,
                              'previous_revision', done -> 'previous', 'stale', done -> 'stale');
END $$;

-- ---------------------------------------------------------------------------
-- kh.revision_view: adds the newest rendition of the revision's content as "processing".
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
               'processing', (SELECT jsonb_build_object(
                                  'rendition', n.id, 'state', n.state, 'quality', n.quality,
                                  'reasons', coalesce(n.quality -> 'reasons', '[]'::jsonb),
                                  'markdown_key', n.artifacts -> 'markdown' ->> 'key',
                                  'markdown_sha256', n.artifacts -> 'markdown' ->> 'sha256')
                                FROM kh.renditions n
                               WHERE n.document_id = r.document_id AND n.sha256 = r.sha256
                               ORDER BY n.created_at DESC, n.id DESC LIMIT 1))
      FROM kh.document_revisions r
      JOIN kh.documents d ON d.id = r.document_id
      JOIN kh.policies p ON p.name = r.policy
     WHERE r.id = p_rev
       AND kh.caller_sub() LIKE 'u:%'
       AND EXISTS (SELECT 1 FROM kh.approvers a
                    WHERE a.audience = p.approver_group AND a.email = lower(substr(kh.caller_sub(), 3)))
$$;

-- ---------------------------------------------------------------------------
-- kh.published_revision: adds the active rendition as "rendition" (null for a native document).
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.published_revision(p_doc uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT jsonb_build_object(
               'id', r.id, 'document_id', r.document_id, 'number', r.number, 'blob_key', r.blob_key,
               'sha256', r.sha256, 'size', r.size, 'content_type', r.content_type, 'title', r.title,
               'labels', r.labels, 'review_by', r.review_by, 'supersedes', r.supersedes,
               'derived_from', r.derived_from, 'authority', r.published_authority,
               'source_revision', r.source_revision, 'source_url', r.source_url, 'policy', r.policy,
               'submitted_by_type', r.submitted_by_type,
               'approved_by', CASE WHEN r.decided_by LIKE 'u:%' THEN substr(r.decided_by, 3) ELSE '' END,
               'published_at', r.decided_at,
               'rendition', (SELECT jsonb_build_object(
                                 'id', n.id, 'state', n.state, 'quality', n.quality,
                                 'markdown_key', n.artifacts -> 'markdown' ->> 'key',
                                 'markdown_sha256', n.artifacts -> 'markdown' ->> 'sha256',
                                 'versions', n.versions, 'accepted_by', n.accepted_by)
                               FROM kh.renditions n WHERE n.id = d.active_rendition))
      FROM kh.documents d
      JOIN kh.document_revisions r ON r.id = d.published_revision
     WHERE d.id = p_doc AND d.state = 'published' AND r.state = 'published' AND kh.can_read(d.audience)
$$;
