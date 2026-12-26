"""Symbol font table and the pure symbol repair of plan 144 (3.1, 3.2)."""

from __future__ import annotations

import pytest

from kh_convert import symbol_fonts
from kh_convert.text_repair import map_symbols, symbol, symbol_font

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("/ABCDEE+Wingdings 3", "wingdings3"),
        ("/SymbolMT", "symbol"),
        ("/Wingdings3", "wingdings3"),
        ("/ArialMT", None),
        ("/CompanyIcons", None),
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
