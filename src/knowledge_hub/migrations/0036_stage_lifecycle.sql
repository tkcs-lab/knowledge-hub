-- 0036: move, withdrawal and purge learn the stage tables (plan 163, 3.3, 3.7 and 3.12).
--
-- kh.move_document (five arguments, 0026), kh.withdraw_source_documents (0012),
-- kh.admin_withdraw_documents (0030), kh.admin_purge_documents (0031) and kh.documents_purge (0016),
-- copied from their newest definition and changed only as follows:
--
-- * One lock order: each takes the document's advisory lock, per document in the order of ids, before it
--   locks the row, and reads the row's conditions again under that lock.
-- * A move and a withdrawal delete every build of the document, the active one included; its staged rows
--   and candidate grants go with it (cascade). They cancel the document's open enhancements; a running one
--   keeps its lease until it ends, so a purge waits for it. A withdrawal also deletes the document's waiting
--   build_index jobs. A move queues build_index for the active rendition (index_document, as before, for a
--   published text that was never converted); the moved chunks stay, relabelled, until that build is active.
-- * The administrator's purge deletes the document's enhancements, its waiting build_index jobs and its
--   verifications, clears the evidence, reason and content hashes of its promotions (the history of what
--   was decided stays), deletes its renditions (their assessments, builds, staged rows and grants go with
--   them) and then its recognitions, and only then queues the derived/<id>/ prefix. It refuses with P0K16
--   while a conversion or an enhancement of the document holds a lease.
-- * The retention purge deletes the waiting jobs of the document (build_index too) before the row, whose
--   cascade removes the stage rows; a document whose conversion or enhancement holds a lease is left for
--   the next run (one busy document must not stop kh daily for every other one).
--
-- kh.append_only_guard (0033) lets a purge do this: a verification may be deleted, and the evidence,
-- reason, sha256 and derivation_id of a promotion cleared, once its document is purged.
--
-- New internal helpers (no role may execute them): kh.drop_document_builds and kh.document_leased.

-- ---------------------------------------------------------------------------
-- Internal helpers.
-- ---------------------------------------------------------------------------

-- Delete every build of a document (staged rows and grants go with them), cancel its open enhancements and,
-- with p_jobs, delete its waiting build_index jobs. The caller holds the document's locks.
CREATE FUNCTION kh.drop_document_builds(p_doc uuid, p_reason text, p_jobs boolean) RETURNS void
    LANGUAGE plpgsql VOLATILE
    SET search_path = kh, pg_temp
    AS $$
BEGIN
    DELETE FROM kh.index_builds WHERE document_id = p_doc;
    -- a running enhancement keeps its lease (lease_until, lease_token) until it ends: a purge waits for it
    UPDATE kh.enhancements SET state = 'cancelled', reason = p_reason, updated_at = now()
     WHERE document_id = p_doc AND state IN ('not_queued', 'queued', 'running', 'waiting_runtime');
    IF p_jobs THEN
        DELETE FROM kh.index_jobs
         WHERE kind = 'build_index' AND state IN ('queued', 'failed')
           AND payload ->> 'document_id' = p_doc::text;
    END IF;
END $$;
REVOKE EXECUTE ON FUNCTION kh.drop_document_builds(uuid, text, boolean) FROM PUBLIC;

-- 'converting' while a process_revision job of one of the document's revisions holds a live lease,
-- 'enhancing' while one of its enhancements does, else null.
CREATE FUNCTION kh.document_leased(p_doc uuid) RETURNS text
    LANGUAGE sql STABLE
    SET search_path = kh, pg_temp
    AS $$
    SELECT CASE
        WHEN EXISTS (SELECT 1 FROM kh.index_jobs j
                      WHERE j.kind = 'process_revision' AND j.state = 'running' AND j.lease_until > now()
                        AND j.payload ->> 'revision_id' IN (SELECT id::text FROM kh.document_revisions
                                                             WHERE document_id = p_doc))
            THEN 'converting'
        WHEN EXISTS (SELECT 1 FROM kh.enhancements e
                      WHERE e.document_id = p_doc AND e.lease_until > now())
            THEN 'enhancing'
    END
