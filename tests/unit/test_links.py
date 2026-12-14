"""links: hub_url, lifecycle and citation_text (plan 116, 3.2)."""

from types import SimpleNamespace

import pytest

from knowledge_hub.links import citation_text, hub_url, lifecycle

pytestmark = pytest.mark.unit

DOC = "doc:6f1c0000-0000-4000-8000-000000000001"


def _settings(read_enabled: bool):
    return SimpleNamespace(read_enabled=read_enabled, public_url="https://hub.example/")


def test_hub_url_with_the_read_page_on():
    assert hub_url(_settings(True), DOC) == f"https://hub.example/read/{DOC}"
    assert hub_url(_settings(True), "rec:abc") == "https://hub.example/read/rec:abc"


def test_hub_url_is_empty_when_the_read_page_is_off():
    assert hub_url(_settings(False), DOC) == ""


def test_hub_url_is_empty_for_a_row_id():
    assert hub_url(_settings(True), "row:people:6f1c0000-0000-4000-8000-000000000001") == ""


@pytest.mark.parametrize(
    ("is_doc", "stale", "outdated", "want"),
    [
        (True, False, True, "superseded"),
        (False, False, True, "outdated"),
        (True, True, False, "stale"),
        (True, False, False, "current"),
        (True, True, True, "superseded"),
    ],
)
def test_lifecycle(is_doc, stale, outdated, want):
    assert lifecycle(is_doc, stale, outdated) == want


def test_citation_of_a_document_with_all_parts():
    assert citation_text("Travel policy", 3, "Meals > Per diem", 7, 7, f"https://h/read/{DOC}") == (
        f"Travel policy (rev 3, Meals > Per diem, p. 7) https://h/read/{DOC}"
    )


def test_citation_with_no_parts_is_the_title():
    assert citation_text("Plain", None, "", None, None, "") == "Plain"
    assert citation_text("Plain", None, None, None, None, "https://h/x") == "Plain https://h/x"


def test_citation_pages():
    assert citation_text("T", None, "", 3, None, "") == "T (p. 3)"
    assert citation_text("T", None, "", 3, 3, "") == "T (p. 3)"
    assert citation_text("T", None, "", 3, 5, "") == "T (pp. 3-5)"


def test_citation_of_a_record():
    assert citation_text("Standup", None, "", None, None, "https://h/r", record_date="2026-01-02") == (
        "Standup (record 2026-01-02) https://h/r"
    )
