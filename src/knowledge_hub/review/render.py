"""HTML of the review page (plan 109, 3.9): every piece of text goes through ``esc``; no script.

A body is shown as text: control and format characters (bidirectional controls, zero-width characters
and the like) are replaced by a visible ``⟨U+XXXX⟩`` mark, then everything is HTML-escaped. The line diff
of a revision against its base is built with ``difflib`` and cut at ``MAX_DIFF_LINES`` lines.
"""

from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from typing import Any

from knowledge_hub.review.service import (
    MAX_DIFF_LINES,
    META_FIELDS,
    allowed_decisions,
    diff_lines,
    facts,
    is_processed,
    mark,
    meta_rows,
)
from knowledge_hub.review.service import join as _join

__all__ = ["MAX_DIFF_LINES", "diff_lines", "is_processed", "mark"]
TRUNCATED = "diff truncated"
CSS_PATH = "/review/static/review.css"
RUNNING = "The extraction is still running."
ACCEPT_DEGRADED = "Accept degraded extraction"

def esc(value: Any) -> str:
    """The only way text reaches the page: marked, then escaped for element content and attributes."""
    return html.escape(mark("" if value is None else str(value)), quote=True)


_SIGN = {"add": "+", "del": "-", "ctx": " ", "hunk": ""}


def diff_html(old: str, new: str, limit: int = MAX_DIFF_LINES) -> str:
    lines, cut = diff_lines(old, new, limit)
    if not lines:
        return '<p class="muted">The text is unchanged.</p>'
    rows = "".join(
        f'<span class="{kind}">{esc(_SIGN[kind] + text)}</span>\n' for kind, text in lines
    )
    tail = f'<p class="truncated">{esc(TRUNCATED)}</p>' if cut else ""
    return f'<pre class="diff">{rows}</pre>{tail}'


def logout_form(csrf: str) -> str:
    """The sign-out form posted to ``/review/logout``; ``csrf`` is ``actions.logout_token`` of the person."""
    return (
        '<form class="logout" method="post" action="/review/logout">'
        f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
        '<button type="submit">Sign out</button></form>'
    )


def page(title: str, body: str, *, who: str = "", logout_csrf: str = "") -> str:
    """A whole document; ``body`` is HTML built by this module, ``title`` and ``who`` are text.

    A page for a signed-in person (``who``) carries the sign-out form when ``logout_csrf`` is given.
    """
    signed = f'<span class="who">{esc(who)}</span>' if who else ""
    if who and logout_csrf:
        signed += logout_form(logout_csrf)
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta name="referrer" content="no-referrer"><title>{esc(title)}</title>'
        f'<link rel="stylesheet" href="{CSS_PATH}"></head>'
        f'<body><header><h1><a href="/review">Review</a></h1>{signed}</header>'
        f"<main>{body}</main></body></html>\n"
    )


def message_page(title: str, text: str, *, who: str = "", logout_csrf: str = "") -> str:
    return page(title, f"<h2>{esc(title)}</h2><p>{esc(text)}</p>", who=who, logout_csrf=logout_csrf)


def list_page(
    email: str, groups: Sequence[str], items: Sequence[Mapping[str, Any]], *, logout_csrf: str = ""
) -> str:
    if not groups:
        body = "<h2>Pending proposals</h2><p>You approve no group.</p>"
        return page("Pending proposals", body, who=email, logout_csrf=logout_csrf)
    head = f'<p class="muted">Groups you approve: {esc(", ".join(groups))}</p>'
    if not items:
        body = f"<h2>Pending proposals</h2>{head}<p>Nothing waits.</p>"
        return page("Pending proposals", body, who=email, logout_csrf=logout_csrf)
    rows = "".join(
        "<tr>"
        f'<td><a href="/review/{esc(item.get("id"))}">{esc(item.get("title") or "(untitled)")}</a></td>'
        f"<td>{esc(item.get('number'))}</td>"
        f"<td>{esc(item.get('approver_group'))}</td>"
        f"<td>{esc(item.get('audience'))}</td>"
        f"<td>{esc(item.get('policy'))}</td>"
        f"<td>{esc(item.get('authority'))}</td>"
        f"<td>{esc(item.get('source'))}:{esc(item.get('source_ref'))}</td>"
        f"<td>{esc(item.get('submitted_by_type'))}</td>"
        f"<td>{esc(item.get('created_at'))}</td>"
        "</tr>"
        for item in items
    )
    table = (
        "<table><thead><tr><th>Title</th><th>Revision</th><th>Approver group</th><th>Group</th>"
        "<th>Policy</th><th>Authority</th><th>Source</th><th>Submitted by</th><th>Submitted</th>"
        f"</tr></thead><tbody>{rows}</tbody></table>"
    )
    body = f"<h2>Pending proposals</h2>{head}{table}"
    return page("Pending proposals", body, who=email, logout_csrf=logout_csrf)


