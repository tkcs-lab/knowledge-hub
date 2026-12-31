import json

import pytest
from pydantic import ValidationError

from knowledge_hub import cli
from knowledge_hub import settings as settings_module
from knowledge_hub.settings import Settings, load_settings

pytestmark = pytest.mark.unit

IDENT = json.dumps({"sub": "dev", "principal_type": "claude_client", "audiences": ["all"]})


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    import os

    for k in list(os.environ):
        if k.startswith("KH_"):
            monkeypatch.delenv(k)


def test_defaults():
    s = load_settings()
    assert s.env == "prod"
    assert s.db_host == "postgres" and s.db_port == 5432 and s.db_name == "kh"
    assert s.max_body_bytes == 1048576
    assert s.embed_model == "bge-m3" and s.embed_dim == 1024
    assert s.s3_region == "garage"
    assert s.rrf_k == 60 and s.search_pool == 50
    assert s.dev_identity is None and s.db_app_password_file is None
    assert s.bi_enabled is False
    assert s.review_overdue_half_life_days == 0 and s.review_overdue_floor == 0.5
    assert s.default_review_days == 365


def test_overdue_settings_are_bounded(monkeypatch):
    for name, value in (
        ("KH_REVIEW_OVERDUE_HALF_LIFE_DAYS", "-1"),
        ("KH_REVIEW_OVERDUE_HALF_LIFE_DAYS", "36501"),
        ("KH_REVIEW_OVERDUE_FLOOR", "-0.1"),
        ("KH_REVIEW_OVERDUE_FLOOR", "1.1"),
    ):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValidationError):
            Settings()
        monkeypatch.delenv(name)


def test_default_review_days_is_bounded(monkeypatch):
    for value in ("0", "3651"):
        monkeypatch.setenv("KH_DEFAULT_REVIEW_DAYS", value)
        with pytest.raises(ValidationError):
            Settings()


def test_record_purge_days(monkeypatch):
    assert Settings().record_purge_days == 30
    for bad in ("0", "3651"):
        monkeypatch.setenv("KH_RECORD_PURGE_DAYS", bad)
        with pytest.raises(ValidationError):
            Settings()


def test_document_purge_days(monkeypatch):
    assert Settings().document_purge_days == 90
    for bad in ("0", "3651"):
        monkeypatch.setenv("KH_DOCUMENT_PURGE_DAYS", bad)
        with pytest.raises(ValidationError):
            Settings()
    monkeypatch.setenv("KH_DOCUMENT_PURGE_DAYS", "3650")
    assert Settings().document_purge_days == 3650


def test_propose_settings_are_gone():
    assert not hasattr(Settings(), "propose_max_bytes") and not hasattr(Settings(), "propose_max_open")


def test_usage_settings(monkeypatch):
    s = Settings()
    assert s.usage_log is True and s.usage_retention_days == 180
    assert s.query_timeout_ms == 3000 and s.query_max_rows == 1000
    monkeypatch.setenv("KH_USAGE_LOG", "false")
    assert Settings().usage_log is False
    for bad in ("0", "3651"):
        monkeypatch.setenv("KH_USAGE_RETENTION_DAYS", bad)
        with pytest.raises(ValidationError):
            Settings()


def test_query_settings_refuse_5001(monkeypatch):
    for var in ("KH_QUERY_TIMEOUT_MS", "KH_QUERY_MAX_ROWS"):
        monkeypatch.setenv(var, "5001")
        with pytest.raises(ValidationError):
            Settings()
        monkeypatch.delenv(var)


def test_prod_refuses_dev_identity(monkeypatch):
    monkeypatch.setenv("KH_DEV_IDENTITY", IDENT)
    with pytest.raises(ValidationError, match="KH_DEV_IDENTITY is set while KH_ENV=prod; refusing to start"):
        Settings()


def test_fake_provider_refused_in_prod(monkeypatch):
    monkeypatch.setenv("KH_EMBED_PROVIDER", "fake")
    msg = "KH_EMBED_PROVIDER=fake is only allowed when KH_ENV is dev or test"
    with pytest.raises(ValidationError, match=msg):
        Settings()


