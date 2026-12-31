"""Gate settings, read from ``KHD_*`` variables; secrets are files (plan 163, 3.10 and 3.14).

``KHD_ENDPOINT`` is the chat completions URL of the one approved endpoint, for example
``https://model.internal:8443/v1/chat/completions``; its model list is the same path with ``models`` in place
of ``chat/completions``. Plain ``http`` is accepted only for an endpoint on the same machine:
``KHD_SAME_HOST=true`` and one of the host names of :data:`SAME_HOST_NAMES`. Every other ``http`` address
is refused with ``plaintext_route``, whatever ``KHD_SAME_HOST`` says.
``https`` needs the pinned authority ``KHD_CA_FILE``.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import ssl
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

MIN_TOKEN_BYTES = 32
SAME_HOST_NAMES = frozenset({"host.docker.internal", "127.0.0.1", "::1"})
ROUTERS = ("none", "bifrost")
CHAT_SUFFIX = "/chat/completions"
_HASH = re.compile(r"^[0-9a-f]{64}$")


class SettingsError(ValueError):
    """A setting is missing or invalid; ``code`` is fixed, the message names the setting, never a secret."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class Settings:
    endpoint: str
    api_key: str = field(default="", repr=False)
    token: bytes = field(default=b"", repr=False)
    model: str = ""
    ca_file: str = ""
    ca_sha256: str = ""
    same_host: bool = False
    router: str = "none"
    router_provider: str = ""
    prompt_hashes: frozenset[str] = frozenset()
    timeout_seconds: float = 180.0
    max_image_bytes: int = 16 * 1024 * 1024
    concurrency: int = 1
    port: int = 8092

    @property
    def scheme(self) -> str:
        return urlsplit(self.endpoint).scheme

    @property
    def host(self) -> str:
        return urlsplit(self.endpoint).hostname or ""

    @property
    def port_number(self) -> int:
        parts = urlsplit(self.endpoint)
        return parts.port or (443 if parts.scheme == "https" else 80)

    @property
    def chat_path(self) -> str:
        return urlsplit(self.endpoint).path

    @property
    def models_path(self) -> str:
        return self.chat_path[: -len(CHAT_SUFFIX)] + "/models"

    @property
    def key_sha256(self) -> str:
        return hashlib.sha256(self.api_key.encode("ascii")).hexdigest()


def _secret_file(environ: Mapping[str, str], name: str, code: str) -> bytes:
    path = environ.get(name, "")
    if not path:
        raise SettingsError(code, f"{name} is not set")
    try:
        data = Path(path).read_bytes().strip()
    except OSError as exc:
        raise SettingsError(code, f"{name} cannot be read") from exc
    if not data:
        raise SettingsError(code, f"{name} is empty")
    return data


def _number(environ: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = environ.get(name, "")
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise SettingsError("invalid_number", f"{name} is not a number") from exc
    if not low <= value <= high:
        raise SettingsError("invalid_number", f"{name} must be between {low} and {high}")
    return value


def _flag(environ: Mapping[str, str], name: str) -> bool:
    raw = environ.get(name, "").strip().lower()
    if raw in ("", "false"):
        return False
    if raw == "true":
        return True
    raise SettingsError("invalid_flag", f"{name} must be true or false")


ALLOWED_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")
)


def literal_address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def address_allowed(address: str, loopback_ok: bool) -> bool:
    """A private address; a loopback address only for a same-host endpoint named by its loopback address."""
    ip = literal_address(address)
    if ip is None or ip.is_multicast or ip.is_unspecified or ip.is_link_local:
        return False
    if ip.is_loopback:
        return loopback_ok
    return any(ip in net for net in ALLOWED_NETWORKS if net.version == ip.version)


def loopback_ok(host: str, same_host: bool) -> bool:
    return same_host and host in ("127.0.0.1", "::1")


def _check_endpoint(url: str, same_host: bool) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SettingsError("invalid_endpoint", "KHD_ENDPOINT must be an http or https URL")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise SettingsError("user_info", "KHD_ENDPOINT must have no user info")
    if parts.query or "?" in url:
        raise SettingsError("query", "KHD_ENDPOINT must have no query")
    if parts.fragment or "#" in url:
        raise SettingsError("fragment", "KHD_ENDPOINT must have no fragment")
    try:
        parts.port  # noqa: B018  (raises for an invalid port)
    except ValueError as exc:
        raise SettingsError("invalid_endpoint", "KHD_ENDPOINT has an invalid port") from exc
    if not parts.path.endswith(CHAT_SUFFIX):
        raise SettingsError("invalid_endpoint", f"KHD_ENDPOINT must end with {CHAT_SUFFIX}")
    host = parts.hostname
    ip = literal_address(host)
    if ip is not None and not ip.is_loopback and not address_allowed(host, False):
        raise SettingsError("public_address", "KHD_ENDPOINT names a public, multicast or link-local address")
    if parts.scheme == "http":
        if host not in SAME_HOST_NAMES:
            raise SettingsError("plaintext_route", "KHD_ENDPOINT uses http to another machine")
        if not same_host:
            raise SettingsError("same_host_required", "KHD_ENDPOINT uses http without KHD_SAME_HOST=true")
    if ip is not None and ip.is_loopback and not loopback_ok(str(ip), same_host):
        raise SettingsError("same_host_required", "KHD_ENDPOINT names loopback without KHD_SAME_HOST=true")


