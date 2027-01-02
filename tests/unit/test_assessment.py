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


def test_a_legacy_result_has_an_unavailable_text_recovery_row_and_is_never_clear():
    """Every check passes, yet a registered legacy recognition kept no record of its OCR: the row says so."""
    result = a.assess(APPLICABLE, answer(APPLICABLE), legacy=True)
    figure = only(result, "text_recovery")
    assert (figure.outcome, figure.reason) == ("unavailable", "legacy_recognition")
    assert result.outcome == "uncertain"
    assert a.assess(APPLICABLE, answer(APPLICABLE)).outcome == "clear"  # the same answer, not legacy


def test_a_known_recovery_figure_adds_no_doubt():
    known = {"page": 3, "before": 400, "after": 380, "reason": None}
    assert a.assess(APPLICABLE, answer(APPLICABLE), recoveries=[known]).outcome == "clear"


# --- applicable checks ----------------------------------------------------------------------------


def test_the_checks_that_apply_follow_content_type_and_pipeline():
    assert "cross_recognition" not in a.applicable_checks(PDF, "standard")
    assert "cross_recognition" in a.applicable_checks(PDF, "vlm")
    assert "table_alignment" not in a.applicable_checks("text/html", "simple")
    assert set(a.DERIVED) <= set(a.applicable_checks("text/html", "simple"))
    assert a.pipeline_of(PDF, {"pipeline": "vlm"}) == "vlm"
    assert a.pipeline_of("text/html", {"pipeline": "legacy"}) == "simple"
    assert a.applicable_checks("application/x-unknown", "standard") == a.DERIVED


# --- quality version 2: the check set per format and pipeline (3.18) ----------------------------------

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
HTML = "text/html"
PNG = "image/png"
BASE_V1 = (
    "table_text_coverage", "table_header", "table_groups", "table_boundary", "table_alignment",
    "control_state", "label_value", "text_agreement", "heading_scope",
)
# the PDF rows of quality version 1, as migration 0032 wrote them
PDF_V1 = {
    "standard": (*BASE_V1, *a.DERIVED),
    "vlm": (*BASE_V1, "cross_recognition", *a.DERIVED),
}
# (content type, pipeline) of the formats that must be able to reach clear
FORMATS = [(DOCX, "simple"), (PPTX, "simple"), (XLSX, "simple"), (HTML, "simple"), (PNG, "vlm"),
           (PDF, "standard"), (PDF, "vlm")]
NOT_RUN_REASONS = ("grid_from_source", "source_kind_unsupported", "ocr_not_independent", "no_ocr_words")


def test_quality_version_2_is_current():
    assert a.QUALITY_VERSION == 2
    assert set(a.NOT_APPLICABLE) == set(a.APPLICABLE)


@pytest.mark.parametrize("key", sorted(a.APPLICABLE))
def test_every_check_is_applicable_or_not_applicable_with_a_reason(key):
    applicable, skipped = a.APPLICABLE[key], a.NOT_APPLICABLE[key]
    assert len(applicable) == len(set(applicable)), key
    assert not set(applicable) & set(skipped), key
    assert set(applicable) | set(skipped) == set(a.CHECK_VERSIONS), key
    assert all(isinstance(r, str) and r for r in skipped.values()), key
    assert a.applicable_checks(*key) == applicable and a.not_applicable_checks(*key) == skipped


def test_the_pdf_rows_of_version_2_equal_version_1():
    for pipeline, checks in PDF_V1.items():
        assert a.APPLICABLE[(PDF, pipeline)] == checks
    assert a.NOT_APPLICABLE[(PDF, "standard")] == {"cross_recognition": "no_second_reading"}
    assert a.NOT_APPLICABLE[(PDF, "vlm")] == {}


def test_the_rows_name_only_the_reasons_of_the_design():
    """3.18: pictures lack only a second reading under a standard profile; Office and HTML lack box geometry
    for table_alignment and a second reading. Nothing else is ever not applicable."""
    for (content_type, pipeline), skipped in a.NOT_APPLICABLE.items():
        want: dict[str, str] = {}
        if content_type in (DOCX, PPTX, XLSX, HTML):
            want["table_alignment"] = "grid_from_source"
        if pipeline != "vlm":
            want["cross_recognition"] = "no_second_reading"
        assert dict(skipped) == want, (content_type, pipeline)


