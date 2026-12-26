-- 0028: the text check (plan 142, p2-old-extractions).
--
-- A processed revision publishes only with a rendition that carries the figures of the check for unreadable
-- text (quality.metrics.text_integrity). An extraction made before the check has none and cannot be approved
-- or published until it is reprocessed.
--
-- kh.publish_revision (five arguments): the rendition query also needs the figures, otherwise P0K15 as for
-- any unusable extraction (a page left open can send the id of an older passed rendition).
--
-- kh.rendition_ready: (a) a passed rendition without the figures publishes and activates nothing and audits
-- rendition_held with reason not_checked; (b) a passed rendition of the published content is activated also
-- while a newer pending revision of other content that the policy would publish on its own exists, so a
-- repaired published text does not stay inactive behind a pending update.
--
-- The version of the check is not compared here. A later, stricter GATE that must block older renditions
-- needs a migration that compares it.
--
-- Same signatures, SECURITY DEFINER and grants as 0023.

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
    v_restore uuid;
    v_restore_number int;
    v_reasons jsonb;
    v_op      text;
    v_cur     text;
    v_rule    text;
    v_held    text;
    v_pub_same boolean := false;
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

    -- passed, but an extraction without the figures of the text check (made before migration 0028, or by an
    -- old worker that finished a job after the migration) publishes and activates nothing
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
        -- the stored rule is re-checked against the CURRENT policy row (finding fix-1). The current rule is
        -- computed as kh.submit_revision computes it (0020: operation, publish / on_update, source, scope,
        -- content type, authority limits) and the stricter of the stored and current rule applies: the
        -- revision publishes on its own only when both say now or reduced.
        SELECT * INTO pol FROM kh.policies WHERE name = n.policy;
        IF pol.name IS NOT NULL THEN
            v_op := CASE WHEN n.base_revision IS NULL THEN 'create' ELSE 'update' END;
            IF v_op = 'update' THEN
                v_cur := CASE pol.on_update WHEN 'publish' THEN 'now' WHEN 'publish_reduced' THEN 'reduced'
                                            ELSE 'pending' END;
            ELSE
                v_cur := CASE pol.publish WHEN 'auto' THEN 'now' ELSE 'pending' END;
            END IF;
            v_rule := CASE WHEN 'pending' IN (n.publish_rule, v_cur) THEN 'pending'
                           WHEN 'reduced' IN (n.publish_rule, v_cur) THEN 'reduced'
                           ELSE 'now' END;
        END IF;
        IF pol.name IS NULL OR pol.kind <> 'document' OR pol.audience IS DISTINCT FROM d.audience
           OR NOT EXISTS (SELECT 1 FROM kh.groups g WHERE g.name = d.audience)
           OR (d.source = ANY (pol.sources)) IS NOT TRUE
           OR (cardinality(pol.scope) > 0
               AND NOT EXISTS (SELECT 1 FROM unnest(pol.scope) p WHERE left(d.source_ref, length(p)) = p))
           OR (n.content_type = ANY (pol.content_types)) IS NOT TRUE
           OR (v_op = ANY (pol.operations)) IS NOT TRUE
           OR v_rule NOT IN ('now', 'reduced')
           OR (kh.authority_rank(n.authority) <= kh.authority_rank(pol.max_authority)) IS NOT TRUE
           OR (kh.authority_rank(n.publish_authority) <= kh.authority_rank(pol.max_authority)) IS NOT TRUE
           OR (v_rule = 'reduced'
               AND (kh.authority_rank(n.publish_authority)
                    <= kh.authority_rank(pol.reduced_authority)) IS NOT TRUE) THEN
            v_held := 'policy_changed';
        -- a revision submitted by a hub key publishes on its own only while that key is live and still
        -- bound to the revision's policy (kh key set-policy moves a key to another policy). A workflow
        -- revision whose subject is not key:<id> matches no key and is held too (defence in depth: only
        -- hub keys make workflow callers today).
        ELSIF (n.submitted_by_sub LIKE 'key:%' OR n.submitted_by_type = 'n8n_workflow')
              AND NOT EXISTS (SELECT 1 FROM kh.api_keys k
                               WHERE 'key:' || k.id = n.submitted_by_sub AND k.revoked_at IS NULL
                                 AND (k.expires_at IS NULL OR k.expires_at > now())
                                 AND k.policy IS NOT DISTINCT FROM n.policy) THEN
            v_held := 'submitter_revoked';
        END IF;
        IF v_held IS NOT NULL THEN
            PERFORM kh.audit_put('rendition_held', 'doc:' || d.id, n.policy,
                jsonb_build_object('rendition', rn.id, 'revision', n.id, 'reason', v_held));
            RETURN jsonb_build_object('action', 'held');
        END IF;

        PERFORM kh.revision_make_published(n.id, n.publish_authority, NULL);
        UPDATE kh.renditions SET state = 'superseded'
         WHERE id = d.active_rendition AND id <> rn.id AND state IN ('passed', 'degraded');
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
             WHERE id = d.active_rendition AND state IN ('passed', 'degraded');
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
           AND (state = 'passed' OR (state = 'degraded' AND coalesce(p_accept_degraded, false)))
           AND quality #> '{metrics,text_integrity}' IS NOT NULL;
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
        UPDATE kh.renditions SET state = 'superseded'
         WHERE id = d.active_rendition AND id <> rn.id AND state IN ('passed', 'degraded');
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
