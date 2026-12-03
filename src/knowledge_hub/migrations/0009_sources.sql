-- 0009: workflow link on hub keys and the sources summary of the dashboard.
ALTER TABLE kh.api_keys
    ADD COLUMN workflow_url text NOT NULL DEFAULT '',
    ADD CONSTRAINT api_keys_workflow_url CHECK (
        workflow_url = '' OR (workflow_url ~ '^https://[^/@[:space:]]+(/[^[:space:]]*)?$' AND length(workflow_url) <= 300));

CREATE INDEX records_source_summary_idx ON kh.records (audience, source, created_by_sub)
    WHERE dataset_row = '' AND outdated_reason = '';

CREATE FUNCTION kh.source_summary()
    RETURNS TABLE (audience text, source text, key_id text, key_name text, workflow_url text,
                   key_status text, live bigint, outdated bigint, first_at timestamptz, last_at timestamptz)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT r.audience, r.source,
           CASE WHEN k.audience = r.audience THEN k.id ELSE '' END,
           CASE WHEN k.audience = r.audience THEN k.name ELSE '' END,
           CASE WHEN k.audience = r.audience THEN k.workflow_url ELSE '' END,
           CASE WHEN k.id IS NULL THEN 'unknown'
                WHEN k.audience <> r.audience THEN 'moved'
                WHEN k.revoked_at IS NOT NULL THEN 'revoked'
                WHEN k.expires_at IS NOT NULL AND k.expires_at <= now() THEN 'expired'
                ELSE 'active' END,
           count(*) FILTER (WHERE NOT r.outdated),
           count(*) FILTER (WHERE r.outdated),
           min(r.ingested_at), max(r.ingested_at)
      FROM kh.records r
      LEFT JOIN kh.api_keys k ON r.created_by_sub = 'key:' || k.id
     WHERE kh.can_read(r.audience) AND r.dataset_row = '' AND r.outdated_reason = ''
     GROUP BY 1, 2, 3, 4, 5, 6
    $$;

REVOKE EXECUTE ON FUNCTION kh.source_summary() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.source_summary() TO kh_app;
