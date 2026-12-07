-- 0015: hub keys bound to ingestion policies (plan 109, 3.4 and 3.6): api_keys.policy, kh.api_key_get
-- returns it, records.policy. A key with no policy (NULL) can write nothing.

ALTER TABLE kh.api_keys ADD COLUMN policy text NULL REFERENCES kh.policies (name) ON DELETE SET NULL;

-- The version of 0006 with one more column; the return type changes, so drop and recreate.
DROP FUNCTION kh.api_key_get(text);
CREATE FUNCTION kh.api_key_get(p_id text)
    RETURNS TABLE(secret_sha256 bytea, audience text, tools text[], policy text)
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT k.secret_sha256, k.audience, k.tools, k.policy FROM kh.api_keys k
          WHERE k.id = p_id AND k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at > now())  $$;
REVOKE EXECUTE ON FUNCTION kh.api_key_get(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.api_key_get(text) TO kh_app;

-- '' marks dataset mirror rows and rows written before policies existed; ingest_record stores the key's policy.
ALTER TABLE kh.records ADD COLUMN policy text NOT NULL DEFAULT '';
