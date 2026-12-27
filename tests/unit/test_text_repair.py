"""Symbol font table and the pure symbol repair of plan 144 (3.1, 3.2)."""

from __future__ import annotations

import pytest

from kh_convert import symbol_fonts
from kh_convert.text_repair import (
    Ink,
    apply_symbols,
    approved_hyphens,
    is_hyphen_shaped,
    map_symbols,
    may_be_hyphen,
    resolve_symbols,
    restore_hyphens,
    symbol,
    symbol_font,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("/ABCDEE+Wingdings 3", "wingdings3"),
        ("/SymbolMT", "symbol"),
        ("/Wingdings3", "wingdings3"),
        ("/ArialMT", None),
        ("/CompanyIcons", None),
        ("/Symbol-BoldItalicMT", "symbol"),
        ("/" + "A" * 200 + "Symbol", None),
    ],
)
def test_symbol_font(name: str, key: str | None) -> None:
    assert symbol_font(name) == key


def test_symbol_by_font() -> None:
    assert symbol("\uf0d2", "wingdings3") == "\u2192"
    assert symbol("\uf0d2", "symbol") == "\u00ae"
    assert symbol("\uf6da", "symbol") == "\u00ae"
    assert symbol("\uf6da", "wingdings3") is None


def test_symbol_unknown_code_or_entry() -> None:
    assert symbol("\uf010", "symbol") is None  # below the table
    assert symbol("\uf100", "symbol") is None  # above the table
    lost = symbol_fonts.FONTS["symbol"].index("\ufffd")
    assert symbol(chr(0xF000 + symbol_fonts.FIRST_CODE + lost), "symbol") is None


def test_map_symbols_keeps_unsure_codes_and_counts_the_rest() -> None:
    text = "a\uf0d2b\uf0d2c\uf0d2d\uf0d2e"
    fonts = {"\uf0d2": {"wingdings3"}}
    assert map_symbols(text, fonts) == ("a\u2192b\u2192c\u2192d\u2192e", 4)
    assert map_symbols(text, {}) == (text, 0)
    assert map_symbols(text, {"\uf0d2": {None}}) == (text, 0)
    assert map_symbols(text, {"\uf0d2": {"wingdings3", "symbol"}}) == (text, 0)
    assert map_symbols(text, {"\uf0d2": {"wingdings3", None}}) == (text, 0)


def test_map_symbols_changes_no_other_character() -> None:
    text = "Q3 2024: 1,234.56 - 7% (\u00ae) \u2192 ok\uf0d2"
    assert map_symbols(text, {"\uf0d2": {"wingdings3"}}) == (text[:-1] + "\u2192", 1)
    assert map_symbols("12 34 5.6", {}) == ("12 34 5.6", 0)


def test_symbol_fonts_has_five_tables_of_224_characters() -> None:
    assert len(symbol_fonts.FONTS) == 5
    assert all(len(table) == 224 for table in symbol_fonts.FONTS.values())


HYPHEN = Ink(width=0.27, height=0.08, middle=0.53, fill=1.0, clear=True)


def test_hyphen_shape_accepts_a_hyphen() -> None:
    assert is_hyphen_shaped(HYPHEN)


@pytest.mark.parametrize(
    "ink",
    [
        Ink(0.13, 0.13, 0.53, 1.0, True),  # a middle dot
        Ink(0.9, 0.08, 0.53, 1.0, True),  # an em dash
        Ink(0.10, 0.04, 0.53, 1.0, True),  # too narrow
        Ink(0.27, 0.19, 0.53, 1.0, True),  # too high
        Ink(0.27, 0.08, 0.53, 0.5, True),  # not solid
        Ink(0.27, 0.08, 0.10, 1.0, True),  # an underscore
        Ink(0.27, 0.08, 0.90, 1.0, True),  # a high bar
        Ink(0.27, 0.08, 0.53, 1.0, False),  # runs through the box
        Ink(0.20, 0.15, 0.53, 1.0, True),  # not flat enough
    ],
)
def test_hyphen_shape_refuses_other_shapes(ink: Ink) -> None:
    assert not is_hyphen_shaped(ink)


def test_hyphen_shape_refuses_no_ink() -> None:
    assert not is_hyphen_shaped(None)


