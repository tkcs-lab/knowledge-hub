"""The review data logic without HTML (plan 115, 3.13): the pending list, one proposal, a decision.

The review REST API (``web/reviews.py``) stands on this module. Every database call goes through the
``kh_review`` pool as the person (``review_tx``); the
definers (``kh.pending_for_reviewer``, ``kh.revision_view``, ``kh.publish_revision``, ``kh.decide_revision``,
and for a text of a converted original ``kh.promote_candidate``, ``kh.reject_candidate``,
``kh.rollback_rendition``, ``kh.verify_rendition``, ``kh.publish_with_override`` and ``kh.accept_native``)
decide, this module only shapes their answers. A strict rule of a policy (plan 163, 3.8) that holds a text
is the database's refusal P0K18, raised here as ``PublicationHeld`` with the reason. Failures are raised as
``ReviewError`` subclasses; a database or pool failure that is none of those propagates to the REST
API's error handling.

Text that is shown is never trusted: ``mark`` replaces control and format characters (bidirectional
controls, zero-width characters and the like) by a visible ``⟨U+XXXX⟩`` mark; ``proposal`` returns its diff
already marked. ``diff_lines`` itself returns the raw lines.
"""

from __future__ import annotations

import difflib
import unicodedata
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from knowledge_hub.processing.artifacts import read_artifact
from knowledge_hub.processing.formats import NATIVE_TYPES
from knowledge_hub.review.auth import ReviewContext, Reviewer, resolve, review_tx
from knowledge_hub.revisions.store import BlobIntegrityError, read_verified

MAX_DIFF_LINES = 2000

# decision value -> the revision state it leads to (approve and accept_degraded publish)
DECISION_STATES = {
    "approve": "published",
    "accept_degraded": "published",
    "reject": "rejected",
    "changes": "changes_requested",
}

# a decision on one text of a converted original (plan 163, 3.9) -> the state its answer leads to
CANDIDATE_DECISIONS = {
    "promote_candidate": "promoted",
    "reject_candidate": "rejected",
    "rollback": "rolled_back",
}

# the decisions on a policy's strict rules (plan 163, 3.8 and 3.9) -> the state their answer leads to;
# override and accept_native are offered only when kh.revision_view says may_override
POLICY_DECISIONS = {
    "verify": "verified",
    "override": "overridden",
    "accept_native": "accepted_native",
}

# the reasons of kh.hold_reasons (migration 0040)
HOLD_REASONS = frozenset({
    "awaiting_enhancement", "enhancement_failed", "enhancement_unresolved", "enhancement_not_available",
    "verification_required",
})

# the shortest reason an override or accept_native takes (the database checks it too)
MIN_OVERRIDE_REASON = 10

_READABLE = ("passed", "degraded")

# Cc control, Cf format (bidi controls, zero-width characters), Zl/Zp line and paragraph separators,
# Co private use, Cs surrogates. Tab and newline are the only ones shown as they are.
_MARKED = frozenset({"Cc", "Cf", "Zl", "Zp", "Co", "Cs"})
_KEEP = frozenset("\t\n")

META_FIELDS = (
    ("title", "Title"),
    ("authority", "Authority"),
    ("labels", "Labels"),
    ("review_by", "Review by"),
    ("supersedes", "Supersedes"),
    ("derived_from", "Derived from"),
    ("source_url", "Source URL"),
    ("source_revision", "Source revision"),
)


# --- errors ------------------------------------------------------------------------------------------


class ReviewError(Exception):
    """Base of the failures the page and the API map to answers."""


class NotFound(ReviewError):
    """No such proposal for this person (missing, malformed id, or outside their approver groups)."""


class Unavailable(ReviewError):
    """The text of the proposal cannot be read now (no blob store)."""


class IntegrityFailed(ReviewError):
    """A stored text failed its integrity check."""


class InvalidDecision(ReviewError):
    """The decision does not fit the proposal (for example accept_degraded on a native text)."""


class ProposalChanged(ReviewError):
    """P0K12: the digest no longer matches the proposal."""


class AuthorityNotPermitted(ReviewError):
    """P0K10: the authority is above the policy maximum."""


class ExtractionUnusable(ReviewError):
    """P0K15, or no rendition given for a processed original."""