def test_dev_identity_accepted_in_dev(monkeypatch):
    monkeypatch.setenv("KH_ENV", "dev")
    monkeypatch.setenv("KH_DEV_IDENTITY", IDENT)
    monkeypatch.setenv("KH_EMBED_PROVIDER", "fake")
    s = Settings()
    assert s.dev_identity.sub == "dev" and s.dev_identity.audiences == ["all"]


def test_dev_identity_refuses_service(monkeypatch):
    monkeypatch.setenv("KH_ENV", "dev")
    monkeypatch.setenv("KH_DEV_IDENTITY", json.dumps({"sub": "x", "principal_type": "service"}))
    with pytest.raises(ValidationError):
        Settings()


def test_dsn_socket_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("KH_DB_HOST", "/var/run/postgresql")
    assert Settings().dsn("app") == "host=/var/run/postgresql port=5432 dbname=kh user=kh_app"
    pw = tmp_path / "pw"
    pw.write_text("s3cret\n")
    monkeypatch.setenv("KH_DB_APP_PASSWORD_FILE", str(pw))
    assert Settings().dsn("app").endswith("user=kh_app password=s3cret")


def test_review_password_file(monkeypatch, tmp_path):
    monkeypatch.setenv("KH_DB_HOST", "/var/run/postgresql")
    assert Settings().db_review_password_file is None
    assert Settings().dsn("review") == "host=/var/run/postgresql port=5432 dbname=kh user=kh_review"
    pw = tmp_path / "pw"
    pw.write_text("r3view\n")
    monkeypatch.setenv("KH_DB_REVIEW_PASSWORD_FILE", str(pw))
    assert Settings().db_review_password_file == pw
    assert Settings().dsn("review").endswith("user=kh_review password=r3view")


def test_cli_serve_exits_2_on_settings_error(monkeypatch, capsys):
    monkeypatch.setenv("KH_ENV", "prod")
    monkeypatch.setenv("KH_DEV_IDENTITY", IDENT)
    assert cli.main(["serve"]) == 2
    assert "refusing to start" in capsys.readouterr().err


def test_changed_and_removed_settings(monkeypatch):
    s = load_settings()
    assert s.max_record_bytes == 1048576
    for gone in (
        "forgejo_org", "forgejo_notes_token_file", "agent_notes_enabled", "agent_proposals_enabled",
        "agent_email_domains", "agent_note_daily_limit", "agent_proposal_daily_limit",
        "agent_max_body_bytes", "ci_status_logins", "promotion_daily_limit", "superseded_weight",
        "disputed_weight", "grist_url", "grist_doc_id", "grist_key_file", "max_raw_bytes",
        "pf_issuer", "pf_audience", "pf_jwks_url",
    ):
        assert gone not in Settings.model_fields, gone
    monkeypatch.setenv("KH_MAX_RECORD_BYTES", "10")
    assert load_settings().max_record_bytes == 10


def test_cli_has_only_serve_and_migrate():
    assert cli.COMMANDS == ("serve", "migrate")


def test_similar_settings(monkeypatch):
    s = Settings()
    assert s.similar_limit == 3 and s.similar_min_score == 0.5
    monkeypatch.setenv("KH_SIMILAR_LIMIT", "5")
    monkeypatch.setenv("KH_SIMILAR_MIN_SCORE", "0.8")
    s = Settings()
    assert s.similar_limit == 5 and s.similar_min_score == 0.8
    for name, bad in (("KH_SIMILAR_LIMIT", "11"), ("KH_SIMILAR_MIN_SCORE", "1.5")):
        monkeypatch.setenv(name, bad)
        with pytest.raises(ValidationError):
            Settings()
        monkeypatch.undo()


def test_search_min_similarity_setting(monkeypatch):
    assert Settings().search_min_similarity == 0.0
    monkeypatch.setenv("KH_SEARCH_MIN_SIMILARITY", "0.35")
    assert Settings().search_min_similarity == 0.35
    for bad in ("-0.1", "1.5"):
        monkeypatch.setenv("KH_SEARCH_MIN_SIMILARITY", bad)
        with pytest.raises(ValidationError):
            Settings()


