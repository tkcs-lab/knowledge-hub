"""Pure rules of the document move (plan 3.8): path, text and the rendered file."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence

from knowledge_hub.revisions.text import check_text  # noqa: F401 - re-exported, moved in plan 3.5

_PATH_RE = re.compile(r"[a-z0-9][a-z0-9/_-]*\.md")


def validate_path(path: str) -> bool:
    """A Markdown path the indexer takes: no dot segment, no ``//``, not the root ``README.md``."""
    if not _PATH_RE.fullmatch(path) or path == "README.md":
        return False
    if ".." in path or "//" in path:
        return False
    return all(seg and not seg.startswith(".") for seg in path.split("/"))


def _q(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_file(
    doc_id: str, title: str, review_by: str, labels: list[str], body: str, supersedes: Sequence[str] = ()
) -> str:
    flow = ", ".join(_q(label) for label in labels)
    head = f"id: {_q(doc_id)}\ntitle: {_q(title)}\nreview_by: {_q(review_by)}\nlabels: [{flow}]"
    if supersedes:
        head += f"\nsupersedes: [{', '.join(_q(s) for s in supersedes)}]"
    return f"---\n{head}\n---\n{body}"