INDEX_NOT_READY = "The index of this text is being prepared. Try again in a moment."


class IndexNotReady(ReviewError):
    """P0K17: the index of the text is not built yet (plan 163, 3.7); its build was asked for."""

    code = "index_not_ready"
    text = INDEX_NOT_READY


class PublicationHeld(ReviewError):
    """P0K18: a strict rule of the policy holds the text (plan 163, 3.8). ``reason`` is the first unmet
    requirement, ``reasons`` all of them, as an override has to name them."""

    code = "publication_held"

    def __init__(self, rev: str, reason: str, reasons: tuple[str, ...] = ()) -> None:
        super().__init__(rev)
        self.reason = reason
        self.reasons = reasons or (reason,)


class OverrideRefused(ReviewError):
    """P0K20: the person may not set a strict rule of this policy aside (not a member of its
    override_approvers now, or the policy names none)."""


# --- data --------------------------------------------------------------------------------------------


_FIGURE_KEYS = ("text_integrity", "text_repair", "table_structure", "converter_document_chars")


@dataclass(frozen=True)
class Extraction:
    rendition: str
    state: str
    reasons: tuple[str, ...]
    figures: dict[str, Any] | None = None


@dataclass(frozen=True)
class ReviewItem:
    """One pending proposal: the fields of ``ReviewRow``, and the ones the HTML list also shows.

    ``content_type`` and ``extraction`` are not part of ``kh.pending_for_reviewer``; they stay empty here.
    """

    revision: str
    document: str
    title: str
    group: str
    approver_group: str
    policy: str
    number: int
    submitted_at: str
    submitter: str
    content_type: str = ""
    extraction: Extraction | None = None
    authority: str = ""
    source: str = ""
    source_ref: str = ""
    submitter_type: str = ""


@dataclass(frozen=True)
class MetaRow:
    field: str
    published: str
    proposed: str
    changed: bool


@dataclass(frozen=True)
class DiffLine:
    kind: str  # context, add, del or hunk
    text: str


@dataclass(frozen=True)
class Diff:
    lines: tuple[DiffLine, ...]
    truncated: bool


@dataclass(frozen=True)
class Candidate:
    """A second text of the same original beside the shown one (plan 163, 3.9), as the approver sees it.

    ``build`` and ``assessment`` are the ids a decision on it must name; ``differences`` is the shown text
    against this one; ``decisions`` are those that fit now (``candidate_decisions``)."""

    rendition: str
    origin: str
    state: str
    reasons: tuple[str, ...]
    build: str | None
    index_ready: bool
    assessment: str | None
    outcome: str
    derivation: str | None
    open_findings: tuple[Mapping[str, Any], ...]
    hold_reasons: tuple[str, ...]
    differences: Diff
    decisions: tuple[str, ...]


@dataclass(frozen=True)
class ReviewProposal:
    """What the proposal page shows. ``view`` and ``base`` are the ``kh.revision_view`` objects."""

    revision: str
    view: Mapping[str, Any]
    base: Mapping[str, Any] | None
    old_text: str
    new_text: str
    facts: tuple[tuple[str, Any], ...]
    meta: tuple[MetaRow, ...]
    diff: Diff
    extraction: Extraction | None
    decisions: tuple[str, ...]
    authorities: tuple[str, ...]
    digest: str
    candidate: Candidate | None = None
    rollback_targets: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class Decision:
    decision: str
    digest: str
    rendition: str = ""
    authority: str = ""
    note: str = ""


@dataclass(frozen=True)
class CandidateDecision:
    """A decision on one text of a revision's original, with the ids the person saw (plan 163, 3.9).

    ``rendition`` is the text; ``build`` and ``assessment`` (empty: the text has none) are those the page
    showed for it, and ``digest`` is the revision's. ``accept`` is the explicit accept decision for a
    degraded text; ``authority`` applies when a promotion publishes a pending revision; ``note`` is the
    reason of a rejection or a rollback, and of an override or accept_native (at least ten characters).
    ``verify`` also names the ``derivation`` and the ``accepted_findings`` (each open finding, as shown);
    ``override`` names the ``unmet`` requirements the page showed (``hold_reasons``).
    """

    decision: str
    digest: str
    rendition: str
    build: str = ""
    assessment: str = ""
    authority: str = ""
    accept: bool = False
    note: str = ""
    derivation: str = ""
    unmet: tuple[str, ...] = ()
    accepted_findings: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class CandidateOutcome:
    state: str
    revision: str
    document: str
    rendition: str
    published: bool
    number: int = field(default=0, compare=False)  # of the shown revision; not part of the outcome


