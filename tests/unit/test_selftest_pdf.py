"""The committed self-test PDF is exactly what scripts/make_selftest_pdf.py writes (plan 111, 3.8)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "make_selftest_pdf.py"
COMMITTED = ROOT / "src" / "kh_convert" / "selftest.pdf"
BROKEN_SCRIPT = ROOT / "scripts" / "make_broken_pdf.py"
BROKEN = ROOT / "src" / "kh_convert" / "selftest-broken.pdf"

SYMBOLS_SCRIPT = ROOT / "scripts" / "make_symbols_pdf.py"
SYMBOLS = ROOT / "src" / "kh_convert" / "selftest-symbols.pdf"

pytestmark = pytest.mark.unit


def test_committed_pdf_equals_a_fresh_run(tmp_path: Path) -> None:
    fresh = tmp_path / "fresh.pdf"
    subprocess.run([sys.executable, str(SCRIPT), str(fresh)], check=True)
    assert COMMITTED.read_bytes() == fresh.read_bytes()


def test_pdf_shape() -> None:
    data = COMMITTED.read_bytes()
    assert data.startswith(b"%PDF-")
    assert data.count(b"/Type /Page ") == 2
    assert b"odblacute" in data and b"ToUnicode" in data


def test_committed_broken_pdf_equals_a_fresh_run(tmp_path: Path) -> None:
    fresh = tmp_path / "fresh.pdf"
    subprocess.run([sys.executable, str(BROKEN_SCRIPT), str(fresh)], check=True)
    assert BROKEN.read_bytes() == fresh.read_bytes()


def test_broken_pdf_shape() -> None:
    data = BROKEN.read_bytes()
    assert data.startswith(b"%PDF-")
    assert data.count(b"/Type /Page ") == 3
    assert data.count(b"/ToUnicode 11 0 R") == 2  # the two fonts of the damaged pages
    assert b"<61> <0061>" in data and b"<21> <FFFD>" in data and b"<6E> <FFFD>" in data
    assert data.count(b"beginbfchar") == 3  # 223 codes in blocks of at most 100
    assert b"100 beginbfchar" in data and b"23 beginbfchar" in data


def test_committed_symbols_pdf_equals_a_fresh_run(tmp_path: Path) -> None:
    fresh = tmp_path / "fresh.pdf"
    subprocess.run([sys.executable, str(SYMBOLS_SCRIPT), str(fresh)], check=True)
    assert SYMBOLS.read_bytes() == fresh.read_bytes()


def test_symbols_pdf_shape() -> None:
    data = SYMBOLS.read_bytes()
    assert data.startswith(b"%PDF-")
    assert data.count(b"/Type /Page ") == 4


def test_committed_tables_pdf_equals_a_fresh_run(tmp_path: Path) -> None:
    fresh = tmp_path / "fresh.pdf"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "make_tables_pdf.py"), str(fresh)], check=True)
    committed = (ROOT / "src" / "kh_convert" / "selftest-tables.pdf").read_bytes()
    assert committed == fresh.read_bytes()
    assert committed.count(b"/Type /Page ") == 18


def test_committed_wide_pdf_equals_a_fresh_run(tmp_path: Path) -> None:
    script = str(ROOT / "scripts" / "make_tables_pdf.py")
    wide = tmp_path / "wide.pdf"
    subprocess.run([sys.executable, script, str(tmp_path / "tables.pdf"), str(wide)], check=True)
    committed = (ROOT / "src" / "kh_convert" / "selftest-wide.pdf").read_bytes()
    assert committed == wide.read_bytes()
    assert committed.count(b"/Type /Page ") == 5
