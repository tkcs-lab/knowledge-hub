-- 0035: publication and its index in one transaction (plan 163, 3.7 and 3.9).
--
-- kh.rendition_ready, kh.publish_revision (five arguments), kh.revision_view and kh.published_revision,
-- copied from their newest definition (0028, 0026, 0021) and changed only as follows:
--
-- * Publishing or activating a converted text needs a build of that rendition in state ready, active or
--   retired that fits the document's current group and kh.index_identity (kh.index_fingerprint()). The
--   chunks of that build replace kh.chunks through kh.activate_build in the same transaction, after
--   kh.revision_make_published, so the owner trigger copies the labels, authority and group that are
--   published now. No index_document job is queued for a converted text any more.
--   Without a fitting build kh.rendition_ready queues build_index and answers awaiting_index;
--   kh.publish_revision raises P0K17 (index not ready) and the review service asks for the build with
--   kh.request_index_build in its own transaction.
-- * A rendition of origin enhanced is taken only when it is the document's active rendition (a metadata-only
--   revision after a promotion); the original must be the revision's in any case.
-- * kh.rendition_ready reads its publication checks from kh.publication_rule (0034).
-- * One lock order: the document's advisory lock first, then its row. kh.rendition_ready locked the row
--   first; kh.publish_revision now takes the advisory lock before kh.revision_for_decision locks the row.
-- * kh.revision_view shows the active rendition when it is of the revision's original, else the newest
--   native one, so a later result never replaces what an approver looks at. Both views add assessment
--   (not_assessed without a row; null for a text that is not converted), index_ready, and hold_reason and
--   candidate, which stay null until the enhancement phases fill them.
--
-- New: kh.queue_build (internal) queues one build_index job per rendition; kh.request_index_build
-- (kh_review) lets an approver of the revision ask for the build of the rendition they saw.

-- ---------------------------------------------------------------------------
-- Internal helpers.
-- ---------------------------------------------------------------------------

-- The build of a rendition that may become the document's index now: finished, of the document's current
-- group and of the present index identity. The active one first, then the newest.
CREATE FUNCTION kh.fitting_build(p_rendition uuid) RETURNS uuid
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT b.id
      FROM kh.index_builds b
      JOIN kh.documents d ON d.id = b.document_id
     WHERE b.rendition_id = p_rendition
       AND b.state IN ('ready', 'active', 'retired')
       AND b.audience = d.audience
       AND b.fingerprint = kh.index_fingerprint()
     ORDER BY (b.state = 'active') DESC, b.created_at DESC, b.id DESC
     LIMIT 1
$$;
REVOKE EXECUTE ON FUNCTION kh.fitting_build(uuid) FROM PUBLIC;

-- Queue build_index for one rendition unless a job for it is already waiting, running or retrying.
-- True when a job was queued.
CREATE FUNCTION kh.queue_build(p_document uuid, p_rendition uuid) RETURNS boolean
    LANGUAGE plpgsql VOLATILE
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM kh.index_jobs j
                WHERE j.kind = 'build_index' AND j.payload ->> 'rendition_id' = p_rendition::text
                  AND (j.state IN ('queued', 'running') OR (j.state = 'failed' AND j.attempts < 5))) THEN
        RETURN false;
    END IF;
    INSERT INTO kh.index_jobs (kind, payload)
    VALUES ('build_index', jsonb_build_object('document_id', p_document, 'rendition_id', p_rendition));
    RETURN true;
END $$;
REVOKE EXECUTE ON FUNCTION kh.queue_build(uuid, uuid) FROM PUBLIC;

-- The assessment word of a rendition (3.3): the outcome of the newest row of the newest quality version,
-- not_assessed without a row; null without a rendition.
CREATE FUNCTION kh.assessment_outcome(p_rendition uuid) RETURNS text
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT CASE WHEN p_rendition IS NULL THEN NULL
                ELSE coalesce((SELECT a.outcome FROM kh.assessments a WHERE a.rendition_id = p_rendition
                                ORDER BY a.quality_version DESC, a.created_at DESC, a.id DESC LIMIT 1),
                              'not_assessed') END
$$;
REVOKE EXECUTE ON FUNCTION kh.assessment_outcome(uuid) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- kh.rendition_ready, from 0028.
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
-- kh.publish_revision (five arguments), from 0028.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.publish_revision(p_rev uuid, p_digest text, p_authority text, p_rendition uuid,
                                    p_accept_degraded boolean) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    r      kh.document_revisions%ROWTYPE;
    pol    kh.policies%ROWTYPE;
    d      kh.documents%ROWTYPE;
    rn     kh.renditions%ROWTYPE;
    v_doc  uuid;
    v_auth text;
    v_build uuid;
    done   jsonb;
    v_processed boolean;
    v_accepted  boolean := false;
