"""One audit line per tool call (plan 116, 3.5): ids and counts, never query text or content."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("knowledge_hub.audit")

MAX_IDS = 100
_configured = False


def caller_hash(key: bytes, sub: str) -> str:
    sub_key = hmac.new(key, b"kh-audit-v1", hashlib.sha256).digest()
    return hmac.new(sub_key, sub.encode(), hashlib.sha256).hexdigest()[:32]


def returned_ids(tool: str, result: Any) -> list[str]:
    try:
        if tool == "search" and isinstance(result, dict) and isinstance(result.get("hits"), list):
            return [h["id"] for h in result["hits"]]
        if tool == "get_doc" and isinstance(result, dict) and isinstance(result.get("id"), str):
            return [result["id"]]
    except Exception:
        return []
    return []


_keys: dict[str, bytes] = {}
_warned: set[str] = set()


def audit_key(settings: Any) -> bytes | None:
    """The cursor key, read once per file; a failed read warns once and is retried on the next call."""
    if settings.cursor_key_file is None:
        return None
    path = str(settings.cursor_key_file)
    cached = _keys.get(path)
    if cached is not None:
        return cached
    try:
        key = Path(path).read_bytes().strip()
    except Exception:
        if path not in _warned:
            _warned.add(path)
            log.warning("audit key unreadable: caller is empty in audit lines")
        return None
    _keys[path] = key
    _warned.discard(path)
    return key


def configure_audit_logger() -> None:
    """Give the audit logger its own stdout handler once; nothing else configures ``knowledge_hub.*``."""
    global _configured
    if _configured:
        return
    _configured = True
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


def write_line(
    *,
    settings: Any,
    caller: Any,
    request_id: str,
    tool: str,
    outcome: str,
    seconds: float,
    ids: list[str],
) -> None:
    if not settings.mcp_audit_log:
        return
    try:
        key = audit_key(settings)
        line = {
            "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "request_id": request_id,
            "caller": caller_hash(key, caller.sub) if key is not None else "",
            "principal": "person" if caller.principal_type == "claude_client" else "workflow",
            "client_id": caller.client_id,
            "tool": tool,
            "outcome": outcome,
            "ms": int(seconds * 1000),
            "count": len(ids),
            "ids": ids[:MAX_IDS],
            "zone": caller.zone,
            "withheld": sorted(caller.withheld),
        }
        log.info(json.dumps(line, separators=(",", ":"), sort_keys=True))
    except Exception:
        log.warning("audit line failed")