@dataclass(frozen=True)
class DecisionOutcome:
    state: str
    revision: str
    number: int
    title: str
    authority: str


# --- text helpers (moved from render.py) -------------------------------------------------------------


def mark(text: str) -> str:
    """``text`` with every control or format character replaced by ``⟨U+XXXX⟩`` (not yet escaped)."""
    return "".join(
        f"⟨U+{ord(ch):04X}⟩"
        if ch not in _KEEP and unicodedata.category(ch) in _MARKED
        else ch
        for ch in text
    )


def join(values: Any) -> str:
    if isinstance(values, (list, tuple)):
        return ", ".join(str(v) for v in values)
    return "" if values is None else str(values)


def diff_lines(old: str, new: str, limit: int = MAX_DIFF_LINES) -> tuple[list[tuple[str, str]], bool]:
    """``(kind, text)`` lines of the unified diff of ``old`` to ``new``, at most ``limit`` of them.

    ``kind`` is ``add``, ``del``, ``ctx`` or ``hunk``; the second value is True when the diff was cut.
    Lines are split on newline only, so other separators stay in the text and are shown marked.
    """
    a = old.split("\n") if old else []
    b = new.split("\n") if new else []
    out: list[tuple[str, str]] = []
    for line in difflib.unified_diff(a, b, lineterm="", n=3):
        if line.startswith(("---", "+++")) and not out:
            continue  # the two file header lines
        if len(out) >= limit:
            return out, True
        if line.startswith("@@"):
            out.append(("hunk", line))
        elif line.startswith("+"):
            out.append(("add", line[1:]))
        elif line.startswith("-"):
            out.append(("del", line[1:]))
        else:
            out.append(("ctx", line[1:]))
    return out, False


def marked_diff(old: str, new: str, limit: int = MAX_DIFF_LINES) -> Diff:
    """The diff as the API shows it: kinds ``context|add|del|hunk``, every line already marked."""
    lines, cut = diff_lines(old, new, limit)
    return Diff(tuple(DiffLine("context" if k == "ctx" else k, mark(t)) for k, t in lines), cut)


def facts(rev: Mapping[str, Any]) -> tuple[tuple[str, Any], ...]:
    """The label and value pairs the proposal page opens with."""
    return (
        ("Revision", rev.get("number")),
        ("State", rev.get("state")),
        ("Group", rev.get("audience")),
        ("Approver group", rev.get("approver_group")),
        ("Policy", rev.get("policy")),
        ("Source", f"{rev.get('source') or ''}:{rev.get('source_ref') or ''}"),
        ("Submitted by", f"{rev.get('submitted_by_sub') or ''} ({rev.get('submitted_by_type') or ''})"),
        ("Submitted", rev.get("created_at")),
        ("Summary", rev.get("summary")),
        ("Content type", rev.get("content_type")),
        ("SHA-256", rev.get("sha256")),
        ("Digest", rev.get("digest")),
    )


def meta_rows(rev: Mapping[str, Any], base: Mapping[str, Any] | None) -> tuple[MetaRow, ...]:
    """Published against proposed value of each metadata field; ``changed`` only with a published base."""
    rows = []
    for key, _label in META_FIELDS:
        new = join(rev.get(key))
        if base is None:
            rows.append(MetaRow(key, "", new, False))
            continue
        old = join(base.get("published_authority" if key == "authority" else key))
        rows.append(MetaRow(key, old, new, old != new))
    return tuple(rows)


def is_processed(rev: Mapping[str, Any]) -> bool:
    """True for an original that was converted (not Markdown or plain text): its text is a rendition."""
    content_type = str(rev.get("content_type") or "")
    return bool(content_type) and content_type not in NATIVE_TYPES


