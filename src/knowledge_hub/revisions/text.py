"""Text rules of document content (plan 3.5): moved from ``propose_render.check_text``."""

from __future__ import annotations

import re
import unicodedata

_BIDI = {chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A))}
_TAG_RE = re.compile(r"</?[A-Za-z]")


def check_text(text: str) -> bool:
    """True when ``text`` holds no control character (tab and newline apart), bidirectional control
    (U+202A-202E, U+2066-2069), HTML comment or tag."""
    for ch in text:
        if ch in _BIDI:
            return False
        if ch not in "\t\n" and unicodedata.category(ch) == "Cc":
            return False
    return "<!--" not in text and _TAG_RE.search(text) is None


def decode_text(data: bytes) -> str | None:
    """The text of ``data`` when it is UTF-8 and passes ``check_text``, else ``None``."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text if check_text(text) else None
