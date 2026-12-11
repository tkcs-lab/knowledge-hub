"""``sync_document``, ``withdraw_documents`` and ``list_source_documents``: how a hub key feeds documents
into the revision store under its policy (plan 109, 3.3, 3.5, 3.10)."""

import datetime as dt
import logging
import re
from typing import Any
from urllib.parse import urlsplit

from mcp.server.mcpserver import MCPServer
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb

from knowledge_hub.db.caller_tx import caller_tx
from knowledge_hub.mcp import errors
from knowledge_hub.mcp.errors import KhError, ToolCall, kh_error, tool_guard
from knowledge_hub.mcp.server import Deps
from knowledge_hub.policy.engine import AUTHORITY_ABOVE_MAX, DENIED, WriteRequest, evaluate
from knowledge_hub.policy.store import load_policy, load_ranks
from knowledge_hub.processing.formats import PROCESSED_TYPES
from knowledge_hub.revisions.store import submit
from knowledge_hub.revisions.text import check_text

log = logging.getLogger(__name__)

AUDIT_TIMEOUT = 5.0
MAX_REFS = 500
DEFAULT_PAGE = 500

BAD_LINKS = "derived_from or supersedes is invalid"
DOC_WITHDRAWN = "the document was withdrawn; it cannot be synced again"
TOO_MANY_REFS = "at most 500 source_refs per call"
KEEPS_DOCUMENTS = "this policy keeps documents whose source was deleted"

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_UPLOAD_RE = re.compile(r"upl:([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")

# under row-level security a key sees only its own uploads
_UPLOAD_SQL = (
    "SELECT sha256, size, content_type FROM kh.uploads"
    " WHERE id = %s AND consumed_at IS NULL AND expires_at > now()"
)
_EXISTS_SQL = "SELECT id FROM kh.documents WHERE audience = %s AND source = %s AND source_ref = %s"
_LIVE_REFS_SQL = (
    "SELECT source_ref FROM kh.documents WHERE audience = %s AND source = %s AND policy = %s"
    " AND source_ref = ANY(%s)"
)
_LIST_SQL = """
SELECT source_ref, id, state, coalesce(rev ->> 'sha256', ''), coalesce(rev ->> 'source_revision', '')
  FROM (SELECT d.source_ref, d.id, d.state, kh.published_revision(d.id) AS rev
          FROM kh.documents d
         WHERE d.audience = %s AND d.source = %s AND d.policy = %s AND d.source_ref > %s
           AND (cardinality(%s::text[]) = 0
                OR EXISTS (SELECT 1 FROM unnest(%s::text[]) s WHERE left(d.source_ref, length(s)) = s))
         ORDER BY d.source_ref
         LIMIT %s) page
 ORDER BY source_ref
"""


def _nul_arg(texts: dict[str, str], lists: dict[str, list[str]]) -> str | None:
    """The name of the first argument that holds a NUL character, which Postgres text cannot store."""
    for name, value in texts.items():
        if "\x00" in value:
            return name
    for name, values in lists.items():
        if any("\x00" in v for v in values):
            return name
    return None


async def _deny(call: ToolCall, tool: str, policy_name: str | None, reason: str, text: str) -> KhError:
    """Audit a refusal and return the error to raise.

    The refusal rolls the call's transaction back, so the event is written in a transaction of its own.
    """
    try:
        async with caller_tx(call.deps.app_pool, call.caller, timeout=AUDIT_TIMEOUT) as conn:
            await conn.execute(
                "SELECT kh.audit_put('policy_denied', NULL, %s, %s)",
                (policy_name, Jsonb({"tool": tool, "reason": reason})),
            )
    except Exception:
        log.warning("policy_denied audit event dropped", exc_info=True)
    return KhError("policy_denied", text)


def _require_workflow(call: ToolCall) -> None:
    if call.caller.principal_type != "n8n_workflow":
        raise kh_error("only_workflows", errors.ONLY_WORKFLOWS)


