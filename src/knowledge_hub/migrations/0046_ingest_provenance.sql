-- 0046: the durable provenance of an ingestion job (plan 163, 3.8; review finding F26 of PR #164).
--
-- Under enhancement.mode: automatic only the ingestion of a new revision, and the retries of that very job,
-- may ask for an enhancement. Until now the worker told such a job apart by the keys its payload lacked,
-- which fails open for any new producer and for every job queued before this release. Now the job carries a
-- positive mark that no worker can write:
--
-- * kh.index_jobs.ingest_revision_id names the revision whose ingestion queued the job. Only migrator
--   definers set it: kh.submit_revision when it inserts a processed revision, and kh.queue_ingestion_retry.
--   kh_indexer keeps INSERT and UPDATE on every other column and none on this one, so a job it queues
--   (kh reprocess, kh processing rederive, reassess, reindex, backfill, a test) has no mark. A retry of a job
--   keeps its row and so its mark; a job whose worker crashed after publishing is claimed again with it.
-- * The column is added without a value: every job queued before this migration (0.13.1 and the builds
--   before this one) has no mark and never asks for an enhancement. The migration queues nothing and
--   requests nothing.
-- * kh.queue_ingestion_retry(revision, payload) (kh_indexer): queues a process_revision job for the revision
--   and marks it as its ingestion only while the revision is pending, its document is not withdrawn, its
--   type is processed and its original has no passed, degraded or superseded rendition (its first run ended
--   without a text), and only when that revision's ingestion was submitted after this migration: an earlier
--   job of it carries the mark (fix-9 E). A pending revision whose run failed under 0.13.1 has no such job,
--   so neither a historical job nor the upgrade nor a later retry submits its original to the model.
--   Otherwise the job is queued without the mark. kh reprocess calls it for a revision it does not mark as
--   a repeat. Returns the job id and whether it carries the mark.
--
-- * kh.enhancement_request (from 0037) holds the same rule for origin automatic (fix-9 F): the requester
--   must be 'job:<id>' of a running process_revision job that carries the mark of a revision of this very
--   document and original and does not repeat a stage (no start, profile or reprocess); otherwise the
--   answer is refused_not_ingestion and no row is written. kh_indexer loses INSERT on kh.enhancements:
--   every row enters through the definer (the worker updates rows, never adds one).
--
-- * kh.enhancements.away_after_contact (fix-9 J): the consecutive ends of runs with upstream contact because
--   the runtime went away; the worker uses an attempt at the third, so a run never resends the same pages
--   for ever. An end before any contact is not counted.
--
-- A column added to kh.index_jobs later must be granted to kh_indexer explicitly (column privileges).

ALTER TABLE kh.index_jobs ADD COLUMN ingest_revision_id uuid NULL;
CREATE INDEX index_jobs_ingest_revision_idx ON kh.index_jobs (ingest_revision_id)
    WHERE ingest_revision_id IS NOT NULL;

REVOKE INSERT, UPDATE ON kh.index_jobs FROM kh_indexer;
GRANT INSERT (kind, payload, state, attempts, last_error, created_at, run_after, claimed_at, lease_until)
    ON kh.index_jobs TO kh_indexer;
GRANT UPDATE (kind, payload, state, attempts, last_error, created_at, run_after, claimed_at, lease_until)
    ON kh.index_jobs TO kh_indexer;


CREATE FUNCTION kh.queue_ingestion_retry(p_rev uuid, p_payload jsonb) RETURNS jsonb
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_ingest boolean;
    v_id     bigint;
BEGIN
    IF p_rev IS NULL OR (p_payload IS NOT NULL AND jsonb_typeof(p_payload) <> 'object') THEN
        RAISE EXCEPTION 'invalid arguments' USING ERRCODE = '22023';
    END IF;
    SELECT EXISTS (
        SELECT 1 FROM kh.document_revisions r
          JOIN kh.documents d ON d.id = r.document_id
         WHERE r.id = p_rev AND r.state = 'pending' AND d.state <> 'withdrawn'
           AND kh.is_processed_type(r.content_type)
           -- proof of a submission after 0046: only the migrator definers write the mark
           AND EXISTS (SELECT 1 FROM kh.index_jobs j WHERE j.ingest_revision_id = p_rev)
           AND NOT EXISTS (SELECT 1 FROM kh.renditions rn
                            WHERE rn.document_id = r.document_id AND rn.sha256 = r.sha256
                              AND rn.state IN ('passed', 'degraded', 'superseded')))
      INTO v_ingest;
    INSERT INTO kh.index_jobs (kind, payload, ingest_revision_id)
    VALUES ('process_revision',
            coalesce(p_payload, '{}'::jsonb) - 'reprocess' || jsonb_build_object('revision_id', p_rev)
              || CASE WHEN v_ingest THEN '{}'::jsonb ELSE '{"reprocess": true}'::jsonb END,
            CASE WHEN v_ingest THEN p_rev END)
    RETURNING id INTO v_id;
    RETURN jsonb_build_object('job', v_id, 'ingestion', v_ingest);
END $$;
REVOKE EXECUTE ON FUNCTION kh.queue_ingestion_retry(uuid, jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.queue_ingestion_retry(uuid, jsonb) TO kh_indexer;


-- ---------------------------------------------------------------------------
-- kh.submit_revision, from 0026: the process_revision job of a processed revision carries its mark.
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
        INSERT INTO kh.index_jobs (kind, payload, ingest_revision_id)
        VALUES ('process_revision', jsonb_build_object('revision_id', v_rev_id), v_rev_id);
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


-- ---------------------------------------------------------------------------
-- kh.enhancement_request, from 0037: origin automatic needs the ingestion mark (fix-9 F).
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.enhancement_request(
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
    -- an automatic request comes from the running ingestion job of this very original, and only from it
    IF p_origin = 'automatic' AND NOT EXISTS (
        SELECT 1 FROM kh.index_jobs j
          JOIN kh.document_revisions r ON r.id = j.ingest_revision_id
         WHERE p_by ~ '^job:[0-9]{1,18}$' AND j.id = substr(p_by, 5)::bigint
           AND j.kind = 'process_revision' AND j.state = 'running'
           AND j.payload ->> 'revision_id' = r.id::text
           AND NOT (j.payload ? 'start') AND NOT (j.payload ? 'profile')
           AND coalesce(j.payload -> 'reprocess', 'false'::jsonb) <> 'true'::jsonb
           AND r.document_id = p_doc AND r.sha256 = p_sha256) THEN
        RETURN jsonb_build_object('result', 'refused_not_ingestion');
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

REVOKE INSERT ON kh.enhancements FROM kh_indexer;

ALTER TABLE kh.enhancements ADD COLUMN away_after_contact int NOT NULL DEFAULT 0
    CHECK (away_after_contact >= 0);
