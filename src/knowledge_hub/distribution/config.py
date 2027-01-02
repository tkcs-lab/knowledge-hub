"""``deployment.yaml``: the host settings of the distribution (plan 112, 3.5)."""

from __future__ import annotations

import ipaddress
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from knowledge_hub.distribution import versions
from knowledge_hub.docvlm_gate import settings as docvlm
from knowledge_hub.settings import check_public_url
from knowledge_hub.vlm_gate.settings import DEFAULT_PROMPT

GOOGLE_ISSUER_HOST = "accounts.google.com"


class DeploymentError(ValueError):
    """Each line of the message is ``deployment.yaml: <text>``."""


def _strict() -> ConfigDict:
    return ConfigDict(extra="forbid")


def _public_url(value: str | None, path: str) -> str | None:
    if value is not None:
        check_public_url(value, "prod", f"{path}.public_url")
    return value


def _oidc_errors(oidc: OidcConfig | None, path: str) -> list[str]:
    if oidc is None:
        return []
    errors = []
    if not oidc.allowed_domains:
        errors.append(f"{path}.oidc.allowed_domains must not be empty")
    host = (urlsplit(oidc.issuer).hostname or "").lower()
    if host == GOOGLE_ISSUER_HOST and not oidc.hosted_domains:
        errors.append(f"{path}.oidc.hosted_domains is required for a Google issuer")
    return errors


class OidcConfig(BaseModel):
    model_config = _strict()
    issuer: str
    client_id: str
    allowed_domains: list[str] = []
    hosted_domains: list[str] = []


NETWORKS_MAX = 8
RESERVED_NETWORKS = ("bridge", "host", "none", "default")
RESERVED_ALIASES = (
    "localhost",
    "postgres",
    "garage",
    "ollama",
    "kh-convert",
    "knowledge-hub-panel",
    "knowledge-hub-local",
    "kh-private-postgres",
    "kh-private-garage",
    "kh-private-ollama",
    "kh-private-convert",
    "kh-vlm-gate",
    "kh-private-vlm-gate",
    "kh-convert-enhance",
    "kh-private-convert-enhance",
    "kh-docvlm-gate",
    "kh-private-docvlm-gate",
)


class HubNetwork(BaseModel):
    model_config = _strict()
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
    aliases: list[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")]] = Field(
        min_length=1, max_length=8
    )


