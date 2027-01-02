"""convert/checkpoints.json (plan 163, section 4 "Real image checkpoints").

A checkpoint is recorded only for a workflow run that ended in success, with the commit that was tested.
The file holds all four checkpoints (the tests below fail when it or one of them is missing).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

FILE = Path(__file__).resolve().parents[2] / "convert" / "checkpoints.json"
# the four real image checkpoints, in the order they are taken (plan 163, section 4)
PHASES = {1: "p1b", 2: "p14b", 3: "p22f", 4: "p32b"}
FORMATS = {"docx", "pptx", "xlsx", "html", "png", "jpeg", "tiff"}  # the originals checkpoint 3 runs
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


def check_sequence(records: list[dict]) -> None:
    """At most one record per checkpoint, none but the four, in the order of their phases."""
    numbers = [r["checkpoint"] for r in records]
    assert len(numbers) == len(set(numbers))
    assert numbers == sorted(numbers) and set(numbers) <= set(PHASES)


def test_recorded_checkpoints_have_the_form_and_succeeded() -> None:
    records = _records()
    assert records
    for rec in records:
        check_record(rec)
    check_sequence(records)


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
    # every other field is checked too, not the conclusion alone
    for field, bad in (
        ("commit", "abc"),
        ("commit", "G" * 40),
        ("run_id", 0),
        ("run_id", "1"),
        ("platforms", []),
        ("platforms", ["riscv"]),
        ("image_bytes", 0),
        ("selftest", {}),
        ("checkpoint", 0),
    ):
        with pytest.raises(AssertionError):
            check_record({**good, field: bad})
    with pytest.raises(AssertionError):
        check_record({**good, "extra": 1})


def _record(number: int) -> dict:
    return {
        "checkpoint": number,
        "commit": f"{number:x}" * 40,
        "run_id": number,
        "conclusion": "success",
        "platforms": ["amd64", "arm64"],
        "image_bytes": 1,
        "selftest": {"chunks": 1},
    }


def test_four_checkpoints_are_accepted_in_the_order_of_their_phases():
    records = [_record(n) for n in PHASES]
    for rec in records:
        check_record(rec)
    check_sequence(records)
    assert [r["checkpoint"] for r in records] == [1, 2, 3, 4]
    assert list(PHASES.values()) == ["p1b", "p14b", "p22f", "p32b"]


def test_a_fifth_checkpoint_or_a_checkpoint_out_of_order_is_refused():
    with pytest.raises(AssertionError):
        check_sequence([_record(n) for n in (1, 2, 3, 4, 5)])
    with pytest.raises(AssertionError):
        check_sequence([_record(3), _record(2)])
    with pytest.raises(AssertionError):
        check_sequence([_record(2), _record(2)])


def test_checkpoint_3_names_a_run_of_every_format_original():
    third = [r for r in _records() if r["checkpoint"] == 3]
    assert third, "checkpoint 3 is recorded in convert/checkpoints.json"
    numbers = third[0]["selftest"]
    assert set(numbers["formats_run"]) == FORMATS
    for arch in third[0]["platforms"]:  # seconds and peak memory of each format, by platform
        assert numbers["stage_seconds_by_format"][arch].keys() >= FORMATS
        assert numbers["stage_peak_rss_bytes_by_format"][arch].keys() >= FORMATS


# checkpoint 4 (p32b, scripts/ci_enhancement_route.sh): each refusal with its code, none with a page request
REFUSALS = {
    "changed_endpoint_after_check": "probe_invalid",
    "http_to_other_machine_same_host_false": "plaintext_route",
    "http_to_other_machine_same_host_true": "plaintext_route",
    "wrong_authority": "tls",
    "missing_key": "key_missing",
    "model_server_without_key_check": "key_not_required",
}
FACTS = {"source_text_layer", "no_form_controls"}


def test_checkpoint_4_names_both_routes_every_refusal_and_both_candidates():
    fourth = [r for r in _records() if r["checkpoint"] == 4]
    assert fourth, "checkpoint 4 is recorded in convert/checkpoints.json"
    assert "amd64" in fourth[0]["platforms"]
    run = fourth[0]["selftest"]["enhancement"]
    assert run["routes"] == ["direct", "router"]
    assert run["refusals"] == REFUSALS
    assert run["cancel"] == {"state": "cancelled", "upstream": "unconfirmed", "converter_child": "terminated"}
    candidates = {c["content_type"]: c for c in run["candidates"]}
    assert set(candidates) == {"application/pdf", "image/png"}
    for candidate in candidates.values():
        assert candidate["quality_version"] == 2
        assert candidate["checks"] and "not_run" not in candidate["checks"].values()
        assert set(candidate["facts"]) == FACTS
        for name in FACTS:  # a further condition is named exactly when its fact is not confirmed
            confirmed = candidate["facts"][name].startswith("confirmed:")
            assert (name in candidate["eligibility"]) != confirmed
    assert candidates["image/png"]["facts"]["source_text_layer"] == "disproven:raster_source"
