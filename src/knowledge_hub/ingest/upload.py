"""``POST /ingest/upload``: an original from a hub key, checked before it is stored (plan 111, 3.6).

The checks run in this order, and each one answers before any later work starts:

1. Host: the host without port must be in ``KH_ALLOWED_HOSTS`` and must not be the public hostname
   (404, empty body). The public-host guard only runs with ``KH_PUBLIC_URL`` set, and the MCP SDK checks
   ``KH_ALLOWED_HOSTS`` for ``/mcp`` only, so the endpoint checks it itself.
2. Key: ``Authorization: Bearer khk_...`` of a workflow key whose tools list ``upload`` (401, empty body).
3. Converter: processing must be configured (503).
4. Headers: ``Content-Type`` in ``PROCESSED_TYPES`` (415), ``Content-Length`` present (411) and at most
   ``KH_MAX_ORIGINAL_BYTES`` (413).
5. Policy: a document policy of an active group of the key that lists the type and the ``X-KH-Source``
   source (403, audited as ``policy_denied`` with reason ``upload``).
6. Limits: a free upload slot within 5 s, and fewer than ``KH_UPLOADS_PER_KEY`` open uploads (429).
7. Body: read in chunks with a running SHA-256, stopped at ``Content-Length`` + 1 byte (413), within
   ``BODY_SECONDS`` for the whole body (408).
8. Sniff: the bytes must fit the declared type (400, or 415 for an OLE file).
9. Store: the blob first, then the ``kh.uploads`` row in the caller's transaction; a failed insert
   deletes the blob again.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from typing import Any
from urllib.parse import urlsplit

from psycopg.types.json import Jsonb

from knowledge_hub.auth.claims import Caller
from knowledge_hub.auth.hostguard import normalize_host
from knowledge_hub.auth.keys import verify_key
from knowledge_hub.db.caller_tx import caller_tx
from knowledge_hub.metrics import METRICS
from knowledge_hub.policy.engine import DENIED
from knowledge_hub.policy.model import SOURCE_RE
from knowledge_hub.policy.store import load_policy
from knowledge_hub.processing.formats import PROCESSED_TYPES, UNSUPPORTED, sniff

__all__ = ["UploadEndpoint"]

log = logging.getLogger("knowledge_hub.ingest")

NOT_CONFIGURED = "document processing is not configured"
TOO_LARGE = "the file is too large"
TOO_MANY_OPEN = "too many open uploads"
BUSY = "too many uploads at once; retry later"

SLOT_WAIT_SECONDS = 5.0
BODY_SECONDS = 120.0  # the whole body read; a slow sender must not hold an upload slot for longer
AUDIT_TIMEOUT = 5.0
TX_TIMEOUT = 5.0

_OPEN_SQL = "SELECT count(*) FROM kh.uploads WHERE consumed_at IS NULL AND expires_at > now()"
_INSERT_SQL = (
    "INSERT INTO kh.uploads (id, key_sub, policy, audience, blob_key, sha256, size, content_type, expires_at)"
    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now() + make_interval(hours => %s::int)) RETURNING expires_at"
)


class _Answer(Exception):
    """Ends the request with ``status`` and, when ``error`` is set, ``{"error": error}``."""

    def __init__(self, status: int, error: str | None = None, headers: dict[str, str] | None = None) -> None:
        super().__init__(status)
        self.status = status
        self.error = error
        self.headers = headers or {}


def _result(status: int) -> str:
    """The ``kh_uploads_total`` label of an answer: a closed set, never a key, host or file name."""
    if status == 200:
        return "ok"
    if status == 413:
        return "too_large"
    if status in (415, 400):
        return "unsupported"
    if status == 429:
        return "busy"
    if status >= 500:
        return "unavailable"
    return "refused"  # 401, 403, 404, 405, 408, 411


class _Disconnected(Exception):
    """The client went away while the body was read."""


def _headers(scope: dict[str, Any]) -> dict[bytes, list[bytes]]:
    out: dict[bytes, list[bytes]] = {}
    for name, value in scope.get("headers", []):
        out.setdefault(name.lower(), []).append(value)
    return out


def _one(headers: dict[bytes, list[bytes]], name: bytes) -> str | None:
    """The header's only value; ``None`` when it is missing or sent more than once."""
    values = headers.get(name, [])
    return values[0].decode("latin-1") if len(values) == 1 else None