_LABELS = dict(META_FIELDS)
_CHOICE_LABELS = {
    "approve": "Approve",
    "accept_degraded": ACCEPT_DEGRADED,
    "reject": "Reject",
    "changes": "Request changes",
}


def _meta_html(rev: Mapping[str, Any], base: Mapping[str, Any] | None) -> str:
    rows = []
    for row in meta_rows(rev, base):
        label = esc(_LABELS[row.field])
        if base is None:
            rows.append(f"<tr><th>{label}</th><td></td><td>{esc(row.proposed)}</td></tr>")
            continue
        cls = ' class="changed"' if row.changed else ""
        rows.append(f"<tr{cls}><th>{label}</th><td>{esc(row.published)}</td><td>{esc(row.proposed)}</td></tr>")
    return (
        "<table class=\"meta\"><thead><tr><th>Field</th><th>Published</th><th>Proposed</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _facts_html(rev: Mapping[str, Any]) -> str:
    items = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in facts(rev))
    return f'<dl class="facts">{items}</dl>'


def _choices(state: str | None) -> tuple[tuple[str, str], ...]:
    return tuple((value, _CHOICE_LABELS[value]) for value in allowed_decisions(state))


def failed_text(reasons: Any) -> str:
    return f"The extraction failed: {_join(reasons) or 'no reason recorded'}."


def decision_form(
    rev: Mapping[str, Any],
    authorities: Sequence[str],
    csrf: str,
    *,
    rendition: str = "",
    state: str | None = None,
) -> str:
    """The form posted to ``/review/<rev>/decision``; bound to the shown digest and rendition.

    ``state`` is the rendition's state for a processed original (None for a native one).
    """
    wanted = str(rev.get("authority") or "")
    options = "".join(
        f'<option value="{esc(name)}"{" selected" if name == wanted else ""}>{esc(name)}</option>'
        for name in authorities
    )
    choices = "".join(
        f'<label><input type="radio" name="decision" value="{value}"'
        f'{" checked" if value == "approve" else ""}> {esc(label)}</label>'
        for value, label in _choices(state)
    )
    return (
        f'<form class="decision" method="post" action="/review/{esc(rev.get("id"))}/decision">'
        f'<input type="hidden" name="digest" value="{esc(rev.get("digest"))}">'
        f'<input type="hidden" name="rendition" value="{esc(rendition)}">'
        f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
        f"<fieldset><legend>Decision</legend>{choices}</fieldset>"
        f'<label>Authority <select name="authority">{options}</select></label>'
        '<label>Note <textarea name="note" rows="3" maxlength="2000"></textarea></label>'
        '<button type="submit">Send decision</button></form>'
    )


def _extraction(rev: Mapping[str, Any], processing: Mapping[str, Any] | None) -> str:
    """Original type, rendition id, quality state and reasons of a processed original."""
    p = processing or {}
    facts = (
        ("Original content type", rev.get("content_type")),
        ("Rendition", p.get("rendition")),
        ("Extraction", p.get("state") or "queued"),
        ("Quality reasons", _join(p.get("reasons"))),
    )
    items = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in facts)
    return f'<h3>Extraction</h3><dl class="facts">{items}</dl>'


def detail_page(
    email: str,
    rev: Mapping[str, Any],
    base: Mapping[str, Any] | None,
    old_text: str,
    new_text: str,
    *,
    authorities: Sequence[str],
    csrf: str,
    logout_csrf: str = "",
    processing: Mapping[str, Any] | None = None,
) -> str:
    """The proposal page. ``processing`` is the rendition object of ``kh.revision_view`` for a processed
    original (``{}`` when it has none yet); ``new_text`` is then the extracted Markdown."""
    title = str(rev.get("title") or "(untitled)")
    processed = is_processed(rev)
    state = str((processing or {}).get("state") or "queued") if processed else None
    against = "the published revision" if base is not None else "nothing (a new document)"
    if rev.get("state") != "pending":
        form = f"<p>This proposal is {esc(rev.get('state'))}; nothing to decide.</p>"
    else:
        form = decision_form(
            rev, authorities, csrf,
            rendition=str((processing or {}).get("rendition") or "") if processed else "", state=state,
        )
    head = _extraction(rev, processing) if processed else ""
    if state in ("queued", "running"):
        text = f"<h3>Text</h3><p>{esc(RUNNING)}</p>"
        form = "" if rev.get("state") == "pending" else form
    elif state in ("failed", "superseded"):
        text = f"<h3>Text</h3><p>{esc(failed_text((processing or {}).get('reasons')))}</p>"
    else:
        text = (
            f"<h3>Text</h3><p class=\"muted\">Compared with {esc(against)}.</p>"
            f"{diff_html(old_text, new_text)}"
        )
    meta = _meta_html(rev, base)
    body = f"<h2>{esc(title)}</h2>{_facts_html(rev)}{head}<h3>Metadata</h3>{meta}{text}{form}"
    return page(title, body, who=email, logout_csrf=logout_csrf)
