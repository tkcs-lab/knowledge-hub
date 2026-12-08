"""POST handlers of the review page (plan 109, 3.9): the decision on a proposal, and sign-out.

Every POST passes the same gate before anything else happens: ``Origin`` equals the origin of
``KH_PUBLIC_URL``; ``Sec-Fetch-Site``, when sent, is ``same-origin``; the body is
``application/x-www-form-urlencoded``; the person has a valid session; the ``csrf`` field equals
HMAC(review key, ``csrf|<session iat>|<email>|<rev>|<digest>``, plus ``|<rendition>`` for a processed
original: see ``decision_token``), compared in constant time. Any failure
answers 403 with an empty body and changes nothing.

The decision calls ``kh.publish_revision`` (approve, or accept a degraded extraction; a processed original
passes its rendition) or ``kh.decide_revision`` (reject, request changes)
through the ``kh_review`` pool as the person (``review_tx``). A revision outside the person's approver
groups answers 404 like a missing one, before and inside the database (P0K13).
"""

from __future__ import annotations

import hmac
import logging
import uuid
from typing import Any
from urllib.parse import parse_qs, urlsplit

import psycopg
from psycopg_pool import PoolTimeout
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response
from starlette.routing import Route

from knowledge_hub.review import render
from knowledge_hub.review.auth import (
    SESSION_COOKIE,
    ReviewContext,
    Reviewer,
    csrf_token,
    current_reviewer,
    empty,
    review_tx,
    secured,
)

log = logging.getLogger(__name__)

FORM_TYPE = "application/x-www-form-urlencoded"
MAX_BODY = 16 * 1024
MAX_NOTE = 2000
FIELDS = frozenset({"decision", "authority", "digest", "rendition", "csrf", "note"})
LOGOUT_REV = "logout"  # the csrf token of the sign-out form binds this in place of a revision

NOT_FOUND = "proposal not found"
STALE = "the document changed since this proposal; ask for a new proposal"
AUTHORITY = "the policy of this proposal does not permit that authority"
UNUSABLE = "The extraction is not usable."
BAD_DECISION = "choose approve, reject or request changes"
NOTE_TOO_LONG = f"the note is longer than {MAX_NOTE} characters"
UNAVAILABLE = "the review page is unavailable; try again later"
SIGNED_OUT = "You are signed out."

# decision field -> the revision state kh.decide_revision sets (approve publishes instead)
DECISIONS = {
    "approve": "published",
    "accept_degraded": "published",
    "reject": "rejected",
    "changes": "changes_requested",
}
DONE = {
    "accept_degraded": (
        "Published", "Revision {number} of “{title}” is published with authority {authority}"
        " and a degraded extraction."),
    "approve": ("Published", "Revision {number} of “{title}” is published with authority {authority}."),
    "reject": ("Rejected", "Revision {number} of “{title}” is rejected."),
    "changes": ("Changes requested", "Changes are requested for revision {number} of “{title}”."),
}


