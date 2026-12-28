-- 0031: administrator purge (plan 157, 3.3). kh.admin_purge_documents deletes the content of withdrawn
-- documents (revisions, renditions, chunks, queued jobs) and queues their files; the emptied row stays until
-- the retention purge, so the source identity keeps refusing a feed. Only kh_migrator can call it.

ALTER TABLE kh.documents ADD COLUMN purged_at timestamptz NULL;

CREATE FUNCTION kh.admin_purge_documents(p_ids uuid[]) RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    d record;
    v_revs text[];
    v_revisions integer;
    v_renditions integer;
    n integer := 0;
BEGIN
    FOR d IN
        SELECT id, source, source_ref, policy FROM kh.documents
         WHERE id = ANY (p_ids) AND state = 'withdrawn' AND purged_at IS NULL
         ORDER BY id
           FOR UPDATE
    LOOP
        SELECT coalesce(array_agg(id::text), '{}') INTO v_revs
          FROM kh.document_revisions WHERE document_id = d.id;
        IF EXISTS (SELECT 1 FROM kh.index_jobs
                    WHERE kind = 'process_revision' AND state = 'running' AND lease_until > now()
                      AND payload ->> 'revision_id' = ANY (v_revs)) THEN
            RAISE EXCEPTION 'document % is being converted', d.id USING ERRCODE = 'P0K16';
        END IF;
        DELETE FROM kh.index_jobs
         WHERE kind IN ('process_revision', 'index_document') AND state IN ('queued', 'failed')
           AND payload ->> 'revision_id' = ANY (v_revs);
        UPDATE kh.documents
           SET published_revision = NULL, active_rendition = NULL, source_url = NULL, title = '',
               labels = '{}', purged_at = now()
         WHERE id = d.id;
        DELETE FROM kh.chunks WHERE document_id = d.id;
        INSERT INTO kh.object_deletions (kind, value, document_id)
        VALUES ('prefix', 'derived/' || d.id || '/', d.id) ON CONFLICT DO NOTHING;
        DELETE FROM kh.renditions WHERE document_id = d.id;
        GET DIAGNOSTICS v_renditions = ROW_COUNT;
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