class HubConfig(BaseModel):
    model_config = _strict()
    bind_address: str = "127.0.0.1"
    port: int = Field(8080, ge=1, le=65535)
    public_url: str | None = None
    allowed_hosts: list[str] = []
    oidc: OidcConfig | None = None
    oauth_redirect_uris: list[str] = []
    oauth_scopes: list[Literal["kh:read", "kh:write"]] = ["kh:read", "kh:write"]
    web_app: bool = False
    read_page: bool | None = None  # null or absent: the value of web_app
    mcp: bool = True
    metrics: bool = False
    networks: list[HubNetwork] = Field([], max_length=NETWORKS_MAX)

    @model_validator(mode="before")
    @classmethod
    def _renamed(cls, data: Any) -> Any:
        if isinstance(data, dict) and "review_page" in data:
            raise ValueError("hub.review_page was renamed to hub.web_app")
        return data

    @property
    def read_page_on(self) -> bool:
        return self.web_app if self.read_page is None else self.read_page

    @field_validator("bind_address")
    @classmethod
    def _bind(cls, value: str) -> str:
        try:
            ipaddress.ip_address(value)
        except ValueError as exc:
            raise ValueError(f"hub.bind_address {value} is not an IPv4 or IPv6 address") from exc
        return value

    @field_validator("public_url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        return _public_url(value, "hub")

    @model_validator(mode="after")
    def _rules(self) -> HubConfig:
        errors = []
        if self.web_app and not (self.public_url and self.oidc):
            errors.append("hub.web_app needs hub.public_url and hub.oidc")
        if self.read_page and not self.web_app and not (self.public_url and self.oidc):
            errors.append("hub.read_page needs hub.public_url and hub.oidc")
        errors += _oidc_errors(self.oidc, "hub")
        if "kh:read" not in self.oauth_scopes:
            errors.append("hub.oauth_scopes must include kh:read")
        if self.oauth_redirect_uris and not self.oidc:
            errors.append("hub.oauth_redirect_uris needs hub.oidc")
        for i, uri in enumerate(self.oauth_redirect_uris):
            if not _redirect_uri_ok(uri):
                errors.append(
                    f"hub.oauth_redirect_uris[{i}] must be an https URL "
                    "without query, fragment or credentials"
                )
        errors += _network_errors(self.networks)
        if errors:
            raise ValueError("\n".join(errors))
        return self


def _network_errors(networks: list[HubNetwork]) -> list[str]:
    errors = []
    seen: set[str] = set()
    for i, net in enumerate(networks):
        if net.name in RESERVED_NETWORKS or net.name.startswith("knowledge-hub_"):
            errors.append(f"hub.networks[{i}].name {net.name} is reserved")
        elif net.name in seen:
            errors.append(f"hub.networks: {net.name} is listed twice")
        seen.add(net.name)
        for alias in net.aliases:
            if alias in RESERVED_ALIASES:
                errors.append(f"hub.networks[{i}].aliases: {alias} is reserved")
    return errors


def _redirect_uri_ok(uri: str) -> bool:
    if any(c.isspace() or c == "," for c in uri):
        return False
    try:
        parts = urlsplit(uri)
        parts.port  # noqa: B018 - raises on an invalid port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and bool(parts.hostname)
        and "@" not in parts.netloc
        and not parts.query
        and not parts.fragment
        and "?" not in uri
        and "#" not in uri
    )