def allowed_decisions(
    state: str | None,
    *,
    checked: bool,
    held: tuple[str, ...] = (),
    may_override: bool = False,
    provisional: bool = False,
) -> tuple[str, ...]:
    """The decisions offered: a native or passed text approves; a degraded one is accepted on purpose;
    a failed extraction, or one that the check for unreadable text never saw (``checked`` False), can only
    be rejected or sent back. ``state`` is the rendition's (None: native).

    A text that a strict rule holds (``held``, the hold reasons of ``kh.revision_view``) is never approved
    or accepted plainly (plan 163, 3.8): ``verify`` is offered while verification is required, and only
    with ``may_override`` ``override`` (while held) and ``accept_native`` (for a provisional text)."""
    if not checked:
        base: tuple[str, ...] = ("reject", "changes")
    elif state is None or state == "passed":
        base = ("approve", "reject", "changes")
    elif state == "degraded":
        base = ("accept_degraded", "reject", "changes")
    else:
        base = ("reject", "changes")
    if held and checked and state in _READABLE:
        base = tuple(d for d in base if d not in ("approve", "accept_degraded"))
        if "verification_required" in held:
            base += ("verify",)
    if may_override:
        if held and checked and state in _READABLE:
            base += ("override",)
        if provisional:
            base += ("accept_native",)
    return base


def candidate_decisions(
    *,
    state: str,
    origin: str,
    index_ready: bool,
    assessed: bool,
    derived: bool,
    held: tuple[str, ...],
    may_override: bool,
) -> tuple[str, ...]:
    """The decisions on a candidate that fit now (plan 163, 3.8 and 3.9). A text that a strict rule holds
    is promoted by no ordinary decision: ``verify`` while verification is required and only with
    ``may_override`` ``override``. Without a ready index nothing is offered that activates it. An enhanced
    text without assessment is never promoted. Rejecting is always possible; a database refusal still
    decides."""
    out: list[str] = []
    readable = state in _READABLE
    if readable and (assessed or origin != "enhanced"):
        if not held and index_ready:
            out.append("promote_candidate")
        if "verification_required" in held and derived and assessed:
            out.append("verify")
        if held and may_override:
            out.append("override")
    out.append("reject_candidate")
    return tuple(out)


def hold_of(view: Mapping[str, Any]) -> tuple[str, ...]:
    """The hold reasons ``kh.revision_view`` reports (empty: nothing holds the text)."""
    reasons = view.get("hold_reasons")
    if not isinstance(reasons, (list, tuple)):
        return ()
    return tuple(str(r) for r in reasons)


# --- reading -----------------------------------------------------------------------------------------


def _reviewer(ctx: ReviewContext, email: str) -> Reviewer:
    return resolve(ctx, email.lower(), 0)


def _decidable(ctx: ReviewContext, who: Reviewer, row: Mapping[str, Any] | None) -> bool:
    """The person approves the row's group today and the zone serves the document's own group."""
    return (
        row is not None
        and row.get("approver_group") in who.groups
        and ctx.config.is_served(str(row.get("audience") or ""), who.zone)
    )


async def _view(conn: Any, rev: str) -> dict[str, Any] | None:
    cur = await conn.execute("SELECT kh.revision_view(%s::uuid)", (rev,))
    row = await cur.fetchone()
    return row[0] if row and isinstance(row[0], dict) else None


async def _authorities(conn: Any, max_authority: str) -> list[str]:
    cur = await conn.execute(
        "SELECT name FROM kh.authority"
        " WHERE rank <= (SELECT rank FROM kh.authority WHERE name = %s) ORDER BY rank DESC",
        (max_authority,),
    )
    return [name for (name,) in await cur.fetchall()]