$$;
REVOKE EXECUTE ON FUNCTION kh.document_leased(uuid) FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- Promotions and verifications: append-only, except what a purge removes.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.append_only_guard() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_purged boolean;
BEGIN
    SELECT purged_at IS NOT NULL INTO v_purged FROM kh.documents WHERE id = OLD.document_id;
    IF TG_OP = 'UPDATE' THEN
        -- a purge clears the content of a promotion: evidence, reason and the hashes, nothing else
        -- (nested: the fields of a promotion are read only for a promotion)
        IF TG_TABLE_NAME = 'promotions' AND v_purged THEN
            IF NEW.evidence = '{}'::jsonb AND NEW.reason IS NULL AND NEW.sha256 IS NULL
               AND NEW.derivation_id IS NULL
               AND (NEW.id, NEW.document_id, NEW.action, NEW.from_rendition, NEW.to_rendition, NEW.from_build,
                    NEW.to_build, NEW.assessment_id, NEW.fingerprint, NEW.rule, NEW.person, NEW.created_at)
                   IS NOT DISTINCT FROM
                   (OLD.id, OLD.document_id, OLD.action, OLD.from_rendition, OLD.to_rendition, OLD.from_build,
                    OLD.to_build, OLD.assessment_id, OLD.fingerprint, OLD.rule, OLD.person, OLD.created_at)
            THEN
                RETURN NEW;
            END IF;
        END IF;
        RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'P0K14';
    END IF;
    IF v_purged IS NULL OR (v_purged AND TG_TABLE_NAME = 'verifications') THEN
        RETURN OLD;                                 -- the document is gone, or a purge deletes it
    END IF;
    RAISE EXCEPTION '% is deleted only with its document', TG_TABLE_NAME USING ERRCODE = 'P0K14';
END $$;
REVOKE EXECUTE ON FUNCTION kh.append_only_guard() FROM PUBLIC;

-- ---------------------------------------------------------------------------
-- kh.move_document, from 0026.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.move_document(p_doc uuid, p_from text, p_to text, p_to_local boolean,
                                            p_declassify boolean)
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
    -- every build was made for the old group: none may become the index again
    PERFORM kh.drop_document_builds(p_doc, 'moved', false);
    IF d.active_rendition IS NOT NULL THEN
        INSERT INTO kh.index_jobs (kind, payload)
        SELECT 'build_index', jsonb_build_object('document_id', p_doc, 'rendition_id', d.active_rendition)
         WHERE NOT EXISTS (SELECT 1 FROM kh.index_jobs j
                            WHERE j.kind = 'build_index' AND j.state = 'queued'
                              AND j.payload ->> 'rendition_id' = d.active_rendition::text);
    ELSIF d.published_revision IS NOT NULL THEN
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

-- ---------------------------------------------------------------------------
-- kh.withdraw_source_documents (kh_app), from 0012.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.withdraw_source_documents(p_source text, p_refs text[]) RETURNS int
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    pol  kh.policies%ROWTYPE;
    v_id uuid;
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
    FOR v_id IN
        SELECT id FROM kh.documents
         WHERE audience = pol.audience AND source = p_source AND source_ref = ANY (p_refs)
           AND policy = pol.name AND state <> 'withdrawn'
         ORDER BY id
    LOOP
        -- the advisory lock first, then the row, whose conditions are read again under both locks
        PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_id::text));
        SELECT id, source_ref INTO d FROM kh.documents
         WHERE id = v_id AND audience = pol.audience AND source = p_source AND source_ref = ANY (p_refs)
           AND policy = pol.name AND state <> 'withdrawn'
           AND (cardinality(pol.scope) = 0
                OR EXISTS (SELECT 1 FROM unnest(pol.scope) p WHERE left(source_ref, length(p)) = p))
           FOR UPDATE;
        CONTINUE WHEN NOT FOUND;
        UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now(), updated_at = now() WHERE id = d.id;
        UPDATE kh.document_revisions SET state = 'retired', decided_at = now()
         WHERE document_id = d.id AND state IN ('published', 'pending');
        DELETE FROM kh.chunks WHERE document_id = d.id;
        PERFORM kh.drop_document_builds(d.id, 'withdrawn', true);
        PERFORM kh.audit_put('withdrawn', 'doc:' || d.id, pol.name,
                             jsonb_build_object('source', p_source, 'source_ref', d.source_ref));
        n := n + 1;
    END LOOP;
    RETURN n;
