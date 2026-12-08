"""Routes of the review page (plan 109, 3.9): sign-in, the pending list, one proposal and its decision.

Every answer carries the security headers of ``auth.SECURITY_HEADERS``. A person who is not signed in is
sent to ``/review/login`` (no ``next`` parameter). A revision outside the person's approver groups, or one
the database does not show them, answers 404 like a missing one. The decision POST and the sign-out are
in ``actions.py``.
"""

from __future__ import annotations

import logging
import uuid
from importlib import resources
from typing import Any

from starlette.requests import Request
from starlette.responses import HTMLResponse, Response
from starlette.routing import Route

from knowledge_hub.processing.artifacts import read_artifact
from knowledge_hub.review import render
from knowledge_hub.review.actions import build_action_routes, decision_token, logout_token
from knowledge_hub.review.auth import (
    ReviewContext,
    Reviewer,
    build_auth_routes,
    current_reviewer,
    empty,
    review_tx,
    secured,
    to_login,
)
from knowledge_hub.revisions.store import BlobIntegrityError, read_verified

log = logging.getLogger(__name__)

NOT_FOUND = "proposal not found"
INTEGRITY = "the stored text of this proposal failed its integrity check"
UNAVAILABLE = "the review page is unavailable; try again later"


def _html(text: str, status: int = 200) -> Response:
    return secured(HTMLResponse(text, status_code=status))


def _css() -> bytes:
    try:
        return resources.files("knowledge_hub.review").joinpath("static/review.css").read_bytes()
    except (FileNotFoundError, OSError):
        log.warning("review: static/review.css is missing from the package")
        return b""


def _rev_id(value: str) -> str | None:
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return None
    text = str(parsed)
    return text if text == value.lower() else None


async def _authorities(conn: Any, max_authority: str) -> list[str]:
    cur = await conn.execute(
        "SELECT name FROM kh.authority"
        " WHERE rank <= (SELECT rank FROM kh.authority WHERE name = %s) ORDER BY rank DESC",
        (max_authority,),
    )
    return [name for (name,) in await cur.fetchall()]


async def _view(conn: Any, rev: str) -> dict[str, Any] | None:
    cur = await conn.execute("SELECT kh.revision_view(%s::uuid)", (rev,))
    row = await cur.fetchone()
    return row[0] if row and isinstance(row[0], dict) else None


_READABLE = ("passed", "degraded")


async def _extracted(blobs: Any, view: dict[str, Any]) -> str:
    """The Markdown of the rendition a processed revision shows ("" while there is none to read)."""
    p = view.get("processing") or {}
    if p.get("state") in _READABLE and p.get("markdown_key") and p.get("markdown_sha256"):
        return _text(await read_artifact(blobs, {"key": p["markdown_key"], "sha256": p["markdown_sha256"]}))
    return ""


async def _body_text(blobs: Any, view: dict[str, Any]) -> str:
    if render.is_processed(view):
        return await _extracted(blobs, view)
    return _text(await read_verified(blobs, view["blob_key"], view["sha256"]))


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def build_review_routes(ctx: ReviewContext) -> list[Route]:
    css = _css()

    async def stylesheet(request: Request) -> Response:
        return secured(Response(css, media_type="text/css; charset=utf-8"))

    async def pending(request: Request) -> Response:
        who = current_reviewer(request, ctx)
        if who is None:
            return to_login()
        groups = sorted(who.groups)
        items: list[dict[str, Any]] = []
        if groups:
            async with review_tx(ctx, who) as conn:
                cur = await conn.execute("SELECT kh.pending_for_reviewer()")
                rows = [r for (r,) in await cur.fetchall()]
            # The database lists the groups kh.approvers names; the page also needs today's membership.
            items = [r for r in rows if isinstance(r, dict) and r.get("approver_group") in who.groups]
        return _html(render.list_page(who.email, groups, items, logout_csrf=logout_token(ctx, who)))

    async def detail(request: Request) -> Response:
        who = current_reviewer(request, ctx)
        if who is None:
            return to_login()
        rev = _rev_id(request.path_params["rev"])
        if rev is None or not who.groups:
            return _not_found(who)
        async with review_tx(ctx, who) as conn:
            view = await _view(conn, rev)
            if view is None or view.get("approver_group") not in who.groups:
                return _not_found(who)
            base_id = view.get("base_revision")
            base = await _view(conn, str(base_id)) if base_id else None
            authorities = await _authorities(conn, str(view.get("max_authority") or ""))
        if ctx.blobs is None:
            return _html(render.message_page("Unavailable", UNAVAILABLE, who=who.email,
                                             logout_csrf=logout_token(ctx, who)), 503)
        try:
            new_text = await _body_text(ctx.blobs, view)
            old_text = await _body_text(ctx.blobs, base) if base else ""
        except BlobIntegrityError as exc:
            log.error("review: blob integrity check failed for %s", exc)
            return _html(render.message_page("Integrity check failed", INTEGRITY, who=who.email,
                                             logout_csrf=logout_token(ctx, who)), 500)
        processing = (view.get("processing") or {}) if render.is_processed(view) else None
        rendition = str((processing or {}).get("rendition") or "")
        csrf = decision_token(ctx.key, who.iat, who.email, rev, str(view.get("digest") or ""), rendition)
        return _html(
            render.detail_page(
                who.email, view, base, old_text, new_text, authorities=authorities, csrf=csrf,
                logout_csrf=logout_token(ctx, who), processing=processing,
            )
        )

    def _not_found(who: Reviewer) -> Response:
        token = logout_token(ctx, who)
        return _html(render.message_page("Not found", NOT_FOUND, who=who.email, logout_csrf=token), 404)

    async def bare(request: Request) -> Response:
        return empty(404)

    return [
        Route("/review", pending, methods=["GET"]),
        Route("/review/static/review.css", stylesheet, methods=["GET"]),
        *build_auth_routes(ctx),
        *build_action_routes(ctx),
        Route("/review/static/{rest:path}", bare, methods=["GET"]),
        Route("/review/{rev}", detail, methods=["GET"]),
    ]
