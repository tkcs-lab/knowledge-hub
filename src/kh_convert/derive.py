"""The derivation stage of contract v2: a native Docling document in, Markdown and chunks out (plan 163).

``run`` reads the native document through the bounded gunzip and ``DoclingDocument``, refuses image
addresses that are not ``data:`` URIs, serializes it with docling-core's own serializers and chunks it with
``HybridChunker`` over the tokenizer of the profile. It imports no recognizer: nothing of ``docling`` is
loaded, only ``docling_core`` and the tokenizer files of the image (``test_kh_convert_derive.py`` proves it
in a subprocess).

What the stage adds to upstream, each part small and public:

- ``KhChunkingSerializerProvider`` hands the chunker a ``ChunkingDocSerializer`` with the table serializer
  and the Markdown parameters of the profile. No private method of the chunker is used.
- Text that a model wrote (descriptions, classifications and chart tables of pictures) always carries the
  marker of ``describe.py``; what the document claims about a marker is removed first.
- A table without a recognized heading row gets an empty heading row (its first data row is never a heading),
  the fixed notice ``NOTICE`` and, in each chunk that names it, the chunk field ``header_unknown``. The
  notice adds words of Knowledge Hub and moves or changes no value. Chunks whose part of the table lacks it
  get it put before them, and the chunker works with the budget less the notice so that this still fits.
- The labels and values of a key-value or form item are written (docling-core writes a comment for them):
  one line per label, its linked cells next to it, each cell text as the document holds it with its white
  space collapsed, in the reading order of the graph. An item with no cell text keeps the comment.
- Every text goes through ``normalize`` and the token count of a chunk is that of its stored
  ``embed_text``, taken with the tokenizer of the profile; a chunk above the budget is split by semchunk
  (what upstream uses for plain text) and one that still does not fit fails the stage with ``token_budget``.

Any change of the Markdown or of the chunk file this module writes raises
`profiles.resolve.DERIVE_VERSION` in the same commit (plan 163, 3.18).

Chunk boxes are written as the provenance holds them (``[page, l, t, r, b]``, origin as stored), like v1.
Equal input gives equal bytes: nothing here reads a clock, a random source or the order of a set.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import warnings
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from docling_core.transforms.chunker.doc_chunk import DocChunk
from docling_core.transforms.chunker.hierarchical_chunker import (
    ChunkingDocSerializer,
    ChunkingSerializerProvider,
    TripletTableSerializer,
)
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.serializer.base import (
    BaseDocSerializer,
    BaseTableSerializer,
    SerializationResult,
)
from docling_core.transforms.serializer.common import create_ser_result
from docling_core.transforms.serializer.markdown import (
    MARKDOWN_SEPARATOR_ROW_RE,
    MarkdownAnnotationSerializer,
    MarkdownDocSerializer,
    MarkdownFormSerializer,
    MarkdownKeyValueSerializer,
    MarkdownMetaSerializer,
    MarkdownParams,
    MarkdownPictureSerializer,
    MarkdownTableSerializer,
)
from docling_core.types.doc import DoclingDocument, TableCell, TableData, TableItem
from docling_core.types.doc.base import ImageRefMode
from docling_core.types.doc.document import DocItem, PictureItem, PictureTabularChartData
from docling_core.types.doc.items.key_value import GraphCell, GraphData, GraphLinkLabel

from kh_convert import describe, frames
from kh_convert.child import StageFailure
from kh_convert.frames import Part
from kh_convert.normalize import normalize_extracted
from kh_convert.stages import StageSettings

NOTICE = "(table without recognized column headings)"
NOTICE_LINE = NOTICE + "\n"
MAX_BOXES = 20
NATIVE_RAW_BYTES = 512 * 1024 * 1024  # 3.5: the output cap for a native document
PLACEHOLDER = "[image]"
MODEL_TOKENIZERS = {"bge-m3": "BAAI/bge-m3"}  # the same table as profiles.resolve.TOKENIZERS

_TAG_OPEN = re.compile(r"<(?=/?[A-Za-z!])")
_AFTER_SENTENCE = re.compile(r"(?<=\. )")
_SPLIT_ROUNDS = 8


# --- text hygiene ------------------------------------------------------------------------------------------


def clean(text: str) -> str:
    """The text as the hub stores it: tag openers written as ``&lt;`` (or the hub would strip them with all
    that follows), then ``normalize_extracted`` until nothing changes: ``normalize(clean(x)) == clean(x)``."""
    text = _TAG_OPEN.sub("&lt;", text)
    for _ in range(8):
        again = normalize_extracted(text)
        if again == text:
            return text
        text = again
    return text


def mark_model_text(text: str) -> str:
    """Text that a model wrote, between the markers of ``describe.py``; empty stays empty.

    Each line goes through ``clean_answer``, which removes what the document claims about markers, tags and
    links and turns brackets into parentheses, so no text of a document can fake or close a marker.
    """
    lines = [line for line in (describe.clean_answer(raw) for raw in text.splitlines()) if line]
    if not lines:
        return ""
    body = "\n".join(lines)
    return f"{describe.MARKER} {body} {describe.END_MARKER}"


# --- the serializers ---------------------------------------------------------------------------------------


def has_unknown_header(item: Any) -> bool:
    """Whether a table has cells but no recognized heading row (the same rule as docling-core's Markdown)."""
    data = item.data
    return bool(data.num_rows > 0 and data.num_cols > 0 and data._count_column_header_rows() == 0)


def _with_empty_heading_row(item: TableItem) -> TableItem:
    """A copy of ``item`` with one empty heading row on top, so no data row is used as headings."""
    data = item.data
    cells = [
        cell.model_copy(
            update={
                "start_row_offset_idx": cell.start_row_offset_idx + 1,
                "end_row_offset_idx": cell.end_row_offset_idx + 1,
            }
        )
        for cell in data.table_cells
    ]
    top = [
        TableCell(
            text="",
            start_row_offset_idx=0,
            end_row_offset_idx=1,
            start_col_offset_idx=col,
            end_col_offset_idx=col + 1,
            column_header=True,
        )
        for col in range(data.num_cols)
    ]
    shifted = TableData(table_cells=[*top, *cells], num_rows=data.num_rows + 1, num_cols=data.num_cols)
    return item.model_copy(update={"data": shifted})


class HeadingAwareMarkdownTableSerializer(MarkdownTableSerializer):
    """``MarkdownTableSerializer`` with an empty heading row and the notice for a table without headings."""

    def serialize(  # type: ignore[override]
        self, *, item: TableItem, doc_serializer: BaseDocSerializer, doc: DoclingDocument, **kwargs: Any
    ) -> SerializationResult:
        if kwargs.get("_nested_in_table") or not has_unknown_header(item):
            return super().serialize(item=item, doc_serializer=doc_serializer, doc=doc, **kwargs)
        res = super().serialize(
            item=_with_empty_heading_row(item), doc_serializer=doc_serializer, doc=doc, **kwargs
        )
        lines = res.text.splitlines(True)
        sep = next(
            (i for i, line in enumerate(lines) if MARKDOWN_SEPARATOR_ROW_RE.match(line.rstrip("\n"))), None
        )
        at = max(sep - 1, 0) if sep is not None else 0
        lines.insert(at, NOTICE_LINE)
        return res.model_copy(update={"text": "".join(lines)})


class HeadingAwareTripletTableSerializer(TripletTableSerializer):
    """``TripletTableSerializer``; a table without recognized headings is written as ``row = value`` triplets
    (the first row is data) behind the notice. A split of the table falls between two triplets."""

    def serialize(  # type: ignore[override]
        self, *, item: TableItem, doc_serializer: BaseDocSerializer, doc: DoclingDocument, **kwargs: Any
    ) -> SerializationResult:
        if kwargs.get("_nested_in_table") or not has_unknown_header(item):
            return super().serialize(item=item, doc_serializer=doc_serializer, doc=doc, **kwargs)
        parts: list[SerializationResult] = []
        cap_res = doc_serializer.serialize_captions(item=item, **kwargs)
        if cap_res.text:
            parts.append(cap_res)
        if item.self_ref not in doc_serializer.get_excluded_refs(**kwargs):
            text = _headerless_triplets(item)
            if text:
                parts.append(create_ser_result(text=f"{NOTICE_LINE}{text}", span_source=item))
            ftn_res = doc_serializer.serialize_footnotes(item=item, **kwargs)
            if ftn_res.text:
                parts.append(ftn_res)
        return create_ser_result(text="\n\n".join(p.text for p in parts), span_source=parts)

    def get_header_and_body_lines(self, *, table_text: str, **kwargs: Any) -> tuple[list[str], list[str]]:
        """No heading lines; the body is the text cut after each ``". "`` and each line break, so a split
        falls between two triplets and the pieces put together are the text again."""
        lines = [p for line in table_text.splitlines(True) for p in _AFTER_SENTENCE.split(line) if p]
        return [], lines


def _headerless_triplets(item: TableItem) -> str:
    rows = [[" ".join(cell.text.split()) for cell in row] for row in item.data.grid]
    if not rows:
        return ""
    if len(rows[0]) == 1:
        return ". ".join(row[0] for row in rows if row[0])
    return ". ".join(f"{row[0]} = {value}" for row in rows for value in row[1:])


class MarkedMetaSerializer(MarkdownMetaSerializer):
    """The standard meta of an item is model-written (summary, description, classification, chart table):
    it always carries the marker. Custom meta fields (such as the text layer of a table) are not text."""

    def serialize(self, *, item: Any, doc: Any, **kwargs: Any) -> SerializationResult:  # type: ignore[override]
        meta = getattr(item, "meta", None)
        if meta is None:
            return create_ser_result(text="", span_source=item if isinstance(item, DocItem) else [])
        kwargs["allowed_meta_names"] = set(type(meta).model_fields)
        res = super().serialize(item=item, doc=doc, **kwargs)
        return create_ser_result(
            text=mark_model_text(res.text), span_source=item if isinstance(item, DocItem) else []
        )


class MarkedAnnotationSerializer(MarkdownAnnotationSerializer):
    """The annotations of an item are model-written: the marker is always added."""

    def serialize(self, *, item: Any, doc: Any, **kwargs: Any) -> SerializationResult:  # type: ignore[override]
        res = super().serialize(item=item, doc=doc, **kwargs)
        return create_ser_result(text=mark_model_text(res.text), span_source=item)


class MarkedPictureSerializer(MarkdownPictureSerializer):
    """A chart table that a model read from a picture (legacy annotation) is marked like the rest."""

    def serialize(  # type: ignore[override]
        self, *, item: PictureItem, doc_serializer: BaseDocSerializer, doc: DoclingDocument, **kwargs: Any
    ) -> SerializationResult:
        res = super().serialize(
            item=item, doc_serializer=doc_serializer, doc=doc, **{**kwargs, "enable_chart_tables": False}
        )
        charts = [a for a in item.get_annotations() if isinstance(a, PictureTabularChartData)]
        if not charts or not kwargs.get("enable_chart_tables", True):
            return res
        temp = DoclingDocument(name="chart")
        table = temp.add_table(data=charts[0].chart_data).export_to_markdown(temp)
        chart = mark_model_text(table)
        if not chart:
            return res
        text = "\n\n".join(t for t in (res.text, chart) if t)
        return create_ser_result(
            text=text, span_source=[res, create_ser_result(text=chart, span_source=item)]
        )


_LINKED = (GraphLinkLabel.TO_VALUE, GraphLinkLabel.TO_CHILD)


def graph_lines(graph: GraphData) -> list[str]:
    """The cell texts of a key-value or form graph, one line per label: the cell, then the cells it links to
    (its value, its children) in the order of the links; a cell that another cell links to stands with that
    cell; cells in the order of the graph otherwise. Nothing is added but the space between two texts."""
    by_id = {cell.cell_id: cell for cell in graph.cells}
    if len(by_id) != len(graph.cells):  # ids that repeat cannot carry links: one line per cell, in order
        return [t for t in (" ".join(c.text.split()) for c in graph.cells) if t]
    owners: dict[int, int] = {}  # a cell that another cell links to -> the first cell that does
    children: dict[int, list[int]] = {}
    for link in graph.links:
        if link.label in _LINKED and link.source_cell_id != link.target_cell_id:
            if link.target_cell_id not in owners:
                owners[link.target_cell_id] = link.source_cell_id
                children.setdefault(link.source_cell_id, []).append(link.target_cell_id)
    lines: list[str] = []
    done: set[int] = set()

    def walk(cell: GraphCell, out: list[GraphCell]) -> None:
        done.add(cell.cell_id)
        out.append(cell)
        for target in children.get(cell.cell_id, []):
            if target not in done and target in by_id:
                walk(by_id[target], out)

    for first in (True, False):  # cells in a link cycle (no root) come last, each with what it links to
        for cell in graph.cells:
            if cell.cell_id in done or (first and cell.cell_id in owners and owners[cell.cell_id] in by_id):
                continue
            group: list[GraphCell] = []
            walk(cell, group)
            if line := " ".join(t for t in (" ".join(c.text.split()) for c in group) if t):
                lines.append(line)
    return lines


def _graph_result(item: Any, doc_serializer: BaseDocSerializer, **kwargs: Any) -> SerializationResult | None:
    if item.self_ref in doc_serializer.get_excluded_refs(**kwargs):
        return create_ser_result()
    lines = graph_lines(item.graph)
    return create_ser_result(text="\n\n".join(lines), span_source=item) if lines else None


class KhKeyValueSerializer(MarkdownKeyValueSerializer):
    """The labels and values of a key-value item as text; an item without any keeps docling-core's comment."""

    def serialize(  # type: ignore[override]
        self, *, item: Any, doc_serializer: BaseDocSerializer, doc: DoclingDocument, **kwargs: Any
    ) -> SerializationResult:
        res = _graph_result(item, doc_serializer, **kwargs)
        if res is None:
            return super().serialize(item=item, doc_serializer=doc_serializer, doc=doc, **kwargs)
        return res


class KhFormSerializer(MarkdownFormSerializer):
    """The labels and values of a form item as text; an item without any keeps docling-core's comment."""

    def serialize(  # type: ignore[override]
        self, *, item: Any, doc_serializer: BaseDocSerializer, doc: DoclingDocument, **kwargs: Any
    ) -> SerializationResult:
        res = _graph_result(item, doc_serializer, **kwargs)
        if res is None:
            return super().serialize(item=item, doc_serializer=doc_serializer, doc=doc, **kwargs)
        return res


def markdown_params(compact_tables: bool, placeholder: str) -> MarkdownParams:
    return MarkdownParams(
        image_mode=ImageRefMode.PLACEHOLDER,
        image_placeholder=placeholder,
        escape_underscores=False,
        escape_html=False,
        compact_tables=compact_tables,
    )


def table_serializer(kind: str) -> BaseTableSerializer:
    return (
        HeadingAwareTripletTableSerializer() if kind == "triplets" else HeadingAwareMarkdownTableSerializer()
    )


def _serializer_parts() -> dict[str, Any]:
    return {
        "picture_serializer": MarkedPictureSerializer(),
        "meta_serializer": MarkedMetaSerializer(),
        "annotation_serializer": MarkedAnnotationSerializer(),
        "key_value_serializer": KhKeyValueSerializer(),
        "form_serializer": KhFormSerializer(),
    }


class KhChunkingSerializerProvider(ChunkingSerializerProvider):
    """``ChunkingDocSerializer(doc, table_serializer)`` with the table form and the Markdown parameters of
    the profile, and the marked model text."""

    def __init__(self, table: str = "markdown", compact_tables: bool = False) -> None:
        self.table = table
        self.compact_tables = compact_tables

    def get_serializer(self, doc: DoclingDocument) -> BaseDocSerializer:
        return ChunkingDocSerializer(
            doc=doc,
            table_serializer=table_serializer(self.table),
            params=markdown_params(self.compact_tables, ""),
            **_serializer_parts(),
        )


def serialize_markdown(document: DoclingDocument, compact_tables: bool = False) -> str:
    """The Markdown of the whole document: Markdown tables, ``[image]`` for a picture."""
    serializer = MarkdownDocSerializer(
        doc=document,
        table_serializer=HeadingAwareMarkdownTableSerializer(),
        params=markdown_params(compact_tables, PLACEHOLDER),
        **_serializer_parts(),
    )
    return clean(serializer.serialize().text)


# --- the document ------------------------------------------------------------------------------------------


def _refuse_foreign_images(value: Any) -> None:
    """Every ``image`` of the document (pages, pictures, tables) must be a ``data:`` URI."""
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            image = node.get("image")
            if isinstance(image, dict):
                uri = image.get("uri")
                if uri is not None and not (isinstance(uri, str) and uri.startswith("data:")):
                    raise StageFailure("document_invalid")
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)


