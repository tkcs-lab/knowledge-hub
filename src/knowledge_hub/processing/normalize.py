"""Normalization of text extracted by the converter."""

from __future__ import annotations

import re
from typing import Any

_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f‪-‮⁦-⁩]")
# zero-width and directional marks (U+200B-200F): invisible, so they can hide or split words
_FORMAT = re.compile("[\u200b-\u200f]")
# raw HTML tags, which native documents refuse (revisions/text.py): a whole tag goes, and the "<" of any
# tag opener left over, so no tag reaches a client
_TAG = re.compile(r"</?[A-Za-z][^<>]*>")
_TAG_OPEN = re.compile(r"<(?=/?[A-Za-z])")
_IMAGE = "<!-- image -->"
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_PLACEHOLDER = "\x00IMG\x00"  # cannot occur: control characters are stripped first


def normalize_extracted(text: str) -> str:
    """Drop control, bidi and zero-width characters; keep image markers as ``[image]``, drop other comments
    and HTML tags."""
    text = _CONTROL.sub("", text)
    text = _FORMAT.sub("", text)
    text = text.replace(_IMAGE, _PLACEHOLDER)
    text = _COMMENT.sub("", text)
    text = _TAG_OPEN.sub("", _TAG.sub("", text))
    return text.replace(_PLACEHOLDER, "[image]")


def normalize_response(resp: Any) -> tuple[str, list[dict[str, Any]]]:
    """The normalized Markdown and the chunk dictionaries of a converter answer."""
    markdown = normalize_extracted(resp.markdown)
    chunks = [
        {
            "text": normalize_extracted(c.text),
            "embed_text": normalize_extracted(c.embed_text),
            "headings": [normalize_extracted(x) for x in c.headings],
            "page_from": c.page_from,
            "page_to": c.page_to,
            "table": c.table,
            "boxes": [list(b) for b in c.boxes],
            **({"ai": True} if c.ai else {}),
            **({"table_uncertain": c.table_uncertain} if c.table_uncertain is not None else {}),
        }
        for c in resp.chunks
    ]
    return markdown, chunks