def test_tier_weights_setting_is_gone():
    assert "tier_weights" not in Settings.model_fields


OAUTH = {
    "KH_PUBLIC_URL": "https://kh.example.com",
    "KH_OIDC_ISSUER": "https://sso.example.com",
    "KH_OIDC_CLIENT_ID": "kh",
    "KH_OIDC_CLIENT_SECRET_FILE": "/run/secrets/oidc",
    "KH_OIDC_ALLOWED_DOMAINS": "Example.com, ,b.io",
}


def _oauth(monkeypatch, **over):
    for k, v in {**OAUTH, **over}.items():
        if v is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)


def test_oauth_defaults_and_properties(monkeypatch):
    s = Settings()
    assert s.oauth_enabled is False and s.resource_url is None
    assert s.oauth_dcr is True and s.directory_view_seconds == 30
    assert s.oauth_access_ttl_seconds == 3600 and s.oauth_refresh_ttl_days == 30
    assert s.oauth_max_clients == 200 and s.oauth_register_per_min == 30 and s.oauth_authorize_per_min == 600
    assert s.directory_keycloak_subgroups is False
    assert s.redirect_allowlist_tuple == ("https://claude.ai/api/mcp/auth_callback", "http://localhost", "http://127.0.0.1")
    _oauth(monkeypatch)
    s = Settings()
    assert s.oauth_enabled and s.resource_url == "https://kh.example.com/mcp"
    assert s.allowed_domains_tuple == ("example.com", "b.io") and s.hosted_domains_tuple == ()


def test_oauth_numeric_bounds(monkeypatch):
    for name, bad in (
        ("OAUTH_ACCESS_TTL_SECONDS", "299"), ("OAUTH_ACCESS_TTL_SECONDS", "86401"),
        ("OAUTH_REFRESH_TTL_DAYS", "0"), ("OAUTH_REFRESH_TTL_DAYS", "366"),
        ("OAUTH_MAX_CLIENTS", "0"), ("OAUTH_MAX_CLIENTS", "10001"),
        ("OAUTH_REGISTER_PER_MIN", "1001"), ("OAUTH_AUTHORIZE_PER_MIN", "100001"),
        ("DIRECTORY_VIEW_SECONDS", "4"), ("DIRECTORY_VIEW_SECONDS", "601"),
    ):
        monkeypatch.setenv(f"KH_{name}", bad)
        with pytest.raises(ValidationError):
            Settings()
        monkeypatch.delenv(f"KH_{name}")


@pytest.mark.parametrize(
    "missing", ["KH_PUBLIC_URL", "KH_OIDC_ISSUER", "KH_OIDC_CLIENT_ID", "KH_OIDC_CLIENT_SECRET_FILE"]
)
def test_oidc_must_be_set_together(monkeypatch, missing):
    _oauth(monkeypatch, **{missing: None})
    with pytest.raises(ValidationError, match="KH_OIDC_\\* and KH_PUBLIC_URL must be set together"):
        Settings()


def test_oauth_requires_allowed_domains(monkeypatch):
    _oauth(monkeypatch, KH_OIDC_ALLOWED_DOMAINS=" , ")
    with pytest.raises(ValidationError, match="KH_OIDC_ALLOWED_DOMAINS is required when OAuth is on"):
        Settings()


def test_google_issuer_requires_hosted_domains(monkeypatch):
    _oauth(monkeypatch, KH_OIDC_ISSUER="https://accounts.google.com")
    with pytest.raises(ValidationError, match="KH_OIDC_HOSTED_DOMAINS is required for a Google issuer"):
        Settings()
    monkeypatch.setenv("KH_OIDC_HOSTED_DOMAINS", "Example.com")
    assert Settings().hosted_domains_tuple == ("example.com",)


def test_dev_identity_refused_while_oauth_is_on(monkeypatch):
    _oauth(monkeypatch, KH_ENV="dev", KH_DEV_IDENTITY=IDENT)
    with pytest.raises(ValidationError, match="KH_DEV_IDENTITY must not be set while OAuth is on"):
        Settings()