BEGIN
    -- the advisory lock first; kh.revision_for_decision then locks the row (3.7). An unknown revision takes
    -- no lock and is refused there.
    SELECT document_id INTO v_doc FROM kh.document_revisions WHERE id = p_rev;
    IF FOUND THEN
        PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_doc));
    END IF;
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
           AND (state = 'passed' OR (state = 'degraded' AND coalesce(p_accept_degraded, false)))
           AND quality #> '{metrics,text_integrity}' IS NOT NULL
           AND (origin <> 'enhanced' OR id = d.active_rendition);
        IF NOT FOUND THEN
            RAISE EXCEPTION 'the extraction is not usable' USING ERRCODE = 'P0K15';
        END IF;
        v_build := kh.fitting_build(rn.id);
        IF v_build IS NULL THEN
            RAISE EXCEPTION 'the index of this text is not ready' USING ERRCODE = 'P0K17';
        END IF;
        IF rn.state = 'degraded' THEN
            UPDATE kh.renditions SET accepted_by = substr(kh.caller_sub(), 3) WHERE id = rn.id;
            v_accepted := true;
        END IF;
    END IF;

    done := kh.revision_make_published(r.id, v_auth, kh.caller_sub());
    IF v_processed THEN
        UPDATE kh.renditions SET state = 'superseded'
         WHERE id = d.active_rendition AND id <> rn.id AND state IN ('passed', 'degraded');
        UPDATE kh.documents SET active_rendition = rn.id WHERE id = r.document_id;
        PERFORM kh.activate_build(r.document_id, r.id, v_build);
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
-- kh.request_index_build (kh_review): an approver of a pending revision asks for the index of the
-- rendition they saw, after kh.publish_revision answered P0K17. Same visibility as kh.revision_view; the
-- rendition must be a usable one of the revision's original. True when a job was queued, false when one
-- is already waiting; P0K13 when the person may not see the revision.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.request_index_build(p_rev uuid, p_rendition uuid) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    who  text := kh.caller_sub();
    r    kh.document_revisions%ROWTYPE;
    d    kh.documents%ROWTYPE;
    pol  kh.policies%ROWTYPE;
    rn   kh.renditions%ROWTYPE;
BEGIN
    SELECT * INTO r FROM kh.document_revisions WHERE id = p_rev;
    IF FOUND THEN
        SELECT * INTO d FROM kh.documents WHERE id = r.document_id;
        SELECT * INTO pol FROM kh.policies WHERE name = r.policy;
    END IF;
    IF r.id IS NULL OR d.id IS NULL OR pol.name IS NULL OR NOT kh.zone_allows(d.audience)
       OR who IS NULL OR who NOT LIKE 'u:%'
       OR NOT EXISTS (SELECT 1 FROM kh.approvers a
                       WHERE a.audience = pol.approver_group AND a.email = lower(substr(who, 3))) THEN
        RAISE EXCEPTION 'revision not found' USING ERRCODE = 'P0K13';
    END IF;
    IF r.state <> 'pending' OR d.state = 'withdrawn' OR NOT kh.is_processed_type(r.content_type) THEN
        RETURN false;
    END IF;
    SELECT * INTO rn FROM kh.renditions
     WHERE id = p_rendition AND document_id = d.id AND sha256 = r.sha256 AND state IN ('passed', 'degraded')
       AND (origin <> 'enhanced' OR id = d.active_rendition);
    IF NOT FOUND OR kh.fitting_build(rn.id) IS NOT NULL THEN
        RETURN false;
    END IF;
    RETURN kh.queue_build(d.id, rn.id);
END $$;
REVOKE EXECUTE ON FUNCTION kh.request_index_build(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.request_index_build(uuid, uuid) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.revision_view, from 0026.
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
               'candidate', NULL)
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
     WHERE r.id = p_rev
       AND kh.zone_allows(d.audience)
       AND kh.caller_sub() LIKE 'u:%'
       AND EXISTS (SELECT 1 FROM kh.approvers a
                    WHERE a.audience = p.approver_group AND a.email = lower(substr(kh.caller_sub(), 3)))
$$;

-- ---------------------------------------------------------------------------
-- kh.published_revision, from 0021. index_ready: the chunks of the published text are in the index.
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
                               FROM kh.renditions n WHERE n.id = d.active_rendition),
               'assessment', CASE WHEN kh.is_processed_type(r.content_type)
                                  THEN kh.assessment_outcome(d.active_rendition) END,
               'index_ready', EXISTS (SELECT 1 FROM kh.chunks c
                                       WHERE c.document_id = d.id AND c.revision_id = r.id
                                         AND c.rendition_id IS NOT DISTINCT FROM d.active_rendition),
               'hold_reason', NULL,
               'candidate', NULL)
      FROM kh.documents d
      JOIN kh.document_revisions r ON r.id = d.published_revision
     WHERE d.id = p_doc AND d.state = 'published' AND r.state = 'published' AND kh.can_read(d.audience)
$$;