END $$;
REVOKE EXECUTE ON FUNCTION kh.withdraw_source_documents(text, text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.withdraw_source_documents(text, text[]) TO kh_app;

-- ---------------------------------------------------------------------------
-- kh.admin_withdraw_documents (kh_migrator), from 0030.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.admin_withdraw_documents(p_ids uuid[]) RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_id uuid;
    d    record;
    n    integer := 0;
BEGIN
    FOR v_id IN SELECT DISTINCT id FROM unnest(p_ids) AS id WHERE id IS NOT NULL ORDER BY id
    LOOP
        PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_id::text));
        SELECT id, source, source_ref, policy INTO d FROM kh.documents
         WHERE id = v_id AND state <> 'withdrawn'
           FOR UPDATE;
        CONTINUE WHEN NOT FOUND;
        UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now(), updated_at = now() WHERE id = d.id;
        UPDATE kh.document_revisions SET state = 'retired', decided_at = now()
         WHERE document_id = d.id AND state IN ('published', 'pending', 'changes_requested');
        DELETE FROM kh.chunks WHERE document_id = d.id;
        PERFORM kh.drop_document_builds(d.id, 'withdrawn', true);
        PERFORM kh.audit_put('withdrawn', 'doc:' || d.id, d.policy,
                             jsonb_build_object('source', d.source, 'source_ref', d.source_ref,
                                                'reason', 'administrator'));
        n := n + 1;
    END LOOP;
    RETURN n;
END $$;
REVOKE EXECUTE ON FUNCTION kh.admin_withdraw_documents(uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.admin_withdraw_documents(uuid[]) TO kh_migrator;

-- ---------------------------------------------------------------------------
-- kh.admin_purge_documents (kh_migrator), from 0031.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.admin_purge_documents(p_ids uuid[]) RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_id uuid;
    d record;
    v_revs text[];
    v_busy text;
    v_revisions integer;
    v_renditions integer;
    n integer := 0;
BEGIN
    FOR v_id IN SELECT DISTINCT id FROM unnest(p_ids) AS id WHERE id IS NOT NULL ORDER BY id
    LOOP
        PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_id::text));
        SELECT id, source, source_ref, policy INTO d FROM kh.documents
         WHERE id = v_id AND state = 'withdrawn' AND purged_at IS NULL
           FOR UPDATE;
        CONTINUE WHEN NOT FOUND;
        v_busy := kh.document_leased(d.id);
        IF v_busy = 'converting' THEN
            RAISE EXCEPTION 'document % is being converted', d.id USING ERRCODE = 'P0K16';
        ELSIF v_busy = 'enhancing' THEN
            RAISE EXCEPTION 'document % is being enhanced', d.id USING ERRCODE = 'P0K16';
        END IF;
        SELECT coalesce(array_agg(id::text), '{}') INTO v_revs
          FROM kh.document_revisions WHERE document_id = d.id;
        DELETE FROM kh.index_jobs
         WHERE kind IN ('process_revision', 'index_document') AND state IN ('queued', 'failed')
           AND payload ->> 'revision_id' = ANY (v_revs);
        UPDATE kh.documents
           SET published_revision = NULL, active_rendition = NULL, source_url = NULL, title = '',
               labels = '{}', purged_at = now()
         WHERE id = d.id;
        DELETE FROM kh.chunks WHERE document_id = d.id;
        -- the stage rows: the document row stays, so no cascade removes them
        DELETE FROM kh.enhancements WHERE document_id = d.id;
        DELETE FROM kh.index_jobs
         WHERE kind = 'build_index' AND state IN ('queued', 'failed')
           AND payload ->> 'document_id' = d.id::text;
        DELETE FROM kh.verifications WHERE document_id = d.id;
        UPDATE kh.promotions SET evidence = '{}'::jsonb, reason = NULL, sha256 = NULL, derivation_id = NULL
         WHERE document_id = d.id;
        -- renditions first (assessments, builds, staged rows and grants go with them), recognitions after
        DELETE FROM kh.renditions WHERE document_id = d.id;
        GET DIAGNOSTICS v_renditions = ROW_COUNT;
        DELETE FROM kh.recognitions WHERE document_id = d.id;
        INSERT INTO kh.object_deletions (kind, value, document_id)
        VALUES ('prefix', 'derived/' || d.id || '/', d.id) ON CONFLICT DO NOTHING;
        DELETE FROM kh.document_revisions WHERE document_id = d.id;
        GET DIAGNOSTICS v_revisions = ROW_COUNT;
        PERFORM kh.audit_put('purged', 'doc:' || d.id, d.policy,
                             jsonb_build_object('source', d.source, 'source_ref', d.source_ref,
                                                'revisions', v_revisions, 'renditions', v_renditions,
                                                'reason', 'administrator'));
        n := n + 1;
    END LOOP;
    RETURN n;
