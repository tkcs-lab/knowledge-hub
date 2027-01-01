"""The verdict of an assessment (plan 163, 3.9), one case per scenario of the requirement "Converted text
carries an assessment". The measurements have the shape of the converter's answer (``EvidenceV2``): a check, a
version, a status and items with a reason code, a page, a box and numbers; never a word of the document."""

from __future__ import annotations

import pytest

from knowledge_hub.processing import assessment as a
from knowledge_hub.processing.contract_v2 import EvidenceV2
from knowledge_hub.processing.stages import ForeignAssessment, refuse_foreign

pytestmark = pytest.mark.unit

PDF = "application/pdf"
APPLICABLE = a.applicable_checks(PDF, "standard")
ENHANCED = a.applicable_checks(PDF, "vlm")


def item(reason: str, page: int | None = 2, box=(10.0, 20.0, 30.0, 40.0), numbers=(1.0,)) -> dict:
    return {"reason": reason, "page": page, "box": list(box) if box else None, "numbers": list(numbers)}


def ok(check: str) -> dict:
    return {"check": check, "version": 1, "status": "pass", "items": []}


def found(check: str, *reasons: str, version: int = 1) -> dict:
    return {"check": check, "version": version, "status": "uncertain", "items": [item(r) for r in reasons]}


def not_run(check: str, reason: str) -> dict:
    """How the converter writes a check that did not run (``Measurement.wire``)."""
    return {"check": check, "version": 1, "status": "not_applicable", "items": [item(reason, None, None, ())]}


def answer(checks, **over) -> list:
    """Every check passes, except what ``over`` replaces; parsed by the hub's own model."""
    measurements = [over.get(c) or ok(c) for c in checks]
    return EvidenceV2.model_validate({"measurements": measurements}).measurements


def verdict(checks=APPLICABLE, **over):
    return a.assess(checks, answer(checks, **over))


def only(result: a.Assessment, check: str) -> a.CheckResult:
    return next(c for c in result.checks if c.check == check)


# --- scenarios ------------------------------------------------------------------------------------


def test_sound_document_is_clear():
    """Correct tables, a sparse matrix, a long progressive table and several heading rows: every check ran
    and found nothing."""
    result = verdict()
    assert result.outcome == "clear"
    assert result.reason is None
    assert [c.check for c in result.checks] == list(APPLICABLE)
    assert {c.outcome for c in result.checks} == {"pass"}


def test_lost_cell_is_uncertain_and_names_the_place():
    result = verdict(table_text_coverage=found("table_text_coverage", "word_in_no_cell", "ink_in_empty_cell"))
    assert result.outcome == "uncertain" and result.reason == "findings"
    hit = only(result, "table_text_coverage")
    assert hit.outcome == "uncertain" and hit.reason == "word_in_no_cell"
    assert hit.locators[0]["page"] == 2 and hit.locators[0]["box"] == [10.0, 20.0, 30.0, 40.0]


HEADER_REASONS = ["no_header", "header_is_data", "unit_line_outside", "continued_header_differs"]


@pytest.mark.parametrize("reason", HEADER_REASONS)
def test_missing_headings_units_or_periods_are_uncertain(reason):
    result = verdict(table_header=found("table_header", reason))
    assert result.outcome == "uncertain" and only(result, "table_header").reason == reason


@pytest.mark.parametrize(
    ("check", "reason"),
    [
        ("table_groups", "group_mark_against_rules"),  # a group row that lost its role
        ("table_boundary", "header_repeated"),  # two tables joined
        ("table_alignment", "cell_differs_none"),  # a value on another row than on the page
    ],
)
def test_group_rows_joined_tables_and_shifted_rows_are_uncertain(check, reason):
    result = verdict(**{check: found(check, reason)})
    assert result.outcome == "uncertain"
    assert only(result, check).locators[0]["page"] == 2


CONTROL_REASONS = [
    "field_value_differs", "control_without_result", "control_without_mark", "control_evidence_unavailable",
]


@pytest.mark.parametrize("reason", CONTROL_REASONS)
def test_state_of_a_control_is_uncertain(reason):
    result = verdict(control_state=found("control_state", reason))
    assert result.outcome == "uncertain"
    assert only(result, "control_state").outcome == "uncertain"


