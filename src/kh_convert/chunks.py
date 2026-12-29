"""HybridChunker over the baked bge-m3 tokenizer, and the mapping of a chunk to contract v1 (plan 111, 3.7).

docling_core and transformers are imported only inside functions, so this module imports without them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from kh_convert import table_chunks, tables
from kh_convert.tables import View

TOKENIZER = "BAAI/bge-m3"
MAX_BOXES = 20


def tokenizer_dir(artifacts_path: str | Path) -> Path:
    """The folder of the baked tokenizer, by docling-core's artifacts convention."""
    from docling_core.transforms.chunker.tokenizer.huggingface import get_tokenizer_folder

    return Path(artifacts_path) / get_tokenizer_folder(TOKENIZER)


def make_chunker(artifacts_path: str | Path, max_tokens: int, views: dict[str, View] | None = None) -> Any:
    """The chunker of plan 154. It loads its tokenizer from the image only, never from the network."""
    from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer

    folder = tokenizer_dir(artifacts_path)
    if not folder.is_dir():
        raise FileNotFoundError(f"tokenizer folder missing: {folder}")
    # A Path (not a repo id) makes docling-core load exactly this folder.
    tokenizer = HuggingFaceTokenizer.from_pretrained(folder, max_tokens=max_tokens, local_files_only=True)
    return table_chunks.make_chunker(tokenizer, views or {})


def _label(item: Any) -> str:
    label = getattr(item, "label", None)
    return str(getattr(label, "value", label) or "")


def map_chunk(chunk: Any, embed_text: str) -> dict[str, Any]:
    """Contract v1 fields of one chunk: headings, pages and boxes from provenance, the first table."""
    meta = getattr(chunk, "meta", None)
    headings = [tables.escape_tags(str(h)) for h in (getattr(meta, "headings", None) or [])]
    pages: list[int] = []
    boxes: list[list[float]] = []
    table: str | None = None
    for item in getattr(meta, "doc_items", None) or []:
        if table is None and _label(item) == "table":
            table = str(item.self_ref)
        for prov in getattr(item, "prov", None) or []:
            page = int(prov.page_no)
            pages.append(page)
            if len(boxes) < MAX_BOXES:
                bbox = prov.bbox
                boxes.append([page, float(bbox.l), float(bbox.t), float(bbox.r), float(bbox.b)])
    return {
        "text": tables.escape_tags(str(chunk.text)),
        "embed_text": tables.escape_tags(embed_text),
        "headings": headings,
        "page_from": min(pages) if pages else None,
        "page_to": max(pages) if pages else None,
        "table": table,
        "boxes": boxes,
    }


def chunk_document(
    document: Any, artifacts_path: str | Path, max_tokens: int, views: dict[str, View] | None = None
) -> list[dict[str, Any]]:
    chunker = make_chunker(artifacts_path, max_tokens, views)
    out = []
    for chunk in chunker.chunk(dl_doc=document):
        mapped = map_chunk(chunk, chunker.contextualize(chunk))
        if mapped["table"] is not None:
            mapped["table_uncertain"] = table_chunks.uncertain(chunk, views or {})
        out.append(mapped)
    return out