def _prompt_hashes(environ: Mapping[str, str]) -> frozenset[str]:
    raw = _secret_file(environ, "KHD_PROMPT_HASHES_FILE", "prompt_hashes_missing")
    hashes = set()
    for line in raw.decode("utf-8", "replace").splitlines():
        line = line.strip().lower()
        if not line or line.startswith("#"):
            continue
        if not _HASH.match(line):
            raise SettingsError("prompt_hashes_invalid", "KHD_PROMPT_HASHES_FILE must hold SHA-256 hex lines")
        hashes.add(line)
    if not hashes:
        raise SettingsError("prompt_hashes_missing", "KHD_PROMPT_HASHES_FILE holds no hash")
    return frozenset(hashes)


def _ca(environ: Mapping[str, str], scheme: str) -> tuple[str, str]:
    path = environ.get("KHD_CA_FILE", "")
    if scheme != "https":
        if path:
            raise SettingsError("ca_unused", "KHD_CA_FILE is set for an http endpoint")
        return "", ""
    if not path:
        raise SettingsError("ca_missing", "KHD_CA_FILE is required for an https endpoint")
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise SettingsError("ca_missing", "KHD_CA_FILE cannot be read") from exc
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    try:
        context.load_verify_locations(cafile=path)
    except (ssl.SSLError, OSError, ValueError) as exc:
        raise SettingsError("ca_invalid", "KHD_CA_FILE holds no certificate") from exc
    if not context.get_ca_certs():
        raise SettingsError("ca_invalid", "KHD_CA_FILE holds no certificate")
    return path, hashlib.sha256(data).hexdigest()


def from_env(environ: Mapping[str, str]) -> Settings:
    same_host = _flag(environ, "KHD_SAME_HOST")
    url = environ.get("KHD_ENDPOINT", "")
    _check_endpoint(url, same_host)
    scheme = urlsplit(url).scheme
    model = environ.get("KHD_MODEL", "")
    if not model:
        raise SettingsError("model_missing", "KHD_MODEL is not set")
    raw_key = _secret_file(environ, "KHD_API_KEY_FILE", "key_missing")
    if any(not 0x21 <= byte <= 0x7E for byte in raw_key):
        raise SettingsError("key_invalid", "KHD_API_KEY_FILE must hold printable ASCII only")
    token = _secret_file(environ, "KHD_TOKEN_FILE", "token_missing")
    if len(token) < MIN_TOKEN_BYTES:
        raise SettingsError("token_short", f"KHD_TOKEN_FILE must hold at least {MIN_TOKEN_BYTES} bytes")
    ca_file, ca_sha256 = _ca(environ, scheme)
    router = environ.get("KHD_ROUTER", "") or "none"
    if router not in ROUTERS:
        raise SettingsError("router_invalid", "KHD_ROUTER must be one of " + ", ".join(ROUTERS))
    provider = environ.get("KHD_ROUTER_PROVIDER", "")
    if router == "bifrost" and not provider:
        raise SettingsError("router_provider_missing", "KHD_ROUTER_PROVIDER is required with bifrost")
    if router == "none" and provider:
        raise SettingsError("router_provider_unused", "KHD_ROUTER_PROVIDER is set without a router")
    return Settings(
        endpoint=url,
        api_key=raw_key.decode("ascii"),
        token=token,
        model=model,
        ca_file=ca_file,
        ca_sha256=ca_sha256,
        same_host=same_host,
        router=router,
        router_provider=provider,
        prompt_hashes=_prompt_hashes(environ),
        timeout_seconds=float(_number(environ, "KHD_TIMEOUT_SECONDS", 180, 1, 1800)),
        max_image_bytes=_number(environ, "KHD_MAX_IMAGE_BYTES", 16 * 1024 * 1024, 1024, 64 * 1024 * 1024),
        concurrency=_number(environ, "KHD_CONCURRENCY", 1, 1, 16),
        port=_number(environ, "KHD_PORT", 8092, 1, 65535),
    )