class UploadEndpoint:
    """ASGI app (a class, so Starlette hands it the raw request and the body can be streamed)."""

    def __init__(self, settings: Any, deps: Any) -> None:
        self.settings = settings
        self.deps = deps
        self.hosts = frozenset(
            normalize_host(h) for h in settings.allowed_hosts.split(",") if h.strip()
        )
        self.public_host = (
            normalize_host(urlsplit(settings.public_url).hostname or "") if settings.public_url else None
        )
        self.slots = asyncio.Semaphore(settings.upload_concurrency)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        try:
            body = await self._handle(scope, receive)
        except _Answer as answer:
            METRICS.upload_result(_result(answer.status))
            error = None if answer.error is None else {"error": answer.error}
            await self._send(send, answer.status, error, answer.headers)
            return
        except _Disconnected:
            return
        except Exception:
            METRICS.upload_result("unavailable")
            raise
        METRICS.upload_result("ok")
        await self._send(send, 200, body, {})

    # -- checks, in the order of the module docstring --

    def _host_ok(self, headers: dict[bytes, list[bytes]]) -> bool:
        raw = _one(headers, b"host")
        if raw is None:
            return False
        host = normalize_host(raw)
        return bool(host) and host in self.hosts and host != self.public_host

    async def _caller(self, headers: dict[bytes, list[bytes]]) -> Caller:
        header = _one(headers, b"authorization")
        if header is None:
            raise _Answer(401)
        scheme, sep, token = header.partition(" ")
        if scheme.lower() != "bearer" or not sep or not token or token != token.strip():
            raise _Answer(401)
        caller = await verify_key(self.deps.app_pool, self.deps.config, token, self.settings.trust_zone)
        if caller is None or caller.principal_type != "n8n_workflow" or "upload" not in caller.tools:
            raise _Answer(401)
        return caller

    async def _handle(self, scope: dict[str, Any], receive: Any) -> dict[str, Any]:
        headers = _headers(scope)
        if not self._host_ok(headers):
            raise _Answer(404)
        if scope.get("method") != "POST":
            raise _Answer(405, headers={"allow": "POST"})
        caller = await self._caller(headers)
        if not self.settings.processing_enabled or self.deps.blobs is None:
            raise _Answer(503, NOT_CONFIGURED)

        content_type = (_one(headers, b"content-type") or "").split(";", 1)[0].strip().lower()
        if content_type not in PROCESSED_TYPES:
            raise _Answer(415, UNSUPPORTED)
        length_text = _one(headers, b"content-length")
        if length_text is None or not length_text.isascii() or not length_text.isdigit():
            raise _Answer(411)
        # a long digit string is too large anyway, and int() refuses more than 4300 digits
        if len(length_text) > 12 or int(length_text) > self.settings.max_original_bytes:
            raise _Answer(413, TOO_LARGE)
        length = int(length_text)
        source = _one(headers, b"x-kh-source") or ""

        policy = await self._policy(caller, content_type, source)

        try:
            await asyncio.wait_for(self.slots.acquire(), SLOT_WAIT_SECONDS)
        except TimeoutError:
            raise _Answer(429, BUSY, {"retry-after": "5"}) from None
        try:
            await self._check_open(caller)
            try:
                async with asyncio.timeout(BODY_SECONDS):
                    data, sha = await self._read_body(receive, length)
            except TimeoutError:
                raise _Answer(408) from None
            refusal = sniff(content_type, data)
            if refusal is not None:
                raise _Answer(415 if refusal == UNSUPPORTED else 400, refusal)
            return await self._store(caller, policy, content_type, data, sha)
        finally:
            self.slots.release()

    async def _policy(self, caller: Caller, content_type: str, source: str) -> Any:
        async with caller_tx(self.deps.app_pool, caller, timeout=TX_TIMEOUT) as conn:
            policy = await load_policy(conn, caller.policy)
        ok = (
            policy is not None
            and policy.kind == "document"
            and policy.audience in caller.audiences
            and self.deps.config.is_served(policy.audience, self.settings.trust_zone)
            and content_type in policy.content_types
            and SOURCE_RE.fullmatch(source) is not None
            and source in policy.sources
        )
        if not ok:
            await self._audit_denied(caller, policy.name if policy is not None else caller.policy)
            raise _Answer(403, DENIED)
        return policy

    async def _audit_denied(self, caller: Caller, policy_name: str | None) -> None:
        try:
            async with caller_tx(self.deps.app_pool, caller, timeout=AUDIT_TIMEOUT) as conn:
                await conn.execute(
                    "SELECT kh.audit_put('policy_denied', NULL, %s, %s)",
                    (policy_name, Jsonb({"tool": "upload", "reason": "upload"})),
                )
        except Exception:
            log.warning("policy_denied audit event dropped", exc_info=True)

    async def _check_open(self, caller: Caller) -> None:
        async with caller_tx(self.deps.app_pool, caller, timeout=TX_TIMEOUT) as conn:
            cur = await conn.execute(_OPEN_SQL)
            row = await cur.fetchone()
        if int(row[0]) >= self.settings.uploads_per_key:
            raise _Answer(429, TOO_MANY_OPEN)

    async def _read_body(self, receive: Any, length: int) -> tuple[bytearray, str]:
        """The body in one buffer of ``length`` bytes, filled in place, so an upload holds it only once."""
        digest = hashlib.sha256()
        data = bytearray(length)
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                raise _Disconnected
            chunk = message.get("body", b"")
            end = size + len(chunk)
            if end > length:  # the hard stop: never more than Content-Length + 1 byte
                raise _Answer(413, TOO_LARGE)
            digest.update(chunk)
            data[size:end] = chunk
            size = end
            if not message.get("more_body", False):
                break
        if size != length:
            raise _Answer(411)
        return data, digest.hexdigest()

    async def _store(
        self, caller: Caller, policy: Any, content_type: str, data: bytearray, sha: str
    ) -> dict[str, Any]:
        upload_id = uuid.uuid4()
        key = f"docs/_in/{upload_id}/{sha}"
        blobs = self.deps.blobs
        await blobs.put_new(key, data, content_type)
        try:
            async with caller_tx(self.deps.app_pool, caller, timeout=TX_TIMEOUT) as conn:
                # one key's uploads are counted and inserted one at a time, so the cap holds
                await conn.execute("SELECT pg_advisory_xact_lock(hashtext('upload:' || %s))", (caller.sub,))
                cur = await conn.execute(_OPEN_SQL)
                if int((await cur.fetchone())[0]) >= self.settings.uploads_per_key:
                    raise _Answer(429, TOO_MANY_OPEN)
                cur = await conn.execute(
                    _INSERT_SQL,
                    (upload_id, caller.sub, policy.name, policy.audience, key, sha, len(data), content_type,
                     self.settings.upload_ttl_hours),
                )
                expires_at = (await cur.fetchone())[0]
        except BaseException:
            try:
                await blobs.delete(key)
            except Exception:
                log.exception("could not delete upload blob %s", key)
            raise
        return {
            "upload": f"upl:{upload_id}",
            "sha256": sha,
            "size": len(data),
            "expires_at": expires_at.isoformat(),
        }

    # -- responses --

    @staticmethod
    async def _send(send: Any, status: int, payload: dict[str, Any] | None, extra: dict[str, str]) -> None:
        """``payload`` as JSON, or an empty body when it is ``None``."""
        if payload is None:
            body = b""
            headers = [(b"content-length", b"0")]
        else:
            body = json.dumps(payload).encode()
            headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
        headers += [(k.encode("latin-1"), v.encode("latin-1")) for k, v in extra.items()]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
