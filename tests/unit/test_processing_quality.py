from dataclasses import dataclass, field

import pytest

from knowledge_hub.processing.quality import assess, enrichment_incomplete

pytestmark = pytest.mark.unit

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@dataclass
class Err:
    category: str


@dataclass
class Pages:
    count: int = 10
    without_text: list = field(default_factory=list)
    ocr: list = field(default_factory=list)


@dataclass
class Stats:
    chars: int = 5000
    tables: int = 0
    pictures: int = 0
    table_errors: int = 0
    seconds: float = 1.0
    peak_rss_bytes: int = 1


@dataclass
class Resp:
    status: str = "success"
    errors: list = field(default_factory=list)
    pages: Pages = field(default_factory=Pages)
    stats: Stats = field(default_factory=Stats)
    enrichment: object = None


def test_passed_with_metrics():
    q = assess(Resp(), PDF)
    assert q.state == "passed" and q.reasons == []
    assert q.metrics["pages"] == 10 and q.metrics["chars"] == 5000


@pytest.mark.parametrize(
    "cat,reason",
    [
        ("password_protected", "password_protected"),
        ("corrupt", "corrupt"),
        ("unsupported", "unsupported"),
        ("too_many_pages", "too_many_pages"),
        ("timeout", "converter_error"),
        ("other", "converter_error"),
    ],
)
def test_failure_status(cat, reason):
    q = assess(Resp(status="failure", errors=[Err(cat)]), PDF)
    assert (q.state, q.reasons) == ("failed", [reason])


def test_failure_without_errors():
    assert assess(Resp(status="failure"), PDF).reasons == ["converter_error"]


def test_failure_timeout_total():
    q = assess(Resp(status="failure", errors=[Err("timeout_total")]), PDF)
    assert q.reasons == ["timeout_total"]


def test_no_pages_pdf_and_image_only():
    r = Resp(pages=Pages(count=0))
    assert assess(r, PDF).reasons == ["no_pages"]
    assert assess(r, "image/png").reasons == ["no_pages"]
    assert assess(r, DOCX).state == "passed"


def test_empty_text():
    q = assess(Resp(stats=Stats(chars=0)), DOCX)
    assert (q.state, q.reasons) == ("failed", ["empty_text"])


def test_partial():
    q = assess(Resp(status="partial_success", errors=[Err("page"), Err("page"), Err("table")]), DOCX)
    assert q.state == "degraded" and q.reasons == ["partial", "page", "table"]


def test_pages_without_text():
    r = Resp(pages=Pages(count=10, without_text=[1, 2, 3]))
    assert assess(r, PDF).reasons == ["pages_without_text"]
    assert assess(Resp(pages=Pages(count=10, without_text=[1, 2])), PDF).state == "passed"
    assert assess(r, DOCX).state == "passed"


def test_little_text():
    r = Resp(stats=Stats(chars=499))
    assert assess(r, PDF).reasons == ["little_text"]
    assert assess(Resp(stats=Stats(chars=500)), PDF).state == "passed"
    assert assess(r, DOCX).state == "passed"


def test_table_errors():
    q = assess(Resp(stats=Stats(table_errors=1)), DOCX)
    assert (q.state, q.reasons) == ("degraded", ["table_errors"])


@dataclass
class Item:
    outcome: str
    image_sha256: str | None = None


@dataclass
class Enr:
    status: str = "complete"
    described: int = 0
    skipped: int = 0
    failed: int = 0
    items: list = field(default_factory=list)


def _enriched(chars: int = 5000, **kw):
    return Resp(stats=Stats(chars=chars), enrichment=Enr(**kw))


def test_no_enrichment_is_unchanged():
    q = assess(Resp(), PDF)
    assert q.state == "passed" and "enrichment" not in q.metrics and "described_images" not in q.metrics


def test_descriptions_add_a_reason_without_changing_the_state():
    items = [Item("described", "a" * 64), Item("too_small"), Item("described", "b" * 64)]
    items.append(Item("described", "a" * 64))  # the same picture twice
    q = assess(_enriched(described=3, skipped=1, items=items), PDF)
    assert (q.state, q.reasons) == ("passed", ["ai_descriptions"])
    assert q.metrics["enrichment"] == {"status": "complete", "described": 3, "skipped": 1, "failed": 0}
    assert q.metrics["described_images"] == ["a" * 64, "b" * 64]


def test_descriptions_next_to_another_reason_keep_the_degraded_state():
    q = assess(_enriched(chars=100, described=1), PDF)  # 100 chars over 10 pages
    assert (q.state, q.reasons) == ("degraded", ["little_text", "ai_descriptions"])


def test_text_free_file_with_a_description_is_held_as_ai_only():
    q = assess(_enriched(chars=0, described=1, items=[Item("described", "a" * 64)]), "image/png")
    assert (q.state, q.reasons) == ("degraded", ["ai_only", "ai_descriptions"])


def test_text_free_file_without_a_description_still_fails():
    lost = [Item("unreachable", "a" * 64)]
    q = assess(_enriched(chars=0, status="failed", failed=1, items=lost), "image/png")
    assert (q.state, q.reasons) == ("failed", ["empty_text"])
    assert q.metrics["enrichment"]["status"] == "failed" and q.metrics["described_images"] == []


def test_enrichment_incomplete_holds_a_passed_result_that_lost_pictures():
    old = ["a" * 64, "b" * 64]
    failed = assess(_enriched(status="failed", failed=1, items=[Item("unreachable", "a" * 64)]), PDF)
    assert failed.state == "passed"
    held = enrichment_incomplete(failed, _enriched(status="failed").enrichment, old)
    assert (held.state, held.reasons) == ("degraded", ["enrichment_incomplete"])


def test_enrichment_incomplete_is_not_raised_when_nothing_was_lost_or_not_failed():
    failed = Enr(status="failed", failed=1)
    q = assess(Resp(), PDF)
    assert enrichment_incomplete(q, failed, []) is q  # nothing described before
    ok = assess(_enriched(described=1, items=[Item("described", "a" * 64)]), PDF)
    assert enrichment_incomplete(ok, failed, ["a" * 64]).state == "passed"  # the picture is described again
    limited = Enr(status="limited")
    assert enrichment_incomplete(q, limited, ["a" * 64]) is q  # a limited result is not held
    assert enrichment_incomplete(q, None, ["a" * 64]) is q
    degraded = assess(Resp(stats=Stats(chars=10)), PDF)
    assert enrichment_incomplete(degraded, failed, ["a" * 64]) is degraded
