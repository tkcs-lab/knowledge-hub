-- 0026: the database zone backstop and the move tombstones of documents (plan 128, 3.3, 3.4).
--
-- kh.groups.local_only marks a group whose knowledge is served only to a process in the local trust zone.
-- kh.zone_audiences narrows a caller's audience list to the served groups; kh.zone_allows tells whether
-- the current session (GUC kh.zone, a missing value counts as public) may see a group. The review
-- definers check the document's audience too, and kh.bi_group() hides a local-only group from BI logins.
-- kh.document_moves records that a document was moved into a local-only group, so that the old policy's
-- next sync does not recreate it (kh.submit_revision answers P0K12 "document was moved").

ALTER TABLE kh.groups ADD COLUMN local_only boolean NOT NULL DEFAULT false;

CREATE FUNCTION kh.zone_audiences(p_audiences text, p_zone text) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT coalesce(string_agg(g.name, ',' ORDER BY g.name), '')
            FROM kh.groups g
           WHERE g.name = ANY (coalesce(string_to_array(nullif(p_audiences, ''), ','), '{}'::text[]))
             AND (NOT g.local_only OR p_zone = 'local') $$;

CREATE FUNCTION kh.zone_allows(p_audience text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT EXISTS (SELECT 1 FROM kh.groups g
                          WHERE g.name = p_audience
                            AND (NOT g.local_only OR current_setting('kh.zone', true) = 'local')) $$;

REVOKE EXECUTE ON FUNCTION kh.zone_audiences(text, text) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION kh.zone_allows(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.zone_audiences(text, text) TO kh_app, kh_review;
GRANT EXECUTE ON FUNCTION kh.zone_allows(text) TO kh_app, kh_review;

-- ---------------------------------------------------------------------------
-- kh.pending_for_reviewer, from 0013, with the zone check on the document's audience.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.pending_for_reviewer() RETURNS SETOF jsonb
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
       AND kh.zone_allows(d.audience)
       AND kh.caller_sub() LIKE 'u:%'
       AND EXISTS (SELECT 1 FROM kh.approvers a
                    WHERE a.audience = p.approver_group AND a.email = lower(substr(kh.caller_sub(), 3)))
     ORDER BY r.created_at, r.id
$$;

-- ---------------------------------------------------------------------------
-- kh.revision_view, from 0021, with the zone check.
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
       AND kh.zone_allows(d.audience)
       AND kh.caller_sub() LIKE 'u:%'
       AND EXISTS (SELECT 1 FROM kh.approvers a
                    WHERE a.audience = p.approver_group AND a.email = lower(substr(kh.caller_sub(), 3)))
$$;

-- ---------------------------------------------------------------------------
-- kh.revision_for_decision, from 0013, with the zone check (not found when the zone does not serve it).
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.revision_for_decision(p_rev uuid, p_digest text) RETURNS kh.document_revisions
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
    IF NOT kh.zone_allows((SELECT audience FROM kh.documents WHERE id = doc)) THEN
        RAISE EXCEPTION '%', not_found USING ERRCODE = 'P0K13';
    END IF;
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


-- ---------------------------------------------------------------------------
-- kh.bi_group: a local-only group has no BI login that reads anything.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.bi_group() RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT b.audience FROM kh.bi_roles b JOIN kh.groups g ON g.name = b.audience
           WHERE b.role_name = session_user AND NOT g.local_only $$;

-- ---------------------------------------------------------------------------
-- kh.document_moves: documents moved into a local-only group, like kh.record_moves.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.document_moves (
    audience   text NOT NULL,
    source     text NOT NULL,
    source_ref text NOT NULL,
    moved_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (audience, source, source_ref)
);
ALTER TABLE kh.document_moves ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.document_moves FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.document_moves FOR ALL TO kh_migrator USING (true) WITH CHECK (true);

-- ---------------------------------------------------------------------------
-- kh.move_document, from 0016: the tombstone, the retired pending revisions and the declassify audit flag.
-- ---------------------------------------------------------------------------

-- The caller (kh move) reads kh.yaml as well as kh.groups, so it says whether the target is local-only
-- (p_to_local) and whether the move declassifies (p_declassify); the function adds what kh.groups says.
CREATE FUNCTION kh.move_document(p_doc uuid, p_from text, p_to text, p_to_local boolean, p_declassify boolean)
    RETURNS text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    d kh.documents%ROWTYPE;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext('doc:' || p_doc::text));
    SELECT * INTO d FROM kh.documents WHERE id = p_doc FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF d.state = 'withdrawn' THEN
        RAISE EXCEPTION 'document was withdrawn' USING ERRCODE = 'P0K12';
    END IF;
    IF p_from = p_to OR d.audience <> p_from THEN
        RAISE EXCEPTION 'document is not in from_group' USING ERRCODE = 'P0K09';
    END IF;
    IF d.superseded_by IS NOT NULL OR cardinality(coalesce(d.supersedes, '{}')) > 0
       OR EXISTS (SELECT 1 FROM kh.documents WHERE superseded_by = p_doc)
       OR EXISTS (SELECT 1 FROM kh.records WHERE replaced_by = 'doc:' || p_doc::text) THEN
        RAISE EXCEPTION 'the document is linked to another item' USING ERRCODE = 'P0K0A';
    END IF;
    UPDATE kh.documents SET audience = p_to, updated_at = now() WHERE id = p_doc;
    UPDATE kh.chunks SET audience = p_to WHERE document_id = p_doc;
    IF d.published_revision IS NOT NULL THEN
        INSERT INTO kh.index_jobs (kind, payload)
        VALUES ('index_document', jsonb_build_object('revision_id', d.published_revision));
    END IF;
    IF p_to_local OR EXISTS (SELECT 1 FROM kh.groups WHERE name = p_to AND local_only) THEN
        INSERT INTO kh.document_moves (audience, source, source_ref) VALUES (p_from, d.source, d.source_ref)
        ON CONFLICT (audience, source, source_ref) DO UPDATE SET moved_at = now();
        UPDATE kh.document_revisions SET state = 'retired' WHERE document_id = p_doc AND state = 'pending';
    ELSE
        DELETE FROM kh.document_moves WHERE audience = p_to AND source = d.source AND source_ref = d.source_ref;
    END IF;
    PERFORM kh.audit_put('moved', 'doc:' || p_doc, d.policy,
                         jsonb_build_object('from', p_from, 'to', p_to)
                         || CASE WHEN p_declassify
                                      OR EXISTS (SELECT 1 FROM kh.groups WHERE name = p_from AND local_only)
                                 THEN jsonb_build_object('declassify', true) ELSE '{}'::jsonb END);
    RETURN p_from;
END $$;

REVOKE EXECUTE ON FUNCTION kh.move_document(uuid, text, text, boolean, boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.move_document(uuid, text, text, boolean, boolean) TO kh_migrator;

-- The three-argument form of 0016 stays for the previous release and reads kh.groups only.
CREATE OR REPLACE FUNCTION kh.move_document(p_doc uuid, p_from text, p_to text) RETURNS text
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT kh.move_document(p_doc, p_from, p_to, false, false) $$;


-- ---------------------------------------------------------------------------
-- kh.submit_revision, from 0020: a tombstone of the policy's group refuses to recreate a moved document.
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
        -- moved into a local-only group: the old policy's feed may not recreate it (plan 128, 3.4)
        IF EXISTS (SELECT 1 FROM kh.document_moves
                    WHERE audience = pol.audience AND source = v_source AND source_ref = v_ref) THEN
            RAISE EXCEPTION 'document was moved' USING ERRCODE = 'P0K12';
        END IF;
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