def test_blank_control_and_blank_cell_leave_no_finding():
    """A control that is not selected and a cell that is empty on the page, and the text says so: the checks
    pass with no item, so the assessment has no finding and is clear."""
    result = verdict()
    assert only(result, "control_state").locators == ()
    assert only(result, "table_text_coverage").locators == ()
    assert result.outcome == "clear"


def test_valid_characters_that_are_wrong_are_uncertain():
    wrong = found("text_agreement", "word_differs_from_ocr", "ocr_number_not_in_reading")
    result = verdict(text_agreement=wrong)
    assert result.outcome == "uncertain"
    assert only(result, "text_agreement").reason == "word_differs_from_ocr"


@pytest.mark.parametrize(
    ("check", "reason"),
    [
        ("label_value", "value_without_label"),
        ("label_value", "row_value_without_label"),
        ("heading_scope", "column_labels_as_heading"),
        ("heading_scope", "heading_in_columns"),
        ("heading_scope", "caption_in_heading_type"),
    ],
)
def test_value_without_its_label_or_heading_is_uncertain(check, reason):
    result = verdict(**{check: found(check, reason)})
    assert result.outcome == "uncertain" and only(result, check).reason == reason


@pytest.mark.parametrize(
    ("check", "reason"),
    [
        ("derived_tables", "markdown_cell_missing"),
        ("derived_tables", "chunk_cell_missing"),
        ("derived_headings", "headings_differ"),
        ("derived_headings", "embedding_not_headed"),
        ("derived_unknown_header", "notice_missing_embedding"),
        ("derived_coverage", "text_not_in_chunk"),
        ("derived_doubt", "finding_not_on_chunk"),
    ],
)
def test_each_derived_check_alone_turns_clear_into_uncertain(check, reason):
    """The reading is right, the derived text lost something: one derived check alone is enough."""
    assert verdict().outcome == "clear"
    result = verdict(**{check: found(check, reason)})
    assert result.outcome == "uncertain"
    assert result.finding_checks() == [check]
    assert only(result, check).locators[0]["page"] == 2


def test_every_derived_check_is_in_the_parametrization():
    assert set(a.DERIVED) == {
        "derived_tables", "derived_headings", "derived_unknown_header", "derived_coverage", "derived_doubt",
    }


# --- a check that could not run ------------------------------------------------------------------


NOT_RUN_REASONS = ["no_text_layer", "source_not_pdf", "not_installed", "derived_parts_missing"]


@pytest.mark.parametrize("reason", NOT_RUN_REASONS)
def test_a_check_that_could_not_run_gives_uncertain_with_its_reason_and_never_clear(reason):
    result = verdict(text_agreement=not_run("text_agreement", reason))
    assert result.outcome == "uncertain" and result.reason == "incomplete_checks"
    assert only(result, "text_agreement").outcome == "not_run"
    assert only(result, "text_agreement").reason == reason


def test_a_check_that_raised_counts_as_not_run():
    broken = [item("check_error", None, None, ())]
    raised = {"check": "table_groups", "version": 0, "status": "fail", "items": broken}
    result = verdict(table_groups=raised)
    assert result.outcome == "uncertain" and result.reason == "incomplete_checks"
    assert only(result, "table_groups").outcome == "not_run"
    assert only(result, "table_groups").reason == "check_error"


def test_a_failing_check_with_another_reason_gives_failed():
    hard = {"check": "table_groups", "version": 1, "status": "fail", "items": [item("table_destroyed")]}
    assert verdict(table_groups=hard).outcome == "failed"


def test_a_check_missing_from_the_answer_is_not_run():
    result = a.assess(APPLICABLE, answer(APPLICABLE)[:-1])
    assert result.outcome == "uncertain"
    assert only(result, "derived_doubt").reason == "missing"


def test_unknown_checks_and_versions_count_as_not_run():
    unknown_version = {"check": "table_header", "version": 2, "status": "pass", "items": []}
    result = verdict(table_header=unknown_version)
    assert result.outcome == "uncertain" and only(result, "table_header").reason == "unknown_version"
    extra = EvidenceV2.model_validate({"measurements": [ok("new_check")]}).measurements
    result = a.assess(APPLICABLE, [*answer(APPLICABLE), *extra])
    assert result.outcome == "uncertain"
    assert only(result, "new_check").reason == "unknown_check"