async def _document_policy(call: ToolCall, tool: str):
    """The key's document policy; a key without one, or bound to a record policy, is refused."""
    policy = await load_policy(call.conn, call.caller.policy)
    if policy is None or policy.kind != "document":
        raise await _deny(call, tool, call.caller.policy, "no_policy", DENIED)
    if policy.audience not in call.caller.audiences or not call.deps.config.is_active(policy.audience):
        raise await _deny(call, tool, policy.name, "submitter", DENIED)
    return policy


def _review_url(deps: Deps, revision: str, state: str) -> str:
    """The review page of a revision that waits; empty when nothing waits or the page is off."""
    settings = deps.settings
    if state != "pending":
        return ""
    if settings.web_enabled and settings.public_url:
        return f"{settings.public_url.rstrip('/')}/reviews/{revision}"
    if not settings.review_enabled:
        return ""
    return f"{settings.public_url.rstrip('/')}/review/{revision}"


async def sync_document(
    call: ToolCall,
    source: str,
    source_ref: str,
    title: str,
    body: str,
    content_type: str = "text/markdown",
    labels: list[str] = [],  # noqa: B006 - the guard reads the default; it is never mutated
    source_revision: str = "",
    source_url: str = "",
    review_by: str = "",
    supersedes: list[str] = [],  # noqa: B006
    derived_from: list[str] = [],  # noqa: B006
    authority: str = "",
    upload: str = "",
) -> dict[str, Any]:
    _require_workflow(call)
    deps = call.deps
    bad = _nul_arg(
        {"source": source, "source_ref": source_ref, "title": title, "body": body,
         "content_type": content_type, "source_revision": source_revision, "source_url": source_url,
         "review_by": review_by, "authority": authority, "upload": upload},
        {"labels": labels, "supersedes": supersedes, "derived_from": derived_from},
    )
    if bad is not None:
        raise kh_error("bad_arg", errors.BAD_ARG, name=bad)
    if not source_ref:
        raise kh_error("bad_arg", errors.BAD_ARG, name="source_ref")
    if not title.strip() or "\n" in title or "\r" in title:
        raise kh_error("bad_arg", errors.BAD_ARG, name="title")
    if review_by:
        try:
            if not _DATE_RE.fullmatch(review_by):
                raise ValueError(review_by)
            dt.date.fromisoformat(review_by)
        except ValueError:
            raise kh_error("bad_arg", errors.BAD_ARG, name="review_by") from None
    if source_url and urlsplit(source_url).scheme.lower() not in ("http", "https"):
        # the browser renders it as a link: only web addresses (never javascript: or data:)
        raise kh_error("bad_arg", errors.BAD_ARG, name="source_url")
    if upload:
        if body:
            raise kh_error("bad_arg", errors.BAD_ARG, name="body")
        if content_type not in PROCESSED_TYPES:
            raise kh_error("bad_arg", errors.BAD_ARG, name="content_type")
    if not (check_text(title) and check_text(body)):
        raise kh_error("bad_text", errors.BAD_TEXT)
    data = body.encode()
    if len(data) > deps.settings.max_record_bytes:
        raise kh_error("too_large", errors.TOO_LARGE)
    if deps.blobs is None:
        raise kh_error("not_configured", errors.NOT_CONFIGURED)
    wanted = sorted(set(labels))
    if wanted:
        async with call.conn.cursor() as cur:
            await cur.execute("SELECT name FROM kh.labels WHERE name = ANY(%s)", (wanted,))
            known = {r[0] for r in await cur.fetchall()}
        if known != set(wanted) or set(wanted) & deps.config.archived_label_set:
            raise kh_error("bad_label", errors.BAD_LABEL)

    policy = await _document_policy(call, "sync_document")
    async with call.conn.cursor() as cur:
        await cur.execute(_EXISTS_SQL, (policy.audience, source, source_ref))
        found = await cur.fetchone()
    exists = found is not None
    decision = evaluate(
        policy,
        WriteRequest("update" if exists else "create", source, source_ref, content_type,
                     authority or None, wanted),
        await load_ranks(call.conn),
    )
    if not decision.allowed:
        text = AUTHORITY_ABOVE_MAX if decision.reason == "authority_above_max" else DENIED
        raise await _deny(call, "sync_document", policy.name, decision.reason, text)
    if not upload and content_type in PROCESSED_TYPES:
        # checked after the policy, so a type the policy does not list is refused as before (plan 109)
        raise kh_error("bad_arg", errors.BAD_ARG, name="content_type")

    rev_fields: dict[str, Any] = {
        "policy": policy.name, "content_type": content_type, "title": title, "labels": wanted,
        "review_by": review_by, "supersedes": supersedes, "derived_from": derived_from,
        "authority": authority, "source_revision": source_revision, "source_url": source_url,
        "summary": "",
    }
    if upload:
        rev_fields.update(await _upload_fields(call, upload, content_type))
    try:
        result = await submit(
            call,
            {"source": source, "source_ref": source_ref, **({"id": str(found[0])} if found else {})},
            rev_fields,
            data,
        )
    except pg_errors.Error as exc:
        raise await _map_submit_error(call, policy.name, exc) from None
    return {
        "id": f"doc:{result.document_id}",
        "revision": result.revision_id,
        "number": result.number,
        "state": result.state,
        "unchanged": result.unchanged,
        "review_url": _review_url(deps, result.revision_id, result.state),
        "processing": bool(upload) and not result.unchanged,
    }


