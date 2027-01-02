-- 0044: the daily cleanup removes ended candidate grants (plan 163, p37, 3.12).
--
-- kh_indexer only reads kh.candidate_grants (0033) and writes none. This gives it the narrowest way to delete
-- ended grants and nothing else: kh.candidate_grants_purge(p_now) deletes only rows whose expires_at is before
-- the smaller of p_now and the database clock, so no caller can delete an unexpired grant by passing a later
-- time, and no other right on the table changes. An audit event records the number, like the other grant
-- writes. An ended grant is inert (kh.staged_visible reads expires_at); this only removes the row.

CREATE FUNCTION kh.candidate_grants_purge(p_now timestamptz) RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_n integer;
BEGIN
    DELETE FROM kh.candidate_grants WHERE expires_at < least(coalesce(p_now, now()), now());
    GET DIAGNOSTICS v_n = ROW_COUNT;
    IF v_n > 0 THEN
        PERFORM kh.audit_put('candidate_grants_expired', 'candidate_grants', NULL,
                             jsonb_build_object('count', v_n));
    END IF;
    RETURN v_n;
END $$;
REVOKE EXECUTE ON FUNCTION kh.candidate_grants_purge(timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.candidate_grants_purge(timestamptz) TO kh_indexer;
