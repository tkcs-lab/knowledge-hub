-- 0027: registered confidential OAuth clients bound to a trust zone (plan 128, 3.5).
--
-- kh.oauth_clients gains the zone a client belongs to, who registered it and the SHA-256 of its secret.
-- Dynamic registration forces zone 'public'; a registered client (registered_by IS NOT NULL) is created by
-- the migrator role only and is exempt from the client limit, the removal of never-authorised clients and
-- the idle purge. The client getter and the token getter take the zone of the calling instance, because
-- both instances share the tables. The old functions stay for the previous release, as 0025 did.

ALTER TABLE kh.oauth_clients ADD COLUMN zone text NOT NULL DEFAULT 'public'
    CONSTRAINT oauth_clients_zone_check CHECK (zone IN ('public', 'local'));
ALTER TABLE kh.oauth_clients ADD COLUMN registered_by text;
ALTER TABLE kh.oauth_clients ADD COLUMN secret_sha256 text;
-- a registered client proves itself with its secret, so it cannot exist without the digest
ALTER TABLE kh.oauth_clients ADD CONSTRAINT oauth_clients_registered_secret_check
    CHECK (registered_by IS NULL OR secret_sha256 IS NOT NULL);

CREATE FUNCTION kh.oauth_client_get_v2(p_id text, p_zone text) RETURNS TABLE(info jsonb, registered boolean, secret_sha256 text)
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT c.info, c.registered_by IS NOT NULL, c.secret_sha256
          FROM kh.oauth_clients c
          WHERE c.client_id = p_id AND c.zone = p_zone  $$;
REVOKE EXECUTE ON FUNCTION kh.oauth_client_get_v2(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.oauth_client_get_v2(text, text) TO kh_app;

CREATE FUNCTION kh.oauth_token_get_v3(p_token bytea, p_kind text, p_zone text) RETURNS TABLE(family_id uuid, family_started_at timestamptz, client_id text, email text, scopes text[], resource text, expires_at timestamptz, used_at timestamptz, client_host text)
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ SELECT t.family_id, t.family_started_at, t.client_id, t.email, t.scopes, t.resource, t.expires_at, t.used_at, t.client_host
          FROM kh.oauth_tokens t
          JOIN kh.oauth_clients c ON c.client_id = t.client_id
          WHERE t.token_sha256 = p_token AND t.kind = p_kind AND t.revoked_at IS NULL AND t.expires_at > now()
            AND c.zone = p_zone  $$;
REVOKE EXECUTE ON FUNCTION kh.oauth_token_get_v3(bytea, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.oauth_token_get_v3(bytea, text, text) TO kh_app;

CREATE OR REPLACE FUNCTION kh.oauth_client_put(p_id text, p_info jsonb, p_max integer) RETURNS boolean
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ DECLARE v_count integer;
          BEGIN
              DELETE FROM kh.oauth_clients
               WHERE authorized_at IS NULL AND created_at < now() - interval '1 hour' AND registered_by IS NULL;
              SELECT count(*) INTO v_count FROM kh.oauth_clients WHERE registered_by IS NULL;
              IF v_count >= p_max THEN
                  RETURN false;
              END IF;
              INSERT INTO kh.oauth_clients (client_id, info, zone) VALUES (p_id, p_info, 'public');
              RETURN true;
          END;  $$;

CREATE OR REPLACE FUNCTION kh.oauth_purge() RETURNS integer
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ DECLARE v_total integer := 0; v_n integer;
          BEGIN
              DELETE FROM kh.oauth_pending WHERE expires_at < now();
              GET DIAGNOSTICS v_n = ROW_COUNT; v_total := v_total + v_n;
              DELETE FROM kh.oauth_codes WHERE expires_at < now();
              GET DIAGNOSTICS v_n = ROW_COUNT; v_total := v_total + v_n;
              DELETE FROM kh.oauth_tokens WHERE expires_at < now() - interval '1 day';
              GET DIAGNOSTICS v_n = ROW_COUNT; v_total := v_total + v_n;
              DELETE FROM kh.oauth_clients
              WHERE registered_by IS NULL
                AND ((authorized_at IS NULL AND created_at < now() - interval '1 hour')
                     OR last_used_at < now() - interval '30 days');
              GET DIAGNOSTICS v_n = ROW_COUNT; v_total := v_total + v_n;
              RETURN v_total;
          END;  $$;
