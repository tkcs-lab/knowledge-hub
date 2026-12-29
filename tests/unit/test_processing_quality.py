from dataclasses import dataclass, field

import pytest

from knowledge_hub.processing.integrity import Integrity
from knowledge_hub.processing.quality import assess as _assess
from knowledge_hub.processing.quality import enrichment_incomplete

pytestmark = pytest.mark.unit

OK = Integrity("ok", {"gate": 1})
PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def assess(resp, content_type, integrity=OK):
    return _assess(resp, content_type, integrity=integrity)


@dataclass
class Err:
    category: str


@dataclass
class Pages:
    count: int = 10
    without_text: list = field(default_factory=list)
    ocr: list = field(default_factory=list)
    ocr_replaced: list = field(default_factory=list)


@dataclass
class Stats:
    chars: int = 5000
    tables: int = 0
    pictures: int = 0
    table_errors: int = 0
    seconds: float = 1.0
    peak_rss_bytes: int = 1
    document_replacement_chars: int | None = None
    document_private_use_chars: int | None = None


@dataclass
class Resp:
    status: str = "success"
    errors: list = field(default_factory=list)
    pages: Pages = field(default_factory=Pages)
    stats: Stats = field(default_factory=Stats)
    enrichment: object = None
    text_repair: object = None
    tables: object = None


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


# --- text integrity (plan 142) ---


def test_failed_integrity_fails_the_rendition_with_unreadable_text():
    verdict = Integrity("failed", {"gate": 1, "share": 0.6084})
    q = assess(Resp(), PDF, integrity=verdict)
    assert (q.state, q.reasons) == ("failed", ["unreadable_text"])
    assert q.metrics["text_integrity"] == {"gate": 1, "share": 0.6084}


def test_held_integrity_degrades_with_some_unreadable_text():
    q = assess(Resp(), PDF, integrity=Integrity("held", {"gate": 1}))
    assert (q.state, q.reasons) == ("degraded", ["some_unreadable_text"])


def test_text_integrity_is_always_in_the_metrics():
    assert assess(Resp(), PDF).metrics["text_integrity"] == {"gate": 1}
    assert assess(Resp(status="failure"), PDF).metrics["text_integrity"] == {"gate": 1}
    assert assess(Resp(), PDF).state == "passed"


def test_failed_conversion_and_no_pages_come_before_the_text_check():
    failed = Integrity("failed", {"gate": 1})
    assert assess(Resp(status="failure"), PDF, integrity=failed).reasons == ["converter_error"]
    assert assess(Resp(pages=Pages(count=0)), PDF, integrity=failed).reasons == ["no_pages"]


def test_held_integrity_adds_to_other_degraded_reasons():
    held = Integrity("held", {"gate": 1})
    q = assess(Resp(stats=Stats(table_errors=1)), DOCX, integrity=held)
    assert q.reasons == ["table_errors", "some_unreadable_text"]


def test_assess_needs_the_integrity_argument():
    with pytest.raises(TypeError):
        _assess(Resp(), PDF)  # type: ignore[call-arg]


def test_measured_text_decides_through_assess():
    from knowledge_hub.processing.integrity import measure

    bad = "\ufffd" * 60 + " ab" * 20
    assert _assess(Resp(), PDF, integrity=measure(bad, [])).reasons == ["unreadable_text"]
    assert _assess(Resp(), PDF, integrity=measure("fine text", [])).state == "passed"


# --- recovery of broken text layers (plan 142, 3.3) ---


def _replaced(*entries):
    return Pages(ocr_replaced=[{"page": p, "chars_before": b, "chars_after": a} for p, b, a in entries])


def test_no_replaced_page_leaves_no_record():
    q = assess(Resp(), PDF)
    assert "text_recovery" not in q.metrics and q.reasons == []


def test_a_recovered_page_passes_with_the_mark():
    q = assess(Resp(pages=_replaced((3, 100, 98))), PDF)
    assert (q.state, q.reasons) == ("passed", ["text_recovered"])
    assert q.metrics["text_recovery"] == {
        "method": "page_ocr", "pages": [3], "page_count": 1, "incomplete_pages": [], "outcome": "recovered"}


