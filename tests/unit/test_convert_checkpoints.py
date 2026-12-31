"""convert/checkpoints.json (plan 163, section 4 "Real image checkpoints").

A checkpoint is recorded only for a workflow run that ended in success, with the commit that was tested.
The file may be absent until the first checkpoint ran; when present it must have this form.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

FILE = Path(__file__).resolve().parents[2] / "convert" / "checkpoints.json"
KEYS = {"checkpoint", "commit", "run_id", "conclusion", "platforms", "image_bytes", "selftest"}


def _records() -> list[dict]:
    data = json.loads(FILE.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else [data]


def check_record(rec: dict) -> None:
    assert set(rec) == KEYS
    assert isinstance(rec["checkpoint"], int) and rec["checkpoint"] >= 1
    assert re.fullmatch(r"[0-9a-f]{40}", rec["commit"])
    assert isinstance(rec["run_id"], int) and rec["run_id"] > 0
    assert rec["conclusion"] == "success"
    assert rec["platforms"] and set(rec["platforms"]) <= {"amd64", "arm64"}
    assert isinstance(rec["image_bytes"], int) and rec["image_bytes"] > 0
    assert isinstance(rec["selftest"], dict) and rec["selftest"]


@pytest.mark.skipif(not FILE.exists(), reason="no checkpoint recorded yet")
def test_recorded_checkpoints_have_the_form_and_succeeded() -> None:
    records = _records()
    assert records
    for rec in records:
        check_record(rec)
    numbers = [r["checkpoint"] for r in records]
    assert len(numbers) == len(set(numbers))


def test_a_failed_or_unfinished_run_is_rejected() -> None:
    good = {
        "checkpoint": 1,
        "commit": "a" * 40,
        "run_id": 1,
        "conclusion": "success",
        "platforms": ["amd64"],
        "image_bytes": 1,
        "selftest": {"chunks": 1},
    }
    check_record(good)
    for bad in ("failure", "cancelled", None, "in_progress"):
        with pytest.raises(AssertionError):
            check_record({**good, "conclusion": bad})
    with pytest.raises(AssertionError):
        check_record({k: v for k, v in good.items() if k != "run_id"})
