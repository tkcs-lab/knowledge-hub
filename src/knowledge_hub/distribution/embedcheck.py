"""The external embedding check: ``kh distribution embed-check`` (plan 118, 3.4)."""

from __future__ import annotations

import re

import httpx

from knowledge_hub.setup.ollama import _same_model

ID = "embedding-external"
TIMEOUT = 10.0
_PROBE_TEXT = "kh setup probe"


def _result(status: str, detail: str) -> dict[str, str]:
    return {"id": ID, "status": status, "detail": detail}


def _hex(digest: str) -> str:
    """A digest as bare lower-case hex: ``ollama list`` shows 12 characters, the API the full sha256."""
    return digest.strip().lower().removeprefix("sha256:")


def _same_digest(actual: str, expected: str) -> bool:
    a, e = _hex(actual), _hex(expected)
    if not a or not e:
        return False
    short, long_ = sorted((a, e), key=len)
    return long_.startswith(short)


def _printable(value: str) -> str:
    """A reported digest as safe text: only hex and ``sha256:``, cut at 71 characters."""
    return re.sub(r"[^0-9A-Za-z:]", "?", value)[:71]


def _fail(detail: str) -> dict[str, str]:
    return _result("fail", detail)


async def _listed(client: httpx.AsyncClient, url: str, model: str) -> tuple[dict | None, str | None]:
    """The ``/api/tags`` entry of the model, or ``(None, error detail)`` when the endpoint fails."""
    try:
        response = await client.get("/api/tags")
    except httpx.TransportError as exc:
        return None, f"cannot reach {url}: {type(exc).__name__}"
    if response.status_code != 200:
        return None, f"{url} answered {response.status_code} on /api/tags"
    try:
        entries = [e for e in response.json().get("models", []) if isinstance(e, dict)]
    except (ValueError, AttributeError):
        return None, f"{url} answered a malformed body on /api/tags"
    for entry in entries:
        if _same_model(str(entry.get("name", "")), model):
            return entry, None
    return {}, None


async def check(
    url: str,
    model: str,
    dim: int,
    *,
    pull: bool,
    digest: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, str]:
    url = url.rstrip("/")
    try:
        async with httpx.AsyncClient(base_url=url, transport=transport, timeout=TIMEOUT) as client:
            entry, error = await _listed(client, url, model)
            if error:
                return _fail(error)
            if not entry:
                if not pull:
                    return _fail(
                        f'model {model} is not on {url}; run "ollama pull {model}" there, '
                        "or set embedding.pull_missing: true"
                    )
                response = await client.post(
                    "/api/pull", json={"model": model, "stream": False}, timeout=None
                )
                if response.status_code != 200:
                    return _fail(f"{url} answered {response.status_code} on /api/pull")
                entry, error = await _listed(client, url, model)
                if error:
                    return _fail(error)
            if digest:
                actual = str((entry or {}).get("digest", ""))
                if not _same_digest(actual, digest):
                    return _fail(
                        f"model {model} on {url} has digest {_printable(actual)}, expected {digest}: "
                        "the model was replaced"
                    )
            response = await client.post("/api/embed", json={"model": model, "input": _PROBE_TEXT})
            if response.status_code != 200:
                return _fail(f"{url} answered {response.status_code} on /api/embed")
            try:
                vectors = response.json().get("embeddings") or [[]]
                n = len(vectors[0])
            except (ValueError, AttributeError, TypeError, IndexError):
                return _fail(f"{url} answered a malformed body on /api/embed")
            if n != dim:
                return _fail(f"model {model} answers {n} dimensions, expected {dim}")
    except httpx.TransportError as exc:
        return _fail(f"cannot reach {url}: {type(exc).__name__}")
    return _result("ok", f"{url} {model} {dim} dimensions")