def test_no_evidence_is_uncertain_with_incomplete_checks():
    result = a.unavailable(APPLICABLE, "evidence_unavailable")
    assert result.outcome == "uncertain" and result.reason == "incomplete_checks"
    assert {c.outcome for c in result.checks} == {"not_run"}


# --- two readings and recoveries ------------------------------------------------------------------


def test_agreement_of_two_readings_alone_never_gives_clear():
    """cross_recognition passes and every other applicable check is missing or did not run."""
    only_compare = answer(["cross_recognition"])
    result = a.assess(ENHANCED, only_compare)
    assert result.outcome == "uncertain" and result.reason == "incomplete_checks"
    assert only(result, "cross_recognition").outcome == "pass"
    no_second = {c: not_run(c, "source_not_pdf") for c in ENHANCED if c != "cross_recognition"}
    result = a.assess(ENHANCED, answer(ENHANCED, **no_second))
    assert result.outcome == "uncertain"


def test_agreement_cannot_remove_a_finding():
    result = verdict(ENHANCED, table_groups=found("table_groups", "group_mark_against_rules"))
    assert result.outcome == "uncertain" and only(result, "cross_recognition").outcome == "pass"


def test_a_second_reading_that_did_not_run_gives_uncertain():
    result = verdict(ENHANCED, cross_recognition=not_run("cross_recognition", "no_second_reading"))
    assert result.outcome == "uncertain" and result.reason == "incomplete_checks"


def test_a_difference_the_page_supports_is_resolved_and_others_are_findings():
    resolved = found("cross_recognition", "cell_differs_enhanced")
    result = verdict(ENHANCED, cross_recognition=resolved)
    assert result.outcome == "clear"
    assert only(result, "cross_recognition").locators[0]["resolved"] is True
    for code in ("cell_differs_native", "cell_differs_none"):
        unresolved = verdict(ENHANCED, cross_recognition=found("cross_recognition", code))
        assert unresolved.outcome == "uncertain", code
    mixed = found("cross_recognition", "cell_differs_enhanced", "control_differs_none")
    assert verdict(ENHANCED, cross_recognition=mixed).outcome == "uncertain"


def test_an_unavailable_recovery_figure_never_gives_clear():
    lost = {"page": 3, "before": None, "after": None, "reason": "text_layer_no_reference"}
    result = a.assess(APPLICABLE, answer(APPLICABLE), recoveries=[lost])
    assert result.outcome == "uncertain"
    figure = only(result, "text_recovery")
    assert figure.outcome == "unavailable" and figure.locators[0]["page"] == 3
    half = {"page": 3, "before": 400, "after": None, "reason": "ocr_failed"}
    assert a.assess(APPLICABLE, answer(APPLICABLE), recoveries=[half]).outcome == "uncertain"


def test_a_known_recovery_figure_adds_no_doubt():
    known = {"page": 3, "before": 400, "after": 380, "reason": None}
    assert a.assess(APPLICABLE, answer(APPLICABLE), recoveries=[known]).outcome == "clear"


# --- applicable checks ----------------------------------------------------------------------------


def test_the_checks_that_apply_follow_content_type_and_pipeline():
    assert "cross_recognition" not in a.applicable_checks(PDF, "standard")
    assert "cross_recognition" in a.applicable_checks(PDF, "vlm")
    assert "text_agreement" not in a.applicable_checks("text/html", "simple")
    assert set(a.DERIVED) <= set(a.applicable_checks("text/html", "simple"))
    assert a.pipeline_of(PDF, {"pipeline": "vlm"}) == "vlm"
    assert a.pipeline_of("text/html", {"pipeline": "legacy"}) == "simple"
    assert a.applicable_checks("application/x-unknown", "standard") == a.DERIVED


# --- an assessment belongs to one text ------------------------------------------------------------

TEXT = {"recognition_id": "r1", "result_id": "res", "derivation_id": "d1", "chunks_sha256": "c" * 64}


def test_a_row_for_the_same_text_is_accepted():
    refuse_foreign(dict(TEXT), dict(TEXT))


@pytest.mark.parametrize("key", ["recognition_id", "result_id", "derivation_id", "chunks_sha256"])
def test_a_row_for_another_derivation_is_refused(key):
    with pytest.raises(ForeignAssessment):
        refuse_foreign({**TEXT, key: "other"}, dict(TEXT))