def read_native(data: bytes) -> DoclingDocument:
    """The native document of a gzip part."""
    try:
        raw = frames.gunzip(data, NATIVE_RAW_BYTES)
        value = json.loads(raw)
        del raw
        _refuse_foreign_images(value)
        return DoclingDocument.model_validate(value)
    except StageFailure:
        raise
    except (frames.FrameError, ValueError, RecursionError) as exc:
        raise StageFailure("document_invalid") from exc


def unknown_header_tables(document: DoclingDocument) -> frozenset[str]:
    return frozenset(t.self_ref for t in document.tables if has_unknown_header(t))


# --- chunks ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Derived:
    markdown: str
    chunks: list[dict[str, Any]]


def _label(item: Any) -> str:
    label = getattr(item, "label", None)
    return str(getattr(label, "value", label) or "")


def _places(items: list[Any]) -> tuple[int | None, int | None, list[list[float]]]:
    pages: list[int] = []
    boxes: list[list[float]] = []
    for item in items:
        for prov in getattr(item, "prov", None) or []:
            page = int(prov.page_no)
            pages.append(page)
            if len(boxes) < MAX_BOXES:
                box = prov.bbox
                boxes.append([page, float(box.l), float(box.t), float(box.r), float(box.b)])
    return (min(pages), max(pages), boxes) if pages else (None, None, boxes)


