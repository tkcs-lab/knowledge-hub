"""The Docling side of plan 154: table views of a document, its Markdown and a chunker that keeps rows whole.

docling_core is imported only inside functions. The document is read, never changed.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from kh_convert import tables
from kh_convert.tables import View

PAGED = frozenset({"application/pdf", "image/png", "image/jpeg", "image/tiff"})
EDGE = 0.03  # of the page width
ROOM = 96  # tokens a table piece keeps for itself; longer headings above it are cut
# The private methods of docling-core 2.110.0 the chunker replaces or calls; the self-test checks them.
HOOKS = (
    "_split_by_doc_items",
    "_split_using_plain_text",
    "_merge_chunks_with_matching_metadata",
    "_doc_chunk_length",
)


def _view(item: Any, header_rows: int) -> View:
    page = int(item.prov[0].page_no) if item.prov else None
    grid = item.data.grid
    if not grid or not grid[0]:
        return View(item.self_ref, page, [], [], state="empty")
    width = len(grid[0])
    first = header_rows
    headings = []
    for column in range(width):
        parts = [
            tables.escape(grid[r][column].text or "")
            for r in range(first)
            if grid[r][column].start_row_offset_idx == r
        ]
        headings.append(" - ".join(p for p in parts if p))
    detected = first > 0 and any(c.column_header for row in grid for c in row)
    if not detected:  # Docling shows the first row as headings all the same: nothing is bound as such
        headings, first = [""] * width, 0
    sections = {
        c.start_row_offset_idx - first
        for c in item.data.table_cells
        if c.start_row_offset_idx >= first and c.col_span == width > 1
    }
    rows = [[tables.escape(c.text or "") for c in row] for row in grid[first:]]
    view = View(item.self_ref, page, headings, rows, sections, first)
    if not detected:
        view.state, view.headless, view.demoted = "unclear", True, header_rows == 1
    return view


def _follows(
    above: Any, below: Any, on_page: dict[int, list[str]], tables_on: dict[int, list[str]], document: Any
) -> bool | None:
    """None unless ``below`` is the first table of the page after the one ``above`` closes as its last
    table, with the same columns and edges; then whether nothing stands between them."""
    if not above.prov or not below.prov:
        return None
    page, after = above.prov[-1].page_no, below.prov[0].page_no
    if after != page + 1 or above.data.num_cols != below.data.num_cols:
        return None
    if tables_on[page][-1] != above.self_ref or tables_on[after][0] != below.self_ref:
        return None
    a, b, room = above.prov[-1].bbox, below.prov[0].bbox, EDGE * document.pages[after].size.width
    if abs(a.l - b.l) > room or abs(a.r - b.r) > room:
        return None
    return on_page[page][-1] == above.self_ref and on_page[after][0] == below.self_ref


def build_views(document: Any, content_type: str) -> dict[str, View]:
    from docling_core.transforms.serializer.markdown import _count_header_rows
    from docling_core.types.doc import TableItem

    on_page: dict[int, list[str]] = {}
    tables_on: dict[int, list[str]] = {}
    found = []
    for item, _level in document.iterate_items():
        numbers = dict.fromkeys(p.page_no for p in getattr(item, "prov", None) or [])
        for number in numbers:
            on_page.setdefault(number, []).append(item.self_ref)
        if isinstance(item, TableItem):
            found.append(item)
            for number in numbers:
                tables_on.setdefault(number, []).append(item.self_ref)
    views: dict[str, View] = {}
    above = None
    for item in found:
        view = _view(item, _count_header_rows(item) if item.data.grid else 0)
        if content_type in PAGED and view.state == "marked":
            adjacent = None if above is None else _follows(above, item, on_page, tables_on, document)
            if adjacent is not None:
                view = tables.continued(view, views[above.self_ref], adjacent)
            elif (
                view.first_row == 1
                and len(view.rows) >= 2
                and tables.looks_like_data(view.headings, view.rows)
            ):
                view.state = "unclear"
        views[item.self_ref] = view
        above = item if view.state != "empty" else None
    return views


def _table_serializer(views: dict[str, View]) -> Any:
    from docling_core.transforms.serializer.common import create_ser_result
    from docling_core.transforms.serializer.markdown import MarkdownTableSerializer

    class Tables(MarkdownTableSerializer):
        def serialize(self, *, item: Any, doc_serializer: Any, doc: Any, **kwargs: Any) -> Any:
            done = super().serialize(item=item, doc_serializer=doc_serializer, doc=doc, **kwargs)
            view = views.get(item.self_ref)
            if view is None or view.state == "empty" or kwargs.get("_nested_in_table"):
                return done
            text = tables.rewritten(done.text, view)
            return done if text == done.text else create_ser_result(text=text, span_source=[done])

    return Tables()


def export_markdown(document: Any, views: dict[str, View]) -> str:
    """``document.export_to_markdown()`` with the tables of ``views``; the same bytes when none changes."""
    from docling_core.transforms.serializer.markdown import MarkdownDocSerializer, MarkdownParams
    from docling_core.types.doc.document import DEFAULT_CONTENT_LAYERS, DOCUMENT_TOKENS_EXPORT_LABELS

    params = MarkdownParams(labels=DOCUMENT_TOKENS_EXPORT_LABELS, layers=DEFAULT_CONTENT_LAYERS)
    return (
        MarkdownDocSerializer(doc=document, table_serializer=_table_serializer(views), params=params)
        .serialize()
        .text
    )


def _table_ref(chunk: Any) -> str | None:
    for item in chunk.meta.doc_items:
        if str(getattr(item.label, "value", item.label)) == "table":
            return str(item.self_ref)
    return None


def make_chunker(tokenizer: Any, views: dict[str, View]) -> Any:
    from docling_core.transforms.chunker.doc_chunk import DocChunk
    from docling_core.transforms.chunker.hierarchical_chunker import (
        ChunkingDocSerializer,
        ChunkingSerializerProvider,
    )
    from docling_core.transforms.chunker.hybrid_chunker import HybridChunker

    class Provider(ChunkingSerializerProvider):
        def get_serializer(self, doc: Any) -> Any:
            return ChunkingDocSerializer(doc=doc, table_serializer=_table_serializer(views))

    class RowChunker(HybridChunker):
        _rows_written: int = 0  # chunks of tables so far, for the limit of one document

        def _split_by_doc_items(self, doc_chunk: Any, doc_serializer: Any) -> list[Any]:
            view = views.get(_table_ref(doc_chunk) or "")
            found = tables.parse(doc_chunk.text) if view and view.state != "empty" else None
            if view is None or found is None:
                return super()._split_by_doc_items(doc_chunk, doc_serializer=doc_serializer)
            before, headings, rows, after = found
            if view.note:
                before = before.replace(view.note, "").strip()
            shown = replace(view, headings=headings, rows=rows, marks={})
            doc_chunk = self._with_room(doc_chunk)
            room = self.max_tokens - self._doc_chunk_length(doc_chunk).other_len
            count = self.tokenizer.count_tokens
            try:
                left = tables.MAX_PIECES - self._rows_written
                texts = tables.pack(shown, before, count, room, left)
                texts += tables.by_lines(after, count, room)
                view.split_columns = view.split_columns or shown.split_columns
            except (tables.CannotSplit, IndexError, ValueError):  # a ragged parsed row too
                view.whole = True  # by lines, each piece flagged and saying so
                rest = doc_chunk.text.replace(view.note.replace(tables.NOTE_WHOLE, "").strip(), "")
                parts = tables.by_lines(rest, count, max(room - count(view.note) - 2, 32))
                texts = [
                    f"{view.note}\n\n{p}" for p in parts[: max(tables.MAX_PIECES - self._rows_written, 1)]
                ]
            self._rows_written += len(texts)
            return [DocChunk(text=t, meta=doc_chunk.meta) for t in texts]

        def _with_room(self, doc_chunk: Any) -> Any:
            """The chunk with its longest headings cut, marked with "…", while they leave under ROOM."""
            while self.max_tokens - self._doc_chunk_length(doc_chunk).other_len < ROOM:
                headings = list(doc_chunk.meta.headings or [])
                longest = max(range(len(headings)), key=lambda i: len(headings[i]), default=None)
                if longest is None or len(headings[longest]) <= 12:
                    break
                half = headings[longest][: len(headings[longest]) // 2].rstrip("… ")
                headings[longest] = half + "…"
                meta = doc_chunk.meta.model_copy(update={"headings": headings})
                doc_chunk = DocChunk(text=doc_chunk.text, meta=meta)
            return doc_chunk

        def _split_using_plain_text(self, doc_chunk: Any, doc_serializer: Any) -> list[Any]:
            view = views.get(_table_ref(doc_chunk) or "")
            if view is not None and view.state != "empty":
                return [doc_chunk]  # cut above, within the budget
            return super()._split_using_plain_text(doc_chunk, doc_serializer=doc_serializer)

        def _merge_chunks_with_matching_metadata(self, chunks: list[Any]) -> list[Any]:
            """Merge as Docling does, with at most one table piece per chunk, its introduction beside it."""
            runs: list[list[Any]] = []
            has_table, headings = False, None
            for chunk in chunks:
                table = _table_ref(chunk) is not None
                if not runs or chunk.meta.headings != headings:
                    runs.append([])
                    has_table, headings = False, chunk.meta.headings
                elif table and has_table:
                    intro = [runs[-1].pop()] if _table_ref(runs[-1][-1]) is None else []
                    runs.append(intro)
                    has_table = False
                runs[-1].append(chunk)
                has_table = has_table or table
            merge = super()._merge_chunks_with_matching_metadata
            return [merged for run in runs for merged in merge(run)]

    return RowChunker(
        tokenizer=tokenizer, merge_peers=True, repeat_table_header=True, serializer_provider=Provider()
    )


def uncertain(chunk: Any, views: dict[str, View]) -> bool:
    """Whether a chunk holds text of a table whose headings or checkboxes are not confirmed."""
    return any(
        (view := views.get(str(item.self_ref))) is not None and view.uncertain
        for item in chunk.meta.doc_items
    )


def figures(views: dict[str, View], marks: dict[str, int]) -> dict[str, Any] | None:
    """The ``tables`` object of the contract: counts and page numbers only; None when nothing is counted."""
    unclear = [v for v in views.values() if v.uncertain]
    counts = {"unclear": len(unclear), "marks": 0, "unclear_marks": 0, "skipped": 0, "failures": 0, **marks}
    counts["not_split"] = sum(v.whole for v in views.values())
    if not views:
        return None  # no table: nothing was assessed
    return {**counts, "unclear_pages": sorted({v.page for v in unclear if v.page})}