def _text(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


async def _body_text(blobs: Any, view: Mapping[str, Any]) -> str:
    if is_processed(view):
        p = view.get("processing") or {}
        if p.get("state") in _READABLE and p.get("markdown_key") and p.get("markdown_sha256"):
            key = {"key": p["markdown_key"], "sha256": p["markdown_sha256"]}
            return _text(await read_artifact(blobs, key))
        return ""
    return _text(await read_verified(blobs, view["blob_key"], view["sha256"]))


async def _candidate_text(blobs: Any, cand: Mapping[str, Any]) -> str:
    if cand.get("state") in _READABLE and cand.get("markdown_key") and cand.get("markdown_sha256"):
        key = {"key": cand["markdown_key"], "sha256": cand["markdown_sha256"]}
        return _text(await read_artifact(blobs, key))
    return ""


def _candidate(
    cand: Mapping[str, Any], found: Mapping[str, Any] | None, shown: str, text: str, *, may_override: bool
) -> Candidate:
    """The candidate block from the ``candidate`` of ``kh.revision_view`` and ``kh.candidate_findings``."""
    reasons = cand.get("reasons")
    holds = cand.get("hold_reasons")
    held = tuple(str(h) for h in holds) if isinstance(holds, (list, tuple)) else ()
    open_found = (found or {}).get("open_findings")
    findings = tuple(f for f in open_found if isinstance(f, dict)) if isinstance(open_found, list) else ()
    assessment = cand.get("assessment_id")
    build = cand.get("build")
    ready = cand.get("index_ready") is True and build is not None
    derivation = cand.get("derivation_id")
    outcome = str(cand.get("assessment") or (found or {}).get("outcome") or "not_assessed")
    return Candidate(
        rendition=str(cand["rendition"]),
        origin=str(cand.get("origin") or "native"),
        state=str(cand.get("state") or ""),
        reasons=tuple(str(r) for r in reasons) if isinstance(reasons, (list, tuple)) else (),
        build=None if build is None else str(build),
        index_ready=ready,
        assessment=None if assessment is None else str(assessment),
        outcome=outcome,
        derivation=None if derivation is None else str(derivation),
        open_findings=findings,
        hold_reasons=held,
        differences=marked_diff(shown, text),
        decisions=candidate_decisions(
            state=str(cand.get("state") or ""), origin=str(cand.get("origin") or "native"),
            index_ready=ready, assessed=assessment is not None, derived=derivation is not None,
            held=held, may_override=may_override,
        ),
    )


def _item(row: Mapping[str, Any]) -> ReviewItem:
    return ReviewItem(
        revision=str(row.get("id") or ""),
        document=str(row.get("document_id") or ""),
        title=str(row.get("title") or ""),
        group=str(row.get("audience") or ""),
        approver_group=str(row.get("approver_group") or ""),
        policy=str(row.get("policy") or ""),
        number=int(row.get("number") or 0),
        submitted_at=str(row.get("created_at") or ""),
        submitter=str(row.get("submitted_by_sub") or ""),
        authority=str(row.get("authority") or ""),
        source=str(row.get("source") or ""),
        source_ref=str(row.get("source_ref") or ""),
        submitter_type=str(row.get("submitted_by_type") or ""),
    )


async def pending_for(ctx: ReviewContext, email: str) -> list[ReviewItem]:
    """The pending proposals of the approver groups the person belongs to today (empty without any)."""
    who = _reviewer(ctx, email)
    if not who.groups:
        return []
    async with review_tx(ctx, who) as conn:
        cur = await conn.execute("SELECT kh.pending_for_reviewer()")
        rows = [r for (r,) in await cur.fetchall()]
    # The database lists the groups kh.approvers names; the page also needs today's membership.
    return [_item(r) for r in rows if isinstance(r, dict) and _decidable(ctx, who, r)]


async def proposal(ctx: ReviewContext, email: str, rev: str) -> ReviewProposal:
    """One proposal with its base, texts, diff and allowed decisions.

    Raises ``NotFound``, ``Unavailable`` (no blob store) or ``IntegrityFailed``.
    """
    who = _reviewer(ctx, email)
    if not who.groups:
        raise NotFound(rev)
    async with review_tx(ctx, who) as conn:
        view = await _view(conn, rev)
        if not _decidable(ctx, who, view):
            raise NotFound(rev)
        base_id = view.get("base_revision")
        base = await _view(conn, str(base_id)) if base_id else None
        authorities = await _authorities(conn, str(view.get("max_authority") or ""))
        cand = view.get("candidate") if is_processed(view) else None
        cand = cand if isinstance(cand, dict) and cand.get("rendition") else None
        targets: list[Any] = []
        if is_processed(view) and view.get("state") == "published":
            # the earlier texts a rollback accepts now (migration 0045); null for anyone who may not decide
            cur = await conn.execute("SELECT kh.rollback_targets(%s::uuid)", (rev,))
            row = await cur.fetchone()
            targets = row[0] if row and isinstance(row[0], list) else []
        checked: Mapping[str, Any] | None = None
        if cand is not None:
            # the approver's own call: the definer answers null for anyone else (migration 0041)
            cur = await conn.execute("SELECT kh.candidate_findings(%s::uuid)", (cand["rendition"],))
            row = await cur.fetchone()
            checked = row[0] if row and isinstance(row[0], dict) else None
    if ctx.blobs is None:
        raise Unavailable(rev)
    try:
        new_text = await _body_text(ctx.blobs, view)
        old_text = await _body_text(ctx.blobs, base) if base else ""
        cand_text = await _candidate_text(ctx.blobs, cand) if cand is not None else ""
    except BlobIntegrityError as exc:
        raise IntegrityFailed(str(exc)) from exc
    processed = is_processed(view)
    p = (view.get("processing") or {}) if processed else None
    state = str((p or {}).get("state") or "queued") if processed else None
    extraction = None
    # An extraction older than the text check has no figures; the database refuses to publish it.
    unchecked = (
        view.get("state") == "pending"
        and state in _READABLE
        and not (((p or {}).get("quality") or {}).get("metrics") or {}).get("text_integrity")
    )
    if p is not None:
        reasons = p.get("reasons") or []
        reason_list = tuple(str(r) for r in reasons) if isinstance(reasons, (list, tuple)) else ()
        if unchecked and "not_checked" not in reason_list:
            reason_list += ("not_checked",)
        metrics = (p.get("quality") or {}).get("metrics") or {}
        found = {k: metrics[k] for k in _FIGURE_KEYS if isinstance(metrics, dict) and k in metrics}
        extraction = Extraction(
            str(p.get("rendition") or ""), state or "queued", reason_list, figures=found or None
        )
    # A pending proposal whose extraction still runs cannot be decided; a decided one has nothing to decide.
    running = state in ("queued", "running")
    pending = view.get("state") == "pending" and not running
    may_override = view.get("may_override") is True
    if pending:
        decisions = allowed_decisions(
            state, checked=not unchecked, held=hold_of(view), may_override=may_override
        )
    elif processed and view.get("state") == "published":
        # a held earlier text (migration 0047) is listed with its hold_reasons: no ordinary rollback reaches
        # it, only an override that names them (the database checks the right and answers override_refused)
        ordinary = any(isinstance(t, dict) and not t.get("hold_reasons") for t in targets)
        decisions = ("rollback",) if ordinary else ()
        if may_override and view.get("provisional") is True:
            decisions += ("accept_native",)
    else:
        decisions = ()
    shown = state not in ("queued", "running", "failed", "superseded")
    diff = marked_diff(old_text, new_text) if shown else Diff((), False)
    candidate = None
    if cand is not None:
        candidate = _candidate(cand, checked, new_text, cand_text, may_override=may_override)
    return ReviewProposal(
        revision=rev, view=view, base=base, old_text=old_text, new_text=new_text,
        facts=facts(view), meta=meta_rows(view, base), diff=diff, extraction=extraction,
        decisions=decisions, authorities=tuple(authorities), digest=str(view.get("digest") or ""),
        candidate=candidate, rollback_targets=tuple(t for t in targets if isinstance(t, dict)),
    )


# --- deciding ----------------------------------------------------------------------------------------


async def _request_index(ctx: ReviewContext, who: Reviewer, rev: str, rendition: str) -> None:
    """Ask for the build of the rendition the person saw, in its own transaction (the refused publication
    rolled back its own). ``kh.request_index_build`` queues one ``build_index`` job at most."""
    async with review_tx(ctx, who) as conn:
        await conn.execute("SELECT kh.request_index_build(%s::uuid, %s::uuid)", (rev, rendition))


def _uuid(value: str, *, required: bool) -> str | None:
    """``value`` as a canonical uuid string; None when empty and not required. InvalidDecision otherwise."""
    if not value:
        if required:
            raise InvalidDecision("missing id")
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise InvalidDecision("malformed id") from exc


def _override_reason(decision: CandidateDecision) -> str:
    reason = decision.note.strip()
    if len(reason) < MIN_OVERRIDE_REASON:
        raise InvalidDecision(f"{decision.decision} needs a reason of {MIN_OVERRIDE_REASON}+ characters")
    return reason


def candidate_statement(rev: str, decision: CandidateDecision) -> tuple[str, tuple[Any, ...]]:
    """The definer call of a candidate decision, with the ids the person saw. Raises ``InvalidDecision`` for
    an unknown decision, a missing or malformed id, the accept decision on anything but a promotion or an
    override, an override without the unmet requirements it saw, or an override or accept_native without a
    reason."""
    choice = decision.decision
    if choice not in CANDIDATE_DECISIONS and choice not in POLICY_DECISIONS:
        raise InvalidDecision(choice)
    if decision.accept and choice not in ("promote_candidate", "override"):
        raise InvalidDecision(choice)
    revision = _uuid(rev, required=True)
    rendition = _uuid(decision.rendition, required=True)
    if choice == "verify":
        if not decision.derivation:
            raise InvalidDecision("missing derivation")
        return (
            "SELECT kh.verify_rendition(%s::uuid, %s, %s::uuid, %s::uuid, %s, %s, %s)",
            (rendition, decision.derivation, _uuid(decision.assessment, required=False), revision,
             decision.digest, Jsonb([dict(f) for f in decision.accepted_findings]), decision.note),
        )
    if choice == "accept_native":
        return (
            "SELECT kh.accept_native(%s::uuid, %s::uuid, %s, %s)",
            (rendition, revision, decision.digest, _override_reason(decision)),
        )
    if choice == "override":
        unmet = tuple(decision.unmet)
        if not unmet or not set(unmet) <= HOLD_REASONS:
            raise InvalidDecision("an override names the unmet requirements it saw")
        return (
            "SELECT kh.publish_with_override(%s::uuid, %s, %s::uuid, %s::uuid, %s::uuid, %s, %s,"
            " %s::text[], %s)",
            (revision, decision.digest, rendition, _uuid(decision.build, required=False),
             _uuid(decision.assessment, required=False), decision.authority.strip(), decision.accept,
             list(unmet), _override_reason(decision)),
        )
    if choice == "reject_candidate":
        return (
            "SELECT kh.reject_candidate(%s::uuid, %s::uuid, %s, %s)",
            (rendition, revision, decision.digest, decision.note),
        )
    build = _uuid(decision.build, required=True)
    assessment = _uuid(decision.assessment, required=False)
    if choice == "rollback":
        return (
            "SELECT kh.rollback_rendition(%s::uuid, %s::uuid, %s::uuid, %s::uuid, %s, %s)",
            (rendition, build, assessment, revision, decision.digest, decision.note),
        )
    return (
        "SELECT kh.promote_candidate(%s::uuid, %s::uuid, %s::uuid, %s::uuid, %s, %s, %s)",
        (rendition, build, assessment, revision, decision.digest, decision.authority.strip(),
         decision.accept),
    )


def _refusal(exc: psycopg.Error, rev: str) -> ReviewError | None:
    """The ``ReviewError`` of a definer's refusal, or None for any other database failure."""
    state = exc.sqlstate
    if state == "P0K12":
        return ProposalChanged(rev)
    if state == "P0K13":
        return NotFound(rev)
    if state == "P0K15":
        return ExtractionUnusable(rev)
    if state == "P0K10":
        return AuthorityNotPermitted(rev)
    if state == "P0K18":
        return held_error(exc, rev)
    if state == "P0K20":
        return OverrideRefused(rev)
    if state == "22023":
        return InvalidDecision(rev)
    return None


def held_error(exc: Any, rev: str) -> PublicationHeld:
    """``PublicationHeld`` from the P0K18 refusal: its message is the first reason, its detail all of them."""
    diag = getattr(exc, "diag", None)
    reason = str(getattr(diag, "message_primary", "") or "")
    detail = str(getattr(diag, "message_detail", "") or "")
    reasons = tuple(r for r in detail.split(",") if r) or ((reason,) if reason else ())
    return PublicationHeld(rev, reason or (reasons[0] if reasons else "held"), reasons)


async def decide_candidate(
    ctx: ReviewContext, email: str, rev: str, decision: CandidateDecision
) -> CandidateOutcome:
    """Promote, reject or roll back to one text of the revision's original, verify it, override a strict
    rule of the policy for it, or accept the published native text without the enhancement, as the person.

    ``rev`` is the revision the page showed (the published one, or for a promotion, a verification and an
    override also the newest pending one). Raises ``NotFound``, ``InvalidDecision``, ``ProposalChanged``,
    ``AuthorityNotPermitted``, ``ExtractionUnusable``, ``PublicationHeld`` (with the reason),
    ``OverrideRefused`` or ``IndexNotReady`` (the build was queued); other database failures propagate."""
    sql, params = candidate_statement(rev, decision)
    who = _reviewer(ctx, email)
    if not who.groups:
        raise NotFound(rev)
    try:
        async with review_tx(ctx, who) as conn:
            view = await _view(conn, rev)
            if not _decidable(ctx, who, view):
                raise NotFound(rev)
            if not is_processed(view):
                raise InvalidDecision(decision.decision)
            # activation copies the whole index of the text; plan 163, 3.7 bounds it
            await conn.execute("SET LOCAL statement_timeout = '30s'")
            cur = await conn.execute(sql, params)
            row = await cur.fetchone()
            result = row[0] if row and isinstance(row[0], dict) else {}
    except psycopg.Error as exc:
        refused = _refusal(exc, rev)
        if refused is not None:
            raise refused from exc
        if exc.sqlstate == "P0K17" and decision.decision == "override":  # it publishes a pending revision
            await _request_index(ctx, who, rev, str(params[2]))
            raise IndexNotReady(rev) from exc
        raise
    if result.get("action") == "awaiting_index":
        raise IndexNotReady(rev)
    return CandidateOutcome(
        state={**CANDIDATE_DECISIONS, **POLICY_DECISIONS}[decision.decision],
        revision=str(result.get("revision") or rev),
        document=str(result.get("document_id") or view.get("document_id") or ""),
        rendition=str(result.get("rendition") or decision.rendition),
        published=bool(result.get("published")),
        number=int(view.get("number") or 0),
    )


async def decide(ctx: ReviewContext, email: str, rev: str, decision: Decision) -> DecisionOutcome:
    """Apply a decision as the person. Raises ``NotFound``, ``InvalidDecision``, ``ProposalChanged``,
    ``AuthorityNotPermitted``, ``ExtractionUnusable``, ``PublicationHeld`` (a strict rule of the policy
    holds the text; only an override publishes it) or ``IndexNotReady`` (after asking for the build);
    other database failures propagate."""
    choice = decision.decision
    if choice not in DECISION_STATES:
        raise InvalidDecision(choice)
    who = _reviewer(ctx, email)
    if not who.groups:
        raise NotFound(rev)
    authority = decision.authority.strip()
    try:
        async with review_tx(ctx, who) as conn:
            view = await _view(conn, rev)
            if not _decidable(ctx, who, view):
                raise NotFound(rev)
            processed = is_processed(view)
            if choice == "accept_degraded" and not processed:
                raise InvalidDecision(choice)
            if choice in ("approve", "accept_degraded"):
                if processed:
                    if not decision.rendition:
                        raise ExtractionUnusable(rev)
                    # activation copies the whole index of the text; plan 163, 3.7 bounds it
                    await conn.execute("SET LOCAL statement_timeout = '30s'")
                    cur = await conn.execute(
                        "SELECT kh.publish_revision(%s::uuid, %s, %s, %s::uuid, %s)",
                        (rev, decision.digest, authority, decision.rendition, choice == "accept_degraded"),
                    )
                else:
                    cur = await conn.execute(
                        "SELECT kh.publish_revision(%s::uuid, %s, %s)", (rev, decision.digest, authority)
                    )
                row = await cur.fetchone()
                result = row[0] if row and isinstance(row[0], dict) else {}
            else:
                await conn.execute(
                    "SELECT kh.decide_revision(%s::uuid, %s, %s, %s)",
                    (rev, decision.digest, DECISION_STATES[choice], decision.note),
                )
                result = {}
    except psycopg.Error as exc:
        refused = _refusal(exc, rev)
        if refused is not None:
            raise refused from exc
        if exc.sqlstate == "P0K17":
            await _request_index(ctx, who, rev, decision.rendition)
            raise IndexNotReady(rev) from exc
        raise
    return DecisionOutcome(
        state=DECISION_STATES[choice],
        revision=rev,
        number=int(view.get("number") or 0),
        title=str(view.get("title") or "(untitled)"),
        authority=str(result.get("authority") or authority or view.get("authority") or ""),
    )
