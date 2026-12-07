-- 0013: the publish-side definers (plan 109, 3.6 and 3.7): kh.publish_revision, kh.decide_revision and
-- kh.pending_for_reviewer, EXECUTE for kh_review only; the index_document job kind, queued for every
-- publication (here and, through the kh.submit_revision replaced below, for automatic publication).
--
-- SQLSTATEs of the review definers: P0K10 the authority is not permitted by the policy; P0K12 the proposal
-- no longer matches (already decided, stale, digest mismatch or a base other than the published revision);
-- P0K13 not found (no such revision, or the caller is not an approver of the policy's approver group:
-- both answer the same). In kh.submit_revision P0K12 keeps its 0012 meaning (the document was withdrawn).

ALTER TABLE kh.index_jobs DROP CONSTRAINT index_jobs_kind_check;
ALTER TABLE kh.index_jobs ADD CONSTRAINT index_jobs_kind_check
    CHECK (kind IN ('git_push', 'embed_record', 'dataset_refresh', 'index_document'));

-- ---------------------------------------------------------------------------
-- Internal helper (no grant): the pending revision p_rev, its document locked, for an approver of its
-- policy's approver group, bound to p_digest. Raises P0K13 / P0K12 as described above.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.revision_for_decision(p_rev uuid, p_digest text) RETURNS kh.document_revisions
    LANGUAGE plpgsql VOLATILE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    not_found constant text := 'revision not found';
    who   text := kh.caller_sub();
    doc   uuid;
    r     kh.document_revisions%ROWTYPE;
    pol   kh.policies%ROWTYPE;
BEGIN
    SELECT document_id INTO doc FROM kh.document_revisions WHERE id = p_rev;
    IF NOT FOUND THEN
        RAISE EXCEPTION '%', not_found USING ERRCODE = 'P0K13';
    END IF;
    PERFORM 1 FROM kh.documents WHERE id = doc FOR UPDATE;
    -- read again under the document lock: a concurrent decision has committed by now
    SELECT * INTO STRICT r FROM kh.document_revisions WHERE id = p_rev;
    SELECT * INTO pol FROM kh.policies WHERE name = r.policy;
    IF NOT FOUND OR who IS NULL OR who NOT LIKE 'u:%'
       OR NOT EXISTS (SELECT 1 FROM kh.approvers a
                       WHERE a.audience = pol.approver_group AND a.email = lower(substr(who, 3))) THEN
        RAISE EXCEPTION '%', not_found USING ERRCODE = 'P0K13';
    END IF;
    IF r.state IS DISTINCT FROM 'pending' THEN
        RAISE EXCEPTION 'the proposal was already decided or is stale' USING ERRCODE = 'P0K12';
    END IF;
    IF p_digest IS NULL OR p_digest IS DISTINCT FROM r.digest THEN
        RAISE EXCEPTION 'the proposal does not match its digest' USING ERRCODE = 'P0K12';
    END IF;
    RETURN r;
