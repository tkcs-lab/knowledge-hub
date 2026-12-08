-- 0020: the processing gate in kh.submit_revision and the content type in the revision digest (plan 111, 3.3, 3.4).
--
-- kh.revision_digest takes the content type right after the content hash. It is a new 12-argument
-- function, not a CREATE OR REPLACE (which would add an overload); the only callers are
-- kh.submit_revision (the revision and its restore revision), recreated below, and then the
-- 11-argument function is dropped. Stored digests of existing revisions are compared as stored.
--
-- kh.submit_revision, for a processed content type (kh.is_processed_type): requires a single-use upload
-- of the caller's key, policy, group, hash, size and type (else P0K11 'unknown upload'), takes its blob,
-- stores the policy decision in publish_rule and publish_authority, leaves the revision pending, queues
-- a process_revision job and answers "processing": true. The upload is consumed only when a revision is
-- inserted, never for 'unchanged'. A native type that names an upload gets P0K11 'unknown upload'.

CREATE FUNCTION kh.revision_digest(p_sha256 text, p_content_type text, p_kind text, p_title text,
                                   p_labels text[], p_review_by date, p_supersedes text[],
                                   p_derived_from text[], p_authority text, p_base_revision uuid,
                                   p_policy text, p_document_id uuid) RETURNS text
    LANGUAGE sql IMMUTABLE
    SET search_path = kh, pg_temp
    AS $$ SELECT encode(sha256(convert_to(jsonb_build_object(
              'sha256', p_sha256, 'content_type', p_content_type, 'kind', p_kind, 'title', p_title,
              'labels', p_labels, 'review_by', p_review_by, 'supersedes', p_supersedes,
              'derived_from', p_derived_from, 'authority', p_authority, 'base_revision', p_base_revision,
              'policy', p_policy, 'document_id', p_document_id)::text, 'UTF8')), 'hex') $$;
REVOKE EXECUTE ON FUNCTION kh.revision_digest(text, text, text, text, text[], date, text[], text[], text, uuid,
    text, uuid) FROM PUBLIC;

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
    v_processed boolean;
    v_upload  kh.uploads%ROWTYPE;
    v_blob    text := rev ->> 'blob_key';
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
    IF v_title IS NULL OR btrim(v_title) = '' OR v_sha IS NULL OR v_sha !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'revision fields are invalid' USING ERRCODE = '22023';
    END IF;
    -- a processed type (plan 111, 3.4) takes its blob from a single-use upload of the caller's key;
    -- a native type never names one. The upload is consumed only when a revision is inserted.
    v_processed := kh.is_processed_type(v_ctype);
    IF v_processed THEN
        IF coalesce(rev ->> 'upload', '') !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN
            RAISE EXCEPTION 'unknown upload' USING ERRCODE = 'P0K11';
        END IF;
        SELECT * INTO v_upload FROM kh.uploads
         WHERE id = (rev ->> 'upload')::uuid AND key_sub = who AND policy = pol.name
           AND audience = pol.audience AND consumed_at IS NULL AND expires_at > now()
           AND sha256 = v_sha AND size = (rev ->> 'size')::bigint AND content_type = v_ctype
           FOR UPDATE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'unknown upload' USING ERRCODE = 'P0K11';
        END IF;
        v_blob := v_upload.blob_key;
    ELSIF coalesce(rev ->> 'upload', '') <> '' THEN
        RAISE EXCEPTION 'unknown upload' USING ERRCODE = 'P0K11';
    END IF;
    IF coalesce(v_blob, '') = '' THEN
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
        INSERT INTO kh.documents (id, doc_key, audience, title, labels, review_by, authority,
                                  source, source_ref, policy, state, source_url)
        VALUES (coalesce(nullif(doc ->> 'id', '')::uuid, gen_random_uuid()), length(v_source)::text || ':' || v_source || ':' || v_ref,
                pol.audience, v_title, v_labels, NULL, pol.authority,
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
    v_digest := kh.revision_digest(v_sha, v_ctype, pol.kind, v_title, v_labels, v_review, v_sup, v_der, v_auth,
                                   pub.id, pol.name, d.id);
    -- the policy decision; a processed revision stores it and stays pending until its rendition is ready
    IF v_rule = 'now' OR (v_rule = 'reduced'
                          AND kh.authority_rank(v_auth) <= kh.authority_rank(pol.reduced_authority)) THEN
        v_pub_auth := v_auth;
    ELSIF v_rule = 'reduced' THEN
        v_pub_auth := pol.reduced_authority;
    END IF;
    INSERT INTO kh.document_revisions (id, document_id, number, blob_key, sha256, size, content_type, title,
        labels, review_by, supersedes, derived_from, authority, base_revision, source_revision, source_url,
        policy, digest, submitted_by_sub, submitted_by_type, summary, state, publish_rule, publish_authority)
    VALUES (v_rev_id, d.id, v_number, v_blob, v_sha, (rev ->> 'size')::int, v_ctype, v_title,
        v_labels, v_review, v_sup, v_der, v_auth, pub.id, coalesce(rev ->> 'source_revision', ''), v_url,
        pol.name, v_digest, who, kh.caller_type(), coalesce(rev ->> 'summary', ''), 'pending',
        CASE WHEN v_processed THEN v_rule ELSE 'none' END,
        CASE WHEN v_processed THEN v_pub_auth END);
    PERFORM kh.audit_put('submitted', 'doc:' || d.id, pol.name,
        jsonb_build_object('revision', v_rev_id, 'number', v_number, 'operation', v_op, 'rule', v_rule));

    v_state := 'pending';
    IF v_processed THEN
        UPDATE kh.uploads SET consumed_at = now(), revision_id = v_rev_id WHERE id = v_upload.id;
        INSERT INTO kh.index_jobs (kind, payload)
        VALUES ('process_revision', jsonb_build_object('revision_id', v_rev_id));
        RETURN jsonb_build_object('unchanged', false, 'document_id', d.id, 'revision_id', v_rev_id,
                                  'number', v_number, 'state', 'pending', 'restore_revision_id', NULL,
                                  'processing', true);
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
            VALUES (v_restore, d.id, v_restore_number, v_blob, v_sha, (rev ->> 'size')::int,
                v_ctype, v_title, v_labels, v_review, v_sup, v_der, v_auth, v_rev_id,
                coalesce(rev ->> 'source_revision', ''), v_url, pol.name,
                kh.revision_digest(v_sha, v_ctype, pol.kind, v_title, v_labels, v_review, v_sup, v_der, v_auth,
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

DROP FUNCTION kh.revision_digest(text, text, text, text[], date, text[], text[], text, uuid, text, uuid);