class _Counter:
    """Token counts of one tokenizer: docling-core's ``HuggingFaceTokenizer`` around a transformers one."""

    def __init__(self, hf_tokenizer: Any, max_tokens: int) -> None:
        from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer

        self.tokenizer = HuggingFaceTokenizer(tokenizer=hf_tokenizer, max_tokens=max(max_tokens, 1))

    def __call__(self, text: str) -> int:
        return int(self.tokenizer.count_tokens(text=text))


def _semchunk(text: str, size: int, count: Any) -> list[str]:
    import semchunk

    return list(semchunk.chunkerify(count, chunk_size=size)(text))


def derive_chunks(
    document: DoclingDocument, options: Any, hf_tokenizer: Any, budget: int
) -> Iterator[dict[str, Any]]:
    """The chunks of ``document`` (see the module text); ``options`` is a ``DerivationOptions``."""
    unknown = unknown_header_tables(document)
    full = _Counter(hf_tokenizer, budget)
    notice_tokens = full(NOTICE_LINE) if unknown else 0
    inner = budget - notice_tokens
    if inner <= 0:
        raise StageFailure("token_budget")
    kind = options.serializer.table
    chunker = HybridChunker(
        tokenizer=_Counter(hf_tokenizer, inner).tokenizer,
        merge_peers=options.chunker.merge_peers,
        repeat_table_header=options.chunker.repeat_table_header,
        omit_header_on_overflow=kind == "triplets",
        serializer_provider=KhChunkingSerializerProvider(kind, options.serializer.params.compact_tables),
    )

    def render(meta: Any, raw: str, needs_notice: bool) -> tuple[str, str, int]:
        if needs_notice and NOTICE not in raw:
            raw = NOTICE_LINE + raw
        text = clean(raw)
        embed = clean(chunker.contextualize(chunk=DocChunk(text=raw, meta=meta)))
        return text, embed, full(embed)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for chunk in chunker.chunk(dl_doc=document):
            items = list(chunk.meta.doc_items)
            tables = [i.self_ref for i in items if _label(i) == "table"]
            needs_notice = any(ref in unknown for ref in tables)
            page_from, page_to, boxes = _places(items)
            headings = [clean(str(h)) for h in (chunk.meta.headings or [])]
            for raw in _fit(chunk, needs_notice, render, full, budget, notice_tokens):
                text, embed, tokens = render(chunk.meta, raw, needs_notice)
                if not text.strip():
                    continue
                out: dict[str, Any] = {
                    "text": text,
                    "embed_text": embed,
                    "headings": headings,
                    "page_from": page_from,
                    "page_to": page_to,
                    "table": tables[0] if tables else None,
                    "boxes": boxes,
                    "tokens": max(tokens, 1),
                }
                if describe.MARKER in text:
                    out["ai"] = True
                if needs_notice:
                    out["header_unknown"] = True
                yield out


