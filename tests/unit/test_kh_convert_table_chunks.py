"""The row chunker, continuation detection and Markdown export on small Docling documents (plan 154)."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("docling_core.transforms.chunker")
pytestmark = pytest.mark.unit

from docling_core.transforms.chunker.tokenizer.base import BaseTokenizer  # noqa: E402
from docling_core.types.doc import (  # noqa: E402
    BoundingBox,
    DoclingDocument,
    ProvenanceItem,
    TableCell,
    TableData,
)

from kh_convert import table_chunks, tables  # noqa: E402


class Words(BaseTokenizer):
    max_tokens: int = 128

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def get_max_tokens(self) -> int:
        return self.max_tokens

    def get_tokenizer(self) -> Any:
        return None


def table(rows: list[list[str]], page: int = 1, left: float = 10) -> TableData:
    cells = [
        TableCell(
            text=text,
            start_row_offset_idx=r,
            end_row_offset_idx=r + 1,
            start_col_offset_idx=c,
            end_col_offset_idx=c + 1,
            column_header=r == 0,
        )
        for r, row in enumerate(rows)
        for c, text in enumerate(row)
    ]
    return TableData(table_cells=cells, num_rows=len(rows), num_cols=len(rows[0]))


def document(*tables_: tuple[list[list[str]], int]) -> DoclingDocument:
    doc = DoclingDocument(name="t")
    for rows, page in tables_:
        doc.add_page(page_no=page, size={"width": 600, "height": 800})
        doc.add_table(
            data=table(rows),
            prov=ProvenanceItem(page_no=page, bbox=BoundingBox(l=10, t=700, r=500, b=100), charspan=(0, 0)),
        )
    return doc


def chunks(doc: DoclingDocument, max_tokens: int = 128, content_type: str = "application/pdf"):
    views = table_chunks.build_views(doc, content_type)
    chunker = table_chunks.make_chunker(Words(max_tokens=max_tokens), views)
    return views, list(chunker.chunk(dl_doc=doc))


def sheet(n: int) -> list[list[str]]:
    return [["Code", "Name", "Value"], *[[f"c{i}", f"n{i}", f"v{i}"] for i in range(n)]]


def test_rows_stay_whole_and_every_row_is_found_once() -> None:
    doc = document((sheet(60), 1))
    views, found = chunks(doc, 128)
    assert len(found) > 1 and not views["#/tables/0"].whole
    texts = [c.text for c in found]
    assert all("Code" in t for t in texts)  # the headings repeat in every piece
    for i in range(60):
        assert sum(f"c{i} " in t or f"| c{i} |" in t for t in texts) == 1


def test_markdown_export_is_unchanged_when_no_table_is_rewritten() -> None:
    doc = document((sheet(3), 1))
    views = table_chunks.build_views(doc, "application/pdf")
    assert table_chunks.export_markdown(doc, views) == doc.export_to_markdown()


def test_a_table_at_the_top_of_the_next_page_is_a_continuation() -> None:
    doc = document((sheet(3), 1), (sheet(3)[1:], 2))
    views = table_chunks.build_views(doc, "application/pdf")
    second = views["#/tables/1"]
    assert second.state == "unclear" and second.continues == 1
    assert not table_chunks.build_views(doc, "text/html")["#/tables/1"].continues


def test_the_line_fallback_budget_never_reaches_zero() -> None:
    # at 20 tokens the room minus the note is below zero: pieces stay words, not single characters
    views, found = chunks(document((sheet(6), 1)), 20)
    assert views["#/tables/0"].whole
    assert 0 < len(found) < 20
    assert all(c.text.startswith(tables.NOTE_WHOLE[:20]) for c in found)


def test_fallback_pieces_count_against_the_chunk_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tables, "MAX_PIECES", 1)
    views, found = chunks(document((sheet(6), 1)), 20)
    assert views["#/tables/0"].whole and len(found) == 1


@pytest.mark.parametrize("error", [IndexError, ValueError])
def test_a_ragged_row_takes_the_flagged_fallback(monkeypatch: pytest.MonkeyPatch, error: type) -> None:
    def ragged(*_a: Any, **_k: Any) -> list[str]:
        raise error("ragged")

    monkeypatch.setattr(tables, "pack", ragged)
    views, found = chunks(document((sheet(6), 1)), 128)
    assert views["#/tables/0"].whole and found
    assert all(c.text.startswith(tables.NOTE_WHOLE[:20]) for c in found)


def test_two_tables_never_share_a_chunk() -> None:
    views, found = chunks(document((sheet(2), 1), (sheet(2), 2)), 128)
    refs = [{str(i.self_ref) for i in c.meta.doc_items if "table" in str(i.self_ref)} for c in found]
    assert len(found) >= 2 and all(len(r) <= 1 for r in refs)