def test_seventy_of_a_hundred_characters_is_complete():
    q = assess(Resp(pages=_replaced((1, 100, 70))), PDF)
    assert q.reasons == ["text_recovered"] and q.metrics["text_recovery"]["incomplete_pages"] == []


def test_sixty_nine_of_a_hundred_characters_is_incomplete():
    q = assess(Resp(pages=_replaced((1, 100, 69))), PDF)
    assert (q.state, q.reasons) == ("degraded", ["recovery_incomplete"])
    recovery = q.metrics["text_recovery"]
    assert recovery["incomplete_pages"] == [1] and recovery["outcome"] == "not_recovered"


def test_a_page_with_no_recovered_text_is_incomplete():
    q = assess(Resp(pages=_replaced((1, 100, 0), (2, 0, 0))), PDF)
    assert q.reasons == ["recovery_incomplete"] and q.metrics["text_recovery"]["incomplete_pages"] == [1, 2]


def test_a_page_with_an_unknown_count_before_is_incomplete_even_with_text_after():
    q = assess(Resp(pages=_replaced((1, 0, 500))), PDF)
    assert (q.state, q.reasons) == ("degraded", ["recovery_incomplete"])
    recovery = q.metrics["text_recovery"]
    assert recovery["incomplete_pages"] == [1] and recovery["outcome"] == "not_recovered"


def test_held_text_after_recovery_is_not_recovered():
    q = assess(Resp(pages=_replaced((1, 100, 100))), PDF, integrity=Integrity("held", {"gate": 1}))
    assert q.reasons == ["some_unreadable_text"] and q.metrics["text_recovery"]["outcome"] == "not_recovered"


def test_failed_text_keeps_only_its_reason_and_the_record():
    q = assess(Resp(pages=_replaced((1, 100, 100))), PDF, integrity=Integrity("failed", {"gate": 1}))
    assert (q.state, q.reasons) == ("failed", ["unreadable_text"])
    assert q.metrics["text_recovery"]["outcome"] == "not_recovered"


def test_the_record_lists_at_most_twenty_pages():
    q = assess(Resp(pages=_replaced(*[(n, 100, 0) for n in range(1, 31)])), PDF)
    recovery = q.metrics["text_recovery"]
    assert recovery["page_count"] == 30 and len(recovery["pages"]) == 20 == len(recovery["incomplete_pages"])


# --- repaired text and the converter's own figures (plan 144, 3.7) ---


@dataclass
class Repair:
    symbols: int = 0
    hyphens: int = 0
    soft_hyphens: int = 0
    skipped: int = 0
    failures: int = 0
    pages: list = field(default_factory=list)


def test_text_repaired_leaves_passed_as_passed():
    q = assess(Resp(text_repair=Repair(symbols=3, pages=[1])), PDF)
    assert (q.state, q.reasons) == ("passed", ["text_repaired"])
    assert q.metrics["text_repair"] == {
        "symbols": 3, "hyphens": 0, "soft_hyphens": 0, "skipped": 0, "failures": 0,
        "pages": [1], "page_count": 1,
    }


def test_text_repaired_leaves_degraded_as_degraded():
    q = assess(Resp(stats=Stats(table_errors=1), text_repair=Repair(hyphens=2)), PDF)
    assert (q.state, q.reasons) == ("degraded", ["table_errors", "text_repaired"])


def test_text_repaired_comes_after_text_recovered_and_before_ai_descriptions():
    resp = Resp(
        pages=_replaced((1, 100, 98)), enrichment=Enr(described=1), text_repair=Repair(soft_hyphens=1)
    )
    assert assess(resp, PDF).reasons == ["text_recovered", "text_repaired", "ai_descriptions"]