def _fit(
    chunk: Any, needs_notice: bool, render: Any, full: _Counter, budget: int, notice_tokens: int
) -> list[str]:
    """The raw texts of ``chunk``: itself when its embed text fits the full budget, else split by semchunk."""
    raw = str(chunk.text)
    text, embed, tokens = render(chunk.meta, raw, needs_notice)
    if tokens <= budget:
        return [raw]
    overhead = max(tokens - full(text), 0)
    size = budget - overhead - (notice_tokens if needs_notice else 0)
    for _ in range(_SPLIT_ROUNDS):
        if size <= 0:
            break
        pieces = [p for p in _semchunk(raw, size, full) if p.strip()]
        worst = max((render(chunk.meta, p, needs_notice)[2] for p in pieces), default=0)
        if worst <= budget:
            return pieces
        size -= worst - budget
    raise StageFailure("token_budget")


def derive_document(document: DoclingDocument, options: Any, hf_tokenizer: Any, budget: int) -> Derived:
    """Markdown and chunks of a native document: the stage without its parts and tokenizer files."""
    chunks = list(derive_chunks(document, options, hf_tokenizer, budget))
    return Derived(serialize_markdown(document, options.serializer.params.compact_tables), chunks)


# --- the stage ---------------------------------------------------------------------------------------------


