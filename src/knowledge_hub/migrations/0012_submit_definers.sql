-- 0012: the kh_review grants and the submit-side definers (plan 109, 3.6 and 3.7):
-- kh.caller_policy, kh.submit_revision, kh.withdraw_source_documents, kh.revision_view,
-- kh.published_revision and kh.retire_pending. The role kh_review is created outside the
-- migrations (setup postgres step), like kh_app and kh_indexer.
--
-- SQLSTATEs: P0K10 the policy does not permit this write (missing policy, wrong caller, source,
-- scope, content type, operation or authority); P0K11 a document of another policy or an invalid
-- supersedes/derived_from target (missing, unreadable and other-group answer the same); P0K12 the
-- document was withdrawn and takes no new revision.

-- A draft document has no review date until a revision with one is published (plan 3.4).
ALTER TABLE kh.documents ALTER COLUMN review_by DROP NOT NULL;

-- ---------------------------------------------------------------------------
-- kh_review: read the governance tables, run its definers, write nothing.
-- ---------------------------------------------------------------------------

GRANT USAGE ON SCHEMA kh TO kh_review;

GRANT SELECT ON kh.authority, kh.policies, kh.approvers TO kh_review;
CREATE POLICY kh_review_select ON kh.authority FOR SELECT TO kh_review USING (true);
CREATE POLICY kh_review_select ON kh.policies FOR SELECT TO kh_review USING (true);
CREATE POLICY kh_review_select ON kh.approvers FOR SELECT TO kh_review USING (true);

-- The key's ingestion policy; set by the server from the key row (plan 3.6, "Policy of a key").
CREATE FUNCTION kh.caller_policy() RETURNS text
    LANGUAGE sql STABLE
    AS $$ SELECT nullif(current_setting('kh.policy', true), '') $$;
REVOKE EXECUTE ON FUNCTION kh.caller_policy() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.caller_policy() TO kh_app;

GRANT EXECUTE ON FUNCTION kh.caller_audiences(), kh.caller_sub(), kh.caller_type(), kh.caller_policy(),
    kh.can_read(text), kh.audit_put(text, text, text, jsonb) TO kh_review;

-- ---------------------------------------------------------------------------
-- Internal helpers (no grant: only the definers below, which run as kh_migrator, call them)
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.authority_rank(p_name text) RETURNS int
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$ SELECT rank FROM kh.authority WHERE name = p_name $$;
REVOKE EXECUTE ON FUNCTION kh.authority_rank(text) FROM PUBLIC;

CREATE FUNCTION kh.revision_digest(p_sha256 text, p_kind text, p_title text, p_labels text[],
                                   p_review_by date, p_supersedes text[], p_derived_from text[],
                                   p_authority text, p_base_revision uuid, p_policy text,
                                   p_document_id uuid) RETURNS text
    LANGUAGE sql IMMUTABLE
    SET search_path = kh, pg_temp
    AS $$ SELECT encode(sha256(convert_to(jsonb_build_object(
              'sha256', p_sha256, 'kind', p_kind, 'title', p_title, 'labels', p_labels,
              'review_by', p_review_by, 'supersedes', p_supersedes, 'derived_from', p_derived_from,
              'authority', p_authority, 'base_revision', p_base_revision, 'policy', p_policy,
              'document_id', p_document_id)::text, 'UTF8')), 'hex') $$;
REVOKE EXECUTE ON FUNCTION kh.revision_digest(text, text, text, text[], date, text[], text[], text, uuid,
    text, uuid) FROM PUBLIC;

-- Publishes a revision of a locked document (the part kh.publish_revision of 0013 shares):
-- the revision becomes published at p_authority, the previous published revision retired, other
-- pending revisions on the same base stale; the document takes the revision's metadata.
CREATE FUNCTION kh.revision_make_published(p_rev uuid, p_authority text, p_approver text) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    r          kh.document_revisions%ROWTYPE;
    prev       uuid;
    n_retired  int;
    n_stale    int;
BEGIN
    SELECT * INTO STRICT r FROM kh.document_revisions WHERE id = p_rev;
    SELECT published_revision INTO prev FROM kh.documents WHERE id = r.document_id;
    UPDATE kh.document_revisions
       SET state = 'retired', decided_at = now()
     WHERE document_id = r.document_id AND state = 'published' AND id <> p_rev;
    GET DIAGNOSTICS n_retired = ROW_COUNT;
    UPDATE kh.document_revisions
       SET state = 'stale', decided_at = now()
     WHERE document_id = r.document_id AND state = 'pending' AND id <> p_rev
       AND base_revision IS NOT DISTINCT FROM r.base_revision;
    GET DIAGNOSTICS n_stale = ROW_COUNT;
    UPDATE kh.document_revisions
       SET state = 'published', decided_by = p_approver, decided_at = now(),
           published_authority = p_authority
     WHERE id = p_rev;
    UPDATE kh.documents
       SET published_revision = p_rev, title = r.title, labels = r.labels, review_by = r.review_by,
           stale = coalesce(r.review_by < current_date, false), supersedes = r.supersedes,
           authority = p_authority, state = 'published', source_url = r.source_url,
           updated_at = now()
     WHERE id = r.document_id;
    -- supersede links take effect on publication, re-checked: same audience and policy, still published
    UPDATE kh.documents
       SET superseded_by = r.document_id
     WHERE id IN (SELECT substr(t, 5)::uuid FROM unnest(r.supersedes) AS t)
       AND superseded_by IS DISTINCT FROM r.document_id
       AND state = 'published'
       AND (audience, policy) = (SELECT audience, policy FROM kh.documents WHERE id = r.document_id);
    RETURN jsonb_build_object('previous', prev, 'retired', n_retired, 'stale', n_stale);
