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


@dataclass(frozen=True)
class Settings:
    token: bytes
    artifacts_path: Path
    max_bytes: int
    memory_bytes: int
    port: int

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
    )


def load_or_exit(environ: Mapping[str, str] | None = None) -> Settings:
    try:
        return load(environ)
    except SettingsError as exc:
        sys.exit(f"kh-convert: {exc}")
