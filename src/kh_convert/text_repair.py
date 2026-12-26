"""Repair of single characters in the text layer of a PDF page (plan 144, 3.2; pure).

A private-use code of a known symbol font gets the character that font draws: the font of the glyph is the
evidence. Everything else stays as it is, for the hub to judge.
"""

from __future__ import annotations

import re

from kh_convert.symbol_fonts import FIRST_CODE, FONTS

LOST = "\ufffd"
PRIVATE_USE = re.compile("[\ue000-\uf8ff]")

_SUBSET = re.compile(r"^[A-Z]{6}\+")
_STYLE = re.compile(r"(?:regular|bold|italic|oblique|psmt|mt)+$")

# docling-parse names the glyphs of Symbol by Adobe's list, which gives some of them private codes.
_ADOBE_SYMBOL = {
    "\uf6d9": "\u00a9", "\uf6da": "\u00ae", "\uf6db": "\u2122", "\uf8e8": "\u00ae", "\uf8e9": "\u00a9",
    "\uf8ea": "\u2122", "\uf8e6": "\u23d0", "\uf8e7": "\u23af", "\uf8eb": "\u239b", "\uf8ec": "\u239c",
    "\uf8ed": "\u239d", "\uf8ee": "\u23a1", "\uf8ef": "\u23a2", "\uf8f0": "\u23a3", "\uf8f1": "\u23a7",
    "\uf8f2": "\u23a8", "\uf8f3": "\u23a9", "\uf8f4": "\u23aa", "\uf8f5": "\u23ae", "\uf8f6": "\u239e",
    "\uf8f7": "\u239f", "\uf8f8": "\u23a0", "\uf8f9": "\u23a4", "\uf8fa": "\u23a5", "\uf8fb": "\u23a6",
    "\uf8fc": "\u23ab", "\uf8fd": "\u23ac", "\uf8fe": "\u23ad",
}  # fmt: skip


def symbol_font(font_name: str) -> str | None:
    """The key in ``FONTS`` of a PDF font name such as ``/ABCDEE+Wingdings 3``; None for any other font."""
    name = _SUBSET.sub("", font_name.lstrip("/"))
    name = re.sub(r"[^a-z0-9]", "", name.lower())
    name = _STYLE.sub("", name)
    return name if name in FONTS else None


def symbol(ch: str, font: str) -> str | None:
    """The character a known symbol font draws for a private-use code; None when it is not known."""
    if font == "symbol" and ch in _ADOBE_SYMBOL:
        return _ADOBE_SYMBOL[ch]
    index = ord(ch) - 0xF000 - FIRST_CODE
    if not 0 <= index < len(FONTS[font]):
        return None
    known = FONTS[font][index]
    return None if known == LOST else known


def map_symbols(text: str, fonts: dict[str, set[str | None]]) -> tuple[str, int]:
    """Replace the private-use codes whose glyphs all come from one known symbol font.

    ``fonts`` holds, for each private-use character of the text, the ``symbol_font`` of every glyph with that
    code inside the cell. An unknown font or two different fonts leave the code as it is.
    """
    count = 0

    def known(match: re.Match[str]) -> str:
        nonlocal count
        ch = match.group()
        used = fonts.get(ch) or {None}
        font = next(iter(used)) if len(used) == 1 else None
        found = symbol(ch, font) if font is not None else None
        if found is None:
            return ch
        count += 1
        return found

    return PRIVATE_USE.sub(known, text), count