class PanelConfig(BaseModel):
    model_config = _strict()
    enabled: bool = False
    port: int = Field(8081, ge=1, le=65535)
    public_url: str | None = None
    oidc: OidcConfig | None = None

    @field_validator("public_url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        return _public_url(value, "panel")

    @model_validator(mode="after")
    def _rules(self) -> PanelConfig:
        errors = []
        if self.enabled and not (self.public_url and self.oidc):
            errors.append("panel.enabled needs panel.public_url and panel.oidc")
        errors += _oidc_errors(self.oidc, "panel")
        if errors:
            raise ValueError("\n".join(errors))
        return self


class LocalHubConfig(BaseModel):
    model_config = _strict()
    enabled: bool = False
    bind_address: str = "127.0.0.1"
    port: int = Field(8082, ge=1, le=65535)
    public_url: str | None = None
    allowed_hosts: list[str] = []
    embedding_is_local: bool = False
    web_app: bool = True
    read_page: bool = True
    mcp: bool = True

    @field_validator("bind_address")
    @classmethod
    def _bind(cls, value: str) -> str:
        try:
            ip = ipaddress.ip_address(value)
        except ValueError as exc:
            raise ValueError(f"local_hub.bind_address {value} is not an IPv4 or IPv6 address") from exc
        if ip.is_unspecified or not (ip.is_loopback or ip.is_private):
            raise ValueError(f"local_hub.bind_address {value} must be a loopback or private address")
        return value

    @field_validator("public_url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        return _public_url(value, "local_hub")


class DirectorySettings(BaseModel):
    model_config = _strict()
    google_subject: str | None = None
    keycloak_url: str | None = None
    keycloak_realm: str | None = None
    keycloak_client_id: str | None = None


_MEMORY_UNITS = {
    "": 1,
    "b": 1,
    "k": 1024,
    "kb": 1024,
    "m": 1024**2,
    "mb": 1024**2,
    "g": 1024**3,
    "gb": 1024**3,
    "tb": 1024**4,
}


def memory_bytes(text: str) -> int:
    """Bytes in a size such as ``7g`` or ``256MB`` (powers of 1024, no unit means bytes)."""
    digits = text.rstrip("bBkKmMgGtT")
    return int(digits) * _MEMORY_UNITS[text[len(digits) :].lower()]


_GROUP = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")]


def _bad_gate_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port  # raises ValueError for a non-numeric or out-of-range port
    except ValueError:
        return True
    return (
        parts.scheme not in ("http", "https")
        or not host
        or port == 0
        or "@" in parts.netloc
        or bool(parts.query)
        or bool(parts.fragment)
        or "?" in url
        or "#" in url
    )


class PictureDescriptionConfig(BaseModel):
    """``converter.picture_description`` (plan 130, 3.8); off by default."""

    model_config = _strict()
    enabled: bool = False
    url: str | None = Field(None, min_length=1)
    model: str | None = Field(None, min_length=1)
    response_model: str | None = Field(None, min_length=1)
    model_revision: str = ""
    prompt: str = Field(DEFAULT_PROMPT, min_length=1)
    groups: list[_GROUP] = []
    timeout_seconds: int = Field(60, ge=5, le=120)
    max_pictures: int = Field(10, ge=1, le=50)
    min_area: float = Field(0.05, ge=0, le=1)
    max_seconds: int = Field(180, ge=10, le=180)
    max_output_tokens: int = Field(1024, ge=64, le=4096)
    max_total_tokens: int = Field(10000, ge=100, le=100000)
    reasoning_effort: Literal["none", "low", "medium", "high"] = "none"

    @model_validator(mode="after")
    def _rules(self) -> PictureDescriptionConfig:
        errors = []
        p = "converter.picture_description"
        if self.url and _bad_gate_url(self.url):
            errors.append(f"{p}.url must be an http or https URL without credentials, query or fragment")
        if self.enabled:
            if not self.url:
                errors.append(f"{p}.url is required when {p}.enabled is true")
            if not self.model:
                errors.append(f"{p}.model is required when {p}.enabled is true")
            if not self.groups:
                errors.append(f"{p}.groups needs at least one group when {p}.enabled is true")
        if errors:
            raise ValueError("\n".join(errors))
        return self


def _abs_path(value: str | None) -> bool:
    return value is None or (value.startswith("/") and ".." not in value.split("/") and len(value) > 1)


class UpstreamConfig(BaseModel):
    """``converter.enhancement.upstream``: the second hop behind a router (plan 163, 3.10)."""

    model_config = _strict()
    endpoint: str = Field(min_length=1)
    ca_file: str = Field(min_length=1)


def _enhancement_endpoint_error(url: str, path: str, same_host: bool) -> str | None:
    """Why the gate would refuse ``url``, as ``<path>: <reason>``; None when it would take it."""
    try:
        docvlm._check_endpoint(url, same_host)
    except docvlm.SettingsError as exc:
        return f"{path} is refused ({exc.code})"
    return None


class EnhancementConfig(BaseModel):
    """``converter.enhancement`` (plan 163, 3.10): full-page recognition by a model, through its own gate.

    Off by default. Nothing here has a default address or model name; every combination that is incomplete
    or reaches a public address is refused with its key.
    """

    model_config = _strict()
    enabled: bool = False
    endpoint: str | None = Field(None, min_length=1)
    model: str | None = Field(None, min_length=1)
    # what the operator declares about the model behind ``model`` (IR05): the revision of its weights and the
    # release of the runtime that serves it; both go into the recognition fingerprint of enhanced results, so
    # a changed declaration marks earlier results outdated. Declarations, not observations or attestations
    model_revision: str | None = Field(None, min_length=1, max_length=200, pattern=r"^[\x21-\x7e]+$")
    model_runtime: str | None = Field(None, min_length=1, max_length=300, pattern=r"^[\x20-\x7e]+$")
    router: Literal["none", "bifrost"] = "none"
    router_provider: str | None = Field(None, min_length=1)
    router_local_only: bool = False
    upstream: UpstreamConfig | None = None
    confidential: bool = False
    confidential_endpoints: list[str] = []
    same_host: bool = False
    ca_file: str | None = Field(None, min_length=1)
    groups: list[_GROUP] = []
    max_image_bytes: int = Field(16 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    timeout_seconds: int = Field(180, ge=1, le=1800)

    @model_validator(mode="after")
    def _rules(self) -> EnhancementConfig:
        p = "converter.enhancement"
        errors: list[str] = []
        if not self.enabled:
            # a switched-off block carries no setting that could be mistaken for a working route
            used = [
                k
                for k in (
                    "endpoint", "model", "model_revision", "model_runtime", "router_provider", "upstream",
                    "ca_file",
                )
                if getattr(self, k) is not None
            ]
            used += [k for k in ("confidential", "same_host", "router_local_only") if getattr(self, k)]
            used += [k for k in ("confidential_endpoints", "groups") if getattr(self, k)]
            if self.router != "none":
                used.append("router")
            errors += [f"{p}.{k} is only valid with {p}.enabled" for k in used]
            if errors:
                raise ValueError("\n".join(errors))
            return self
        if not self.endpoint:
            errors.append(f"{p}.endpoint is required when {p}.enabled is true")
        if not self.model:
            errors.append(f"{p}.model is required when {p}.enabled is true")
        if self.endpoint:
            reason = _enhancement_endpoint_error(self.endpoint, f"{p}.endpoint", self.same_host)
            if reason:
                errors.append(reason)
        https = bool(self.endpoint) and urlsplit(self.endpoint).scheme == "https"
        if https and not self.ca_file:
            errors.append(f"{p}.ca_file is required with an https {p}.endpoint")
        if self.ca_file and not https:
            errors.append(f"{p}.ca_file is only valid with an https {p}.endpoint")
        if not _abs_path(self.ca_file):
            errors.append(f"{p}.ca_file must be an absolute path")
        if self.router == "none":
            for key in ("router_provider", "upstream"):
                if getattr(self, key) is not None:
                    errors.append(f"{p}.{key} is only valid with {p}.router bifrost")
            if self.router_local_only:
                errors.append(f"{p}.router_local_only is only valid with {p}.router bifrost")
        else:
            if not self.router_provider:
                errors.append(f"{p}.router_provider is required with {p}.router bifrost")
            if self.upstream is None:
                errors.append(f"{p}.upstream is required with {p}.router bifrost")
        if self.upstream is not None:
            up = self.upstream
            if urlsplit(up.endpoint).scheme != "https":
                errors.append(f"{p}.upstream.endpoint must be an https URL")
            else:
                reason = _enhancement_endpoint_error(up.endpoint, f"{p}.upstream.endpoint", False)
                if reason:
                    errors.append(reason)
            if not _abs_path(up.ca_file):
                errors.append(f"{p}.upstream.ca_file must be an absolute path")
        for i, entry in enumerate(self.confidential_endpoints):
            if _enhancement_endpoint_error(entry, f"{p}.confidential_endpoints[{i}]", self.same_host):
                errors.append(f"{p}.confidential_endpoints[{i}] must be an address the gate accepts")
        if self.confidential:
            if self.endpoint and self.endpoint not in self.confidential_endpoints:
                errors.append(f"{p}.confidential needs {p}.endpoint listed in {p}.confidential_endpoints")
            if not self.groups:
                errors.append(f"{p}.groups needs at least one group when {p}.confidential is true")
            if not (https or self.same_host):
                errors.append(f"{p}.confidential needs an https endpoint with {p}.ca_file or {p}.same_host")
            if self.router != "none" and not self.router_local_only:
                errors.append(f"{p}.router_local_only must be true for {p}.confidential with a router")
        else:
            if self.confidential_endpoints:
                errors.append(f"{p}.confidential_endpoints is only valid with {p}.confidential")
            if self.groups:
                errors.append(f"{p}.groups is only valid with {p}.confidential")
        if self.same_host and self.endpoint:
            host = urlsplit(self.endpoint).hostname or ""
            if host not in docvlm.SAME_HOST_NAMES:
                errors.append(
                    f"{p}.same_host needs an endpoint on one of: " + ", ".join(sorted(docvlm.SAME_HOST_NAMES))
                )
        if errors:
            raise ValueError("\n".join(errors))
        return self


class ConverterConfig(BaseModel):
    model_config = _strict()
    enabled: bool = False
    image: str | None = None
    picture_description: PictureDescriptionConfig = PictureDescriptionConfig()
    enhancement: EnhancementConfig = EnhancementConfig()

    @model_validator(mode="after")
    def _exclusive(self) -> ConverterConfig:
        errors = []
        if self.enabled and self.image:
            errors.append("converter.enabled and converter.image are mutually exclusive")
        if self.picture_description.enabled and not (self.enabled or self.image):
            errors.append("converter.picture_description.enabled needs converter.enabled or converter.image")
        if self.enhancement.enabled and not (self.enabled or self.image):
            errors.append("converter.enhancement.enabled needs converter.enabled or converter.image")
        if errors:
            raise ValueError("\n".join(errors))
        return self


def _bad_embedding_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port  # raises ValueError for a non-numeric or out-of-range port
    except ValueError:
        return True
    return (
        parts.scheme not in ("http", "https")
        or not host
        or port == 0
        or "@" in parts.netloc
        or parts.path not in ("", "/")
        or bool(parts.query)
        or bool(parts.fragment)
    )


class EmbeddingConfig(BaseModel):
    model_config = _strict()
    mode: Literal["managed", "external"] = "managed"
    url: str | None = None
    model: str = Field(versions.EMBED_MODEL, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
    pull_missing: bool = False
    model_digest: str | None = Field(None, pattern=r"^(sha256:)?[0-9a-f]{12,64}$")
    groups: list[_GROUP] | None = None

    @model_validator(mode="after")
    def _rules(self) -> EmbeddingConfig:
        errors = []
        managed = self.mode == "managed"
        if not managed and not self.url:
            errors.append("embedding.url is required with embedding.mode external")
        if managed and self.url:
            errors.append("embedding.url is only valid with embedding.mode external")
        if managed and self.pull_missing:
            errors.append("embedding.pull_missing is only valid with embedding.mode external")
        if managed and self.model != versions.EMBED_MODEL:
            errors.append(f"embedding.model must be {versions.EMBED_MODEL} with embedding.mode managed")
        if not managed and not (self.model == "bge-m3" or self.model.startswith("bge-m3:")):
            errors.append("embedding.model must be a bge-m3 model (1024 dimensions)")
        if managed and self.model_digest is not None:
            errors.append("embedding.model_digest is only valid with embedding.mode external")
        if managed and self.groups is not None:
            errors.append("embedding.groups is only valid with embedding.mode external")
        if self.url and _bad_embedding_url(self.url):
            errors.append(
                "embedding.url must be an http or https URL without credentials, path, query or fragment"
            )
        if errors:
            raise ValueError("\n".join(errors))
        return self


class ResourcesConfig(BaseModel):
    model_config = _strict()
    ollama_memory: str = Field("3g", pattern=r"^[1-9][0-9]*[bkmgBKMG]?$")
    converter_memory: str = Field("7g", pattern=r"^[1-9][0-9]*[bkmgBKMG]?$")
    hub_memory: str = Field("3g", pattern=r"^[1-9][0-9]*[bkmgBKMG]?$")
    postgres_memory: str = Field("2g", pattern=r"^[1-9][0-9]*[bkmgBKMG]?$")
    garage_memory: str = Field("512m", pattern=r"^[1-9][0-9]*[bkmgBKMG]?$")
    converter_cpus: float = Field(4.0, ge=0.5, le=64)
    postgres_shared_buffers: str = Field("256MB", pattern=r"^[1-9][0-9]*(kB|MB|GB|TB)?$")

    @model_validator(mode="after")
    def _converter_floor(self) -> ResourcesConfig:
        if memory_bytes(self.converter_memory) < 3 * 1024**3:
            raise ValueError("resources.converter_memory must be at least 3g")
        if memory_bytes(self.postgres_shared_buffers) >= memory_bytes(self.postgres_memory):
            raise ValueError("resources.postgres_shared_buffers must be below resources.postgres_memory")
        return self


class BackupConfig(BaseModel):
    model_config = _strict()
    keep: int = Field(7, ge=1, le=365)


LOCAL_RENAMED = (
    "local was renamed to local_hub: rename the block; to upgrade, write the new file as "
    'deployment.yaml.next and follow "Breaking configuration change" in the runbook'
)


class DeploymentConfig(BaseModel):
    model_config = _strict()
    version: Literal[1]
    hub: HubConfig = HubConfig()
    panel: PanelConfig = PanelConfig()
    local_hub: LocalHubConfig = LocalHubConfig()
    public_bind: bool = False
    directory: DirectorySettings = DirectorySettings()
    converter: ConverterConfig = ConverterConfig()
    embedding: EmbeddingConfig = EmbeddingConfig()
    resources: ResourcesConfig = ResourcesConfig()
    backup: BackupConfig = BackupConfig()

    @model_validator(mode="before")
    @classmethod
    def _renamed(cls, data: Any) -> Any:
        if isinstance(data, dict) and "local" in data:
            raise ValueError(LOCAL_RENAMED)
        return data

    @model_validator(mode="after")
    def _loopback(self) -> DeploymentConfig:
        if not self.public_bind and not ipaddress.ip_address(self.hub.bind_address).is_loopback:
            raise ValueError(
                f"hub.bind_address {self.hub.bind_address} is not loopback; "
                "set public_bind: true to publish on it"
            )
        return self

    @model_validator(mode="after")
    def _local(self) -> DeploymentConfig:
        local = self.local_hub
        if not local.enabled:
            return self
        errors = []
        if self.hub.oidc is None:
            errors.append("local_hub.enabled needs hub.oidc")
        if not (local.web_app or local.read_page or local.mcp):
            errors.append("local_hub.enabled needs at least one of web_app, read_page and mcp")
        if local.port == self.hub.port:
            errors.append("local_hub.port must differ from hub.port")
        if local.port == self.panel.port:
            errors.append("local_hub.port must differ from panel.port")
        if not local.public_url:
            errors.append("local_hub.public_url is required with local_hub.enabled")
        else:
            host = (urlsplit(local.public_url).hostname or "").lower()
            for name, other in (("hub", self.hub.public_url), ("panel", self.panel.public_url)):
                if other and host == (urlsplit(other).hostname or "").lower():
                    errors.append(f"local_hub.public_url host must differ from {name}.public_url")
        if errors:
            raise ValueError("\n".join(errors))
        return self


def _lines(exc: ValidationError) -> list[str]:
    lines: list[str] = []
    for err in exc.errors():
        if err["type"] == "value_error":
            msg = err["msg"].removeprefix("Value error, ")
            lines += msg.splitlines()
        else:
            where = ".".join(str(p) for p in err["loc"])
            lines.append(f"{where}: {err['msg']}" if where else err["msg"])
    return lines


def load_deployment(text: str) -> DeploymentConfig:
    try:
        data: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise DeploymentError("deployment.yaml: invalid YAML") from exc
    if not isinstance(data, dict):
        raise DeploymentError("deployment.yaml: top level must be a mapping")
    try:
        return DeploymentConfig.model_validate(data)
    except ValidationError as exc:
        raise DeploymentError("\n".join(f"deployment.yaml: {line}" for line in _lines(exc))) from exc