END $$;
REVOKE EXECUTE ON FUNCTION kh.revision_make_published(uuid, text, text) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- kh.submit_revision (kh_app): a hub key submits a revision under its own policy.
--
-- doc: {"source", "source_ref", "id"?}: "id" is used only when the document is new.
-- rev: {"policy", "blob_key", "sha256", "size", "content_type", "title", "labels", "review_by",
--       "supersedes", "derived_from", "authority", "source_revision", "source_url", "summary", "id"?}.
--       An empty "authority" keeps the published revision's requested authority (else the policy's).
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.submit_revision(doc jsonb, rev jsonb) RETURNS jsonb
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
REVOKE EXECUTE ON FUNCTION kh.submit_revision(jsonb, jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.submit_revision(jsonb, jsonb) TO kh_app;

-- ---------------------------------------------------------------------------
-- kh.withdraw_source_documents (kh_app): the key's policy withdraws its own documents.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.withdraw_source_documents(p_source text, p_refs text[]) RETURNS int
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    pol  kh.policies%ROWTYPE;
    d    record;
    n    int := 0;
BEGIN
    SELECT * INTO pol FROM kh.policies WHERE name = kh.caller_policy();
    IF NOT FOUND OR pol.kind <> 'document' OR kh.caller_sub() IS NULL
       OR kh.caller_type() IS DISTINCT FROM 'n8n_workflow'
       OR NOT kh.can_read(pol.audience) OR ('withdraw' = ANY (pol.operations)) IS NOT TRUE
       OR p_source IS NULL OR (p_source = ANY (pol.sources)) IS NOT TRUE THEN
        RAISE EXCEPTION 'no ingestion policy permits this write' USING ERRCODE = 'P0K10';
    END IF;
    IF pol.on_source_delete <> 'withdraw' THEN
        RAISE EXCEPTION 'this policy keeps documents whose source was deleted' USING ERRCODE = 'P0K10';
    END IF;
    FOR d IN
        SELECT id, source_ref FROM kh.documents
         WHERE audience = pol.audience AND source = p_source AND source_ref = ANY (p_refs)
           AND policy = pol.name AND state <> 'withdrawn'
           AND (cardinality(pol.scope) = 0
                OR EXISTS (SELECT 1 FROM unnest(pol.scope) p WHERE left(source_ref, length(p)) = p))
         ORDER BY id
           FOR UPDATE
    LOOP
        UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now(), updated_at = now() WHERE id = d.id;
        UPDATE kh.document_revisions SET state = 'retired', decided_at = now()
         WHERE document_id = d.id AND state IN ('published', 'pending');
        DELETE FROM kh.chunks WHERE document_id = d.id;
        PERFORM kh.audit_put('withdrawn', 'doc:' || d.id, pol.name,
                             jsonb_build_object('source', p_source, 'source_ref', d.source_ref));
        n := n + 1;
    END LOOP;
    RETURN n;
END $$;
REVOKE EXECUTE ON FUNCTION kh.withdraw_source_documents(text, text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.withdraw_source_documents(text, text[]) TO kh_app;

-- ---------------------------------------------------------------------------
-- kh.revision_view (kh_review): one revision for an approver of its policy's approver group.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.revision_view(p_rev uuid) RETURNS jsonb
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
               'max_authority', p.max_authority, 'approver_group', p.approver_group)
      FROM kh.document_revisions r
      JOIN kh.documents d ON d.id = r.document_id
      JOIN kh.policies p ON p.name = r.policy
     WHERE r.id = p_rev
       AND kh.caller_sub() LIKE 'u:%'
       AND EXISTS (SELECT 1 FROM kh.approvers a
                    WHERE a.audience = p.approver_group AND a.email = lower(substr(kh.caller_sub(), 3)))
$$;
REVOKE EXECUTE ON FUNCTION kh.revision_view(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.revision_view(uuid) TO kh_review;

-- ---------------------------------------------------------------------------
-- kh.published_revision (kh_app): the published revision of a readable, published document.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.published_revision(p_doc uuid) RETURNS jsonb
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
               'published_at', r.decided_at)
      FROM kh.documents d
      JOIN kh.document_revisions r ON r.id = d.published_revision
     WHERE d.id = p_doc AND d.state = 'published' AND r.state = 'published' AND kh.can_read(d.audience)
$$;
REVOKE EXECUTE ON FUNCTION kh.published_revision(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.published_revision(uuid) TO kh_app;

-- ---------------------------------------------------------------------------
-- kh.retire_pending (kh_migrator): a revoked key, or one whose policy vanished, leaves nothing pending.
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.retire_pending(p_sub text) RETURNS int
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    n int;
BEGIN
    UPDATE kh.document_revisions SET state = 'retired', decided_at = now()
     WHERE submitted_by_sub = p_sub AND state = 'pending';
    GET DIAGNOSTICS n = ROW_COUNT;
    IF n > 0 THEN
        PERFORM kh.audit_put('retired', p_sub, NULL, jsonb_build_object('pending', n));
    END IF;
    RETURN n;
END $$;
REVOKE EXECUTE ON FUNCTION kh.retire_pending(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.retire_pending(text) TO kh_migrator;
