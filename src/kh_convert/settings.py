"""Converter settings, read from the environment only (plan 111, 3.18)."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

MIN_TOKEN_BYTES = 32

DEFAULT_ARTIFACTS_PATH = "/opt/kh-convert/models"
DEFAULT_MAX_BYTES = 52428800
DEFAULT_MEMORY_BYTES = 6442450944
DEFAULT_PORT = 8090


class SettingsError(ValueError):
    """A setting is missing or invalid; the converter does not start."""


DESCRIBE_NAMES = (
    "KHC_DESCRIBE_URL",
    "KHC_DESCRIBE_TOKEN_FILE",
    "KHC_DESCRIBE_MODEL",
    "KHC_DESCRIBE_MODEL_REVISION",
    "KHC_DESCRIBE_PROMPT_SHA256",
    "KHC_DESCRIBE_TIMEOUT_SECONDS",
    "KHC_DESCRIBE_MAX_PICTURES",
    "KHC_DESCRIBE_MIN_AREA",
    "KHC_DESCRIBE_MAX_SECONDS",
    "KHC_DESCRIBE_MAX_OUTPUT_TOKENS",
    "KHC_DESCRIBE_MAX_TOTAL_TOKENS",
    "KHC_DESCRIBE_REASONING_EFFORT",
)
REASONING_EFFORTS = ("none", "low", "medium", "high")
MAX_IMAGE_SIDE = 1536
IMAGES_SCALE = 2.0


@dataclass(frozen=True)
class DescribeSettings:
    """Picture description settings (plan 130, 3.3); present only when KHC_DESCRIBE_URL is set."""

    url: str
    token: bytes
    model: str
    model_revision: str
    prompt_sha256: str
    timeout_seconds: int
    max_pictures: int
    min_area: float
    max_seconds: int
    max_output_tokens: int
    max_total_tokens: int
    reasoning_effort: str

    def __repr__(self) -> str:  # never print the token
        return (
            f"DescribeSettings(url={self.url!r}, model={self.model!r}, "
            f"model_revision={self.model_revision!r}, "
            f"max_pictures={self.max_pictures}, max_seconds={self.max_seconds})"
        )

    def info(self) -> dict:
        """The `picture_description` object of /v1/info: no URL and no secret."""
        return {
            "version": 1,
            "model": self.model,
            "model_revision": self.model_revision,
            "prompt_sha256": self.prompt_sha256,
            "timeout_seconds": self.timeout_seconds,
            "max_pictures": self.max_pictures,
            "min_area": self.min_area,
            "max_seconds": self.max_seconds,
            "max_output_tokens": self.max_output_tokens,
            "max_total_tokens": self.max_total_tokens,
            "reasoning_effort": self.reasoning_effort,
            "max_image_side": MAX_IMAGE_SIDE,
            "images_scale": IMAGES_SCALE,
        }


@dataclass(frozen=True)
class Settings:
    token: bytes
    artifacts_path: Path
    max_bytes: int
    memory_bytes: int
    port: int
    describe: DescribeSettings | None = None

    def __repr__(self) -> str:  # never print the token
        return (
            f"Settings(artifacts_path={self.artifacts_path!r}, max_bytes={self.max_bytes}, "
            f"memory_bytes={self.memory_bytes}, port={self.port})"
        )


def _int(env: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise SettingsError(f"{name} must be an integer") from exc
    if not low <= value <= high:
        raise SettingsError(f"{name} must be between {low} and {high}")
    return value


def read_token(path: Path) -> bytes:
    try:
        token = path.read_bytes().strip()
    except OSError as exc:
        raise SettingsError(f"KHC_TOKEN_FILE cannot be read: {exc.strerror or exc}") from exc
    if len(token) < MIN_TOKEN_BYTES:
        raise SettingsError(f"KHC_TOKEN_FILE must hold at least {MIN_TOKEN_BYTES} bytes")
    return token


def _float(env: Mapping[str, str], name: str, low: float, high: float) -> float:
    try:
        value = float(env[name])
    except ValueError as exc:
        raise SettingsError(f"{name} must be a number") from exc
    if not low <= value <= high:
        raise SettingsError(f"{name} must be between {low} and {high}")
    return value


def _required_int(env: Mapping[str, str], name: str, low: int, high: int) -> int:
    return _int(env, name, low, low, high)


def load_describe(env: Mapping[str, str]) -> DescribeSettings | None:
    """None when KHC_DESCRIBE_URL is unset; otherwise all are required (the revision may be empty)."""
    url = env.get("KHC_DESCRIBE_URL")
    if not url:
        return None
    missing = [n for n in DESCRIBE_NAMES if n != "KHC_DESCRIBE_MODEL_REVISION" and not env.get(n)]
    if missing:
        raise SettingsError(f"{', '.join(missing)} required when KHC_DESCRIBE_URL is set")
    if not url.startswith(("http://", "https://")):
        raise SettingsError("KHC_DESCRIBE_URL must be an http or https URL")
    sha = env["KHC_DESCRIBE_PROMPT_SHA256"]
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise SettingsError("KHC_DESCRIBE_PROMPT_SHA256 must be 64 lower case hex characters")
    effort = env["KHC_DESCRIBE_REASONING_EFFORT"]
    if effort not in REASONING_EFFORTS:
        raise SettingsError(f"KHC_DESCRIBE_REASONING_EFFORT must be one of {', '.join(REASONING_EFFORTS)}")
    try:
        token = Path(env["KHC_DESCRIBE_TOKEN_FILE"]).read_bytes().strip()
    except OSError as exc:
        raise SettingsError(f"KHC_DESCRIBE_TOKEN_FILE cannot be read: {exc.strerror or exc}") from exc
    if len(token) < MIN_TOKEN_BYTES:
        raise SettingsError(f"KHC_DESCRIBE_TOKEN_FILE must hold at least {MIN_TOKEN_BYTES} bytes")
    return DescribeSettings(
        url=url,
        token=token,
        model=env["KHC_DESCRIBE_MODEL"],
        model_revision=env.get("KHC_DESCRIBE_MODEL_REVISION", ""),
        prompt_sha256=sha,
        timeout_seconds=_required_int(env, "KHC_DESCRIBE_TIMEOUT_SECONDS", 1, 600),
        max_pictures=_required_int(env, "KHC_DESCRIBE_MAX_PICTURES", 1, 200),
        min_area=_float(env, "KHC_DESCRIBE_MIN_AREA", 0.0, 1.0),
        max_seconds=_required_int(env, "KHC_DESCRIBE_MAX_SECONDS", 1, 3600),
        max_output_tokens=_required_int(env, "KHC_DESCRIBE_MAX_OUTPUT_TOKENS", 1, 100000),
        max_total_tokens=_required_int(env, "KHC_DESCRIBE_MAX_TOTAL_TOKENS", 1, 10_000_000),
        reasoning_effort=effort,
    )


def load(environ: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if environ is None else environ
    token_file = env.get("KHC_TOKEN_FILE")
    if not token_file:
        raise SettingsError("KHC_TOKEN_FILE is required")
    return Settings(
        token=read_token(Path(token_file)),
        artifacts_path=Path(env.get("KHC_ARTIFACTS_PATH") or DEFAULT_ARTIFACTS_PATH),
        max_bytes=_int(env, "KHC_MAX_BYTES", DEFAULT_MAX_BYTES, 1, 1 << 40),
        memory_bytes=_int(env, "KHC_MEMORY_BYTES", DEFAULT_MEMORY_BYTES, 1, 1 << 50),
        port=_int(env, "KHC_PORT", DEFAULT_PORT, 1, 65535),
        describe=load_describe(env),
    )


def load_or_exit(environ: Mapping[str, str] | None = None) -> Settings:
    try:
        return load(environ)
    except SettingsError as exc:
        sys.exit(f"kh-convert: {exc}")
