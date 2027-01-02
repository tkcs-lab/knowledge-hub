"""Stage contract v2: the answers of the converter, validated before the hub trusts them (plan 3.5).

Every model refuses unknown keys, bounds its lists and texts and takes only finite numbers. An error is
one of the fixed codes of ``ERROR_CODES``, never a text from the converter. A chunk is refused when
``normalize(text) != text`` (so the converter's token counts are the counts of the stored ``embed_text``)
or when its token count is above the budget.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from knowledge_hub.processing.normalize import normalize_extracted

MAX_CHUNKS = 5000
MAX_CHUNK_TEXT = 20000
MAX_HEADINGS = 32
MAX_HEADING = 500
MAX_BOXES = 20
MAX_PAGE = 100000
MAX_PAGES = 10000
MAX_DIAGNOSTICS = 1000
MAX_MEASUREMENTS = 64
MAX_ITEMS = 2000
MAX_NUMBERS = 20
MAX_MAP = 256
MAX_FACT_PAGES = 2000
MAX_FACTS = 10
MAX_PROBLEMS = 200

Hex64 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Short = Annotated[str, Field(min_length=1, max_length=200)]
Code = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Page = Annotated[int, Field(ge=1, le=MAX_PAGE)]
Count = Annotated[int, Field(ge=0, le=2**40)]
Version = Annotated[str, Field(max_length=100)]

# the closed set of error codes: the converter's, the frames' and the client's own
ERROR_CODES = frozenset(
    {
        "bad_request",
        "unauthorized",
        "not_found",
        "unknown_job",
        "job_gone",
        "lease_expired",
        "stage_unavailable",
        "profile_invalid",
        "original_too_large",
        "page_cap",
        "password_protected",
        "corrupt",
        "unsupported",
        "timeout_total",
        "internal",
        "frame_length",
        "frame_manifest",
        "frame_parts",
        "frame_size",
        "frame_hash",
        "frame_trailing",
        "gzip_invalid",
        "gzip_too_large",
        "hash_mismatch",
        "bad_answer",
        "chunk_not_normalized",
        "token_budget",
        "too_large",
        "redirect",
        "rejected",
        # the fixed codes of a converter stage child (kh_convert/child.py)
        "recognition_failed",
        "document_password",
        "document_invalid",
        "page_inference_error",
        "page_truncated",
        "page_repetition",
        "timeout",
        "memory",
        "configuration_changed",
    }
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class ErrorV2(_Strict):
    """The body of an error answer: a code of ``ERROR_CODES`` and nothing else."""

    code: Code

    def known(self) -> str:
        return self.code if self.code in ERROR_CODES else "rejected"


class ModelEntry(_Strict):
    id: Short
    revision: Annotated[str, Field(max_length=200)]


class InfoV2(_Strict):
    contract: Literal[2]
    stages: list[Short] = Field(max_length=16)
    formats: list[Short] = Field(max_length=64)
    versions: dict[Short, Version] = Field(max_length=MAX_MAP)
    models: list[ModelEntry] = Field(max_length=MAX_MAP)
    catalog_hash: Hex64
    limits: dict[Short, Count] = Field(max_length=MAX_MAP)


class ReadyV2(_Strict):
    ready: bool
    reason: Code | None = None
    configuration_hash: Hex64 | None = None


class ProblemV2(_Strict):
    path: str = Field(max_length=300)
    code: Code
    message: str = Field(max_length=300)


class ResolvedV2(_Strict):
    ok: bool
    errors: list[ProblemV2] = Field(default=[], max_length=MAX_PROBLEMS)
    effective: dict[str, Any] = Field(default={}, max_length=MAX_MAP)
    operational: dict[str, Any] = Field(default={}, max_length=MAX_MAP)
    recognition_input: dict[str, Any] = Field(default={}, max_length=MAX_MAP)
    derived_input: dict[str, Any] = Field(default={}, max_length=MAX_MAP)
    sends_pages: bool = False

    @model_validator(mode="after")
    def _consistent(self) -> ResolvedV2:
        if self.ok == bool(self.errors):
            raise ValueError("ok and errors disagree")
        return self


PageOutcomeName = Literal["ok", "failed", "skipped", "timeout", "model_error", "limit", "repetition"]


class PageOutcome(_Strict):
    page: Page
    outcome: PageOutcomeName
    code: Code | None = None


class Diagnostic(_Strict):
    code: Code
    page: Page | None = None


class RecoveryV2(_Strict):
    """A page read by OCR because its text layer was broken; the figures are null without a reference."""

    page: Page
    before: Count | None = None
    after: Count | None = None
    reason: Code | None = None

    @model_validator(mode="after")
    def _reasoned(self) -> RecoveryV2:
        if (self.before is None or self.after is None) and self.reason is None:
            raise ValueError("an unavailable figure needs its reason")
        return self


class RecognitionV2(_Strict):
    """What ``recognize`` says about a native document that arrives as a part."""

    state: Literal["succeeded", "partial", "failed"]
    pages: list[PageOutcome] = Field(max_length=MAX_PAGES)
    diagnostics: list[Diagnostic] = Field(max_length=MAX_DIAGNOSTICS)
    versions: dict[Short, Version] = Field(max_length=MAX_MAP)
    model_requests_sent: Count = 0
    model_requests_answered: Count = 0
    failure_code: Code | None = None
    native_sha256: Hex64 | None = None
    # what the converter also says (p10): the models it used, the pages read by OCR from a broken text
    # layer (figures null with a reason when the earlier layer is no reference) and the effective profile
    models: list[ModelEntry] = Field(default=[], max_length=MAX_MAP)
    recoveries: list[RecoveryV2] = Field(default=[], max_length=MAX_PAGES)
    effective: dict[str, Any] = Field(default={}, max_length=MAX_MAP)
    # a profile that sends pages: the identity of the route's model that its requests named (configured,
    # approved, selected; IR05), the one of its recognition input; null for every other profile
    route_model: dict[str, Any] | None = Field(default=None, max_length=MAX_MAP)

    @model_validator(mode="after")
    def _consistent(self) -> RecognitionV2:
        if self.model_requests_answered > self.model_requests_sent:
            raise ValueError("more answers than requests")
        if (self.state == "failed") != (self.native_sha256 is None):
            raise ValueError("a native document belongs to every state but failed")
        if (self.state == "failed") != (self.failure_code is not None):
            raise ValueError("a failure code belongs to failed only")
        numbers = [p.page for p in self.pages]
        if len(set(numbers)) != len(numbers):
            raise ValueError("a page twice")
        return self


class DerivedV2(_Strict):
    """The manifest of ``derive``; the Markdown and the chunk file arrive as parts."""

    markdown_sha256: Hex64
    chunks_sha256: Hex64
    chunk_count: Annotated[int, Field(ge=0, le=MAX_CHUNKS)]
    tokenizer: Short
    token_budget: Annotated[int, Field(ge=1, le=1_000_000)]


class ChunkV2(_Strict):
    text: str = Field(min_length=1, max_length=MAX_CHUNK_TEXT)
    embed_text: str = Field(min_length=1, max_length=MAX_CHUNK_TEXT)
    headings: list[Annotated[str, Field(max_length=MAX_HEADING)]] = Field(max_length=MAX_HEADINGS)
    page_from: Page | None
    page_to: Page | None
    table: Annotated[str, Field(max_length=40)] | None
    boxes: list[tuple[Page, float, float, float, float]] = Field(max_length=MAX_BOXES)
    tokens: Annotated[int, Field(ge=1, le=1_000_000)]
    ai: bool = False
    table_uncertain: bool | None = None
    header_unknown: bool = False  # a table of the chunk has no recognized column headings

    @model_validator(mode="after")
    def _consistent(self) -> ChunkV2:
        if (self.page_from is None) != (self.page_to is None):
            raise ValueError("one page of a range")
        if self.page_from is not None and self.page_to is not None and self.page_to < self.page_from:
            raise ValueError("page range reversed")
        return self


class ChunkFileProblem(ValueError):
    """A chunk that the hub refuses; ``code`` is one of ``ERROR_CODES``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def check_chunks(chunks: list[ChunkV2], budget: int) -> None:
    """Refuse a chunk with a count above the budget or a text that is not its own normalization."""
    for chunk in chunks:
        if chunk.tokens > budget:
            raise ChunkFileProblem("token_budget")
        strings = [chunk.text, chunk.embed_text, *chunk.headings]
        if any(normalize_extracted(s) != s for s in strings):
            raise ChunkFileProblem("chunk_not_normalized")


