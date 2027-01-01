"""The failure classes D1 to D12 through the whole pipeline and the raw MCP answer (plan 163, 3.9,
3.11, p38).

The converter is ``tests/support/stage_app.py``: the real derive stage and the real evidence stage
(real checks, real readers of the original, real source facts) behind the routes of contract v2,
with the recognition of ``native_docs`` (the documents of a perfect reader and of a reader with one
deliberate fault, placed where the words of the original stand). The original is the layout corpus
PDF. Everything else is the hub: the upload, the processing job, the assessment, the build, the
publication, and then the raw answers of ``search``, ``get_doc`` and ``get_doc`` with ``section``.

For every class the right reading and the wrong one are served. The rule of the plan is the same for
both:

- the right reading is exact (every cell of the truth is in the answer) and says ``clear``;
- the wrong reading either is exact or says ``uncertain`` with a reason on that passage; here it has
  a fault, so every passage of the answer says so, with the reason of the check that the plan lists
  for the class, and the raw answer never holds the wrong value without that mark;
- for D1, D2, D10 and D12 the fault is also made in the derived files only (the reading is right,
  the Markdown or the chunks lost what the reading holds), and the derived checks carry it to the
  passage.

Scans: the classes that no check finds on a picture are listed in ``KNOWN_LIMITS`` and asserted as
not clear, never as passing.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import pytest

from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.mcp.server import Deps
from knowledge_hub.processing.profiles import ProfilesConfig
from tests.integration.test_process_revision import PDF, drain
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_processing_stages import WriteOnceBlobs
from tests.integration.test_rendition_definers import policies as _policies
from tests.support import layout_truth, native_docs, raster_docs
from tests.support.bearer import TestBearerResolver
from tests.support.principals import KH_CONFIG, alice_all
from tests.support.stage_app import (
    NATIVE,
    StageApp,
    allow_types,
    anchor,
    install_pdf_ocr,
    submit_original,
)

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies

# the check that the plan names for the class (3.9, "Failure classes") and the reasons that may show it
CLASSES: dict[str, tuple[str, set[str]]] = {
    "D1": ("table_header", {"no_header", "unit_line_outside", "header_is_data"}),
    "D2": ("table_groups", {"group_row_unmarked"}),
    "D3": ("table_boundary", {"column_pattern_change", "ruled_width_change"}),
    "D4": ("table_text_coverage", {"ink_in_empty_cell", "words_in_no_cell"}),
    "D5": ("control_state", {"control_without_mark"}),
    "D6": ("table_alignment", {"rows_on_one_line"}),
    "D7": ("table_groups", {"span_against_rules"}),
    "D8": ("control_state", {"control_state_differs"}),
    "D9": ("control_state", {"control_without_result"}),
    "D10": ("label_value", {"value_without_label", "row_value_without_label"}),
    "D11": ("text_agreement", {"ocr_number_not_in_reading", "word_differs_from_ocr"}),
    "D12": ("heading_scope", {"column_labels_as_heading", "heading_in_columns"}),
}
assert sorted(CLASSES, key=lambda d: int(d[1:])) == native_docs.D_CLASSES
MARKED = ("uncertain", "failed")


@pytest.fixture
def blobs() -> WriteOnceBlobs:
    return WriteOnceBlobs()


@pytest.fixture
def deps(app_settings, kh_config, app_pool, indexer_pool, blobs) -> Deps:
    return Deps(
        settings=app_settings, config=kh_config, app_pool=app_pool, indexer_pool=indexer_pool,
        bearer=TestBearerResolver(kh_config), blobs=blobs, embedder=FakeEmbedder(1024),
    )  # fmt: skip


# --- serving a reading and reading it back ------------------------------------------------------------------


class Served:
    """One original, published through the pipeline, and the raw answers of the hub about it."""

    def __init__(self, admin: Any, doc: str, app: StageApp) -> None:
        self.admin, self.doc, self.app = admin, doc, app

    def assessment(self) -> tuple[str, dict[str, dict[str, Any]]]:
        """The stored outcome and its checks by name (the hub's own record: *why* the answer says so)."""
        outcome, checks = self.admin.execute(
            "SELECT outcome, checks FROM kh.assessments a JOIN kh.renditions r ON r.id = a.rendition_id"
            " WHERE r.document_id = %s ORDER BY a.created_at DESC LIMIT 1",
            (self.doc,),
        ).fetchone()
        return outcome, {c["check"]: c for c in checks}

    async def search(self, mcp_client: Any, query: str) -> list[dict[str, Any]]:
        res = await mcp_client.call(alice_all, "search", {"query": query, "limit": 20})
        assert not res.is_error, res.text
        return [h for h in res.data["hits"] if h["id"] == f"doc:{self.doc}"]

    async def get_doc(self, mcp_client: Any, section: str | None = None) -> dict[str, Any]:
        args = {"id": f"doc:{self.doc}", **({"section": section} if section else {})}
        res = await mcp_client.call(alice_all, "get_doc", args)
        assert not res.is_error, res.text
        return res.data


async def serve(
    admin, fresh_db, blobs, indexer_pool, tmp_path, monkeypatch, reading, *, original: bytes | None = None,
    content_type: str = PDF, tamper: Callable[..., Any] | None = None, tsv: str | None = None,
    swapped_page: int | None = 20,
) -> Served:  # fmt: skip
    """Publish ``original`` (default: the layout corpus) read as ``reading`` through the real pipeline."""
    install_pdf_ocr(monkeypatch, swapped_page)
    original = original or layout_truth.PDF.read_bytes()
    app = StageApp(tmp_path)
    app.read(original, reading, tsv=tsv)
    app.tamper = tamper
    allow_types(admin, "auto")
    worker = Worker(
        indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
        kinds=("process_revision", "validate_profiles", "build_index"),
        stage_client=app.client(tmp_path),
        profiles=ProfilesConfig(defaults={content_type: NATIVE}),
    )  # fmt: skip
    got = submit_original(admin, fresh_db, original, content_type)
    await drain(worker)
    (state,) = admin.execute("SELECT state FROM kh.documents WHERE id = %s", (got["document_id"],)).fetchone()
    assert state == "published", "the text is held: the answers below would not exist"
    return Served(admin, got["document_id"], app)


def query_of(page: int) -> str:
    """Words that the passage of the page holds (its first heading or cell), for a search."""
    truth = layout_truth.TRUTH[page]
    text = (
        (truth["headings"] or [None])[0] or " ".join(truth["tables"][0]["rows"][0]) if truth["tables"] else ""
    )
    text = text or (truth["headings"] or ["offer"])[0]
    return " ".join(re.findall(r"\w+", text)[:4]) or "offer"


def truth_strings(page: int) -> set[str]:
    """Every cell and heading of the truth of the page that a reader must find in the answer."""
    truth = layout_truth.TRUTH[page]
    out = {h for h in truth["headings"]}
    for table in truth["tables"]:
        for row in [*table["head"], *table["rows"]]:
            out |= {cell for cell in row if cell.strip()}
    return out


def texts(answer: dict[str, Any] | list[dict[str, Any]]) -> str:
    """All the text of a raw answer, as a reader sees it (snippets of hits, the body of a read)."""
    if isinstance(answer, list):
        return "\n".join(h["snippet"] for h in answer)
    return answer["body"]


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def passage_fields(answer: dict[str, Any]) -> dict[str, Any]:
    return {k: answer.get(k) for k in ("assessment", "assessment_reasons", "recognition", "provisional")}


def assert_exact(answers: dict[str, Any], page: int) -> None:
    """The right reading: every passage is clear without a reason, and every cell of the truth is there."""
    shown = squash(texts(answers["doc"]))
    for name, answer in answers.items():
        for fields in (
            (passage_fields(h) for h in answer) if isinstance(answer, list) else [passage_fields(answer)]
        ):
            assert fields["assessment"] == "clear", (name, fields)
            assert fields["assessment_reasons"] == [], (name, fields)
            assert fields["recognition"] == "native", (name, fields)
    missing = {s for s in truth_strings(page) if squash(s) not in shown}
    assert not missing, f"the answer lacks {missing}"


def assert_marked(answers: dict[str, Any], wanted: set[str], *, where: str) -> None:
    """The wrong reading: every passage of every raw answer is marked and names the reason of its check."""
    for name, answer in answers.items():
        for fields in (
            (passage_fields(h) for h in answer) if isinstance(answer, list) else [passage_fields(answer)]
        ):
            assert fields["assessment"] in MARKED, (where, name, fields)
            assert fields["assessment_reasons"], (
                f"{where}: {name} says uncertain without a reason on the passage"
            )
            assert set(fields["assessment_reasons"]) & wanted, (where, name, fields, wanted)


async def raw_answers(served: Served, mcp_client: Any, page: int) -> dict[str, Any]:
    hits = await served.search(mcp_client, query_of(page))
    assert hits, "the search finds no passage of the document"
    return {
        "search": hits,
        "doc": await served.get_doc(mcp_client),
        "section": await served.get_doc(mcp_client, f"page:{page}"),
    }


# --- D1 to D12, right and wrong ----------------------------------------------------------------------------


@pytest.mark.parametrize("d_class", native_docs.D_CLASSES)
async def test_the_right_reading_is_exact_and_clear(
    d_class, admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch, mcp_client
):
    page = native_docs.WRONG_PAGE[d_class]
    original = layout_truth.PDF.read_bytes()
    served = await serve(
        admin, fresh_db, blobs, indexer_pool, tmp_path, monkeypatch, anchor(native_docs.right(page), original)
    )
    outcome, checks = served.assessment()
    assert outcome == "clear" and {c["outcome"] for c in checks.values()} == {"pass"}, checks
    assert_exact(await raw_answers(served, mcp_client, page), page)


@pytest.mark.parametrize("d_class", native_docs.D_CLASSES)
async def test_the_wrong_reading_is_never_given_without_its_mark(
    d_class, admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch, mcp_client
):
    page = native_docs.WRONG_PAGE[d_class]
    wrong = native_docs.wrong(d_class)
    # the twin is wrong by the truth of the corpus: a fact that differs or one that is missing
    report = layout_truth.layout_report(native_docs.read_layout(wrong))
    assert report["wrong"] or report["unresolved"], "the twin has no fault: the test would prove nothing"
    original = layout_truth.PDF.read_bytes()
    served = await serve(admin, fresh_db, blobs, indexer_pool, tmp_path, monkeypatch, anchor(wrong, original))
    check, reasons = CLASSES[d_class]
    outcome, checks = served.assessment()
    assert outcome in MARKED and checks[check]["outcome"] in MARKED, (outcome, checks[check])
    assert {loc["reason"] for loc in checks[check]["locators"]} & reasons
    answers = await raw_answers(served, mcp_client, page)
    assert_marked(answers, reasons, where=d_class)


# --- D1, D2, D10 and D12 with the fault in the derived files only -------------------------------------------


def _strip(text: str, drop: str) -> str:
    return text.replace(drop, "")


def _drop_everywhere(drop: str) -> Callable[[str, list[dict[str, Any]]], tuple[str, list[dict[str, Any]]]]:
    """Derived files that lost ``drop`` (in the Markdown and in every chunk and embedding text)."""

    def tamper(markdown: str, chunks: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
        assert drop in markdown and any(drop in c["text"] for c in chunks), "the fault must change the files"
        for chunk in chunks:
            chunk["text"], chunk["embed_text"] = (
                _strip(chunk["text"], drop),
                _strip(chunk["embed_text"], drop),
            )
        return _strip(markdown, drop), chunks

    return tamper


def _neighbour_heading(markdown: str, chunks: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """The chunk of the table under the heading of another section: headings and embedding text alike."""
    for chunk in chunks:
        old = "\n".join(chunk["headings"])
        assert old, "the page has a heading"
        chunk["headings"] = ["Other section"]
        chunk["embed_text"] = chunk["embed_text"].replace(old, "Other section", 1)
    return markdown, chunks


def _group(page: int) -> str:
    return layout_truth.TRUTH[page]["tables"][0]["groups"][0]["label"]


def _label(page: int) -> str:
    return layout_truth.TRUTH[page]["pairs"][0]["label"]


# class -> (the derived files that lost what the reading holds, the derived check, its reasons)
DERIVED_ONLY: dict[str, tuple[Callable[..., Any], str, set[str]]] = {
    "D1": (  # the unit line of the page is in no Markdown and no chunk
        _drop_everywhere("Amounts in thousands, rounded."),
        "derived_coverage", {"text_not_in_markdown", "text_not_in_chunk"},
    ),
    "D2": (  # the label of the first group row is gone from the files
        _drop_everywhere(_group(native_docs.WRONG_PAGE["D2"])),
        "derived_tables", {"chunk_cell_missing", "markdown_cell_missing"},
    ),
    "D10": (  # the value keeps its place, its label does not
        _drop_everywhere(_label(native_docs.WRONG_PAGE["D10"])),
        "derived_coverage", {"text_not_in_markdown", "text_not_in_chunk"},
    ),
    "D12": (_neighbour_heading, "derived_headings", {"headings_differ"}),
}  # fmt: skip


@pytest.mark.parametrize("d_class", sorted(DERIVED_ONLY))
async def test_a_fault_made_in_the_derived_files_only_is_marked_on_the_passage(
    d_class, admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch, mcp_client
):
    page = native_docs.WRONG_PAGE[d_class]
    original = layout_truth.PDF.read_bytes()
    reading = anchor(native_docs.right(page), original)  # the reading is right
    tamper, check, reasons = DERIVED_ONLY[d_class]
    served = await serve(admin, fresh_db, blobs, indexer_pool, tmp_path, monkeypatch, reading, tamper=tamper)
    outcome, checks = served.assessment()
    assert outcome in MARKED and checks[check]["outcome"] in MARKED, (outcome, checks)
    assert {loc["reason"] for loc in checks[check]["locators"]} & reasons
    # the checks of the reading found nothing: the doubt is that of the derived checks alone
    assert all(c["outcome"] == "pass" for n, c in checks.items() if not n.startswith("derived_")), checks
    assert_marked(await raw_answers(served, mcp_client, page), reasons, where=f"{d_class} derived")


# --- scans: what a check cannot find on a picture -----------------------------------------------------------

# the fault of a picture (raster_docs) -> the class it makes
SCAN_CLASS = {
    "cell_lost": "D4",
    "header_lost": "D1",
    "tables_joined": "D3",
    "subtotal_moved": "D6",
    "control_flipped": "D8",
    "control_missing": "D9",
    "heading_in_table": "D12",
    "digit_changed": "D11",
}
assert set(SCAN_CLASS) == set(raster_docs.FAULTS)
# the classes that the checks of a picture do not find (found by the run below, listed here so that a change
# shows): what no check marks stays uncertain for the incomplete checks and is never clear
KNOWN_LIMITS: dict[str, str] = {
    "digit_changed": "D11: a picture under a standard profile with Tesseract has no independent reference "
    "for its digits (text_agreement is not run: ocr_not_independent); a digit that the reading "
    "gets wrong stays with a person",
}


@pytest.mark.parametrize("fault", raster_docs.FAULTS)
async def test_a_scan_is_never_clear_and_what_no_check_finds_is_listed(
    fault, admin, fresh_db, policies, blobs, indexer_pool, tmp_path, monkeypatch, mcp_client
):
    original = raster_docs.picture("png")
    served = await serve(
        admin, fresh_db, blobs, indexer_pool, tmp_path, monkeypatch, raster_docs.wrong("png", fault),
        original=original, content_type="image/png", tsv=raster_docs.tsv("png"),
    )  # fmt: skip
    outcome, checks = served.assessment()
    hits = await served.search(mcp_client, "Item Quantity Price")
    doc = await served.get_doc(mcp_client)
    assert outcome == "uncertain" and doc["assessment"] == "uncertain"  # a picture is never clear here
    assert checks["text_agreement"]["reason"] == "ocr_not_independent"
    found = {
        name: {loc["reason"] for loc in c["locators"]}
        for name, c in checks.items()
        if c["outcome"] in MARKED and name != "text_agreement"
    }
    d_class = SCAN_CLASS[fault]
    if fault in KNOWN_LIMITS:
        assert not found, f"{d_class} is listed as a limit but a check found it: {found}"
        assert all(h["assessment"] != "clear" for h in hits) and doc["assessment"] != "clear"
    else:
        assert found, f"{d_class} ({fault}) is found by no check of a picture and is not in KNOWN_LIMITS"
        assert any(h["assessment_reasons"] for h in hits), hits
        assert doc["assessment_reasons"]
    print(json.dumps({"scan": fault, "class": d_class, "found": {k: sorted(v) for k, v in found.items()}}))  # noqa: T201
