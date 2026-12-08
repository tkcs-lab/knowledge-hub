"""Converter contract v1: the answers of the converter, validated before the hub trusts them (plan 3.7)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_CHUNKS = 5000
MAX_CHUNK_TEXT = 20000
MAX_MARKDOWN = 16 * 1024 * 1024
MAX_DOCUMENT_B64 = 32 * 1024 * 1024
MAX_ERRORS = 50
MAX_BOXES = 20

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


class ConvertError(_Strict):
    category: ErrorCategory
    message: str = Field(max_length=500)


class ConvertPages(_Strict):
    count: int = Field(ge=0)
    without_text: list[int]
    ocr: list[int]


class ConvertStats(_Strict):
    chars: int = Field(ge=0)
    tables: int = Field(ge=0)
    pictures: int = Field(ge=0)
    table_errors: int = Field(ge=0)
    seconds: float = Field(ge=0)
    peak_rss_bytes: int = Field(ge=0)


class ConvertChunk(_Strict):
    text: str = Field(max_length=MAX_CHUNK_TEXT)
    embed_text: str = Field(max_length=MAX_CHUNK_TEXT)
    headings: list[str]
    page_from: int | None
    page_to: int | None
    table: str | None
    boxes: list[tuple[float, float, float, float, float]] = Field(max_length=MAX_BOXES)


class ConvertResponse(_Strict):
    contract: Literal[1]
    status: Literal["success", "partial_success", "failure"]
    errors: list[ConvertError] = Field(max_length=MAX_ERRORS)
    pages: ConvertPages
    stats: ConvertStats
    markdown: str = Field(max_length=MAX_MARKDOWN)
    document_gz_b64: str = Field(max_length=MAX_DOCUMENT_B64)
    chunks: list[ConvertChunk] = Field(max_length=MAX_CHUNKS)