async def _upload_fields(call: ToolCall, upload: str, content_type: str) -> dict[str, Any]:
    """The revision fields of an open upload of this key (plan 111, 3.6); ``unknown upload`` otherwise.

    The definer checks the same row again under its lock and consumes it.
    """
    m = _UPLOAD_RE.fullmatch(upload)
    if m is None:
        raise kh_error("unknown_upload", errors.UNKNOWN_UPLOAD)
    async with call.conn.cursor() as cur:
        await cur.execute(_UPLOAD_SQL, (m.group(1),))
        row = await cur.fetchone()
    if row is None or row[2] != content_type:
        raise kh_error("unknown_upload", errors.UNKNOWN_UPLOAD)
    return {"upload": m.group(1), "sha256": row[0], "size": int(row[1]), "content_type": row[2]}


async def _map_submit_error(call: ToolCall, policy_name: str, exc: pg_errors.Error) -> KhError:
    """The fixed-text error for a failure of ``kh.submit_revision``, by SQLSTATE."""
    state = exc.sqlstate
    if state == "P0K11" and exc.diag.message_primary == BAD_LINKS:
        return kh_error("bad_links", BAD_LINKS)
    if state == "P0K11" and exc.diag.message_primary == errors.UNKNOWN_UPLOAD:
        return kh_error("unknown_upload", errors.UNKNOWN_UPLOAD)
    if state in ("P0K10", "P0K11"):  # not permitted, or the document belongs to another policy
        return await _deny(call, "sync_document", policy_name, "definer", DENIED)
    if state == "P0K12":  # here it means: the document was withdrawn
        return kh_error("document_withdrawn", DOC_WITHDRAWN)
    if state == "22023":
        return kh_error("bad_arg", errors.BAD_ARG, name="title")
    raise exc


