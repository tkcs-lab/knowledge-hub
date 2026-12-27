"""benchmark_problem judges a pair of benchmark runs (plan 144, 3.6)."""

from __future__ import annotations

from typing import Any

import pytest

from kh_convert.selftest import benchmark_problem

pytestmark = pytest.mark.unit

MIB = 1024 * 1024


def _run(**changes: Any) -> dict[str, Any]:
    base = {
        "status": "success",
        "seconds": 100.0,
        "peak_rss_bytes": 2000 * MIB,
        "ocr_pages": 0,
        "replaced_pages": 0,
        "replacement_chars": 10,
        "private_use_chars": 20,
    }
    return {**base, **changes}


def test_a_good_pair_has_no_problem() -> None:
    assert benchmark_problem(_run(), _run(private_use_chars=0, replacement_chars=0)) is None


@pytest.mark.parametrize(
    ("off", "on"),
    [
        (_run(status="failed"), _run(private_use_chars=0, replacement_chars=0)),
        (_run(), _run(status="partial", private_use_chars=0, replacement_chars=0)),
        (_run(ocr_pages=1), _run(private_use_chars=0, replacement_chars=0)),
        (_run(), _run(replaced_pages=2, private_use_chars=0, replacement_chars=0)),
        (_run(), _run(seconds=156.0, private_use_chars=0, replacement_chars=0)),
        (_run(), _run(peak_rss_bytes=2513 * MIB, private_use_chars=0, replacement_chars=0)),
        (_run(), _run(private_use_chars=20, replacement_chars=0)),
        (_run(), _run(private_use_chars=0, replacement_chars=10)),
    ],
)
def test_each_failing_condition_gives_a_message(off: dict[str, Any], on: dict[str, Any]) -> None:
    assert isinstance(benchmark_problem(off, on), str)


def test_limits_are_inclusive_of_the_allowance() -> None:
    on = _run(seconds=155.0, peak_rss_bytes=2512 * MIB, private_use_chars=0, replacement_chars=0)
    assert benchmark_problem(_run(), on) is None
