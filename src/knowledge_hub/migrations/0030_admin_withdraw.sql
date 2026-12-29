-- 0030: administrator withdrawal (plan 157, 3.2). kh.admin_withdraw_documents withdraws the listed
-- documents whatever the policy of their source says about source deletion; only kh_migrator can call it.

CREATE FUNCTION kh.admin_withdraw_documents(p_ids uuid[]) RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    d record;
    n integer := 0;
BEGIN
    FOR d IN
        SELECT id, source, source_ref, policy FROM kh.documents
         WHERE id = ANY (p_ids) AND state <> 'withdrawn'
         ORDER BY id
           FOR UPDATE
    LOOP
        UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now(), updated_at = now() WHERE id = d.id;
        UPDATE kh.document_revisions SET state = 'retired', decided_at = now()
         WHERE document_id = d.id AND state IN ('published', 'pending', 'changes_requested');
        DELETE FROM kh.chunks WHERE document_id = d.id;
        PERFORM kh.audit_put('withdrawn', 'doc:' || d.id, d.policy,
                             jsonb_build_object('source', d.source, 'source_ref', d.source_ref,
                                                'reason', 'administrator'));
        n := n + 1;
    END LOOP;
    RETURN n;
END $$;
REVOKE EXECUTE ON FUNCTION kh.admin_withdraw_documents(uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.admin_withdraw_documents(uuid[]) TO kh_migrator;