def load_tokenizer(artifacts_path: str, tokenizer_id: str) -> Any:
    """The baked tokenizer of the image (never from the network): a transformers tokenizer."""
    from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer

    from kh_convert import chunks as baked

    repo = MODEL_TOKENIZERS.get(tokenizer_id)
    if repo is None or repo != baked.TOKENIZER:
        raise StageFailure("profile_invalid")
    folder = baked.tokenizer_dir(artifacts_path)
    if not folder.is_dir():
        raise StageFailure("internal")
    return HuggingFaceTokenizer.from_pretrained(folder, max_tokens=1, local_files_only=True).tokenizer


def derivation_of(manifest: Mapping[str, Any]) -> Any:
    """The ``DerivationOptions`` of the request: the manifest's own ``derivation`` map when it has one, else
    that of the named profile, looked up in the manifest's ``profiles`` map (the administrator's profiles of
    ``kh.yaml``, which the hub sends for a profile defined there) and the built-in presets."""
    from kh_convert.profiles import resolve
    from kh_convert.profiles.model import ProfileError

    try:
        own = manifest.get("derivation")
        if isinstance(own, Mapping):
            return resolve.DerivationOptions.model_validate(dict(own))
        name = manifest.get("profile")
        if not isinstance(name, str):
            raise StageFailure("profile_invalid")
        book = manifest.get("profiles")
        if book is not None and not isinstance(book, dict):
            raise StageFailure("profile_invalid")
        return resolve.derivation_options(name, book)
    except (ProfileError, ValueError) as exc:
        raise StageFailure("profile_invalid") from exc


