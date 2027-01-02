"""Validate one unsaved profile where the converter is (plan 163, p33b).

``kh profile set`` runs in the panel's container, which has no converter address or token (3.3). It queues a
``validate_profiles`` job whose payload holds the profile name, its compact JSON and the SHA-256 of the
``kh.yaml`` it saw. The processing worker of ``kh serve`` calls ``check_candidate``: the payload is parsed
again as untrusted text, the hash must be that of the file the worker reads, the profile is put into that
file's configuration in memory and the converter's resolver (its security filter included) runs on the
result. The answer is written into the payload of the job row and nothing else: no ``kh.profile_state`` row is
written for a profile that is not saved.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml

from knowledge_hub.config import ConfigError, parse_config
from knowledge_hub.processing.profile_text import ProfileSetError, parse_profile
from knowledge_hub.processing.stage_client import StageRejected, StageUnavailable

MAX_PROBLEMS = 50
MAX_MESSAGE = 300


def _problem(path: str, code: str, message: str) -> dict[str, str]:
    return {"path": path[:200], "code": code[:64], "message": message[:MAX_MESSAGE], "severity": "error"}


def _refused(profile: Any, file_sha256: Any, code: str, message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "profile": profile if isinstance(profile, str) else None,
        "file_sha256": file_sha256 if isinstance(file_sha256, str) else None,
        "problems": [_problem("profile", code, message)],
    }


async def check_candidate(
    payload: Any, *, config_file: Path | None, stages: Any, describe_groups: frozenset[str] = frozenset()
) -> dict[str, Any]:
    """The answer for the job row: ``ok``, the profile, the file hash that was checked, and the problems."""
    name = payload.get("profile") if isinstance(payload, dict) else None
    want = payload.get("file_sha256") if isinstance(payload, dict) else None
    try:
        if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
            raise ProfileSetError("the job holds no profile text")
        body = parse_profile(str(name), payload["text"])
    except ProfileSetError as exc:
        return _refused(name, want, "profile_text", str(exc))
    if stages is None or config_file is None:
        return _refused(name, want, "not_available", "this service has no converter or no kh.yaml")
    try:
        text = Path(config_file).read_text()
    except OSError:
        return _refused(name, want, "config_unreadable", "kh.yaml cannot be read")
    have = hashlib.sha256(text.encode()).hexdigest()
    if have != want:
        return _refused(name, want, "file_changed", "kh.yaml is not the file the preview was made for")
    try:
        data = yaml.safe_load(text) or {}
        if not isinstance(data, dict):
            raise ConfigError("config: top level must be a mapping")
        processing = data.get("processing") or {}
        profiles = dict(processing.get("profiles") or {})
        profiles[name] = body
        data["processing"] = {**processing, "profiles": profiles}
        config = parse_config(data)
    except (yaml.YAMLError, ConfigError, ValueError, AttributeError, TypeError) as exc:
        return _refused(name, want, "config_invalid", " ".join(str(exc).split()))
    from knowledge_hub.admin.processing_cmd import validate

    try:
        info = await stages.info()
        found = await validate(config, stages, formats=list(info.formats), describe_groups=describe_groups)
    except (StageRejected, StageUnavailable) as exc:
        code = getattr(exc, "code", None) or "unavailable"
        return _refused(name, want, "converter_unavailable", f"converter: {code}")
    errors = [f for f in found if f.severity == "error"]
    return {
        "ok": not errors,
        "profile": name,
        "file_sha256": have,
        "problems": [_problem(f.path, f.code, f.message) for f in errors[:MAX_PROBLEMS]],
    }