def test_skipped_or_failures_alone_give_no_reason():
    q = assess(Resp(text_repair=Repair(skipped=4, failures=2)), PDF)
    assert (q.state, q.reasons) == ("passed", [])
    assert q.metrics["text_repair"]["skipped"] == 4 and q.metrics["text_repair"]["failures"] == 2


def test_text_repair_lists_at_most_twenty_pages():
    q = assess(Resp(text_repair=Repair(symbols=1, pages=list(range(1, 31)))), PDF)
    got = q.metrics["text_repair"]
    assert got["pages"] == list(range(1, 21)) and got["page_count"] == 30


def test_text_repaired_is_not_added_to_a_failed_or_ai_only_rendition():
    repair = Repair(symbols=3)
    assert assess(Resp(status="failure", text_repair=repair), PDF).reasons == ["converter_error"]
    failed = Integrity("failed", {"gate": 1})
    assert assess(Resp(text_repair=repair), PDF, integrity=failed).reasons == ["unreadable_text"]
    ai_only = assess(Resp(stats=Stats(chars=0), enrichment=Enr(described=1), text_repair=repair), PDF)
    assert ai_only.reasons == ["ai_only", "ai_descriptions"]


def test_no_text_repair_leaves_no_figure():
    q = assess(Resp(), PDF)
    assert "text_repair" not in q.metrics and "converter_document_chars" not in q.metrics


def test_converter_document_chars_never_changes_the_state():
    q = assess(Resp(stats=Stats(document_replacement_chars=900, document_private_use_chars=7)), PDF)
    assert (q.state, q.reasons) == ("passed", [])
    assert q.metrics["converter_document_chars"] == {"replacement_chars": 900, "private_use_chars": 7}
    one = assess(Resp(stats=Stats(document_private_use_chars=4)), PDF)
    assert one.metrics["converter_document_chars"] == {"replacement_chars": 0, "private_use_chars": 4}


# --- table figures (plan 154, 3.5) ---


@dataclass
class Tables:
    unclear: int = 0
    marks: int = 0
    unclear_marks: int = 0
    skipped: int = 0
    failures: int = 0
    not_split: int = 0
    unclear_pages: list = field(default_factory=list)


def test_table_figures_without_unclear_tables_give_metrics_and_no_reason():
    q = assess(Resp(tables=Tables(marks=4)), PDF)
    assert (q.state, q.reasons) == ("passed", [])
    assert q.metrics["table_structure"] == {
        "unclear": 0, "marks": 4, "unclear_marks": 0, "skipped": 0, "failures": 0, "not_split": 0,
        "unclear_pages": [], "unclear_page_count": 0,
    }


def test_an_unclear_table_gives_table_unclear_and_the_state_stays_passed():
    q = assess(Resp(tables=Tables(unclear=1, marks=4, unclear_pages=[3])), PDF)
    assert (q.state, q.reasons) == ("passed", ["table_unclear"])
    assert q.metrics["table_structure"]["unclear_pages"] == [3]
    assert q.metrics["table_structure"]["unclear_page_count"] == 1


def test_table_unclear_leaves_degraded_as_degraded():
    q = assess(Resp(stats=Stats(table_errors=1), tables=Tables(unclear=2)), PDF)
    assert (q.state, q.reasons) == ("degraded", ["table_errors", "table_unclear"])


def test_table_unclear_comes_after_text_repaired_and_before_ai_descriptions():
    resp = Resp(enrichment=Enr(described=1), text_repair=Repair(symbols=1), tables=Tables(unclear=1))
    assert assess(resp, PDF).reasons == ["text_repaired", "table_unclear", "ai_descriptions"]


def test_table_structure_lists_at_most_twenty_pages():
    q = assess(Resp(tables=Tables(unclear=30, unclear_pages=list(range(1, 31)))), PDF)
    got = q.metrics["table_structure"]
    assert got["unclear_pages"] == list(range(1, 21)) and got["unclear_page_count"] == 30


def test_no_table_figures_leave_no_key():
    assert "table_structure" not in assess(Resp(), PDF).metrics
