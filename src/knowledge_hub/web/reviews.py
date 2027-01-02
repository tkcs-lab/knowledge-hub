"""REST reviews of the browser application (plan 115, 3.6, 3.7 and 3.13).

The three routes run inside ``rest_guard`` (sign-in, rate limit, usage) and use ``review/service.py`` on the
``kh_review`` pool as the person; the guard's own ``kh_app`` transaction stays unused. A person without
approver groups is refused (403 ``forbidden``). A decision fails closed: it needs the CSRF check of
``web/csrf.py`` (403 ``csrf``), then approver groups (403 ``forbidden``), then a sign-in not older than
``KH_REVIEW_SESSION_MINUTES`` (401 ``reauth``), then a valid body (400) before the database is touched.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import Response

from knowledge_hub.api.models import DecisionRequest
from knowledge_hub.mcp.errors import KhError, ToolCall
from knowledge_hub.review import service
from knowledge_hub.review.auth import ReviewContext
from knowledge_hub.web.csrf import CsrfError, check_write
from knowledge_hub.web.guard import FORBIDDEN, NOT_FOUND, error_response, rest_guard
from knowledge_hub.web.people import WebUser
from knowledge_hub.web.reads import parse_uuid
from knowledge_hub.web.session import WebContext
from knowledge_hub.zones import local_only_groups

REAUTH = "sign in again to decide"
CHANGED = "This proposal changed since you opened it. Reload to see the new version."
AUTHORITY_ABOVE = "authority above the policy maximum"
EXTRACTION_UNUSABLE = "the extraction is not usable"
UNAVAILABLE = "the proposal text cannot be read now"
MAX_DECISION_BYTES = 16 * 1024
CANDIDATE_VALUES = frozenset(service.CANDIDATE_DECISIONS) | frozenset(service.POLICY_DECISIONS)
BAD_DECISION = "decision: not allowed for this proposal"
OVERRIDE_REFUSED = "You may not set the rule of this policy aside."
# plan 163, 3.8: the strict rules in words; a held decision answers with the code and these
HOLD_TEXT = {
    "awaiting_enhancement": "The policy waits for the enhanced text; this text is held until it is decided.",
    "enhancement_failed": "The enhancement failed; this text is held until it is decided.",
    "enhancement_unresolved": "The enhancement was cancelled or rejected; this text is held.",
    "enhancement_not_available": "The enhancement does not take this kind of file; this text is held.",
    "verification_required": "The policy needs a person to compare this text with the original first.",
}


def review_context(web: WebContext) -> ReviewContext:
    return ReviewContext(
        settings=web.settings,
        config=web.config,
        signer=web.signer,
        key=web.key,
        upstream=web.upstream,
        pool=web.review_pool,
        membership=web.membership,
        blobs=web.blobs,
        now=web.now,
    )


def _extraction(e: service.Extraction | None) -> dict[str, Any] | None:
    return None if e is None else {"rendition": e.rendition, "state": e.state, "reasons": list(e.reasons)}


def _detail_extraction(e: service.Extraction | None) -> dict[str, Any] | None:
    out = _extraction(e)
    if out is not None and e is not None:
        out["figures"] = e.figures
    return out


def _row(item: service.ReviewItem) -> dict[str, Any]:
    return {
        "revision": item.revision,
        "document": item.document,
        "title": item.title,
        "group": item.group,
        "approver_group": item.approver_group,
        "policy": item.policy,
        "number": item.number,
        "submitted_at": item.submitted_at,
        "submitter": item.submitter,
        "content_type": item.content_type,
        "extraction": _extraction(item.extraction),
    }


def _diff(d: service.Diff) -> dict[str, Any]:
    return {"lines": [{"kind": ln.kind, "text": ln.text} for ln in d.lines], "truncated": d.truncated}


def _finding(f: Any) -> dict[str, Any]:
    box = f.get("box")
    page = f.get("page")
    return {
        "check": f.get("check") if isinstance(f.get("check"), str) else None,
        "reason": f.get("reason") if isinstance(f.get("reason"), str) else None,
        "page": page if isinstance(page, int) and not isinstance(page, bool) else None,
        "box": [float(x) for x in box] if isinstance(box, list) and all(
            isinstance(x, (int, float)) and not isinstance(x, bool) for x in box) else None,
    }


def _candidate(c: service.Candidate | None) -> dict[str, Any] | None:
    if c is None:
        return None
    return {
        "rendition": c.rendition,
        "origin": c.origin,
        "state": c.state,
        "reasons": list(c.reasons),
        "build": c.build,
        "index_ready": c.index_ready,
        "assessment": {
            "id": c.assessment,
            "outcome": c.outcome,
            "derivation_id": c.derivation,
            "open_findings": [_finding(f) for f in c.open_findings],
        },
        "hold_reasons": list(c.hold_reasons),
        "differences": _diff(c.differences),
        "allowed_decisions": list(c.decisions),
        "derivation": c.derivation,
    }


def _hold_reason(v: Any) -> str | None:
    value = v.get("hold_reason")
    return value if isinstance(value, str) and value in service.HOLD_REASONS else None


def _detail(p: service.ReviewProposal) -> dict[str, Any]:
    v = p.view

    def s(key: str) -> str:
        value = v.get(key)
        return "" if value is None else str(value)

    return {
        "revision": p.revision,
        "document": s("document_id"),
        "title": s("title"),
        "number": int(v.get("number") or 0),
        "state": s("state"),
        "group": s("audience"),
        "approver_group": s("approver_group"),
        "policy": s("policy"),
        "source": s("source"),
        "source_ref": s("source_ref"),
        "submitter": s("submitted_by_sub"),
        "submitter_type": s("submitted_by_type"),
        "submitted_at": s("created_at"),
        "summary": s("summary"),
        "content_type": s("content_type"),
        "sha256": s("sha256"),
        "authority": s("authority"),
        "meta": [
            {"field": m.field, "published": service.mark(m.published), "proposed": service.mark(m.proposed),
             "changed": m.changed}
            for m in p.meta
        ],
        "diff": _diff(p.diff),
        "extraction": _detail_extraction(p.extraction),
        "decisions": list(p.decisions),
        "authorities": list(p.authorities),
        "digest": p.digest,
        "index_ready": v.get("index_ready") if isinstance(v.get("index_ready"), bool) else None,
        "hold_reason": _hold_reason(v),
        "candidate": _candidate(p.candidate),
        "rollback_targets": [
            {"rendition": t.get("rendition"), "build": t.get("build"), "assessment": t.get("assessment"),
             "origin": t.get("origin"), "first_active_at": t.get("first_active_at"),
             "hold_reasons": [x for x in (t.get("hold_reasons") or []) if x in HOLD_TEXT]}
            for t in p.rollback_targets
        ],
    }


def _forbidden() -> Response:
    return error_response(403, "forbidden", FORBIDDEN)


def _failure(exc: service.ReviewError) -> Response:
    """A review failure as the fixed REST answer (the texts of plan 3.13)."""
    if isinstance(exc, service.NotFound):
        return error_response(404, "not_found", NOT_FOUND)
    if isinstance(exc, service.ProposalChanged):
        return error_response(409, "proposal_changed", CHANGED)
    if isinstance(exc, service.AuthorityNotPermitted):
        return error_response(400, "bad_request", AUTHORITY_ABOVE)
    if isinstance(exc, service.ExtractionUnusable):
        return error_response(400, "bad_request", EXTRACTION_UNUSABLE)
    if isinstance(exc, service.IndexNotReady):
        # plan 163, 3.7: the build was asked for; the same decision succeeds once it is ready
        return error_response(409, exc.code, exc.text, retry_after=5)
    if isinstance(exc, service.PublicationHeld):
        # plan 163, 3.8: nothing was published; only an override of a permitted person publishes the text
        reason = exc.reason if exc.reason in HOLD_TEXT else None
        reasons = [r for r in exc.reasons if r in HOLD_TEXT]
        text = HOLD_TEXT[reason] if reason else "A rule of the policy holds this text."
        return error_response(409, exc.code, text, reason=reason, reasons=reasons)
    if isinstance(exc, service.OverrideRefused):
        return error_response(403, "override_refused", OVERRIDE_REFUSED)
    if isinstance(exc, service.InvalidDecision):
        return error_response(400, "bad_request", BAD_DECISION)
    if isinstance(exc, service.Unavailable):
        return error_response(503, "internal", UNAVAILABLE)
    raise exc  # IntegrityFailed and unknown failures: the guard answers 500 with a ref


def build_review_handlers(web: WebContext, settings: Any) -> dict[str, Any]:
    ctx = review_context(web)

    async def listing(call: ToolCall, request: Request, user: WebUser) -> Any:
        if not user.approver_groups:
            return _forbidden()
        items = await service.pending_for(ctx, user.email)
        local = await local_only_groups(call.conn, call.deps.config)
        return {"items": [{**_row(i), "local_only": i.group in local} for i in items]}

    async def detail(call: ToolCall, request: Request, user: WebUser) -> Any:
        if not user.approver_groups:
            return _forbidden()
        rev = str(parse_uuid(request.path_params["rev"]))
        try:
            answer = _detail(await service.proposal(ctx, user.email, rev))
        except service.ReviewError as exc:
            return _failure(exc)
        answer["local_only"] = answer["group"] in await local_only_groups(call.conn, call.deps.config)
        return answer

    async def decision(call: ToolCall, request: Request, user: WebUser) -> Any:
        try:
            check_write(request, settings, user, key=web.key)
        except CsrfError as exc:
            return exc.response()
        if not user.approver_groups:
            return _forbidden()
        if web.now() - user.iat > int(settings.review_session_minutes) * 60:
            return error_response(401, "reauth", REAUTH)
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_DECISION_BYTES:
            return error_response(413, "too_large", "the request body is too large")
        rev = str(parse_uuid(request.path_params["rev"]))
        try:
            body = DecisionRequest.model_validate(json.loads(await request.body()))
        except (ValueError, ValidationError) as exc:
            field = "body"
            if isinstance(exc, ValidationError) and exc.errors():
                field = ".".join(str(p) for p in exc.errors()[0]["loc"]) or "body"
            raise KhError("bad_request", f"{field}: invalid") from None
        if body.rendition:
            try:
                uuid.UUID(body.rendition)
            except ValueError:
                raise KhError("bad_request", "rendition: invalid") from None
        if body.decision in CANDIDATE_VALUES:
            return await candidate_decision(user, rev, body)
        wanted = service.Decision(
            body.decision, body.digest, body.rendition or "", body.authority or "", body.note
        )
        try:
            out = await service.decide(ctx, user.email, rev, wanted)
        except service.ReviewError as exc:
            return _failure(exc)
        return {"state": out.state, "revision": out.revision, "number": out.number}

    async def candidate_decision(user: WebUser, rev: str, body: DecisionRequest) -> Any:
        """A decision on one text of a converted original, with the ids the person saw (plan 163, 3.9).

        The approver right is re-read by the service on this request (present membership, then the
        database's own ``kh.approvers`` check); a stale id is the database's P0K12, answered 409."""
        for field in ("build", "assessment"):
            value = getattr(body, field)
            if value:
                try:
                    uuid.UUID(value)
                except ValueError:
                    raise KhError("bad_request", f"{field}: invalid") from None
        wanted = service.CandidateDecision(
            decision=body.decision, digest=body.digest, rendition=body.rendition or "",
            build=body.build or "", assessment=body.assessment or "", authority=body.authority or "",
            accept=body.accept, note=body.note, derivation=body.derivation or "",
            unmet=tuple(body.unmet), accepted_findings=tuple(body.accepted_findings),
        )
        try:
            out = await service.decide_candidate(ctx, user.email, rev, wanted)
        except service.ReviewError as exc:
            return _failure(exc)
        return {"state": out.state, "revision": out.revision, "number": out.number}

    return {"listing": listing, "detail": detail, "decision": decision}


def review_routes(web: WebContext, deps: Any, settings: Any) -> list[tuple[str, str, Any]]:
    """``(path, method, endpoint)`` of the three routes."""
    h = build_review_handlers(web, settings)
    return [
        ("/api/v1/reviews", "GET", rest_guard(web, deps, "/api/v1/reviews", h["listing"])),
        ("/api/v1/reviews/{rev}", "GET", rest_guard(web, deps, "/api/v1/reviews/{rev}", h["detail"])),
        (
            "/api/v1/reviews/{rev}/decision",
            "POST",
            rest_guard(web, deps, "/api/v1/reviews/{rev}/decision", h["decision"]),
        ),
    ]
