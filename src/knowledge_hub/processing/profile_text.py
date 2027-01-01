"""The text of one processing profile as ``kh profile set`` and its check job take it (plan 163, p33b).

Pure. The text is never trusted: the command and the job that validates it (``indexer/worker.py``) both run
``parse_profile`` on it. A profile holds only ``extends``, ``recognition`` and ``derivation`` and no key that
names an address, a header, a path, a command or a switch; the converter's resolver adds its own security
filter on top.
"""

from __future__ import annotations

import json
from typing import Any

from knowledge_hub.processing.profiles import PRESET_NAMES, PROFILE_NAME_RE

MAX_TEXT = 16384
MAX_DEPTH = 12
MAX_NODES = 2000
TOP_KEYS = frozenset({"extends", "recognition", "derivation"})
# key names that would carry an address, a header, a path, a command or a switch (lower case, exact)
FORBIDDEN_KEYS = frozenset(
    {
        "url", "urls", "uri", "endpoint", "endpoints", "address", "host", "hostname", "base_url", "proxy",
        "header", "headers", "token", "api_key", "apikey", "secret", "password", "authorization",
        "path", "paths", "file", "files", "directory", "dir", "artifacts_path", "model_path",
        "command", "commands", "cmd", "script", "scripts", "exec", "args", "env", "environment",
        "enable_remote_services", "allow_external_plugins",
    }
)


class ProfileSetError(Exception):
    """A refusal of the profile name or text; ``code`` is the exit status of ``kh profile set``."""

    def __init__(self, text: str, code: int = 2) -> None:
        super().__init__(text)
        self.code = code


def _walk(value: Any, path: str, depth: int, count: list[int]) -> None:
    count[0] += 1
    if depth > MAX_DEPTH or count[0] > MAX_NODES:
        raise ProfileSetError("the profile is too deep or too large")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not key or len(key) > 80:
                raise ProfileSetError(f"{path}: a key is not valid")
            if key.lower() in FORBIDDEN_KEYS:
                raise ProfileSetError(f"{path}.{key}: forbidden_by_policy: a profile cannot set this")
            _walk(item, f"{path}.{key}", depth + 1, count)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _walk(item, f"{path}[{i}]", depth + 1, count)
    elif isinstance(value, str):
        if len(value) > 500:
            raise ProfileSetError(f"{path}: a text is longer than 500 characters")
    elif value is not None and not isinstance(value, (bool, int, float)):
        raise ProfileSetError(f"{path}: the value is not valid")


def parse_profile(name: str, text: str) -> dict[str, Any]:
    """The profile of ``text`` or a refusal; the text is not trusted."""
    if not PROFILE_NAME_RE.fullmatch(name):
        raise ProfileSetError("the profile name is 1-40 of a-z, 0-9 and -")
    if name in PRESET_NAMES:
        raise ProfileSetError("the name belongs to a built-in profile")
    if not text or len(text) > MAX_TEXT:
        raise ProfileSetError(f"the profile text is 1 to {MAX_TEXT} characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ProfileSetError("the profile text has a control character; pass compact JSON")

    def refuse_constant(value: str) -> Any:
        raise ValueError(value)

    try:
        body = json.loads(text, parse_constant=refuse_constant)
    except ValueError:
        raise ProfileSetError("the profile text is not valid JSON") from None
    if not isinstance(body, dict) or not body:
        raise ProfileSetError("the profile must be a non-empty JSON object")
    extra = sorted(set(body) - TOP_KEYS)
    if extra:
        raise ProfileSetError(
            f"{name}.{extra[0][:40]}: a profile holds only extends, recognition, derivation"
        )
    _walk(body, name, 0, [0])
    return body
