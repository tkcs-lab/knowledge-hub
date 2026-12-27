"""Repair of single characters in the text layer of a PDF page (plan 144, 3.2 and 3.3; pure).

Two repairs, each only on evidence from the file: a private-use code of a known symbol font gets the character
that font draws, and a lost or soft hyphen after a letter comes back when the glyph at its place is drawn as
a hyphen. A digit is never a neighbour of a repaired hyphen. Everything else stays as it is, for the hub to
judge.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from kh_convert.symbol_fonts import FIRST_CODE, FONTS

LOST = "\ufffd"
SOFT = "\u00ad"
PRIVATE_USE = re.compile("[\ue000-\uf8ff]")
DAMAGED = re.compile("[\ufffd\u00ad]")

# The shape of a hyphen, as shares of the height of the glyph box (plan 144, 3.3).
MIN_WIDTH = 0.15
MAX_WIDTH = 0.45
MAX_HEIGHT = 0.18
MIN_FILL = 0.80
MIN_ASPECT = 1.6
CENTRE = (0.30, 0.75)  # the ink's middle, from the bottom of the box

_SUBSET = re.compile(r"^[A-Z]{6}\+")
_STYLES = ("regular", "bold", "italic", "oblique", "psmt", "mt")
MAX_FONT_NAME = 128  # a real font name is far shorter; a longer one is not looked at

# docling-parse names the glyphs of Symbol by Adobe's list, which gives some of them private codes.
_ADOBE_SYMBOL = {
    "\uf6d9": "\u00a9", "\uf6da": "\u00ae", "\uf6db": "\u2122", "\uf8e8": "\u00ae", "\uf8e9": "\u00a9",
    "\uf8ea": "\u2122", "\uf8e6": "\u23d0", "\uf8e7": "\u23af", "\uf8eb": "\u239b", "\uf8ec": "\u239c",
    "\uf8ed": "\u239d", "\uf8ee": "\u23a1", "\uf8ef": "\u23a2", "\uf8f0": "\u23a3", "\uf8f1": "\u23a7",
    "\uf8f2": "\u23a8", "\uf8f3": "\u23a9", "\uf8f4": "\u23aa", "\uf8f5": "\u23ae", "\uf8f6": "\u239e",
    "\uf8f7": "\u239f", "\uf8f8": "\u23a0", "\uf8f9": "\u23a4", "\uf8fa": "\u23a5", "\uf8fb": "\u23a6",
    "\uf8fc": "\u23ab", "\uf8fd": "\u23ac", "\uf8fe": "\u23ad",
}  # fmt: skip


@lru_cache(maxsize=1024)
def symbol_font(font_name: str) -> str | None:
    """The key in ``FONTS`` of a PDF font name such as ``/ABCDEE+Wingdings 3``; None for any other font.

    The work is bounded by the name: a name over ``MAX_FONT_NAME`` characters is no known font, and style
    suffixes come off in a loop of at most one step for each of its characters.
    """
    if len(font_name) > MAX_FONT_NAME:
        return None
    name = _SUBSET.sub("", font_name.lstrip("/"))
    name = re.sub(r"[^a-z0-9]", "", name.lower())
    for _ in range(len(name)):
        for style in _STYLES:
            if name.endswith(style):
                name = name[: -len(style)]
                break
        else:
            break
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


def resolve_symbols(text: str, fonts: dict[str, set[str | None]]) -> dict[str, tuple[str, str]]:
    """For each private-use character of the text whose glyphs all come from one known symbol font: that font
    and the character it draws. An unknown font, two different fonts or an unknown code are left out.

    ``fonts`` holds, for each private-use character, the ``symbol_font`` of every glyph with that code inside
    the cell.
    """
    found: dict[str, tuple[str, str]] = {}
    for ch in set(PRIVATE_USE.findall(text)):
        used = fonts.get(ch) or {None}
        font = next(iter(used)) if len(used) == 1 else None
        drawn = symbol(ch, font) if font is not None else None
        if font is not None and drawn is not None:
            found[ch] = (font, drawn)
    return found


def apply_symbols(
    text: str, resolved: dict[str, tuple[str, str]], fonts: dict[str, set[str | None]]
) -> tuple[str, int]:
    """Replace the characters of ``resolved`` whose glyphs in this cell all come from the font it names.

    A word of a line is rewritten with the decision made for the line: a code the line refused stays in the
    word, and a word whose own glyphs disagree with the line keeps the code too.
    """
    count = 0

    def known(match: re.Match[str]) -> str:
        nonlocal count
        ch = match.group()
        entry = resolved.get(ch)
        if entry is None or fonts.get(ch) != {entry[0]}:
            return ch
        count += 1
        return entry[1]

    return PRIVATE_USE.sub(known, text), count


def map_symbols(text: str, fonts: dict[str, set[str | None]]) -> tuple[str, int]:
    """Replace the private-use codes whose glyphs all come from one known symbol font.

    An unknown font or two different fonts leave the code as it is.
    """
    return apply_symbols(text, resolve_symbols(text, fonts), fonts)


@dataclass(frozen=True)
class Ink:
    """The ink inside a glyph box: width, height and middle as shares of the box height, and how full."""

    width: float
    height: float
    middle: float
    fill: float
    clear: bool  # no ink at the left or right edge of the box, so nothing runs through it


def is_hyphen_shaped(ink: Ink | None) -> bool:
    """One solid horizontal bar of hyphen size in the middle of the line, with space on both sides."""
    if ink is None:
        return False
    return (
        ink.clear
        and MIN_WIDTH <= ink.width <= MAX_WIDTH
        and ink.height <= MAX_HEIGHT
        and ink.fill >= MIN_FILL
        and ink.width >= MIN_ASPECT * ink.height
        and CENTRE[0] <= ink.middle <= CENTRE[1]
    )


def may_be_hyphen(text: str, i: int) -> bool:
    """After a letter, and before a letter, a space or the end: a digit is never a neighbour."""
    if i == 0 or not text[i - 1].isalpha():
        return False
    return i + 1 == len(text) or text[i + 1].isalpha() or text[i + 1].isspace()


def approved_hyphens(text: str, shaped: list[bool]) -> list[bool]:
    """For each U+FFFD and soft hyphen of the text, in reading order: does it come back as a hyphen?

    ``shaped`` says whether the glyph at its place is hyphen shaped. A list of another length approves none.
    """
    places = [m.start() for m in DAMAGED.finditer(text)]
    if len(places) != len(shaped):
        return [False] * len(places)
    return [ok and may_be_hyphen(text, i) for i, ok in zip(places, shaped, strict=True)]


def restore_hyphens(text: str, shaped: list[bool]) -> tuple[str, int, int]:
    """Put back the lost and soft hyphens of a cell that the page draws as hyphens.

    ``shaped`` says for each U+FFFD and soft hyphen of the text, in reading order, whether the glyph at its
    place is hyphen shaped. A list of another length changes nothing. A word of a line passes the glyphs its
    line approved, so it never changes a hyphen the line keeps. Returns the text, the number of lost hyphens
    and the number of soft hyphens that came back.
    """
    places = [m.start() for m in DAMAGED.finditer(text)]
    out = list(text)
    lost = soft = 0
    for i, ok in zip(places, approved_hyphens(text, shaped), strict=True):
        if not ok:
            continue
        out[i] = "-"
        if text[i] == LOST:
            lost += 1
        else:
            soft += 1
    return "".join(out), lost, soft
