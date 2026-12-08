"""The committed self-test PDF is exactly what scripts/make_selftest_pdf.py writes (plan 111, 3.8)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "make_selftest_pdf.py"
COMMITTED = ROOT / "src" / "kh_convert" / "selftest.pdf"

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
