"""The derived checks of the evidence stage (plan 163, 3.9): Markdown, chunks and embedding texts.

The derived files are the output of ``derive.derive_document`` for the recognized documents of
``tests/support/native_docs.py``, with the budgets 128 and 512 and both table forms. The checks read the
native document and the derived files only and never call ``derive``; the faults are made in the derived
files (the one that turns a first data row into headings takes the files of a document whose header is
recognized, and holds them against the reading that has none).
"""

from __future__ import annotations

import copy
import gzip
import hashlib
import json
import re
from collections.abc import Callable
from typing import Any

import pytest
from docling_core.types.doc import DoclingDocument

from kh_convert import derive, evidence
from kh_convert.evidence import Item, Measurement, derived
from kh_convert.evidence.derived import NOTICE
from tests.support import layout_truth, native_docs
from tests.unit.test_kh_convert_derive import TOKENIZER, options

pytestmark = pytest.mark.unit

KINDS = ("markdown", "triplets")
BUDGETS = (128, 512)
NOTICE_LINE = NOTICE + "\n"
ABSENT = "first_column_heading_absent"
PAGES = [("layout", p) for p in native_docs.LAYOUT_PAGES] + [("form", p) for p in native_docs.FORM_PAGES]

Files = tuple[str, list[dict[str, Any]]]


def derive_files(document: DoclingDocument, kind: str, budget: int) -> Files:
    result = derive.derive_document(document, options(kind, budget), TOKENIZER, budget)
    return result.markdown, copy.deepcopy(result.chunks)


def unmarked(page: int) -> DoclingDocument:
    """The page of the corpus with the heading cells of its tables not recognized."""
    document = native_docs.right(page).model_copy(deep=True)
    for table in document.tables:
        for cell in table.data.table_cells:
            cell.column_header = False
    return document


def measure(
    document: DoclingDocument, files: Files, budget: int | None, findings: list[Measurement] | None = None
) -> dict[str, Measurement]:
    markdown, chunks = files
    found = derived.check(None, document, derived.Derived(markdown, chunks, budget), findings or [])
    assert [m.check for m in found] == list(evidence.MODULES["derived"])
    assert {m.version for m in found} == {1}
    evidence.validate([m.wire() for m in found])
    return {m.check: m for m in found}


def reasons(found: dict[str, Measurement]) -> dict[str, list[str]]:
    return {name: [i.reason for i in m.items] for name, m in found.items() if m.items}


def with_first_column_heading(document: DoclingDocument) -> int:
    count = 0
    for table in document.tables:
        data = table.data
        header_rows = data._count_column_header_rows()  # noqa: SLF001
        if data.num_cols > 1 and any(data.grid[r][0].text.strip() for r in range(header_rows)):
            count += 1
    return count


# --- the right pages are clean -----------------------------------------------------------------------------


@pytest.mark.parametrize("budget", BUDGETS)
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("corpus", "page"), PAGES, ids=[f"{c}-{p}" for c, p in PAGES])
def test_a_right_page_is_clean_in_both_serializers(corpus: str, page: int, kind: str, budget: int) -> None:
    document = native_docs.right(page, corpus)  # type: ignore[arg-type]
    found = reasons(measure(document, derive_files(document, kind, budget), budget))
    if kind == "markdown":
        assert found == {}
        return
    expected = with_first_column_heading(document)
    assert found == ({"derived_coverage": [ABSENT] * expected} if expected else {})


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("page", native_docs.LAYOUT_PAGES)
def test_a_page_whose_tables_have_no_recognized_headings_is_clean_and_says_so(page: int, kind: str) -> None:
    document = unmarked(page)
    files = derive_files(document, kind, 512)
    assert (NOTICE in files[0]) == bool(document.tables)
    assert reasons(measure(document, files, 512)) == {}


@pytest.mark.parametrize("kind", KINDS)
def test_the_whole_corpus_in_one_document_is_clean(kind: str) -> None:
    document = native_docs.corpus()
    found = reasons(measure(document, derive_files(document, kind, 128), 128))
    assert found == (
        {"derived_coverage": [ABSENT] * with_first_column_heading(document)} if kind == "triplets" else {}
    )