async def withdraw_documents(call: ToolCall, source: str, source_refs: list[str]) -> dict[str, Any]:
    _require_workflow(call)
    if "\x00" in source or any("\x00" in r for r in source_refs):
        raise kh_error("bad_arg", errors.BAD_ARG, name="source_refs")
    if len(source_refs) > MAX_REFS:
        raise kh_error("too_many_refs", TOO_MANY_REFS)
    refs = sorted(set(source_refs))
    policy = await _document_policy(call, "withdraw_documents")
    async with call.conn.cursor() as cur:
        await cur.execute(_LIVE_REFS_SQL, (policy.audience, source, policy.name, refs))
        live = {r[0] for r in await cur.fetchall()}
    try:
        async with call.conn.transaction():  # a savepoint: a refusal must not abort the call
            cur = await call.conn.execute("SELECT kh.withdraw_source_documents(%s, %s)", (source, refs))
            row = await cur.fetchone()
    except pg_errors.Error as exc:
        if exc.sqlstate != "P0K10":
            raise
        keeps = exc.diag.message_primary == KEEPS_DOCUMENTS
        raise await _deny(
            call, "withdraw_documents", policy.name, "on_source_delete" if keeps else "definer",
            KEEPS_DOCUMENTS if keeps else DENIED,
        ) from None
    return {"withdrawn": int(row[0]), "not_found": [r for r in refs if r not in live]}


async def list_source_documents(
    call: ToolCall, source: str, cursor: str = "", limit: int = DEFAULT_PAGE
) -> dict[str, Any]:
    _require_workflow(call)
    if "\x00" in source or "\x00" in cursor:
        raise kh_error("bad_arg", errors.BAD_ARG, name="cursor")
    if not 1 <= limit <= DEFAULT_PAGE:
        raise kh_error("bad_arg", errors.BAD_ARG, name="limit")
    policy = await _document_policy(call, "list_source_documents")
    if source not in policy.sources:
        return {"items": [], "cursor": ""}
    scope = list(policy.scope)
    async with call.conn.cursor() as cur:
        await cur.execute(_LIST_SQL, (policy.audience, source, policy.name, cursor, scope, scope, limit + 1))
        rows = await cur.fetchall()
    page = rows[:limit]
    return {
        "items": [
            {"source_ref": r[0], "id": f"doc:{r[1]}", "state": r[2], "sha256": r[3], "source_revision": r[4]}
            for r in page
        ],
        "cursor": page[-1][0] if len(rows) > limit else "",
    }


def register(server: MCPServer, deps: Deps) -> None:
    server.tool(
        name="sync_document",
        description=(
            "Create or update a document from a source (hub keys only). The key's ingestion policy decides: "
            "a key without a document policy, or a write outside it, is refused. source and source_ref "
            "identify the document; sending the same content and metadata again answers unchanged and "
            "stores nothing. The policy decides whether the text is published at once, published with a "
            "reduced authority, or waits for approval (state pending; review_url names the review page "
            "when it is on). authority names a category up to the policy maximum; empty keeps the current "
            "one or the policy default. review_by is YYYY-MM-DD and optional. supersedes and derived_from "
            "list doc: and rec: ids of the same group. Titles are one line; text may hold no control "
            "characters other than tab and newline, no bidirectional controls, no HTML comment or tag. "
            "An original (PDF, Office, HTML or image) is first sent to POST /ingest/upload; pass the "
            "returned upl: id as upload, its content_type and an empty body. Its text is extracted before "
            "it publishes, and processing is true in the answer."
        ),
    )(tool_guard("sync_document", deps)(sync_document))
    server.tool(
        name="withdraw_documents",
        description=(
            "Withdraw the documents of one source whose source_refs were deleted at the source (hub keys "
            "only, at most 500 refs). Only documents of the key's own policy are touched, and only when "
            "the policy's on_source_delete is withdraw. Answers the number withdrawn and the refs that "
            "were not found."
        ),
    )(tool_guard("withdraw_documents", deps)(withdraw_documents))
    server.tool(
        name="list_source_documents",
        description=(
            "List the published documents of one source that this key's policy covers (hub keys only), "
            "ordered by source_ref, with the sha256 and source_revision of the published text. "
            "Pass the returned cursor to read the next page; an empty cursor means the end."
        ),
    )(tool_guard("list_source_documents", deps)(list_source_documents))
