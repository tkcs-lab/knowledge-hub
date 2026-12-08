"""Normalization of text extracted by the converter."""

from __future__ import annotations

import re

_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f‪-‮⁦-⁩]")
_IMAGE = "<!-- image -->"
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_PLACEHOLDER = "\x00IMG\x00"  # cannot occur: control characters are stripped first


def normalize_extracted(text: str) -> str:
    """Drop control and bidi characters; keep image markers as ``[image]``, drop other comments."""
    text = _CONTROL.sub("", text)
    text = text.replace(_IMAGE, _PLACEHOLDER)
    text = _COMMENT.sub("", text)
    return text.replace(_PLACEHOLDER, "[image]")
