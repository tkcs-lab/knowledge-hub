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

from knowledge_hub.review import render, service
from knowledge_hub.review.actions import build_action_routes, decision_token, logout_token
from knowledge_hub.review.auth import (
    ReviewContext,
    Reviewer,
    build_auth_routes,
    current_reviewer,
    empty,
    secured,
    to_login,
)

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


def _row(item: service.ReviewItem) -> dict[str, Any]:
    """The keys ``render.list_page`` reads."""
    return {
        "id": item.revision, "title": item.title, "number": item.number,
        "approver_group": item.approver_group, "audience": item.group, "policy": item.policy,
        "authority": item.authority, "source": item.source, "source_ref": item.source_ref,
        "submitted_by_type": item.submitter_type, "created_at": item.submitted_at,
    }


def build_review_routes(ctx: ReviewContext) -> list[Route]:
    css = _css()

    async def stylesheet(request: Request) -> Response:
        return secured(Response(css, media_type="text/css; charset=utf-8"))

    async def pending(request: Request) -> Response:
        who = current_reviewer(request, ctx)
        if who is None:
            return to_login()
        groups = sorted(who.groups)
        items = [_row(item) for item in await service.pending_for(ctx, who.email)]
        return _html(render.list_page(who.email, groups, items, logout_csrf=logout_token(ctx, who)))

    async def detail(request: Request) -> Response:
        who = current_reviewer(request, ctx)
        if who is None:
            return to_login()
        rev = _rev_id(request.path_params["rev"])
        if rev is None or not who.groups:
            return _not_found(who)
        try:
            prop = await service.proposal(ctx, who.email, rev)
        except service.NotFound:
            return _not_found(who)
        except service.Unavailable:
            return _html(render.message_page("Unavailable", UNAVAILABLE, who=who.email,
                                             logout_csrf=logout_token(ctx, who)), 503)
        except service.IntegrityFailed as exc:
            log.error("review: blob integrity check failed for %s", exc)
            return _html(render.message_page("Integrity check failed", INTEGRITY, who=who.email,
                                             logout_csrf=logout_token(ctx, who)), 500)
        view = prop.view
        processing = (view.get("processing") or {}) if render.is_processed(view) else None
        rendition = str((processing or {}).get("rendition") or "")
        csrf = decision_token(ctx.key, who.iat, who.email, rev, prop.digest, rendition)
        return _html(
            render.detail_page(
                who.email, view, prop.base, prop.old_text, prop.new_text,
                authorities=list(prop.authorities), csrf=csrf,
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
