-- 0025: tokens remember the redirect host they were issued through (plan 116, 3.3).

ALTER TABLE kh.oauth_tokens ADD COLUMN client_host text;

CREATE FUNCTION kh.oauth_token_put(p_token bytea, p_kind text, p_family uuid, p_family_started timestamptz, p_client text, p_email text, p_scopes text[], p_resource text, p_expires timestamptz, p_host text) RETURNS void
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ INSERT INTO kh.oauth_tokens (token_sha256, kind, family_id, family_started_at, client_id, email, scopes, resource, expires_at, client_host)
          VALUES (p_token, p_kind, p_family, p_family_started, p_client, p_email, p_scopes, p_resource, p_expires, p_host)  $$;
REVOKE EXECUTE ON FUNCTION kh.oauth_token_put(bytea, text, uuid, timestamptz, text, text, text[], text, timestamptz, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.oauth_token_put(bytea, text, uuid, timestamptz, text, text, text[], text, timestamptz, text) TO kh_app;

-- The nine-argument signature stays for the previous release (rolling deploy, rollback).
CREATE OR REPLACE FUNCTION kh.oauth_token_put(p_token bytea, p_kind text, p_family uuid, p_family_started timestamptz, p_client text, p_email text, p_scopes text[], p_resource text, p_expires timestamptz) RETURNS void
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT kh.oauth_token_put(p_token, p_kind, p_family, p_family_started, p_client, p_email, p_scopes, p_resource, p_expires, NULL::text) $$;

CREATE FUNCTION kh.oauth_token_get_v2(p_token bytea, p_kind text) RETURNS TABLE(family_id uuid, family_started_at timestamptz, client_id text, email text, scopes text[], resource text, expires_at timestamptz, used_at timestamptz, client_host text)
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT t.family_id, t.family_started_at, t.client_id, t.email, t.scopes, t.resource, t.expires_at, t.used_at, t.client_host
          FROM kh.oauth_tokens t
          WHERE t.token_sha256 = p_token AND t.kind = p_kind AND t.revoked_at IS NULL AND t.expires_at > now()  $$;
REVOKE EXECUTE ON FUNCTION kh.oauth_token_get_v2(bytea, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.oauth_token_get_v2(bytea, text) TO kh_app;
