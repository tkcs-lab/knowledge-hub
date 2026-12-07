-- 0017: the cut-over reset and the removal of the Git path (plan 109, 3.4 "Dropped in p21" and 3.12).
-- Deletes the pilot documents (source 'legacy', set by 0011) and the records that are not dataset mirror rows,
-- with their chunks, the record tombstones, the git_push jobs and the jobs that name a deleted row; clears the
-- pointers to deleted ids; writes one audit event; then drops the Git columns, tables and tier.
-- Dataset tables, mirror records and kh.usage_events are untouched. Note: replaced_by is NOT NULL here, so
-- "no pointer" is the empty string, as everywhere else.

CREATE TEMP TABLE reset_doc_ids ON COMMIT DROP AS
    SELECT id FROM kh.documents WHERE source = 'legacy' OR source IS NULL;  -- NULL: a Git row written after 0011
CREATE TEMP TABLE reset_rec_ids ON COMMIT DROP AS
    SELECT id FROM kh.records WHERE dataset_row = '';

DELETE FROM kh.chunks WHERE document_id IN (SELECT id FROM reset_doc_ids)
                         OR record_id IN (SELECT id FROM reset_rec_ids);
UPDATE kh.documents SET superseded_by = NULL WHERE superseded_by IN (SELECT id FROM reset_doc_ids);
DELETE FROM kh.documents WHERE id IN (SELECT id FROM reset_doc_ids);
DELETE FROM kh.records WHERE id IN (SELECT id FROM reset_rec_ids);
DELETE FROM kh.record_moves;

UPDATE kh.records SET replaced_by = ''
 WHERE replaced_by LIKE 'rec:%' AND substr(replaced_by, 5) IN (SELECT id::text FROM reset_rec_ids)
    OR replaced_by LIKE 'doc:%' AND substr(replaced_by, 5) IN (SELECT id::text FROM reset_doc_ids);

DELETE FROM kh.index_jobs
 WHERE kind = 'git_push'
    OR payload ->> 'id' IN (SELECT id::text FROM reset_doc_ids UNION ALL SELECT id::text FROM reset_rec_ids);

INSERT INTO kh.audit_events (action, target, detail)
VALUES ('retired', 'reset-0017',
        jsonb_build_object('documents', (SELECT count(*) FROM reset_doc_ids),
                           'records', (SELECT count(*) FROM reset_rec_ids)));

-- ---------------------------------------------------------------------------
-- Drops
-- ---------------------------------------------------------------------------

DROP TRIGGER tier_authority_sync ON kh.documents;
DROP FUNCTION kh.tier_authority_sync();
DROP TRIGGER owner_propagate_to_chunks ON kh.documents;

ALTER TABLE kh.documents
    DROP COLUMN repo,
    DROP COLUMN path,
    DROP COLUMN body,
    DROP COLUMN commit_sha,
    DROP COLUMN blob_sha,
    DROP COLUMN tier,
    ALTER COLUMN state DROP DEFAULT,
    ALTER COLUMN source SET NOT NULL,
    ALTER COLUMN source_ref SET NOT NULL,
    ALTER COLUMN policy SET NOT NULL,
    ADD CONSTRAINT documents_audience_doc_key UNIQUE (audience, doc_key);
ALTER TABLE kh.chunks DROP COLUMN tier;
ALTER TABLE kh.groups DROP COLUMN repo;
DROP TABLE kh.repo_state;
DROP TABLE kh.index_alerts;

ALTER TABLE kh.index_jobs DROP COLUMN repo;
ALTER TABLE kh.index_jobs DROP CONSTRAINT index_jobs_kind_check;
ALTER TABLE kh.index_jobs ADD CONSTRAINT index_jobs_kind_check
    CHECK (kind IN ('embed_record', 'dataset_refresh', 'index_document'));

ALTER TABLE kh.records
    ADD CONSTRAINT records_policy_dataset CHECK ((policy = '') = (dataset_row <> ''));

-- Chunk triggers without tier (the version in force is 0009's).
CREATE OR REPLACE FUNCTION kh.chunks_inherit_owner() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    IF NEW.document_id IS NOT NULL THEN
        SELECT 'doc:' || d.id, d.authority, d.audience, d.labels, d.stale, d.indexed_at
          INTO NEW.owner_key, NEW.authority, NEW.audience, NEW.labels, NEW.stale, NEW.owner_created_at
          FROM kh.documents d WHERE d.id = NEW.document_id;
    ELSIF NEW.record_id IS NOT NULL THEN
        SELECT 'rec:' || r.id, r.authority, r.audience, r.labels, false, r.ingested_at
          INTO NEW.owner_key, NEW.authority, NEW.audience, NEW.labels, NEW.stale, NEW.owner_created_at
          FROM kh.records r WHERE r.id = NEW.record_id;
    END IF;
    -- No owner row: the supplied values stay and the FK or CHECK rejects the chunk.
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION kh.owner_propagate_to_chunks() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    UPDATE kh.chunks
       SET audience = NEW.audience, labels = NEW.labels, stale = NEW.stale, authority = NEW.authority
     WHERE document_id = NEW.id;
    RETURN NULL;
END $$;

CREATE TRIGGER owner_propagate_to_chunks AFTER UPDATE OF audience, labels, stale, authority ON kh.documents
    FOR EACH ROW EXECUTE FUNCTION kh.owner_propagate_to_chunks();

-- ---------------------------------------------------------------------------
-- kh.submit_revision, recreated from 0013 without the dropped body and tier columns.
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
