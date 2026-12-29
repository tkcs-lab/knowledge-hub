"""Converter contract v1: the answers of the converter, validated before the hub trusts them (plan 3.7)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, model_serializer

MAX_CHUNKS = 5000
MAX_CHUNK_TEXT = 20000
MAX_MARKDOWN = 16 * 1024 * 1024
MAX_DOCUMENT_B64 = 32 * 1024 * 1024
MAX_ERRORS = 50
MAX_BOXES = 20
MAX_ENRICHMENT_ITEMS = 200
MAX_PAGE = 100000
MAX_REPLACED_PAGES = 10000
MAX_TABLE_COUNT = 10_000_000  # no document comes near; it bounds what a converter may claim

ErrorCategory = Literal[
    "timeout", "password_protected", "corrupt", "unsupported", "too_many_pages", "page", "table", "other"
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConverterInfo(_Strict):
    contract: Literal[1]
    kh_convert: str
    docling: str
    docling_core: str
    models_digest: str
    tesseract: str
    ocr_langs: list[str]
    tokenizer: str
    picture_description: dict[str, Any] | None = None

    @model_serializer(mode="wrap")
    def _omit_unset_picture_description(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if data.get("picture_description") is None:
            data.pop("picture_description", None)  # keeps every config hash of a disabled install
        return data


class ConvertError(_Strict):
    category: ErrorCategory
    message: str = Field(max_length=500)


class ReplacedPage(_Strict):
    page: int = Field(ge=1, le=MAX_PAGE)
    chars_before: int = Field(ge=0)
    chars_after: int = Field(ge=0)


class ConvertPages(_Strict):
    count: int = Field(ge=0)
    without_text: list[int]
    ocr: list[int]
    # an old converter omits it
    ocr_replaced: list[ReplacedPage] = Field(default=[], max_length=MAX_REPLACED_PAGES)


class ConvertStats(_Strict):
    chars: int = Field(ge=0)
    tables: int = Field(ge=0)
    pictures: int = Field(ge=0)
    table_errors: int = Field(ge=0)
    seconds: float = Field(ge=0)
    peak_rss_bytes: int = Field(ge=0)
    document_replacement_chars: int | None = Field(default=None, ge=0)
    document_private_use_chars: int | None = Field(default=None, ge=0)


class TextRepair(_Strict):
    """The characters the converter repaired in the text layer (plan 144); counts and page numbers only."""

    symbols: int = Field(default=0, ge=0)
    hyphens: int = Field(default=0, ge=0)
    soft_hyphens: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)
    failures: int = Field(default=0, ge=0)
    pages: list[Annotated[int, Field(ge=1, le=MAX_PAGE)]] = Field(default=[], max_length=MAX_REPLACED_PAGES)


class TableFigures(_Strict):
    """What the converter found in the tables (plan 154); counts and page numbers only."""

    unclear: int = Field(default=0, ge=0, le=MAX_TABLE_COUNT)
    marks: int = Field(default=0, ge=0, le=MAX_TABLE_COUNT)
    unclear_marks: int = Field(default=0, ge=0, le=MAX_TABLE_COUNT)
    skipped: int = Field(default=0, ge=0, le=MAX_TABLE_COUNT)
    failures: int = Field(default=0, ge=0, le=MAX_TABLE_COUNT)
    not_split: int = Field(default=0, ge=0, le=MAX_TABLE_COUNT)
    unclear_pages: list[Annotated[int, Field(ge=1, le=MAX_PAGE)]] = Field(
        default=[], max_length=MAX_REPLACED_PAGES
    )


class ConvertChunk(_Strict):
    text: str = Field(max_length=MAX_CHUNK_TEXT)
    embed_text: str = Field(max_length=MAX_CHUNK_TEXT)
    headings: list[str]
    page_from: int | None
    page_to: int | None
    table: str | None
    boxes: list[tuple[float, float, float, float, float]] = Field(max_length=MAX_BOXES)
    ai: bool = False
    table_uncertain: bool | None = None  # of a table chunk; None: not assessed


class EnrichmentItem(_Strict):
    ref: str = Field(max_length=200)
    image_sha256: str | None = Field(default=None, max_length=64)
    page: int | None = None
    outcome: str = Field(max_length=40)
    seconds: float = Field(default=0, ge=0)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)


class Enrichment(_Strict):
    status: Literal["none", "complete", "limited", "failed"]
    pictures: int = Field(ge=0)
    described: int = Field(ge=0)
    skipped: int = Field(ge=0)
    failed: int = Field(ge=0)
    model: str | None = Field(default=None, max_length=200)
    model_revision: str = Field(default="", max_length=200)
    prompt_sha256: str = Field(default="", max_length=64)
    items: list[EnrichmentItem] = Field(max_length=MAX_ENRICHMENT_ITEMS)


class ConvertResponse(_Strict):
    contract: Literal[1]
    status: Literal["success", "partial_success", "failure"]
    errors: list[ConvertError] = Field(max_length=MAX_ERRORS)
    pages: ConvertPages
    stats: ConvertStats
    markdown: str = Field(max_length=MAX_MARKDOWN)
    document_gz_b64: str = Field(max_length=MAX_DOCUMENT_B64)
    chunks: list[ConvertChunk] = Field(max_length=MAX_CHUNKS)
    enrichment: Enrichment | None = None
    text_repair: TextRepair | None = None
    tables: TableFigures | None = None