def test_applicable_equals_the_converter_selftest():
    from kh_convert import selftest_stages as st

    for (content_type, pipeline), applicable in a.APPLICABLE.items():
        row = st.APPLICABLE_V2[(st.family_of(content_type), pipeline)]
        assert set(applicable) == row.applicable, (content_type, pipeline)
        assert dict(a.NOT_APPLICABLE[(content_type, pipeline)]) == dict(row.not_applicable)
    families = {(st.family_of(ct), p) for ct, p in a.APPLICABLE}
    assert families == set(st.APPLICABLE_V2)


def test_not_applicable_checks_falls_back_like_applicable_checks():
    assert a.not_applicable_checks(HTML, "legacy") == a.not_applicable_checks(HTML, "simple")
    assert a.not_applicable_checks("application/x-unknown", "standard") == {}
    returned = a.not_applicable_checks(PDF, "standard")
    returned["table_header"] = "changed"  # a copy: the table itself never changes
    assert "table_header" not in a.not_applicable_checks(PDF, "standard")


@pytest.mark.parametrize(("content_type", "pipeline"), FORMATS)
def test_every_applicable_check_without_an_item_is_clear(content_type, pipeline):
    """Scenarios "Office document and HTML" and "Picture": every applicable check ran and found nothing."""
    checks = a.applicable_checks(content_type, pipeline)
    result = verdict(checks)
    assert (result.outcome, result.reason) == ("clear", None)
    assert [c.check for c in result.checks] == list(checks)


@pytest.mark.parametrize(("content_type", "pipeline"), FORMATS)
@pytest.mark.parametrize("reason", NOT_RUN_REASONS)
def test_an_applicable_check_answered_not_applicable_stays_not_run(content_type, pipeline, reason):
    """Scenario "Inapplicable and not run": the converter's not_applicable for a check that the fixed list
    names as applicable is a check that did not run, never a check that does not apply."""
    checks = a.applicable_checks(content_type, pipeline)
    for check in checks:
        result = verdict(checks, **{check: not_run(check, reason)})
        assert (result.outcome, result.reason) == ("uncertain", "incomplete_checks"), check
        assert (only(result, check).outcome, only(result, check).reason) == ("not_run", reason), check


def test_a_picture_read_by_the_same_ocr_stays_uncertain():
    """Scenario "Picture": Tesseract read the picture, so it is no independent witness of its characters."""
    checks = a.applicable_checks(PNG, "standard")
    assert "text_agreement" in checks and "cross_recognition" not in checks
    result = verdict(checks, text_agreement=not_run("text_agreement", "ocr_not_independent"))
    assert (result.outcome, result.reason) == ("uncertain", "incomplete_checks")
    assert only(result, "text_agreement").reason == "ocr_not_independent"


def test_a_missing_applicable_check_of_a_docx_is_not_clear():
    checks = a.applicable_checks(DOCX, "simple")
    result = a.assess(checks, answer(checks[1:]))
    assert (result.outcome, result.reason) == ("uncertain", "incomplete_checks")
    assert only(result, checks[0]).reason == "missing"


def test_a_finding_of_a_check_that_does_not_apply_is_kept():
    """table_alignment does not apply to a DOCX, but a doubt it found is never dropped."""
    checks = a.applicable_checks(DOCX, "simple")
    assert "table_alignment" not in checks
    measured = [*answer(checks), *answer(["table_alignment"], table_alignment=found("table_alignment",
                                                                                    "row_shift"))]
    result = a.assess(checks, measured)
    assert (result.outcome, result.reason) == ("uncertain", "findings")
    assert only(result, "table_alignment").outcome == "uncertain"
    assert "table_alignment" not in result.applicable


# --- an assessment belongs to one text ------------------------------------------------------------

TEXT = {"recognition_id": "r1", "result_id": "res", "derivation_id": "d1", "chunks_sha256": "c" * 64}


def test_a_row_for_the_same_text_is_accepted():
    refuse_foreign(dict(TEXT), dict(TEXT))


@pytest.mark.parametrize("key", ["recognition_id", "result_id", "derivation_id", "chunks_sha256"])
def test_a_row_for_another_derivation_is_refused(key):
    with pytest.raises(ForeignAssessment):
        refuse_foreign({**TEXT, key: "other"}, dict(TEXT))