# --- the faults, made in the derived files only ------------------------------------------------------------


def edit(
    files: Files,
    change: Callable[[str], str],
    *,
    chunks: tuple[int, ...] | None = None,
    markdown: bool = True,
) -> Files:
    """Every text of the files through ``change``; only the chunks named (all by default)."""
    text, stored = files
    for number, chunk in enumerate(stored):
        if chunks is not None and number not in chunks:
            continue
        chunk["text"], chunk["embed_text"] = change(chunk["text"]), change(chunk["embed_text"])
    return (change(text) if markdown else text), stored


def swap_values(label: str, first: str, second: str) -> Callable[[str], str]:
    """In the row of ``label``: the two values change places (pipe row and triplets alike)."""

    def swap(text: str) -> str:
        lines = []
        for line in text.split("\n"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if line.lstrip().startswith("|") and cells[0] == label and first in cells and second in cells:
                a, b = cells.index(first), cells.index(second)
                cells[a], cells[b] = cells[b], cells[a]
                line = "| " + " | ".join(cells) + " |"
            lines.append(line)
        text = "\n".join(lines)
        for heading_a, heading_b in (("Quantity", "Price"),):
            one, two = f"{label}, {heading_a} = {first}", f"{label}, {heading_b} = {second}"
            if one in text and two in text:
                text = text.replace(one, "\0").replace(two, f"{label}, {heading_b} = {first}")
                text = text.replace("\0", f"{label}, {heading_a} = {second}")
        return text

    return swap


def drop_label(label: str) -> Callable[[str], str]:
    def drop(text: str) -> str:
        out = []
        for line in text.split("\n"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if line.lstrip().startswith("|") and cells[0] == label:
                line = "| " + " | ".join(["", *cells[1:]]) + " |"
            out.append(line)
        return "\n".join(out).replace(f"{label}, ", "")

    return drop


def fault_cell_under_another_heading(kind: str) -> tuple[DoclingDocument, Files, int]:
    document = native_docs.right(7)
    row = next(r for r in document.tables[0].data.grid[1:] if r[1].text != r[2].text)
    files = derive_files(document, kind, 512)
    return document, edit(files, swap_values(row[0].text, row[1].text, row[2].text)), 512


def fault_lost_row_label_in_the_second_chunk(kind: str) -> tuple[DoclingDocument, Files, int]:
    document = native_docs.right(14)
    files = derive_files(document, kind, 128)
    assert len(files[1]) >= 2, "the budget splits the table"
    label = document.tables[0].data.grid[-1][0].text  # the last row is in the last chunk
    return document, edit(files, drop_label(label), chunks=(1,), markdown=False), 128


def fault_heading_of_the_neighbour_section(kind: str) -> tuple[DoclingDocument, Files, int]:
    document = native_docs.right(23)
    files = derive_files(document, kind, 512)
    markdown, chunks = files
    assert len(chunks) == 2 and chunks[0]["headings"] != chunks[1]["headings"]
    old, new = chunks[0]["headings"], chunks[1]["headings"]
    chunks[0]["headings"] = new
    chunks[0]["embed_text"] = chunks[0]["embed_text"].replace("\n".join(old), "\n".join(new), 1)
    return document, (markdown, chunks), 512


def fault_first_data_row_turned_into_headings(kind: str) -> tuple[DoclingDocument, Files, int]:
    # the files of the document whose header IS recognized, held against the reading that has none
    return unmarked(7), derive_files(native_docs.right(7), kind, 512), 512


def fault_notice_removed_from_the_embedding_text_only(kind: str) -> tuple[DoclingDocument, Files, int]:
    document = unmarked(7)
    markdown, chunks = derive_files(document, kind, 512)
    for chunk in chunks:
        assert NOTICE in chunk["text"] and NOTICE in chunk["embed_text"]
        chunk["embed_text"] = chunk["embed_text"].replace(NOTICE_LINE, "")
    return document, (markdown, chunks), 512


def fault_dropped_sentence(kind: str) -> tuple[DoclingDocument, Files, int]:
    document = native_docs.right(18)
    sentence = next(
        i.text for i, _ in document.iterate_items() if getattr(i, "text", "").startswith("Amounts")
    )
    files = derive_files(document, kind, 512)
    assert sentence in files[0]
    return document, edit(files, lambda t: t.replace(sentence, "")), 512


def fault_embedding_above_the_budget(kind: str) -> tuple[DoclingDocument, Files, int]:
    document = native_docs.right(7)
    markdown, chunks = derive_files(document, kind, 512)
    chunks[0]["tokens"] = 513
    return document, (markdown, chunks), 512


FAULTS: dict[str, tuple[Callable[[str], tuple[DoclingDocument, Files, int]], str, set[str], int]] = {
    "cell_under_another_heading": (
        fault_cell_under_another_heading,
        "derived_tables",
        {"markdown_cell_other_heading", "chunk_cell_other_heading"},
        7,
    ),
    "lost_row_label_in_the_second_chunk": (
        fault_lost_row_label_in_the_second_chunk, "derived_tables", {"chunk_cell_missing"}, 14,
    ),
    "heading_of_the_neighbour_section": (
        fault_heading_of_the_neighbour_section, "derived_headings", {"headings_differ"}, 23,
    ),
    "first_data_row_turned_into_headings": (
        fault_first_data_row_turned_into_headings, "derived_unknown_header", {"first_row_as_headings"}, 7,
    ),
    "notice_removed_from_the_embedding_text_only": (
        fault_notice_removed_from_the_embedding_text_only,
        "derived_unknown_header",
        {"notice_missing_embedding"},
        7,
    ),
    "dropped_sentence": (
        fault_dropped_sentence, "derived_coverage", {"text_not_in_markdown", "text_not_in_chunk"}, 18,
    ),
    "embedding_above_the_budget": (
        fault_embedding_above_the_budget, "derived_coverage", {"embedding_over_budget"}, 7,
    ),
}  # fmt: skip


def stray_finding() -> list[Measurement]:
    """A finding of another check at a place that no chunk covers (a corner of page 7)."""
    return [Measurement("table_header", 1, "uncertain", (Item("header_is_data", 7, (1.0, 1.0, 9.0, 9.0)),))]


def fault_finding_without_chunk(kind: str) -> tuple[DoclingDocument, Files, int]:
    document = native_docs.right(7)
    return document, derive_files(document, kind, 512), 512


FAULT_CASES = [
    *[pytest.param(name, kind, id=f"{name}-{kind}") for name in FAULTS for kind in KINDS],
    *[pytest.param("finding_without_chunk", kind, id=f"finding_without_chunk-{kind}") for kind in KINDS],
]


@pytest.mark.parametrize(("name", "kind"), FAULT_CASES)
def test_each_fault_is_an_item_of_its_check_with_its_place(name: str, kind: str) -> None:
    if name == "finding_without_chunk":
        document, files, budget = fault_finding_without_chunk(kind)
        check, wanted, page = "derived_doubt", {"finding_not_on_chunk"}, 7
        found = measure(document, files, budget, stray_finding())
    else:
        make, check, wanted, page = FAULTS[name]
        document, files, budget = make(kind)
        found = measure(document, files, budget)
    items = found[check].items
    assert found[check].status == "uncertain"
    assert {i.reason for i in items} & wanted, reasons(found)
    for item in items:
        assert item.page == page and item.box is not None, item
    # the other checks name no other page
    assert {i.page for m in found.values() for i in m.items if i.page is not None} == {page}


def test_a_finding_on_a_chunk_and_a_finding_of_the_whole_page_are_kept() -> None:
    document = native_docs.right(7)
    files = derive_files(document, "markdown", 512)
    on_table = document.tables[0].prov[0].bbox
    box = (on_table.l + 5, on_table.t + 2, on_table.l + 50, on_table.t + 10)
    findings = [
        Measurement("table_header", 1, "uncertain", (Item("on_chunk", 7, box), Item("whole_page", 7))),
        Measurement("label_value", 1, "uncertain", (Item("whole_document"),)),
        Measurement("text_agreement", 1, "pass"),
    ]
    assert measure(document, files, 512, findings)["derived_doubt"].status == "pass"


def test_a_finding_is_judged_in_the_coordinates_of_the_original() -> None:
    from kh_convert.evidence.source import Source

    source = Source(layout_truth.PDF.read_bytes())
    try:
        document = native_docs.right(7)
        files = derive_files(document, "markdown", 512)
        found = derived.check(source, document, derived.Derived(files[0], files[1], 512), stray_finding())
        assert [i.reason for i in found[4].items] == ["finding_not_on_chunk"]
    finally:
        source.close()


def test_a_budget_that_nobody_named_is_said() -> None:
    document = native_docs.right(7)
    found = measure(document, derive_files(document, "markdown", 512), None)
    assert reasons(found) == {"derived_coverage": ["budget_unknown"]}


def test_no_measurement_holds_a_word_of_the_document() -> None:
    document = native_docs.right(18)
    markdown, chunks = derive_files(document, "triplets", 128)
    stored = (markdown.replace("Amounts", "").replace("Interest", ""), chunks)
    found = measure(document, stored, 128, stray_finding())
    wire = [m.wire() for m in found.values()]
    assert sum(len(m["items"]) for m in wire) > 3
    blob = json.dumps(wire)
    words = {
        w
        for i, _ in document.iterate_items()
        for w in re.findall(r"[A-Za-z]{4,}", getattr(i, "text", "") or "")
    }
    words |= {
        w for t in document.tables for c in t.data.table_cells for w in re.findall(r"[A-Za-z]{4,}", c.text)
    }
    assert words >= {"Amounts", "Interest", "Financing"}
    assert not [w for w in words if w in blob], [w for w in words if w in blob]
    for measurement in wire:
        for item in measurement["items"]:
            assert set(item) == {"reason", "page", "box", "numbers"}


# --- the stage ----------------------------------------------------------------------------------------------


def stage_parts(document: DoclingDocument, files: Files) -> dict[str, bytes]:
    native = json.dumps(json.loads(document.model_dump_json())).encode()
    chunks = json.dumps(files[1], sort_keys=True, separators=(",", ":")).encode()
    return {
        "original": layout_truth.PDF.read_bytes(),
        "markdown": files[0].encode(),
        "chunks": gzip.compress(chunks),
        "native0": gzip.compress(native),
    }


def test_the_stage_answers_the_hashes_with_the_measurements() -> None:
    from knowledge_hub.processing.contract_v2 import EvidenceV2

    document = native_docs.right(7)
    files = derive_files(document, "markdown", 512)
    parts = stage_parts(document, files)
    manifest, out = evidence.run({"token_budget": 512}, parts, None)
    assert out == []
    chunk_bytes = json.dumps(files[1], sort_keys=True, separators=(",", ":")).encode()
    assert manifest["markdown_sha256"] == hashlib.sha256(files[0].encode()).hexdigest()
    assert manifest["chunks_sha256"] == hashlib.sha256(chunk_bytes).hexdigest()
    by_check = {m["check"]: m for m in manifest["measurements"]}
    assert {c: by_check[c]["status"] for c in evidence.MODULES["derived"]} == dict.fromkeys(
        evidence.MODULES["derived"], "pass"
    )
    assert EvidenceV2.model_validate(manifest).markdown_sha256 == manifest["markdown_sha256"]


def test_the_stage_without_the_parts_does_not_run_the_derived_checks() -> None:
    document = native_docs.right(7)
    parts = stage_parts(document, derive_files(document, "markdown", 512))
    for missing in ("markdown", "chunks"):
        manifest, _ = evidence.run({}, {k: v for k, v in parts.items() if k != missing}, None)
        assert "markdown_sha256" not in manifest and "chunks_sha256" not in manifest
        for name in evidence.MODULES["derived"]:
            m = next(m for m in manifest["measurements"] if m["check"] == name)
            assert (m["status"], m["items"][0]["reason"]) == ("not_applicable", "derived_parts_missing")


def test_the_stage_runs_the_derived_checks_for_a_word_file_too() -> None:
    document = native_docs.right(7)
    files = derive_files(document, "markdown", 512)
    parts = {**stage_parts(document, files), "original": b"PK\x03\x04 no pdf"}
    manifest, _ = evidence.run({"token_budget": 512}, parts, None)
    by_check = {m["check"]: m for m in manifest["measurements"]}
    base = [c for name, checks in evidence.MODULES.items() if name != "derived" for c in checks]
    assert {by_check[c]["status"] for c in base} == {"not_applicable"}
    assert {by_check[c]["status"] for c in evidence.MODULES["derived"]} == {"pass"}


def test_the_stage_refuses_a_chunk_file_that_is_not_one() -> None:
    from kh_convert import child

    document = native_docs.right(7)
    parts = stage_parts(document, derive_files(document, "markdown", 512))
    for bad in (b"not gzip", gzip.compress(b"{}"), gzip.compress(b"[1]"), gzip.compress(b"[")):
        with pytest.raises(child.StageFailure) as caught:
            evidence.run({}, {**parts, "chunks": bad}, None)
        assert caught.value.code == "document_invalid"
    with pytest.raises(child.StageFailure):
        evidence.run({}, {**parts, "markdown": b"\xff\xfe"}, None)


# --- key-value and form items are texts of the reading (plan 163, 3.9) -------------------------------


def graph_texts(document: DoclingDocument) -> list[str]:
    return [c.text for i in (*document.key_value_items, *document.form_items) for c in i.graph.cells]


def upstream_output(files: Files, document: DoclingDocument) -> Files:
    """The files as docling-core alone wrote them: the comment stands where the texts are."""
    texts = graph_texts(document)

    def lose(text: str) -> str:
        for cell in texts:
            text = text.replace(cell, "")
        return text

    return edit(files, lose)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("corpus", "page"), [("layout", 13), ("form", 1), ("form", 3)])
def test_right_twin_a_page_with_key_value_or_form_items_is_clean_and_counted(
    corpus: str, page: int, kind: str
) -> None:
    document = native_docs.right(page, corpus)  # type: ignore[arg-type]
    assert graph_texts(document)
    reading = derived.read(document)
    for text in graph_texts(document):
        assert any(t.text == text for t in reading.texts), text
    found = reasons(measure(document, derive_files(document, kind, 512), 512))
    assert "text_not_in_markdown" not in found.get("derived_coverage", [])
    assert "text_not_in_chunk" not in found.get("derived_coverage", [])


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("corpus", "page"), [("layout", 13), ("form", 1), ("form", 3)])
def test_wrong_twin_a_lost_key_value_text_is_a_finding_in_the_markdown_and_the_chunks(
    corpus: str, page: int, kind: str
) -> None:
    document = native_docs.right(page, corpus)  # type: ignore[arg-type]
    files = derive_files(document, kind, 512)
    found = measure(document, upstream_output(files, document), 512)["derived_coverage"]
    assert found.status == "uncertain"
    wanted = {"text_not_in_markdown", "text_not_in_chunk"}
    assert wanted <= {i.reason for i in found.items}
    assert all(i.page == page for i in found.items if i.reason in wanted)
    assert all(i.box is not None for i in found.items if i.reason in wanted)


def test_wrong_twin_one_lost_value_is_one_finding_of_its_place_only() -> None:
    document = native_docs.right(1, "form")
    value = next(c.text for c in document.key_value_items[0].graph.cells if c.label == "value")
    files = derive_files(document, "markdown", 512)
    lost = edit(files, lambda t: t.replace(value, ""))
    found = measure(document, lost, 512)["derived_coverage"]
    assert sorted(i.reason for i in found.items) == ["text_not_in_chunk", "text_not_in_markdown"]