def public_origin(url: str) -> str:
    """The origin a browser sends for pages of ``url``: scheme and host, the port only when not default."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    default = {"https": 443, "http": 80}.get(scheme)
    return f"{scheme}://{host}" if port is None or port == default else f"{scheme}://{host}:{port}"


def logout_token(ctx: ReviewContext, who: Reviewer) -> str:
    """The csrf value of a sign-out form for ``who`` (the decision formula with ``logout`` and no digest)."""
    return csrf_token(ctx.key, who.iat, who.email, LOGOUT_REV, "")


def _same_origin(request: Request, origin: str) -> bool:
    sent = request.headers.get("origin")
    if sent is None or not hmac.compare_digest(sent.encode(), origin.encode()):
        return False
    site = request.headers.get("sec-fetch-site")
    if site is not None and site != "same-origin":
        return False
    media = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    return media == FORM_TYPE


async def _body(request: Request) -> bytes | None:
    size = request.headers.get("content-length")
    if size is not None and (not size.isdigit() or int(size) > MAX_BODY):
        return None
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_BODY:
            return None
    return bytes(data)


def _form(data: bytes) -> dict[str, str] | None:
    """The form fields, each at most once and all known; None for anything else."""
    try:
        text = data.decode("utf-8", errors="strict")
        parsed = parse_qs(text, keep_blank_values=True, strict_parsing=bool(text), errors="strict",
                          max_num_fields=len(FIELDS))
    except (UnicodeDecodeError, ValueError):
        return None
    if not set(parsed) <= FIELDS or any(len(values) != 1 for values in parsed.values()):
        return None
    return {name: values[0] for name, values in parsed.items()}


def decision_token(key: bytes, iat: int, email: str, rev: str, digest: str, rendition: str = "") -> str:
    """The csrf value of a decision form: ``csrf|<iat>|<email>|<rev>|<digest>``, and ``|<rendition>`` when
    the revision is a processed original, so a token never approves another rendition."""
    return csrf_token(key, iat, email, rev, f"{digest}|{rendition}" if rendition else digest)


def _csrf_ok(
    ctx: ReviewContext, who: Reviewer, rev: str, digest: str, sent: str, rendition: str = ""
) -> bool:
    want = decision_token(ctx.key, who.iat, who.email, rev, digest, rendition)
    return hmac.compare_digest(sent.encode("utf-8", "replace"), want.encode())


def _rev_id(value: str) -> str | None:
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return None
    text = str(parsed)
    return text if text == value.lower() else None


def _html(text: str, status: int = 200) -> Response:
    return secured(HTMLResponse(text, status_code=status))


def _message(
    ctx: ReviewContext, who: Reviewer, title: str, text: str, status: int, rev: str | None = None
) -> Response:
    back = (
        f'<p><a href="/review/{render.esc(rev)}">Reload the proposal</a></p>' if rev else ""
    ) + '<p><a href="/review">Pending proposals</a></p>'
    body = f"<h2>{render.esc(title)}</h2><p>{render.esc(text)}</p>{back}"
    return _html(render.page(title, body, who=who.email, logout_csrf=logout_token(ctx, who)), status)


async def _view(conn: Any, rev: str) -> dict[str, Any] | None:
    cur = await conn.execute("SELECT kh.revision_view(%s::uuid)", (rev,))
    row = await cur.fetchone()
    return row[0] if row and isinstance(row[0], dict) else None


def build_action_routes(ctx: ReviewContext) -> list[Route]:
    origin = public_origin(str(ctx.settings.public_url or ""))

    async def gate(request: Request) -> tuple[Reviewer, dict[str, str]] | None:
        """The POST rules up to the form; the csrf check itself needs the revision and digest."""
        if not _same_origin(request, origin):
            return None
        who = current_reviewer(request, ctx)
        if who is None:
            return None
        data = await _body(request)
        form = _form(data) if data is not None else None
        if form is None or not form.get("csrf"):
            return None
        return who, form

    async def decision(request: Request) -> Response:
        passed = await gate(request)
        raw = request.path_params["rev"]
        if passed is None:
            return empty(403)
        who, form = passed
        digest = form.get("digest", "")
        rendition = form.get("rendition", "")
        if not digest or not _csrf_ok(ctx, who, raw, digest, form["csrf"], rendition):
            return empty(403)
        rev = _rev_id(raw)
        if rev is None or not who.groups:
            return _message(ctx, who, "Not found", NOT_FOUND, 404)
        choice = form.get("decision", "")
        if choice not in DECISIONS:
            return _message(ctx, who, "Invalid decision", BAD_DECISION, 400, rev)
        if rendition and _rev_id(rendition) is None:
            return _message(ctx, who, "Invalid decision", BAD_DECISION, 400, rev)
        note = form.get("note", "")
        if len(note) > MAX_NOTE:
            return _message(ctx, who, "Note too long", NOTE_TOO_LONG, 400, rev)
        authority = form.get("authority", "").strip()
        try:
            async with review_tx(ctx, who) as conn:
                view = await _view(conn, rev)
                if view is None or view.get("approver_group") not in who.groups:
                    return _message(ctx, who, "Not found", NOT_FOUND, 404)
                processed = render.is_processed(view)
                if choice == "accept_degraded" and not processed:
                    return _message(ctx, who, "Invalid decision", BAD_DECISION, 400, rev)
                if choice in ("approve", "accept_degraded"):
                    if processed:
                        if not rendition:
                            return _message(ctx, who, "Extraction not usable", UNUSABLE, 409, rev)
                        cur = await conn.execute(
                            "SELECT kh.publish_revision(%s::uuid, %s, %s, %s::uuid, %s)",
                            (rev, digest, authority, rendition, choice == "accept_degraded"),
                        )
                    else:
                        cur = await conn.execute(
                            "SELECT kh.publish_revision(%s::uuid, %s, %s)", (rev, digest, authority)
                        )
                    row = await cur.fetchone()
                    result = row[0] if row and isinstance(row[0], dict) else {}
                else:
                    await conn.execute(
                        "SELECT kh.decide_revision(%s::uuid, %s, %s, %s)",
                        (rev, digest, DECISIONS[choice], note),
                    )
                    result = {}
        except psycopg.Error as exc:
            state = exc.sqlstate
            if state == "P0K12":
                return _message(ctx, who, "Proposal changed", STALE, 409, rev)
            if state == "P0K13":
                return _message(ctx, who, "Not found", NOT_FOUND, 404)
            if state == "P0K15":
                return _message(ctx, who, "Extraction not usable", UNUSABLE, 409, rev)
            if state == "P0K10":
                return _message(ctx, who, "Authority not permitted", AUTHORITY, 400, rev)
            log.error("review: decision on %s failed (%s): %s", rev, state, type(exc).__name__)
            return _message(ctx, who, "Unavailable", UNAVAILABLE, 503)
        except PoolTimeout:
            log.error("review: no kh_review connection for the decision on %s", rev)
            return _message(ctx, who, "Unavailable", UNAVAILABLE, 503)
        log.info("review: %s %s revision %s", who.sub, DECISIONS[choice], rev)
        title, text = DONE[choice]
        filled = text.format(
            number=view.get("number"),
            title=view.get("title") or "(untitled)",
            authority=result.get("authority") or authority or view.get("authority"),
        )
        return _message(ctx, who, title, filled, 200)

    async def logout(request: Request) -> Response:
        passed = await gate(request)
        if passed is None:
            return empty(403)
        who, form = passed
        if set(form) != {"csrf"} or not _csrf_ok(ctx, who, LOGOUT_REV, "", form["csrf"]):
            return empty(403)
        resp = _html(render.page("Signed out", f"<h2>Signed out</h2><p>{render.esc(SIGNED_OUT)}</p>"))
        resp.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return resp

    return [
        Route("/review/logout", logout, methods=["POST"]),
        Route("/review/{rev}/decision", decision, methods=["POST"]),
    ]