class Measurement(_Strict):
    check: Code
    version: Annotated[int, Field(ge=0, le=10_000)]
    status: Literal["pass", "fail", "uncertain", "not_applicable"]
    items: list[EvidenceItem] = Field(max_length=MAX_ITEMS)


class EvidenceItem(_Strict):
    """A finding with a place and numbers, never text."""

    reason: Code
    page: Page | None = None
    box: tuple[float, float, float, float] | None = None
    numbers: list[float] = Field(default=[], max_length=MAX_NUMBERS)


FactState = Literal["confirmed", "disproven", "unknown", "not_applicable"]


class FactPage(_Strict):
    """What one page of the original shows of a source fact: a state and a code, never text."""

    page: Page
    state: FactState
    reason: Code | None = None


class SourceFact(_Strict):
    """A statement about the original, measured from it (plan 163, 3.17); only ``confirmed`` meets one."""

    fact: Code
    version: Annotated[int, Field(ge=1, le=10_000)]
    state: FactState
    reason: Code | None = None
    pages: list[FactPage] = Field(max_length=MAX_FACT_PAGES)
    numbers: list[float] = Field(max_length=MAX_NUMBERS)


class EvidenceV2(_Strict):
    measurements: list[Measurement] = Field(max_length=MAX_MEASUREMENTS)
    facts: list[SourceFact] = Field(default=[], max_length=MAX_FACTS)
    # the SHA-256 of the Markdown and of the chunk file that the derived checks read; absent without them
    markdown_sha256: Hex64 | None = None
    chunks_sha256: Hex64 | None = None


Measurement.model_rebuild()
