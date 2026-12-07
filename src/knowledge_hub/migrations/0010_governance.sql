-- 0010: governance tables (plan 109, 3.3, 3.4 and 3.6): kh.policies, kh.governance_state, kh.approvers,
-- kh.audit_events and the definers kh.audit_put and kh.approvers_put. kh_review does not exist yet:
-- its grants arrive in 0012.

-- ---------------------------------------------------------------------------
-- Policies: the database copy of kh.yaml `policies:`, written only by kh_migrator (the governance step).
-- ---------------------------------------------------------------------------

CREATE TABLE kh.policies (
    name              text PRIMARY KEY,
    audience          text NOT NULL,
    kind              text NOT NULL CHECK (kind IN ('record', 'document')),
    sources           text[] NOT NULL,
    scope             text[] NOT NULL DEFAULT '{}',
    content_types     text[] NOT NULL,
    authority         text NOT NULL REFERENCES kh.authority (name),
    max_authority     text NOT NULL REFERENCES kh.authority (name),
    labels            text[] NOT NULL DEFAULT '{}',
    operations        text[] NOT NULL,
    publish           text NOT NULL CHECK (publish IN ('auto', 'approval')),
    on_update         text CHECK (on_update IN ('publish', 'publish_reduced', 'approval')),
    reduced_authority text REFERENCES kh.authority (name),
    on_source_delete  text NOT NULL CHECK (on_source_delete IN ('withdraw', 'keep')),
    approver_group    text NOT NULL
);

CREATE TABLE kh.governance_state (
    id            int PRIMARY KEY CHECK (id = 1),
    config_digest text NOT NULL,
    applied_at    timestamptz NOT NULL
);

-- Effective approvers per audience; replaced as a whole by kh.approvers_put.
CREATE TABLE kh.approvers (
    audience text NOT NULL,
    email    text NOT NULL,
    PRIMARY KEY (audience, email)
);

ALTER TABLE kh.policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.policies FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.policies FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT ON kh.policies TO kh_app, kh_indexer;
CREATE POLICY kh_app_select ON kh.policies FOR SELECT TO kh_app USING (true);
CREATE POLICY kh_indexer_select ON kh.policies FOR SELECT TO kh_indexer USING (true);

ALTER TABLE kh.governance_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.governance_state FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.governance_state FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
GRANT SELECT ON kh.governance_state TO kh_app, kh_indexer;
CREATE POLICY kh_app_select ON kh.governance_state FOR SELECT TO kh_app USING (true);
CREATE POLICY kh_indexer_select ON kh.governance_state FOR SELECT TO kh_indexer USING (true);

-- Approvers: kh_migrator only (and the definer, which runs as it); kh_review reads from 0012.
ALTER TABLE kh.approvers ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.approvers FORCE ROW LEVEL SECURITY;
CREATE POLICY kh_migrator_all ON kh.approvers FOR ALL TO kh_migrator USING (true) WITH CHECK (true);

-- ---------------------------------------------------------------------------
-- Audit events: append-only. No role has UPDATE or DELETE (the owner's own privileges are revoked
-- too, and no row-level policy allows either); rows are inserted only by kh.audit_put.
-- ---------------------------------------------------------------------------

CREATE TABLE kh.audit_events (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    actor_sub  text,
    actor_type text,
    action     text NOT NULL,
    target     text,
    policy     text,
    detail     jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX audit_events_action_at ON kh.audit_events (action, at);
CREATE INDEX audit_events_target ON kh.audit_events (target);

ALTER TABLE kh.audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE kh.audit_events FORCE ROW LEVEL SECURITY;
REVOKE ALL ON kh.audit_events FROM PUBLIC;
REVOKE UPDATE, DELETE, TRUNCATE ON kh.audit_events FROM kh_migrator;
GRANT SELECT, INSERT ON kh.audit_events TO kh_migrator;
GRANT SELECT ON kh.audit_events TO kh_indexer;
CREATE POLICY kh_migrator_all ON kh.audit_events FOR ALL TO kh_migrator USING (true) WITH CHECK (true);
CREATE POLICY kh_indexer_select ON kh.audit_events FOR SELECT TO kh_indexer USING (true);

-- Belt and braces: even a role that is granted UPDATE, DELETE or TRUNCATE later cannot use it.
CREATE FUNCTION kh.audit_events_append_only() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = kh, pg_temp
    AS $$ BEGIN RAISE EXCEPTION 'audit events are append-only' USING ERRCODE = '42501'; END $$;
CREATE TRIGGER audit_events_no_change BEFORE UPDATE OR DELETE ON kh.audit_events
    FOR EACH ROW EXECUTE FUNCTION kh.audit_events_append_only();
CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON kh.audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION kh.audit_events_append_only();

-- ---------------------------------------------------------------------------
-- Definers
-- ---------------------------------------------------------------------------

CREATE FUNCTION kh.audit_put(p_action text, p_target text, p_policy text, p_detail jsonb) RETURNS void
    LANGUAGE sql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$ INSERT INTO kh.audit_events (actor_sub, actor_type, action, target, policy, detail)
          VALUES (kh.caller_sub(), kh.caller_type(), p_action, p_target, p_policy,
                  coalesce(p_detail, '{}'::jsonb))  $$;
REVOKE EXECUTE ON FUNCTION kh.audit_put(text, text, text, jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.audit_put(text, text, text, jsonb) TO kh_app, kh_indexer;

-- p_rows: a JSON array of {"audience": ..., "email": ...}; replaces the whole table.
CREATE FUNCTION kh.approvers_put(p_rows jsonb) RETURNS int
    LANGUAGE plpgsql VOLATILE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
DECLARE
    v_n int;
BEGIN
    IF p_rows IS NULL OR jsonb_typeof(p_rows) <> 'array' THEN
        RAISE EXCEPTION 'approvers_put needs a JSON array' USING ERRCODE = '22023';
    END IF;
    DELETE FROM kh.approvers;
    INSERT INTO kh.approvers (audience, email)
    SELECT DISTINCT r.audience, lower(r.email)
      FROM jsonb_to_recordset(p_rows) AS r(audience text, email text)
     WHERE r.audience IS NOT NULL AND r.email IS NOT NULL;
    GET DIAGNOSTICS v_n = ROW_COUNT;
    RETURN v_n;
END $$;
REVOKE EXECUTE ON FUNCTION kh.approvers_put(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.approvers_put(jsonb) TO kh_indexer, kh_migrator;