@pytest.mark.parametrize(
    ("url", "env", "ok"),
    [
        ("https://h", "prod", True),
        ("https://h:8443", "prod", True),
        ("https://h/", "prod", False),
        ("https://h/x", "prod", False),
        ("https://u@h", "prod", False),
        ("https://h?q", "prod", False),
        ("http://h", "dev", False),
        ("http://localhost", "prod", False),
        ("http://localhost:8080", "test", True),
        ("http://127.0.0.1:8080", "dev", True),
        ("http://[::1]:8080", "dev", True),
    ],
)
def test_public_url_shapes(monkeypatch, url, env, ok):
    _oauth(monkeypatch, KH_PUBLIC_URL=url, KH_ENV=env)
    if ok:
        assert Settings().public_url == url
    else:
        with pytest.raises(ValidationError, match="KH_PUBLIC_URL must be an https URL without a path"):
            Settings()


@pytest.mark.parametrize("value", ["0", "3600"])
def test_config_watch_seconds_bounds(monkeypatch, value):
    monkeypatch.setenv("KH_CONFIG_WATCH_SECONDS", value)
    assert load_settings().config_watch_seconds == int(value)


def test_config_watch_seconds_default_and_limit(monkeypatch):
    assert load_settings().config_watch_seconds == 10
    monkeypatch.setenv("KH_CONFIG_WATCH_SECONDS", "3601")
    with pytest.raises(ValidationError):
        load_settings()


def test_public_url_http_still_refused(monkeypatch):
    monkeypatch.setenv("KH_PUBLIC_URL", "http://x.test")
    monkeypatch.setenv("KH_OIDC_ISSUER", "https://i.test")
    monkeypatch.setenv("KH_OIDC_CLIENT_ID", "c")
    monkeypatch.setenv("KH_OIDC_CLIENT_SECRET_FILE", "/s")
    with pytest.raises(ValidationError, match="KH_PUBLIC_URL must be an https URL without a path"):
        load_settings()


def test_review_enabled_and_session_minutes(monkeypatch, tmp_path):
    f = tmp_path / "f"
    f.write_text("x")
    assert Settings().review_enabled is False
    assert Settings().review_session_minutes == 60
    # the review pool needs the web application (session key) and the kh_review password
    _oauth(monkeypatch, KH_DB_REVIEW_PASSWORD_FILE=str(f))
    assert Settings().review_enabled is False
    key = tmp_path / "session.key"
    key.write_bytes(b"s" * 48)
    monkeypatch.setenv("KH_SESSION_KEY_FILE", str(key))
    monkeypatch.setenv("KH_WEB_APP", "true")
    monkeypatch.setenv("KH_CURSOR_KEY_FILE", str(f))
    assert Settings().web_enabled is True and Settings().review_enabled is True
    monkeypatch.delenv("KH_DB_REVIEW_PASSWORD_FILE")
    assert Settings().review_enabled is False
    for bad in ("4", "61"):
        monkeypatch.setenv("KH_REVIEW_SESSION_MINUTES", bad)
        with pytest.raises(ValidationError):
            Settings()
    monkeypatch.setenv("KH_REVIEW_SESSION_MINUTES", "5")
    assert Settings().review_session_minutes == 5


def test_review_key_file_is_no_longer_used(monkeypatch, tmp_path, caplog):
    f = tmp_path / "f"
    f.write_text("x")
    monkeypatch.setattr(settings_module, "_review_key_warned", False)
    monkeypatch.delenv("KH_REVIEW_KEY_FILE", raising=False)
    with caplog.at_level("WARNING", logger="knowledge_hub.settings"):
        load_settings()
    assert "KH_REVIEW_KEY_FILE" not in caplog.text
    # set without the password file: no start-up error any more, one warning, no effect
    monkeypatch.setenv("KH_REVIEW_KEY_FILE", str(f))
    with caplog.at_level("WARNING", logger="knowledge_hub.settings"):
        loaded = load_settings()
        load_settings()
    assert "review_key_file" not in Settings.model_fields and loaded.review_enabled is False
    assert caplog.text.count("KH_REVIEW_KEY_FILE is no longer used") == 1