def run(
    manifest: dict[str, Any], parts: Mapping[str, bytes], settings: StageSettings
) -> tuple[dict[str, Any], list[Part]]:
    """``POST /v2/derive``: part ``native`` (gzip) in; ``markdown`` and ``chunks`` (gzip) out."""
    options = derivation_of(manifest)
    budget = manifest.get("token_budget", options.chunker.max_tokens)
    if not isinstance(budget, int) or isinstance(budget, bool) or budget < 1:
        raise StageFailure("profile_invalid")
    document = read_native(parts["native"])
    hf_tokenizer = load_tokenizer(settings.artifacts_path, options.tokenizer.id)
    result = derive_document(document, options, hf_tokenizer, budget)
    markdown = result.markdown.encode("utf-8")
    chunks = json.dumps(result.chunks, sort_keys=True, separators=(",", ":")).encode("utf-8")
    answer = {
        "markdown_sha256": hashlib.sha256(markdown).hexdigest(),
        "chunks_sha256": hashlib.sha256(chunks).hexdigest(),
        "chunk_count": len(result.chunks),
        "tokenizer": MODEL_TOKENIZERS[options.tokenizer.id],
        "token_budget": budget,
    }
    return answer, [Part("markdown", markdown), Part("chunks", gzip.compress(chunks, mtime=0))]