@pytest.mark.parametrize(
    ("text", "i", "expected"),
    [
        ("ab-cd", 2, True),
        ("ab- cd", 2, True),
        ("ab-", 2, True),
        ("12-5", 2, False),
        ("ab-5", 2, False),
        ("5-ab", 1, False),
        (" - ", 1, False),
        ("-ab", 0, False),
    ],
)
def test_may_be_hyphen(text: str, i: int, expected: bool) -> None:
    assert may_be_hyphen(text, i) is expected


def test_restore_hyphens_lost_and_soft() -> None:
    assert restore_hyphens("ügyfél\ufffdazonosító", [True]) == ("ügyfél-azonosító", 1, 0)
    assert restore_hyphens("jegyzököny\u00advet", [True]) == ("jegyzököny-vet", 0, 1)
    assert restore_hyphens("a\ufffdb c\u00add", [True, True]) == ("a-b c-d", 1, 1)


def test_restore_hyphens_wrong_length_changes_nothing() -> None:
    assert restore_hyphens("a\ufffdb", []) == ("a\ufffdb", 0, 0)
    assert restore_hyphens("a\ufffdb", [True, True]) == ("a\ufffdb", 0, 0)


def test_restore_hyphens_false_entry_stays() -> None:
    assert restore_hyphens("a\ufffdb c\ufffdd", [False, True]) == ("a\ufffdb c-d", 1, 0)


def test_restore_hyphens_never_changes_digits() -> None:
    assert restore_hyphens("2024\ufffd2025 és\ufffd5", [True, True]) == ("2024\ufffd2025 és\ufffd5", 0, 0)


def test_resolve_symbols_names_font_and_character() -> None:
    assert resolve_symbols("a\uf0d2", {"\uf0d2": {"wingdings3"}}) == {"\uf0d2": ("wingdings3", "\u2192")}
    assert resolve_symbols("a\uf0d2", {"\uf0d2": {"wingdings3", None}}) == {}
    assert resolve_symbols("a\uf0d2", {}) == {}


def test_a_word_never_changes_a_code_its_line_refuses() -> None:
    # one code from two fonts on a line: the line keeps it, so must the word that holds one font
    line_fonts = {"\uf031": {"symbol", None}}
    resolved = resolve_symbols("1\uf031000", line_fonts)
    assert resolved == {}
    assert apply_symbols("\uf031000", resolved, {"\uf031": {"symbol"}}) == ("\uf031000", 0)
    assert map_symbols("1\uf031000", line_fonts) == ("1\uf031000", 0)


def test_a_word_keeps_a_code_whose_own_glyphs_disagree_with_its_line() -> None:
    resolved = resolve_symbols("\uf0d2", {"\uf0d2": {"wingdings3"}})
    assert apply_symbols("\uf0d2", resolved, {"\uf0d2": {"wingdings3"}}) == ("\u2192", 1)
    assert apply_symbols("\uf0d2", resolved, {"\uf0d2": {"symbol"}}) == ("\uf0d2", 0)
    assert apply_symbols("\uf0d2", resolved, {}) == ("\uf0d2", 0)


def test_approved_hyphens_follow_neighbours_and_length() -> None:
    assert approved_hyphens("ab\ufffdcd 1\ufffd2", [True, True]) == [True, False]
    assert approved_hyphens("ab\ufffdcd", [True, True]) == [False]
    assert approved_hyphens("ab\ufffdcd", [False]) == [False]


def test_a_word_cannot_hyphenate_what_its_line_keeps() -> None:
    # the word ends at the lost character; the line shows a digit after it
    assert approved_hyphens("ab\ufffd1", [True]) == [False]
    assert restore_hyphens("ab\ufffd", [False]) == ("ab\ufffd", 0, 0)


def test_symbol_font_of_a_long_repetitive_name_is_fast_and_cached() -> None:
    import time

    name = "/" + "mt" * 60  # 121 characters of style suffixes
    start = time.perf_counter()
    assert symbol_font("/" + "mt" * 500_000) is None
    assert symbol_font(name) is None
    assert time.perf_counter() - start < 1
    assert symbol_font.cache_info().currsize > 0