def test_defaults_without_forgejo(monkeypatch):
    removed = (
        "forgejo_url", "forgejo_bot_token_file", "forgejo_indexer_token_file", "webhook_hmac_file",
        "tech_poll_minutes", "setup_forgejo_admin_token_file", "setup_slack_webhooks_file",
    )
    assert not [name for name in removed if name in Settings.model_fields]
    assert not [name for name in Settings.model_fields if "forgejo" in name or "webhook" in name]
    monkeypatch.setenv("KH_FORGEJO_URL", "http://forgejo:3000")
    monkeypatch.setenv("KH_WEBHOOK_HMAC_FILE", "/run/secrets/x")
    got = Settings()
    assert not hasattr(got, "forgejo_url") and not hasattr(got, "webhook_hmac_file")


def test_converter_url_without_token_file_fails(monkeypatch):
    monkeypatch.setenv("KH_CONVERTER_URL", "http://convert:8090")
    both = "KH_CONVERTER_URL and KH_CONVERTER_TOKEN_FILE are set together"
    with pytest.raises(ValidationError, match=both):
        load_settings()
    monkeypatch.delenv("KH_CONVERTER_URL")
    monkeypatch.setenv("KH_CONVERTER_TOKEN_FILE", "/run/secrets/c")
    with pytest.raises(ValidationError, match="are set together"):
        load_settings()


def test_converter_url_must_be_http(monkeypatch):
    monkeypatch.setenv("KH_CONVERTER_TOKEN_FILE", "/run/secrets/c")
    monkeypatch.setenv("KH_CONVERTER_URL", "ftp://convert")
    with pytest.raises(ValidationError, match="http or https"):
        load_settings()
    monkeypatch.setenv("KH_CONVERTER_URL", "https://convert:8090")
    s = load_settings()
    assert s.processing_enabled is True
    assert s.processing_ocr_lang == "eng+hun" and s.upload_concurrency == 2


def test_document_timeout_below_converter_timeout(monkeypatch):
    monkeypatch.setenv("KH_CONVERTER_TOKEN_FILE", "/run/secrets/c")
    monkeypatch.setenv("KH_CONVERTER_URL", "http://convert:8090")
    monkeypatch.setenv("KH_CONVERTER_TIMEOUT_SECONDS", "600")
    with pytest.raises(ValidationError, match="below KH_CONVERTER_TIMEOUT_SECONDS"):
        load_settings()
    monkeypatch.setenv("KH_CONVERTER_TIMEOUT_SECONDS", "601")
    assert load_settings().processing_enabled


def test_processing_disabled_and_bounds(monkeypatch):
    assert load_settings().processing_enabled is False
    monkeypatch.setenv("KH_PROCESSING_OCR_LANG", "english")
    with pytest.raises(ValidationError):
        load_settings()
    monkeypatch.setenv("KH_PROCESSING_OCR_LANG", "eng")
    monkeypatch.setenv("KH_PROCESSING_MAX_TOKENS", "64")
    with pytest.raises(ValidationError):
        load_settings()


def test_short_session_key(monkeypatch, tmp_path):
    key = tmp_path / "session.key"
    key.write_bytes(b"k" * 16 + b"\n")
    monkeypatch.setenv("KH_SESSION_KEY_FILE", str(key))
    with pytest.raises(ValidationError, match="KH_SESSION_KEY_FILE must hold at least 32 bytes"):
        Settings()
    key.write_bytes(b"k" * 32 + b"\n")
    monkeypatch.setenv("KH_WEB_APP", "false")
    monkeypatch.setenv("KH_READ_PAGE", "true")
    monkeypatch.setenv("KH_PUBLIC_URL", "https://hub.example.test")
    monkeypatch.setenv("KH_OIDC_ISSUER", "https://idp.example.test")
    monkeypatch.setenv("KH_OIDC_CLIENT_ID", "id")
    monkeypatch.setenv("KH_OIDC_CLIENT_SECRET_FILE", str(key))
    monkeypatch.setenv("KH_OIDC_ALLOWED_DOMAINS", "example.test")
    assert Settings().read_session_key() == b"k" * 32