END $$;
REVOKE EXECUTE ON FUNCTION kh.revision_for_decision(uuid, text) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- kh.publish_revision (kh_review): an approver publishes a pending revision at an authority up to the
-- policy's maximum (empty: the requested authority). Only path to publication besides the policy's own
-- automatic rules in kh.submit_revision.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.publish_revision(p_rev uuid, p_digest text, p_authority text) RETURNS jsonb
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
    SELECT * INTO STRICT pol FROM kh.policies WHERE name = r.policy;
    SELECT * INTO STRICT d FROM kh.documents WHERE id = r.document_id;
    -- the document changed since this proposal: another revision was published, or it was withdrawn.
    -- (A revision is marked stale when the other one is published, kh.revision_make_published.)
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
REVOKE EXECUTE ON FUNCTION kh.publish_revision(uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.publish_revision(uuid, text, text) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.decide_revision (kh_review): an approver rejects a pending revision or asks for changes.
-- The note is stored on the revision, not in the audit event (detail never holds content).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.decide_revision(p_rev uuid, p_digest text, p_decision text, p_note text) RETURNS void
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    r kh.document_revisions%ROWTYPE;
BEGIN
    IF p_decision IS NULL OR p_decision NOT IN ('rejected', 'changes_requested') THEN
        RAISE EXCEPTION 'decision must be rejected or changes_requested' USING ERRCODE = '22023';
    END IF;
    r := kh.revision_for_decision(p_rev, p_digest);
    UPDATE kh.document_revisions
       SET state = p_decision, decided_by = kh.caller_sub(), decided_at = now(),
           decision_note = coalesce(p_note, '')
     WHERE id = r.id;
    PERFORM kh.audit_put(p_decision, 'doc:' || r.document_id, r.policy,
        jsonb_build_object('revision', r.id, 'number', r.number, 'submitter', r.submitted_by_sub,
                           'approver', kh.caller_sub()));
END $$;
REVOKE EXECUTE ON FUNCTION kh.decide_revision(uuid, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.decide_revision(uuid, text, text, text) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.pending_for_reviewer (kh_review): the pending revisions of the approver groups that list the caller.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.pending_for_reviewer() RETURNS SETOF jsonb
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT jsonb_build_object(
               'id', r.id, 'document_id', r.document_id, 'number', r.number, 'title', r.title,
               'authority', r.authority, 'policy', r.policy, 'approver_group', p.approver_group,
               'audience', d.audience, 'source', d.source, 'source_ref', d.source_ref,
               'document_state', d.state, 'base_revision', r.base_revision,
               'submitted_by_sub', r.submitted_by_sub, 'submitted_by_type', r.submitted_by_type,
               'summary', r.summary, 'created_at', r.created_at)
      FROM kh.document_revisions r
      JOIN kh.documents d ON d.id = r.document_id
      JOIN kh.policies p ON p.name = r.policy
     WHERE r.state = 'pending'
       AND kh.caller_sub() LIKE 'u:%'
       AND EXISTS (SELECT 1 FROM kh.approvers a
                    WHERE a.audience = p.approver_group AND a.email = lower(substr(kh.caller_sub(), 3)))
     ORDER BY r.created_at, r.id
$$;
REVOKE EXECUTE ON FUNCTION kh.pending_for_reviewer() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.pending_for_reviewer() TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.submit_revision, recreated from 0012: the `now` and `reduced` publications queue index_document.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.submit_revision(doc jsonb, rev jsonb) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    deny constant text := 'no ingestion policy permits this write';
    bad_link constant text := 'derived_from or supersedes is invalid';
    who       text := kh.caller_sub();
    pol       kh.policies%ROWTYPE;
    d         kh.documents%ROWTYPE;
    pub       kh.document_revisions%ROWTYPE;
    pend      kh.document_revisions%ROWTYPE;
    v_source  text := doc ->> 'source';
    v_ref     text := doc ->> 'source_ref';
    v_sha     text := rev ->> 'sha256';
    v_ctype   text := rev ->> 'content_type';
    v_title   text := rev ->> 'title';
    v_labels  text[];
    v_review  date := nullif(rev ->> 'review_by', '')::date;
    v_sup     text[];
    v_der     text[];
    v_auth    text := nullif(rev ->> 'authority', '');
    v_url     text := coalesce(rev ->> 'source_url', '');
    v_op      text;
    v_rule    text;
    v_pub_auth text;
    v_rev_id  uuid := coalesce(nullif(rev ->> 'id', '')::uuid, gen_random_uuid());
    v_number  int;
    v_digest  text;
    v_state   text;
    v_restore uuid;
    v_restore_number int;
    t         text;
    t_aud     text;
    t_pol     text;
BEGIN
    -- policy, caller and target audience
    SELECT * INTO pol FROM kh.policies WHERE name = rev ->> 'policy';
    IF NOT FOUND OR pol.kind <> 'document' OR who IS NULL
       OR kh.caller_type() IS DISTINCT FROM 'n8n_workflow'
       OR kh.caller_policy() IS DISTINCT FROM pol.name
       OR NOT kh.can_read(pol.audience) THEN
        RAISE EXCEPTION '%', deny USING ERRCODE = 'P0K10';
    END IF;
    -- source, scope, content type, authority
    IF v_source IS NULL OR v_ref IS NULL OR v_ref = '' OR (v_source = ANY (pol.sources)) IS NOT TRUE
       OR (cardinality(pol.scope) > 0
           AND NOT EXISTS (SELECT 1 FROM unnest(pol.scope) p WHERE left(v_ref, length(p)) = p))
       OR v_ctype IS NULL OR (v_ctype = ANY (pol.content_types)) IS NOT TRUE
       OR v_auth IS NOT NULL AND (kh.authority_rank(v_auth) IS NULL
                                  OR kh.authority_rank(v_auth) > kh.authority_rank(pol.max_authority)) THEN
        RAISE EXCEPTION '%', deny USING ERRCODE = 'P0K10';
    END IF;
    IF v_title IS NULL OR btrim(v_title) = '' OR v_sha IS NULL OR v_sha !~ '^[0-9a-f]{64}$'
       OR coalesce(rev ->> 'blob_key', '') = '' THEN
        RAISE EXCEPTION 'revision fields are invalid' USING ERRCODE = '22023';
    END IF;

    SELECT coalesce(array_agg(DISTINCT l ORDER BY l), '{}') INTO v_labels
      FROM (SELECT jsonb_array_elements_text(coalesce(rev -> 'labels', '[]')) AS l
            UNION SELECT unnest(pol.labels)) s;
    PERFORM kh.assert_labels_exist(v_labels);
    SELECT coalesce(array_agg(DISTINCT x ORDER BY x), '{}') INTO v_sup
      FROM jsonb_array_elements_text(coalesce(rev -> 'supersedes', '[]')) x;
    SELECT coalesce(array_agg(DISTINCT x ORDER BY x), '{}') INTO v_der
      FROM jsonb_array_elements_text(coalesce(rev -> 'derived_from', '[]')) x;

    -- the document, locked; created as a draft when new
    SELECT * INTO d FROM kh.documents
     WHERE audience = pol.audience AND source = v_source AND source_ref = v_ref FOR UPDATE;
    IF NOT FOUND THEN
        INSERT INTO kh.documents (id, doc_key, audience, title, body, labels, review_by, authority, tier,
                                  source, source_ref, policy, state, source_url)
        VALUES (coalesce(nullif(doc ->> 'id', '')::uuid, gen_random_uuid()), v_source || ':' || v_ref,
                pol.audience, v_title, '', v_labels, NULL, pol.authority,
                CASE pol.authority WHEN 'authoritative' THEN 'T0' ELSE 'T0a' END,
                v_source, v_ref, pol.name, 'draft', v_url)
        ON CONFLICT (audience, source, source_ref) DO NOTHING;
        SELECT * INTO STRICT d FROM kh.documents
         WHERE audience = pol.audience AND source = v_source AND source_ref = v_ref FOR UPDATE;
    END IF;
    IF d.policy IS DISTINCT FROM pol.name THEN        -- another policy's (or a legacy) document
        RAISE EXCEPTION 'document belongs to another policy' USING ERRCODE = 'P0K11';
    END IF;
    IF d.state = 'withdrawn' THEN
        RAISE EXCEPTION 'document was withdrawn' USING ERRCODE = 'P0K12';
    END IF;

    -- supersedes / derived_from: readable by the caller, in the document's group, (supersedes) same policy
    FOREACH t IN ARRAY v_sup || v_der LOOP
        t_aud := NULL;
        t_pol := NULL;
        IF t ~ '^(doc|rec):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
           AND t <> 'doc:' || d.id::text THEN
            IF left(t, 3) = 'doc' THEN
                SELECT audience, policy INTO t_aud, t_pol FROM kh.documents
                 WHERE id = substr(t, 5)::uuid AND state = 'published';
            ELSIF NOT (t = ANY (v_sup)) THEN           -- a record can be a source, never superseded
                SELECT audience INTO t_aud FROM kh.records WHERE id = substr(t, 5)::uuid;
            END IF;
        END IF;
        IF t_aud IS NULL OR t_aud <> pol.audience OR NOT kh.can_read(t_aud)
           OR (t = ANY (v_sup) AND t_pol IS DISTINCT FROM pol.name) THEN
            RAISE EXCEPTION '%', bad_link USING ERRCODE = 'P0K11';
        END IF;
    END LOOP;

    -- operation and publish rule
    IF d.published_revision IS NOT NULL THEN
        SELECT * INTO STRICT pub FROM kh.document_revisions WHERE id = d.published_revision;
        v_op := 'update';
        v_rule := CASE pol.on_update WHEN 'publish' THEN 'now' WHEN 'publish_reduced' THEN 'reduced'
                                     ELSE 'pending' END;
        v_auth := coalesce(v_auth, pub.authority, pol.authority);
    ELSE                                              -- nothing published yet: still a creation
        v_op := 'create';
        v_rule := CASE pol.publish WHEN 'auto' THEN 'now' ELSE 'pending' END;
        v_auth := coalesce(v_auth, pol.authority);
    END IF;
    IF (v_op = ANY (pol.operations)) IS NOT TRUE
       OR kh.authority_rank(v_auth) IS NULL                -- an inherited authority is held to the maximum too
       OR kh.authority_rank(v_auth) > kh.authority_rank(pol.max_authority) THEN
        RAISE EXCEPTION '%', deny USING ERRCODE = 'P0K10';
    END IF;

    -- unchanged: same content and metadata as the published revision, or as the newest pending one
    IF pub.id IS NOT NULL AND pub.sha256 = v_sha AND pub.content_type = v_ctype AND pub.title = v_title
       AND pub.labels = v_labels AND pub.review_by IS NOT DISTINCT FROM v_review
       AND pub.supersedes = v_sup AND pub.derived_from = v_der AND pub.authority = v_auth THEN
        RETURN jsonb_build_object('unchanged', true, 'document_id', d.id, 'revision_id', pub.id,
                                  'number', pub.number, 'state', pub.state);
    END IF;
    SELECT * INTO pend FROM kh.document_revisions
     WHERE document_id = d.id AND state = 'pending' AND base_revision IS NOT DISTINCT FROM pub.id
     ORDER BY number DESC LIMIT 1;
    IF FOUND AND pend.sha256 = v_sha AND pend.content_type = v_ctype AND pend.title = v_title
       AND pend.labels = v_labels AND pend.review_by IS NOT DISTINCT FROM v_review
       AND pend.supersedes = v_sup AND pend.derived_from = v_der AND pend.authority = v_auth THEN
        RETURN jsonb_build_object('unchanged', true, 'document_id', d.id, 'revision_id', pend.id,
                                  'number', pend.number, 'state', pend.state);
    END IF;

    -- the revision
    SELECT coalesce(max(number), 0) + 1 INTO v_number FROM kh.document_revisions WHERE document_id = d.id;
    v_digest := kh.revision_digest(v_sha, pol.kind, v_title, v_labels, v_review, v_sup, v_der, v_auth,
                                   pub.id, pol.name, d.id);
    INSERT INTO kh.document_revisions (id, document_id, number, blob_key, sha256, size, content_type, title,
        labels, review_by, supersedes, derived_from, authority, base_revision, source_revision, source_url,
        policy, digest, submitted_by_sub, submitted_by_type, summary, state)
    VALUES (v_rev_id, d.id, v_number, rev ->> 'blob_key', v_sha, (rev ->> 'size')::int, v_ctype, v_title,
        v_labels, v_review, v_sup, v_der, v_auth, pub.id, coalesce(rev ->> 'source_revision', ''), v_url,
        pol.name, v_digest, who, kh.caller_type(), coalesce(rev ->> 'summary', ''), 'pending');
    PERFORM kh.audit_put('submitted', 'doc:' || d.id, pol.name,
        jsonb_build_object('revision', v_rev_id, 'number', v_number, 'operation', v_op, 'rule', v_rule));

    v_state := 'pending';
    IF v_rule = 'now' OR (v_rule = 'reduced'
                          AND kh.authority_rank(v_auth) <= kh.authority_rank(pol.reduced_authority)) THEN
        v_pub_auth := v_auth;
    ELSIF v_rule = 'reduced' THEN
        v_pub_auth := pol.reduced_authority;
    END IF;
    IF v_pub_auth IS NOT NULL THEN
        PERFORM kh.revision_make_published(v_rev_id, v_pub_auth, NULL);
        INSERT INTO kh.index_jobs (kind, payload)
        VALUES ('index_document', jsonb_build_object('revision_id', v_rev_id));
        v_state := 'published';
        PERFORM kh.audit_put('published', 'doc:' || d.id, pol.name,
            jsonb_build_object('revision', v_rev_id, 'number', v_number, 'authority', v_pub_auth,
                               'submitter', who, 'approver', NULL));
        IF v_pub_auth <> v_auth THEN
            -- a pending revision with the same content restores the requested authority
            v_restore := gen_random_uuid();
            v_restore_number := v_number + 1;
            INSERT INTO kh.document_revisions (id, document_id, number, blob_key, sha256, size, content_type,
                title, labels, review_by, supersedes, derived_from, authority, base_revision, source_revision,
                source_url, policy, digest, submitted_by_sub, submitted_by_type, summary, state)
            VALUES (v_restore, d.id, v_restore_number, rev ->> 'blob_key', v_sha, (rev ->> 'size')::int,
                v_ctype, v_title, v_labels, v_review, v_sup, v_der, v_auth, v_rev_id,
                coalesce(rev ->> 'source_revision', ''), v_url, pol.name,
                kh.revision_digest(v_sha, pol.kind, v_title, v_labels, v_review, v_sup, v_der, v_auth,
                                   v_rev_id, pol.name, d.id),
                who, kh.caller_type(), 'restores authority ' || v_auth, 'pending');
            PERFORM kh.audit_put('submitted', 'doc:' || d.id, pol.name,
                jsonb_build_object('revision', v_restore, 'number', v_restore_number, 'operation', 'update',
                                   'rule', 'pending', 'restores', v_auth));
        END IF;
    END IF;

    RETURN jsonb_build_object('unchanged', false, 'document_id', d.id, 'revision_id', v_rev_id,
                              'number', v_number, 'state', v_state, 'restore_revision_id', v_restore);
EXCEPTION WHEN unique_violation THEN
    -- a caller-chosen document or revision id that already exists (anywhere) answers like a refusal
    RAISE EXCEPTION '%', deny USING ERRCODE = 'P0K10';
END $$;