END $$;
REVOKE EXECUTE ON FUNCTION kh.admin_purge_documents(uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.admin_purge_documents(uuid[]) TO kh_migrator;

-- ---------------------------------------------------------------------------
-- kh.documents_purge (kh_indexer), from 0016.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION kh.documents_purge(p_days int) RETURNS SETOF text
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_id uuid;
    d record;
    v_revs text[];
BEGIN
    IF p_days IS NULL OR p_days < 1 THEN
        RAISE EXCEPTION 'days must be at least 1' USING ERRCODE = '22023';
    END IF;
    FOR v_id IN
        SELECT id FROM kh.documents
         WHERE state = 'withdrawn' AND withdrawn_at < now() - make_interval(days => p_days)
         ORDER BY id
    LOOP
        PERFORM pg_advisory_xact_lock(hashtext('doc:' || v_id::text));
        SELECT id, policy INTO d FROM kh.documents
         WHERE id = v_id AND state = 'withdrawn' AND withdrawn_at < now() - make_interval(days => p_days)
           FOR UPDATE;
        CONTINUE WHEN NOT FOUND;
        CONTINUE WHEN kh.document_leased(d.id) IS NOT NULL;   -- the next run takes it
        SELECT coalesce(array_agg(id::text), '{}') INTO v_revs
          FROM kh.document_revisions WHERE document_id = d.id;
        RETURN QUERY SELECT blob_key FROM kh.document_revisions WHERE document_id = d.id ORDER BY number;
        DELETE FROM kh.index_jobs
         WHERE state IN ('queued', 'failed')
           AND ((kind IN ('process_revision', 'index_document') AND payload ->> 'revision_id' = ANY (v_revs))
                OR (kind = 'build_index' AND payload ->> 'document_id' = d.id::text));
        UPDATE kh.records SET replaced_by = '' WHERE replaced_by = 'doc:' || d.id::text;
        DELETE FROM kh.chunks WHERE document_id = d.id;
        -- the cascade removes the stage rows; the trigger queues the derived/<id>/ prefix
        DELETE FROM kh.documents WHERE id = d.id;
        PERFORM kh.audit_put('purged', 'doc:' || d.id, d.policy, '{}'::jsonb);
    END LOOP;
END $$;
REVOKE EXECUTE ON FUNCTION kh.documents_purge(int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.documents_purge(int) TO kh_indexer;
