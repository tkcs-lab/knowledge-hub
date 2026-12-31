"""Environment settings (prefix ``KH_``). Secrets are read from files, never from variables."""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger(__name__)


class DevIdentity(BaseModel):
    sub: str
    principal_type: Literal["claude_client", "n8n_workflow"]
    audiences: list[str] = []
    email: str | None = None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KH_", extra="ignore")

    env: Literal["dev", "test", "prod"] = "prod"
    trust_zone: Literal["public", "local"] = "public"
    workers: bool = True
    dev_identity: DevIdentity | None = None
    allowed_hosts: str = ""
    max_body_bytes: int = 1048576

    db_host: str = "postgres"
    db_port: int = 5432
    db_name: str = "kh"
    db_migrator_password_file: Path | None = None
    db_app_password_file: Path | None = None
    db_indexer_password_file: Path | None = None
    db_review_password_file: Path | None = None

    config_file: Path | None = None
    config_watch_seconds: int = Field(10, ge=0, le=3600)
    branding_dir: Path | None = None
    webui_dir: Path | None = None

    embed_provider: Literal["ollama", "http", "fake"] = "ollama"
    ollama_url: str | None = None
    ollama_pull: bool = True
    embed_model: str = "bge-m3"
    embed_dim: int = 1024
    embed_http_url: str | None = None
    embed_http_token_file: Path | None = None
    embed_http_allowed_audiences: str = "all"
    embed_allowed_audiences: str | None = None  # Ollama: groups whose text may be embedded; None is all

    s3_endpoint: str | None = None
    s3_bucket: str | None = None
    s3_access_key_file: Path | None = None
    s3_secret_key_file: Path | None = None
    s3_region: str = "garage"

    cursor_key_file: Path | None = None
    chunker_version: int = 1
    rrf_k: int = 60
    search_pool: int = 50
    search_min_similarity: float = Field(0.0, ge=0.0, le=1.0)
    stale_weight: float = 0.5
    review_overdue_half_life_days: int = Field(0, ge=0, le=36500)
    review_overdue_floor: float = Field(0.5, ge=0.0, le=1.0)
    similar_limit: int = Field(3, ge=0, le=10)
    similar_min_score: float = Field(0.5, ge=0.0, le=1.0)
    search_max_offset: int = 100
    max_record_bytes: int = 1048576
    default_review_days: int = Field(365, ge=1, le=3650)
    rate_limit_per_min: int = 120
    mcp_max_hits: int = Field(50, ge=1, le=200)
    mcp_max_body_bytes: int = Field(1048576, ge=1024, le=4194304)
    mcp_opens_per_hour: int = Field(300, ge=0, le=100000)
    metrics_token_file: Path | None = None
    usage_log: bool = True
    mcp_audit_log: bool = True
    usage_retention_days: int = Field(default=180, ge=1, le=3650)
    query_timeout_ms: int = Field(3000, ge=100, le=5000)
    query_max_rows: int = Field(1000, ge=1, le=5000)
    dataset_history_days: int = Field(730, ge=1, le=36500)
    record_purge_days: int = Field(30, ge=1, le=3650)
    document_purge_days: int = Field(90, ge=1, le=3650)
    bi_enabled: bool = False

    public_url: str | None = None
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret_file: Path | None = None
    oidc_allowed_domains: str = ""
    oidc_hosted_domains: str = ""
    oauth_dcr: bool = True
    oauth_redirect_allowlist: str = (
        "https://claude.ai/api/mcp/auth_callback,http://localhost,http://127.0.0.1"
    )
    oauth_scopes: str = "kh:read,kh:write"
    oauth_access_ttl_seconds: int = Field(3600, ge=300, le=86400)
    oauth_refresh_ttl_days: int = Field(30, ge=1, le=365)
    oauth_max_clients: int = Field(200, ge=1, le=10000)
    oauth_register_per_min: int = Field(30, ge=1, le=1000)
    oauth_authorize_per_min: int = Field(600, ge=1, le=100000)

    review_session_minutes: int = Field(60, ge=5, le=60)
    web_app: bool = False
    read_page: bool = False
    mcp: bool = True
    portal_url: str | None = None

    session_key_file: Path | None = None
    session_minutes: int = Field(480, ge=15, le=720)
    admin_url: str | None = None
    download_concurrency: int = Field(4, ge=1, le=32)

    directory_view_seconds: int = Field(30, ge=5, le=600)
    directory_google_credentials_file: Path | None = None
    directory_google_subject: str | None = None
    directory_keycloak_url: str | None = None
    directory_keycloak_realm: str | None = None
    directory_keycloak_client_id: str | None = None
    directory_keycloak_client_secret_file: Path | None = None
    directory_keycloak_subgroups: bool = False

    setup_pg_admin_dsn_file: Path | None = None

    converter_url: str | None = None
    converter_token_file: Path | None = None
    converter_timeout_seconds: int = Field(900, ge=60, le=7200)
    converter_max_response_bytes: int = Field(67108864, ge=1048576, le=268435456)
    max_original_bytes: int = Field(52428800, ge=1, le=209715200)
    upload_concurrency: int = Field(2, ge=1, le=8)
    upload_ttl_hours: int = Field(24, ge=1, le=168)
    uploads_per_key: int = Field(50, ge=1, le=1000)
    processing_ocr_lang: str = Field("eng+hun", pattern=r"^[a-z]{3}(\+[a-z]{3})*$")
    processing_max_pages: int = Field(1000, ge=1, le=5000)
    processing_max_tokens: int = Field(512, ge=128, le=2048)
    processing_document_timeout: int = Field(600, ge=30, le=7200)
    processing_lease_seconds: int = Field(1200, ge=120, le=14400)
    converter_describe_groups: str = ""
    enhancement_route_file: Path | None = None
    enhancement_max_queued: int = Field(10000, ge=1, le=1000000)
    enhancement_max_attempts: int = Field(3, ge=1, le=10)
    converter_enhance_url: str | None = None
    converter_enhance_token_file: Path | None = None
    processing_keep_builds: int = Field(1, ge=1, le=20)
    processing_keep_days: int = Field(30, ge=1, le=3650)

    @field_validator("dev_identity", mode="before")
    @classmethod
    def _parse_dev_identity(cls, v):
        if isinstance(v, str):
            if not v.strip():
                return None
            try:
                return json.loads(v)
            except json.JSONDecodeError as exc:
                raise ValueError(f"KH_DEV_IDENTITY is not valid JSON: {exc}") from exc
        return v

    @model_validator(mode="after")
    def _check_env_rules(self) -> Settings:
        if self.env == "prod" and self.dev_identity is not None:
            raise ValueError("KH_DEV_IDENTITY is set while KH_ENV=prod; refusing to start")
        if self.embed_provider == "fake" and self.env not in ("dev", "test"):
            raise ValueError("KH_EMBED_PROVIDER=fake is only allowed when KH_ENV is dev or test")
        oidc = (self.public_url, self.oidc_issuer, self.oidc_client_id, self.oidc_client_secret_file)
        if any(v is not None and v != "" for v in oidc) and not all(v is not None and v != "" for v in oidc):
            raise ValueError("KH_OIDC_* and KH_PUBLIC_URL must be set together")
        if self.public_url:
            self._check_public_url(self.public_url)
        if self.oauth_enabled:
            if not self.allowed_domains_tuple:
                raise ValueError("KH_OIDC_ALLOWED_DOMAINS is required when OAuth is on")
            issuer_host = (urlsplit(self.oidc_issuer or "").hostname or "").lower()
            if issuer_host == "accounts.google.com" and not self.hosted_domains_tuple:
                raise ValueError("KH_OIDC_HOSTED_DOMAINS is required for a Google issuer")
            if self.dev_identity is not None:
                raise ValueError("KH_DEV_IDENTITY must not be set while OAuth is on")
        if self.trust_zone == "local":
            if self.oauth_dcr:
                raise ValueError("KH_TRUST_ZONE=local needs KH_OAUTH_DCR=false")
            if not self.oauth_enabled and self.env not in ("dev", "test"):
                raise ValueError("KH_TRUST_ZONE=local needs OAuth")
            if self.oauth_enabled and self.oauth_scopes_tuple != ("kh:read",):
                raise ValueError("KH_TRUST_ZONE=local needs KH_OAUTH_SCOPES=kh:read")
        scopes = self.oauth_scopes_tuple
        if not set(scopes) <= {"kh:read", "kh:write"} or "kh:read" not in scopes:
            raise ValueError("KH_OAUTH_SCOPES must be a subset of kh:read,kh:write that includes kh:read")
        if self.admin_url:
            check_public_url(self.admin_url, self.env, "KH_ADMIN_URL")
        elif self.admin_url == "":
            self.admin_url = None
        if self.session_key_file is not None and self.session_key_file.is_file():
            self.read_session_key()
        if self.session_key_file is not None and "web_app" not in self.model_fields_set:
            raise ValueError("KH_SESSION_KEY_FILE is set: set KH_WEB_APP to true or false")
        if self.session_key_file is not None and not self.web_app and not self.read_page:
            raise ValueError("KH_SESSION_KEY_FILE is set but KH_WEB_APP and KH_READ_PAGE are false")
        if (self.web_app or self.read_page) and not self.oauth_enabled:
            raise ValueError("KH_WEB_APP and KH_READ_PAGE need KH_PUBLIC_URL and the KH_OIDC_ settings")
        if (self.web_app or self.read_page) and self.session_key_file is None:
            raise ValueError("KH_SESSION_KEY_FILE is required when KH_WEB_APP or KH_READ_PAGE is true")
        if self.web_enabled and self.cursor_key_file is None:
            raise ValueError("KH_CURSOR_KEY_FILE is required when the web application is on")
        if self.portal_url == "":
            self.portal_url = None
        if self.portal_url is not None:
            check_public_url(self.portal_url, self.env, "KH_PORTAL_URL")
            if self.trust_zone == "local":
                raise ValueError("KH_PORTAL_URL is only for the public zone")
            if self.portal_url == self.public_url:
                raise ValueError("KH_PORTAL_URL must differ from KH_PUBLIC_URL")
        if self.converter_url == "":
            self.converter_url = None
        if (self.converter_url is None) != (self.converter_token_file is None):
            raise ValueError("KH_CONVERTER_URL and KH_CONVERTER_TOKEN_FILE are set together")
        if self.converter_url is not None:
            if not re.match(r"^https?://[^/\s]+", self.converter_url):
                raise ValueError("KH_CONVERTER_URL must be an http or https URL")
            if self.processing_document_timeout >= self.converter_timeout_seconds:
                raise ValueError(
                    "KH_PROCESSING_DOCUMENT_TIMEOUT must be below KH_CONVERTER_TIMEOUT_SECONDS"
                )
        if self.converter_enhance_url == "":
            self.converter_enhance_url = None
        if (self.converter_enhance_url is None) != (self.converter_enhance_token_file is None):
            raise ValueError("KH_CONVERTER_ENHANCE_URL and KH_CONVERTER_ENHANCE_TOKEN_FILE are set together")
        enhance = self.converter_enhance_url
        if enhance is not None and not re.match(r"^https?://[^/\s]+", enhance):
            raise ValueError("KH_CONVERTER_ENHANCE_URL must be an http or https URL")
        return self

    def _check_public_url(self, url: str) -> None:
        check_public_url(url, self.env, "KH_PUBLIC_URL")

    @property
    def branding_directory(self) -> Path | None:
        """``KH_BRANDING_DIR``, else ``<directory of KH_CONFIG_FILE>/branding``; None without either."""
        if self.branding_dir is not None:
            return self.branding_dir
        if self.config_file is not None:
            return self.config_file.parent / "branding"
        return None

    @property
    def webui_directory(self) -> Path:
        """``KH_WEBUI_DIR``, else the ``knowledge_hub/webui/dist`` package directory."""
        if self.webui_dir is not None:
            return self.webui_dir
        return Path(__file__).parent / "webui" / "dist"

    @property
    def processing_enabled(self) -> bool:
        return bool(self.converter_url)

    @property
    def review_enabled(self) -> bool:
        return self.web_enabled and self.db_review_password_file is not None

    @property
    def read_enabled(self) -> bool:
        return self.oauth_enabled and self.read_page and self.session_key_file is not None

    @property
    def web_enabled(self) -> bool:
        return self.oauth_enabled and self.web_app and self.session_key_file is not None

    def read_session_key(self) -> bytes:
        """The browser session key: ``KH_SESSION_KEY_FILE``, at least 32 bytes after stripping whitespace."""
        if self.session_key_file is None:
            raise ValueError("KH_SESSION_KEY_FILE is required")
        key = self.session_key_file.read_bytes().strip()
        if len(key) < 32:
            raise ValueError("KH_SESSION_KEY_FILE must hold at least 32 bytes")
        return key

    @property
    def oauth_enabled(self) -> bool:
        return all(
            v is not None and v != ""
            for v in (self.public_url, self.oidc_issuer, self.oidc_client_id, self.oidc_client_secret_file)
        )

    @property
    def resource_url(self) -> str | None:
        return f"{self.public_url}/mcp" if self.public_url else None

    @property
    def allowed_domains_tuple(self) -> tuple[str, ...]:
        return _csv(self.oidc_allowed_domains)

    @property
    def converter_describe_groups_set(self) -> frozenset[str]:
        """Audiences whose pictures get descriptions (``KH_CONVERTER_DESCRIBE_GROUPS``); empty means off."""
        return frozenset(p for p in (x.strip() for x in self.converter_describe_groups.split(",")) if p)

    @property
    def hosted_domains_tuple(self) -> tuple[str, ...]:
        return _csv(self.oidc_hosted_domains)

    @property
    def oauth_scopes_tuple(self) -> tuple[str, ...]:
        return _csv(self.oauth_scopes)

    @property
    def redirect_allowlist_tuple(self) -> tuple[str, ...]:
        return _csv(self.oauth_redirect_allowlist)

    def dsn(self, role: Literal["migrator", "app", "indexer", "review"]) -> str:
        """Build a libpq key/value DSN for ``kh_<role>``."""
        password_file = {
            "migrator": self.db_migrator_password_file,
            "app": self.db_app_password_file,
            "indexer": self.db_indexer_password_file,
            "review": self.db_review_password_file,
        }[role]
        parts = {
            "host": self.db_host,
            "port": str(self.db_port),
            "dbname": self.db_name,
            "user": f"kh_{role}",
        }
        if password_file is not None:
            parts["password"] = password_file.read_text().strip()
            if not self.db_host.startswith("/"):
                # over the network a stand-in server must not get the password in clear or as an md5 challenge
                parts["require_auth"] = "scram-sha-256"
        return " ".join(f"{k}={_quote(v)}" for k, v in parts.items())


def check_public_url(url: str, env: str, name: str) -> None:
    msg = f"{name} must be an https URL without a path"
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # noqa: B018 - raises on a bad port
    except ValueError as exc:
        raise ValueError(msg) from exc
    if not host or parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError(msg)
    if parts.path or parts.query or parts.fragment or url.endswith(("/", "?", "#")):
        raise ValueError(msg)
    if parts.scheme == "https":
        return
    loopback = host in ("localhost", "127.0.0.1", "::1")
    if parts.scheme == "http" and loopback and env in ("dev", "test"):
        return
    raise ValueError(msg)


def _csv(value: str) -> tuple[str, ...]:
    return tuple(p for p in (x.strip().lower() for x in value.split(",")) if p)


def _quote(value: str) -> str:
    if value and not any(c in value for c in " '\\"):
        return value
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


_review_key_warned = False


def load_settings() -> Settings:
    global _review_key_warned
    settings = Settings()
    if os.environ.get("KH_REVIEW_KEY_FILE") and not _review_key_warned:
        _review_key_warned = True
        log.warning("KH_REVIEW_KEY_FILE is no longer used")
    return settings