def test_web_enabled_needs_oauth_and_key(monkeypatch, tmp_path):
    key = tmp_path / "session.key"
    key.write_bytes(b"k" * 32)
    secret = tmp_path / "secret"
    secret.write_text("s")
    monkeypatch.setenv("KH_SESSION_KEY_FILE", str(key))
    monkeypatch.setenv("KH_WEB_APP", "false")
    monkeypatch.setenv("KH_READ_PAGE", "true")
    with pytest.raises(ValidationError, match="need KH_PUBLIC_URL and the KH_OIDC_ settings"):
        Settings()
    monkeypatch.setenv("KH_READ_PAGE", "false")
    with pytest.raises(ValidationError, match="KH_WEB_APP and KH_READ_PAGE are false"):
        Settings()
    monkeypatch.delenv("KH_WEB_APP")
    monkeypatch.delenv("KH_READ_PAGE")
    monkeypatch.delenv("KH_SESSION_KEY_FILE")
    assert Settings().web_enabled is False
    monkeypatch.setenv("KH_SESSION_KEY_FILE", str(key))
    monkeypatch.setenv("KH_WEB_APP", "true")
    monkeypatch.setenv("KH_PUBLIC_URL", "https://hub.example.test")
    monkeypatch.setenv("KH_OIDC_ISSUER", "https://idp.example.test")
    monkeypatch.setenv("KH_OIDC_CLIENT_ID", "id")
    monkeypatch.setenv("KH_OIDC_CLIENT_SECRET_FILE", str(secret))
    monkeypatch.setenv("KH_OIDC_ALLOWED_DOMAINS", "example.test")
    monkeypatch.setenv("KH_CURSOR_KEY_FILE", str(secret))
    assert Settings().web_enabled is True
    monkeypatch.delenv("KH_SESSION_KEY_FILE")
    with pytest.raises(ValidationError, match="KH_SESSION_KEY_FILE is required"):
        Settings()
    monkeypatch.setenv("KH_WEB_APP", "false")
    assert Settings().web_enabled is False


def test_session_settings_bounds(monkeypatch):
    s = Settings()
    assert s.session_minutes == 480 and s.download_concurrency == 4 and s.admin_url is None
    for name, value in (
        ("KH_SESSION_MINUTES", "14"),
        ("KH_SESSION_MINUTES", "721"),
        ("KH_DOWNLOAD_CONCURRENCY", "0"),
        ("KH_DOWNLOAD_CONCURRENCY", "33"),
        ("KH_ADMIN_URL", "https://admin.example.test/x"),
    ):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValidationError):
            Settings()
        monkeypatch.delenv(name)
    for ok in ("15", "720"):
        monkeypatch.setenv("KH_SESSION_MINUTES", ok)
        assert Settings().session_minutes == int(ok)


def test_web_application_needs_the_cursor_key(monkeypatch, tmp_path):
    key = tmp_path / "session.key"
    key.write_bytes(b"s" * 48)
    cursor = tmp_path / "cursor.key"
    cursor.write_bytes(b"c" * 32)
    _oauth(monkeypatch)
    monkeypatch.setenv("KH_SESSION_KEY_FILE", str(key))
    monkeypatch.setenv("KH_WEB_APP", "true")
    monkeypatch.delenv("KH_CURSOR_KEY_FILE", raising=False)
    with pytest.raises(ValidationError, match="KH_CURSOR_KEY_FILE is required"):
        Settings()
    monkeypatch.setenv("KH_CURSOR_KEY_FILE", str(cursor))
    assert Settings().web_enabled is True


def test_mcp_audit_log_defaults_to_true(monkeypatch):
    assert Settings().mcp_audit_log is True
    monkeypatch.setenv("KH_MCP_AUDIT_LOG", "false")
    assert Settings().mcp_audit_log is False


