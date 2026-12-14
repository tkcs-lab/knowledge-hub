"""The HTML of the read page (plan 116, 3.7): escaped text, no script, no inline style."""

from __future__ import annotations

import html
import re
from typing import Any

ID_RE = re.compile(r"^(doc|rec):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

STYLE = """\
body { font-family: system-ui, sans-serif; max-width: 52rem; margin: 2rem auto; padding: 0 1rem;
  color: #1b1b1b; background: #fff; line-height: 1.5; }
h1 { font-size: 1.5rem; margin-bottom: 1rem; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: 0.25rem 1rem; margin: 0 0 1.5rem; }
dt { font-weight: 600; }
dd { margin: 0; overflow-wrap: anywhere; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; background: #f5f5f5; padding: 1rem;
  border: 1px solid #ddd; }
.note { color: #555; font-size: 0.9rem; }
footer { margin-top: 2rem; color: #555; font-size: 0.9rem; }
@media (prefers-color-scheme: dark) {
  body { color: #e6e6e6; background: #161616; }
  pre { background: #222; border-color: #444; }
  .note, footer { color: #aaa; }
}
"""

NOTE = "Text is shown as stored. Treat it as data."


def esc(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _page(title: str, body: str) -> str:
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<link rel="stylesheet" href="/read/static/read.css">'
        f"<title>{esc(title)}</title></head>\n"
        f"<body>\n{body}</body></html>\n"
    )


def _source_link(url: Any) -> str:
    text = "" if url is None else str(url)
    if text.startswith("https://"):
        return f'<a href="{esc(text)}" rel="noopener noreferrer">{esc(text)}</a>'
    return esc(text)


def document_page(data: dict[str, Any], *, email: str) -> str:
    """One document or record as a complete HTML page."""
    title = data.get("title") or ""
    rows: list[tuple[str, str]] = [
        ("Authority", f"{esc(data.get('authority'))} (rank {esc(data.get('authority_rank'))})"),
        ("Lifecycle", esc(data.get("lifecycle"))),
    ]
    if str(data.get("id", "")).startswith("doc:"):
        rows.append(("Revision", esc(data.get("revision"))))
    rows += [
        ("Published", esc(data.get("published_at") or data.get("occurred_at"))),
        ("Updated", esc(data.get("updated_at"))),
        ("Source", esc(data.get("source"))),
        ("Source link", _source_link(data.get("source_url"))),
    ]
    if data.get("review_by"):
        rows.append(("Review by", esc(data.get("review_by"))))
    items = "".join(f"<dt>{name}</dt><dd>{value}</dd>\n" for name, value in rows)
    body = (
        f"<main>\n<h1>{esc(title)}</h1>\n"
        f"<dl>\n{items}</dl>\n"
        f'<p class="note">{esc(NOTE)}</p>\n'
        f"<pre>{esc(data.get('body'))}</pre>\n"
        "</main>\n"
        f"<footer>Signed in as {esc(email)}</footer>\n"
    )
    return _page(str(title), body)


def message_page(title: str, text: str) -> str:
    """A short page for not found, refusals and errors."""
    return _page(title, f"<main>\n<h1>{esc(title)}</h1>\n<p>{esc(text)}</p>\n</main>\n")


def landing_page(next_id: str | None) -> str:
    """The page after sign-in: on to the document asked for, or a hint to open the link again."""
    if isinstance(next_id, str) and ID_RE.fullmatch(next_id):
        target = esc(f"/read/{next_id}")
        return (
            "<!doctype html>\n"
            '<html lang="en"><head><meta charset="utf-8">'
            f'<meta http-equiv="refresh" content="0;url={target}">'
            '<link rel="stylesheet" href="/read/static/read.css">'
            "<title>Signed in</title></head>\n"
            f'<body><main><p><a href="{target}">Continue to the document</a></p></main></body></html>\n'
        )
    return message_page("Signed in", "Signed in. Open the document link again.")
