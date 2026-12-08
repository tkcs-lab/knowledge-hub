from dataclasses import dataclass, field

import pytest

from knowledge_hub.processing.quality import assess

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
