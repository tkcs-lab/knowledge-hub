"""The verdict of an assessment (plan 163, 3.9): which checks apply, and what their measurements add up to.

The converter's ``evidence`` stage measures; this module, in the hub, decides. A measurement holds a place and
numbers, never a word of the document, so an assessment holds no text either. The rules:

* any ``failed`` check gives ``failed``; any finding gives ``uncertain``; ``clear`` needs every applicable
  check to have run, in a version this hub knows, without a finding; everything else is ``uncertain``
  with the reason ``incomplete_checks``. A check that could not run is never a pass.
* a check that raised (``fail`` with ``check_error``) is a fault of the check, not a fact about the text: it
  counts as not run. A check that is unknown, or known only in another version, counts as not run as well.
* two readings that agree, and a model's confidence, can add doubt and never remove it: a ``clear`` still
  needs every other applicable check. A difference between the readings is resolved only when the page itself
  supports the enhanced reading (the reason code ends in ``_enhanced``); every other difference is a finding.
* a recovery figure without an independent reference is ``unavailable`` and never a verified recovery.
* which checks apply is fixed per quality version, content type and pipeline (``APPLICABLE``, and
  ``NOT_APPLICABLE`` with the reason for each check that does not, 3.18). A converter status
  ``not_applicable`` for an applicable check is stored as not run with its reason, never as not applicable.

"Clear" means "these checks found nothing", not "correct".
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

QUALITY_VERSION = 2

# the source facts of the further conditions (3.17) and their current versions; equal to ``kh.fact_versions``
# (migration 0042, compared by tests/integration/test_source_facts.py). They are no checks: they add nothing
# to a verdict. Only ``confirmed`` meets a condition.
FACT_VERSIONS: Mapping[str, int] = {"source_text_layer": 1, "no_form_controls": 1}
FACT_STATES = ("confirmed", "disproven", "unknown", "not_applicable")

# the versions of the converter's checks that this hub knows; another version counts as not run
CHECK_VERSIONS: Mapping[str, int] = {
    name: 1
    for name in (
        "table_text_coverage",
        "table_header",
        "table_groups",
        "table_boundary",
        "table_alignment",
        "control_state",
        "label_value",
        "text_agreement",
        "heading_scope",
        "cross_recognition",
        "derived_tables",
        "derived_headings",
        "derived_unknown_header",
        "derived_coverage",
        "derived_doubt",
    )
}

DERIVED = (
    "derived_tables", "derived_headings", "derived_unknown_header", "derived_coverage", "derived_doubt",
)
_BASE = (
    "table_text_coverage", "table_header", "table_groups", "table_boundary", "table_alignment",
    "control_state", "label_value", "text_agreement", "heading_scope",
)
_MARKUP = tuple(c for c in _BASE if c != "table_alignment")
COMPARE = "cross_recognition"

_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_PICTURES = ("image/png", "image/jpeg", "image/tiff")
_MARKUPS = (_DOCX, _PPTX, _XLSX, "text/html")

# the reasons of 3.18: the property of the format (and pipeline) that a check needs and it lacks
NO_SECOND_READING = {COMPARE: "no_second_reading"}
GRID_FROM_SOURCE = {"table_alignment": "grid_from_source"}

# (content type, pipeline) -> the checks that apply in quality version 2; the same lists as
# ``kh.required_checks`` of that version (migration 0043, compared by
# tests/integration/test_assessment_store.py). The PDF rows are those of version 1. Pictures are compared with
# the image itself, the Office formats and HTML with their markup (3.18).
APPLICABLE: Mapping[tuple[str, str], tuple[str, ...]] = {
    ("application/pdf", "standard"): (*_BASE, *DERIVED),
    ("application/pdf", "vlm"): (*_BASE, COMPARE, *DERIVED),
    **{(t, "standard"): (*_BASE, *DERIVED) for t in _PICTURES},
    **{(t, "vlm"): (*_BASE, COMPARE, *DERIVED) for t in _PICTURES},
    **{(t, "simple"): (*_MARKUP, *DERIVED) for t in _MARKUPS},
}

# the same keys -> the checks that do not apply, each with its reason (``kh.required_checks.not_applicable``).
# Fixed per quality version: nothing that happens at run time makes a check not applicable; an applicable
# check that gives no answer is *not run* and keeps the assessment from being clear.
NOT_APPLICABLE: Mapping[tuple[str, str], Mapping[str, str]] = {
    ("application/pdf", "standard"): NO_SECOND_READING,
    ("application/pdf", "vlm"): {},
    **{(t, "standard"): NO_SECOND_READING for t in _PICTURES},
    **{(t, "vlm"): {} for t in _PICTURES},
    **{(t, "simple"): {**GRID_FROM_SOURCE, **NO_SECOND_READING} for t in _MARKUPS},
}

_FIRST_PIPELINE = {content_type: pipeline for (content_type, pipeline) in reversed(list(APPLICABLE))}


def pipeline_of(content_type: str, effective: Mapping[str, Any] | None) -> str:
    """The pipeline the profile resolved to, as the converter reports it in the effective configuration; a
    content type that has a single pipeline in the table answers with it when nothing is reported."""
    named = (effective or {}).get("pipeline")
    if isinstance(named, str) and (content_type, named) in APPLICABLE:
        return named
    return _FIRST_PIPELINE.get(content_type, "standard")


def applicable_checks(content_type: str, pipeline: str) -> tuple[str, ...]:
    """The checks that must run for this content type and pipeline. An unknown combination gets the derived
    checks only; the verdict then reads what was measured and cannot be better than the list says."""
    found = APPLICABLE.get((content_type, pipeline))
    if found is None:
        found = APPLICABLE.get((content_type, _FIRST_PIPELINE.get(content_type, "")), DERIVED)
    return found


def not_applicable_checks(content_type: str, pipeline: str) -> Mapping[str, str]:
    """The checks that do not apply to this content type and pipeline, each with the property of the format
    that it lacks. It falls back like ``applicable_checks``; an unknown combination names none, so no check is
    ever left out for a format that the table does not know."""
    found = NOT_APPLICABLE.get((content_type, pipeline))
    if found is None:
        found = NOT_APPLICABLE.get((content_type, _FIRST_PIPELINE.get(content_type, "")), {})
    return dict(found)


# --- the result -----------------------------------------------------------------------------------

PASS, UNCERTAIN, FAILED, NOT_RUN, UNAVAILABLE = "pass", "uncertain", "failed", "not_run", "unavailable"
MAX_LOCATORS = 50


@dataclass(frozen=True)
class CheckResult:
    check: str
    version: int
    outcome: str  # pass, uncertain, failed, not_run or unavailable
    reason: str | None = None
    locators: tuple[dict[str, Any], ...] = ()

    def row(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "version": self.version,
            "outcome": self.outcome,
            "reason": self.reason,
            "locators": list(self.locators),
        }


@dataclass(frozen=True)
class Assessment:
    outcome: str  # clear, uncertain or failed
    reason: str | None  # findings, incomplete_checks, check_failed; None for clear
    applicable: tuple[str, ...]
    checks: tuple[CheckResult, ...] = field(default=())

    def rows(self) -> list[dict[str, Any]]:
        return [c.row() for c in self.checks]

    def finding_checks(self) -> list[str]:
        return [c.check for c in self.checks if c.outcome in (UNCERTAIN, FAILED, UNAVAILABLE)]


def _get(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, Mapping) else getattr(obj, name, default)


def _locator(item: Any, *, resolved: bool = False) -> dict[str, Any]:
    box = _get(item, "box")
    out: dict[str, Any] = {
        "reason": _get(item, "reason"),
        "page": _get(item, "page"),
        "box": list(box) if box is not None else None,
        "numbers": list(_get(item, "numbers", []) or []),
    }
    if resolved:
        out["resolved"] = True
    return out


def _capped(locators: list[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    if len(locators) <= MAX_LOCATORS:
        return tuple(locators)
    kept = locators[:MAX_LOCATORS]
    count = float(len(locators))
    kept.append({"reason": "locators_truncated", "page": None, "box": None, "numbers": [count]})
    return tuple(kept)


def _resolved(check: str, reason: str) -> bool:
    """A difference between two readings is resolved only when the page supports the enhanced one."""
    return check == COMPARE and reason.endswith("_enhanced")


def _one(measurement: Any) -> CheckResult:
    check = _get(measurement, "check")
    version, status = _get(measurement, "version"), _get(measurement, "status")
    items = list(_get(measurement, "items", []) or [])
    first = _get(items[0], "reason") if items else None
    known = CHECK_VERSIONS.get(check)
    if known is None:
        return CheckResult(check, version, NOT_RUN, "unknown_check")
    if status == "not_applicable":
        return CheckResult(check, version, NOT_RUN, first or "not_applicable")
    if status == "fail":
        if first in (None, "check_error"):  # the check itself broke: it gave no answer about the text
            return CheckResult(check, version, NOT_RUN, "check_error")
        return CheckResult(check, version, FAILED, first, _capped([_locator(i) for i in items]))
    if version != known:
        return CheckResult(check, version, NOT_RUN, "unknown_version")
    open_items = [i for i in items if not _resolved(check, _get(i, "reason", ""))]
    shown = _capped([_locator(i, resolved=_resolved(check, _get(i, "reason", ""))) for i in items])
    if open_items or (status == "uncertain" and not items):
        reason = _get(open_items[0], "reason") if open_items else first
        return CheckResult(check, version, UNCERTAIN, reason, shown)
    if items:  # every difference is resolved
        return CheckResult(check, version, PASS, "differences_resolved", shown)
    return CheckResult(check, version, PASS)


_RANK = {FAILED: 4, UNCERTAIN: 3, UNAVAILABLE: 3, NOT_RUN: 2, PASS: 0}


def _worst(results: Iterable[CheckResult]) -> CheckResult:
    return max(results, key=lambda r: _RANK[r.outcome])


def recovery_results(recoveries: Iterable[Any]) -> list[CheckResult]:
    """A page read by OCR because its text layer was broken. A figure of ``null`` means that the earlier
    text is no reference: it is ``unavailable``, never a verified recovery, and it is never clear."""
    lost = [r for r in recoveries if _get(r, "before") is None or _get(r, "after") is None]
    if not lost:
        return []
    locators = [
        {"reason": _get(r, "reason") or "recovery_unavailable", "page": _get(r, "page"),
         "box": None, "numbers": []}
        for r in lost
    ]
    return [CheckResult("text_recovery", 1, UNAVAILABLE, "recovery_unavailable", _capped(locators))]


def assess(
    applicable: Sequence[str],
    measurements: Iterable[Any],
    *,
    recoveries: Iterable[Any] = (),
    legacy: bool = False,
) -> Assessment:
    """The verdict for the measurements of one evidence answer.

    ``legacy`` is a result derived from a registered ``legacy`` recognition: that release kept no record of
    the pages it read by OCR, so the text is never clear (``text_recovery`` unavailable).

    ``measurements`` are ``Measurement`` objects or their dicts. Every applicable check appears in the result,
    run or not; a measurement of a check that does not apply is kept only when it found something."""
    groups: dict[str, list[CheckResult]] = {}
    for m in measurements:
        groups.setdefault(str(_get(m, "check")), []).append(_one(m))
    results: list[CheckResult] = []
    for name in applicable:
        found = groups.pop(name, None)
        missing = CheckResult(name, CHECK_VERSIONS.get(name, 0), NOT_RUN, "missing")
        results.append(_worst(found) if found else missing)
    for name, found in groups.items():
        worst = _worst(found)
        if name not in CHECK_VERSIONS or worst.outcome in (FAILED, UNCERTAIN, UNAVAILABLE):
            results.append(worst)  # it applies to nothing here, but a doubt or an unknown is never dropped
    results += recovery_results(recoveries)
    if legacy:
        results.append(CheckResult("text_recovery", 1, UNAVAILABLE, "legacy_recognition"))
    return _verdict(tuple(applicable), results)


def unavailable(applicable: Sequence[str], reason: str) -> Assessment:
    """No evidence at all (a converter without the stage, a refused answer): nothing ran."""
    results = [CheckResult(name, CHECK_VERSIONS.get(name, 0), NOT_RUN, reason) for name in applicable]
    return _verdict(tuple(applicable), results)


def _verdict(applicable: tuple[str, ...], results: list[CheckResult]) -> Assessment:
    outcomes = {r.outcome for r in results}
    if FAILED in outcomes:
        outcome, reason = "failed", "check_failed"
    elif outcomes & {UNCERTAIN, UNAVAILABLE}:
        outcome, reason = "uncertain", "findings"
    elif NOT_RUN in outcomes or not results:
        outcome, reason = "uncertain", "incomplete_checks"
    else:
        outcome, reason = "clear", None
    return Assessment(outcome, reason, applicable, tuple(results))