def test_retrieval_limit_defaults_and_read_page_needs_the_session_key():
    s = load_settings()
    assert (s.mcp_max_hits, s.mcp_max_body_bytes, s.mcp_opens_per_hour) == (50, 1048576, 300)
    assert s.read_page is False and s.read_enabled is False
    assert s.web_app is False and s.mcp is True and s.portal_url is None


def test_zone_defaults():
    s = Settings()
    assert s.trust_zone == "public" and s.workers is True


def test_zone_values_are_bounded(monkeypatch):
    monkeypatch.setenv("KH_TRUST_ZONE", "private")
    with pytest.raises(ValidationError):
        Settings()


def test_local_zone_refuses_dcr_in_every_env(monkeypatch):
    for env in ("dev", "test", "prod"):
        _oauth(monkeypatch, KH_TRUST_ZONE="local", KH_ENV=env, KH_OAUTH_DCR="true")
        with pytest.raises(ValidationError, match="KH_TRUST_ZONE=local needs KH_OAUTH_DCR=false"):
            Settings()


def test_local_zone_needs_oauth_outside_dev_and_test(monkeypatch):
    monkeypatch.setenv("KH_TRUST_ZONE", "local")
    monkeypatch.setenv("KH_OAUTH_DCR", "false")
    monkeypatch.setenv("KH_ENV", "prod")
    with pytest.raises(ValidationError, match="KH_TRUST_ZONE=local needs OAuth"):
        Settings()
    for env in ("dev", "test"):
        monkeypatch.setenv("KH_ENV", env)
        assert Settings().trust_zone == "local"


def test_local_zone_starts_with_oauth_and_no_dcr(monkeypatch):
    _oauth(monkeypatch, KH_TRUST_ZONE="local", KH_OAUTH_DCR="false", KH_OAUTH_SCOPES="kh:read")
    s = Settings()
    assert s.trust_zone == "local" and s.oauth_enabled and s.oauth_dcr is False


@pytest.mark.parametrize("scopes", ["kh:read,kh:write", "kh:write", "kh:write,kh:read"])
def test_local_zone_refuses_any_scopes_but_read(monkeypatch, scopes):
    _oauth(monkeypatch, KH_TRUST_ZONE="local", KH_OAUTH_DCR="false", KH_OAUTH_SCOPES=scopes)
    with pytest.raises(ValidationError, match="KH_TRUST_ZONE=local needs KH_OAUTH_SCOPES=kh:read"):
        Settings()


def test_workers_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("KH_WORKERS", "false")
    assert Settings().workers is False


def test_converter_describe_groups(monkeypatch):
    assert load_settings().converter_describe_groups_set == frozenset()
    monkeypatch.setenv("KH_CONVERTER_DESCRIBE_GROUPS", " hr, Finance ,,hr")
    assert load_settings().converter_describe_groups_set == frozenset({"hr", "Finance"})
    monkeypatch.setenv("KH_CONVERTER_DESCRIBE_GROUPS", "")
    assert load_settings().converter_describe_groups_set == frozenset()


def test_dsn_requires_scram_for_a_network_host(monkeypatch, tmp_path):
    pw = tmp_path / "pw"
    pw.write_text("s3cret\n")
    monkeypatch.setenv("KH_DB_HOST", "kh-private-postgres")
    monkeypatch.setenv("KH_DB_APP_PASSWORD_FILE", str(pw))
    assert Settings().dsn("app") == (
        "host=kh-private-postgres port=5432 dbname=kh user=kh_app password=s3cret require_auth=scram-sha-256"
    )
    monkeypatch.delenv("KH_DB_APP_PASSWORD_FILE")
    assert "require_auth" not in Settings().dsn("app")


def test_processing_lane_settings_defaults(monkeypatch):
    s = load_settings()
    assert s.enhancement_max_queued == 10000 and s.enhancement_max_attempts == 3
    assert s.processing_keep_builds == 1 and s.processing_keep_days == 30
    assert s.enhancement_route_file is None and s.converter_enhance_url is None
    monkeypatch.setenv("KH_ENHANCEMENT_MAX_ATTEMPTS", "0")
    with pytest.raises(ValidationError):
        load_settings()
