"""Pydantic models of every request and answer of the REST API v1 (plan 115, 3.7, 3.13).

Requests (query parameters and bodies) forbid unknown fields. Answers keep the keys the MCP tools return
today; a value whose type the code does not fix is ``Any`` with a comment naming the producing function.
Timestamps and dates are ISO strings, as the tools write them.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ErrorCode = Literal[
    "unauthorized",
    "reauth",
    "csrf",
    "forbidden",
    "not_found",
    "bad_request",
    "proposal_changed",
    "index_not_ready",
    # plan 163, 3.8: a strict rule of the policy holds the text; an override by a person who may not
    "publication_held",
    "override_refused",
    "too_large",
    "rate_limited",
    "internal",
]
DocumentState = Literal["draft", "published", "withdrawn"]
RevisionState = Literal["published", "retired"]
RenditionState = Literal["queued", "running", "passed", "degraded", "failed", "superseded"]
Extraction = Literal["passed", "degraded"]
AssessmentValue = Literal["not_assessed", "clear", "uncertain", "failed"]
RecognitionKind = Literal["native", "enhanced", "legacy"]
DocumentSort = Literal["updated_desc", "updated_asc", "title_asc", "title_desc", "review_by_asc"]
DecisionValue = Literal[
    "approve",
    "accept_degraded",
    "reject",
    "changes",
    # plan 163, 3.8 and 3.9: a decision on one text of a converted original, and on a strict rule
    "promote_candidate",
    "reject_candidate",
    "rollback",
    "verify",
    "override",
    "accept_native",
]
HoldReason = Literal[
    "awaiting_enhancement",
    "enhancement_failed",
    "enhancement_unresolved",
    "enhancement_not_available",
    "verification_required",
]
ContentFormat = Literal["markdown", "text"]


class Request(BaseModel):
    """Base of every request model: unknown fields are refused."""

    model_config = ConfigDict(extra="forbid")


class Answer(BaseModel):
    """Base of every answer model."""

    model_config = ConfigDict(extra="forbid")


# --- errors, session, configuration ------------------------------------------------------------------


class ErrorAnswer(Answer):
    error: ErrorCode
    message: str
    ref: str | None = None  # the uuid logged with an ``internal`` error
    # ``publication_held`` only (web/reviews.py ``_failure``): the first rule that holds the text, and every
    # rule an override must name
    reason: HoldReason | None = None
    reasons: list[HoldReason] | None = None


class Me(Answer):
    email: str
    groups: list[str]
    approver_groups: list[str]
    admin: bool
    admin_url: str | None
    csrf: str
    datasets: list[str]
    session_expires_at: str
    zone: Literal["public", "local"]


class UiFacetConfig(Answer):
    prefix: str
    title: str


class UiConfigAnswer(Answer):
    name: str
    short_name: str
    primary_color: str
    secondary_color: str
    default_theme: Literal["light", "dark", "auto"]
    welcome_title: str
    welcome_text: str
    logo_url: str | None
    icon_url: str | None
    favicon_url: str | None
    font_family: str
    font_url: str | None
    facets: list[UiFacetConfig]


# --- facets ------------------------------------------------------------------------------------------


class FacetValue(Answer):
    label: str
    count: int


class Facet(Answer):
    prefix: str
    title: str
    values: list[FacetValue]


class SourceCount(Answer):
    source: str
    count: int


class GroupCount(Answer):
    group: str
    count: int


class AuthorityCount(Answer):
    name: str
    rank: int
    count: int


class FacetsAnswer(Answer):
    facets: list[Facet]
    sources: list[SourceCount]
    groups: list[GroupCount]
    authority: list[AuthorityCount]


# --- documents ---------------------------------------------------------------------------------------


class DocumentListParams(Request):
    limit: int = Field(50, ge=1, le=100)
    cursor: str | None = None
    labels: list[str] = []
    prefix: str | None = None
    label: str | None = None
    source: str | None = None
    group: str | None = None
    authority: list[str] = []
    stale: bool | None = None
    include_superseded: bool = False
    updated_after: str | None = Field(None, description="Date, YYYY-MM-DD")
    updated_before: str | None = Field(None, description="Date, YYYY-MM-DD")
    q_title: str | None = Field(None, max_length=100)
    sort: DocumentSort = "updated_desc"
    confidentiality: Literal["shared", "local_only"] | None = None


class DocumentRow(Answer):
    id: str  # "doc:<uuid>"
    uuid: str
    title: str
    group: str
    labels: list[str]
    authority: str
    state: DocumentState
    stale: bool
    review_by: str | None
    source: str
    source_ref: str
    source_url: str
    content_type: str | None
    extraction: Extraction | None
    revision: int | None
    updated_at: str
    superseded_by: str | None
    url: str | None
    local_only: bool
    # plan 163, 3.11: the assessment of the active text; null for authored text ("clear" means only that
    # the stated checks found nothing)
    assessment: AssessmentValue | None = None
    assessment_reasons: list[str] | None = None
    recognition: RecognitionKind | None = None
    provisional: bool | None = None


class DocumentPage(Answer):
    items: list[DocumentRow]
    next_cursor: str | None


class RenditionSummary(Answer):
    """The ``rendition`` object ``tools/docs.py`` ``_extracted`` builds."""

    id: str
    state: RenditionState
    quality: Any  # tools/docs.py _extracted: rendition["quality"], a JSON value the converter writes
    versions: Any  # tools/docs.py _extracted: rendition["versions"], a JSON object of tool versions
    accepted_by: str | None
    created_at: str


class FindingPlace(Answer):
    """One finding of the newest assessment of the text shown (plan 163, 3.11): check, reason, place."""

    check: str
    reason: str
    page: int | None = None  # null: a finding of the whole document (no page, or no place at all)
    box: list[float] | None = None  # [left, top, right, bottom] on the page; null: the page or the document


class DocumentDetail(Answer):
    """The ``get_doc`` answer of a document without ``body``, plus ``url``, ``superseded_by_title``,
    ``rendition`` and ``history_count``."""

    id: str
    authority: str
    state: DocumentState
    audience: str
    labels: list[str]
    title: str
    revision: int
    revision_id: str
    review_by: str
    stale: bool
    source: str
    source_ref: str
    source_url: str
    policy: str
    submitted_by_type: str  # tools/docs.py _get_document: rev["submitted_by_type"], not narrowed in code
    approved_by: str | None
    published_at: str | None
    supersedes: list[str]
    superseded_by: str
    derived_from: list[str]
    content_type: str
    original_sha256: str | None = None  # only for a processed original
    original_size: int | None = None  # only for a processed original
    truncated: bool | None = None  # only when the extracted text was cut
    rendition: RenditionSummary | None = None  # only for a processed original
    ai_generated_content: bool | None = None  # only for a processed original: the text holds AI descriptions
    table_uncertain: bool | None = None  # false: nothing detected, not verified; null: not assessed
    assessment: AssessmentValue | None = None  # null: authored text, not converted (3.11)
    assessment_reasons: list[str] | None = None  # at most five codes
    recognition: RecognitionKind | None = None
    provisional: bool | None = None
    form_uncertain: bool | None = None  # true: a check box or option field is not confirmed; null: unknown
    # the open findings of the text shown with page and box (3.11); null: authored text, not converted;
    # the list is cut at MAX_FINDINGS, the reasons above still name every code (five at most)
    findings: list[FindingPlace] | None = None
    url: str | None
    superseded_by_title: str | None
    history_count: int
    hub_url: str
    authority_rank: int | None
    lifecycle: Literal["current", "stale", "superseded", "outdated"]
    updated_at: str
    citation: str
    local_only: bool


class RevisionRow(Answer):
    number: int
    title: str
    authority: str
    published_authority: str | None
    state: RevisionState
    approved_by: str | None
    published_at: str | None
    summary: str
    source_revision: str | None
    sha256: str
    content_type: str
    size: int
    url: str | None


class RevisionList(Answer):
    items: list[RevisionRow]


class ContentParams(Request):
    revision: int | None = Field(None, ge=1)


class ContentAnswer(Answer):
    format: ContentFormat
    body: str
    truncated: bool
    extraction: Extraction | None
    rendition: str | None


# --- search ------------------------------------------------------------------------------------------


class SearchParams(Request):
    q: str = Field(min_length=1)
    min_authority: str | None = None
    authority: list[str] = []
    labels: list[str] = []
    audience: str | None = None
    include_outdated: bool = False
    limit: int = Field(10, ge=1, le=50)
    cursor: str | None = None


class SearchHit(Answer):
    """A hit as ``tools/search.py`` ``_hit`` builds it, plus ``url``."""

    id: str
    authority: str
    title: str
    audience: str
    labels: list[str]
    source: str
    source_url: str
    revision: int | None
    occurred_at: str
    dataset_row: str
    stale: bool
    outdated: bool
    replaced_by: str
    score: float
    similarity: float | None
    snippet: str
    content_type: str | None
    rendition: str | None
    extraction: Extraction | None
    page_from: int | None
    page_to: int | None
    heading_path: Any  # tools/search.py _hit: row["heading_path"], the chunk's heading trail from SQL
    ai_generated: bool  # the hit's chunk is an AI picture description (chunk locator "ai")
    table_uncertain: bool | None  # false: nothing detected, not verified; null: not assessed
    assessment: AssessmentValue | None = None  # null: not converted (records, datasets, authored text)
    assessment_reasons: list[str] | None = None  # at most five codes, the findings on this passage
    recognition: RecognitionKind | None = None
    provisional: bool | None = None
    form_uncertain: bool | None = None  # true: a check box or option field here is not confirmed
    url: str | None
    hub_url: str
    authority_rank: int | None
    lifecycle: Literal["current", "stale", "superseded", "outdated"]
    published_at: str
    updated_at: str
    citation: str
    local_only: bool


class SearchAnswer(Answer):
    mode: Literal["hybrid", "keyword"]
    hits: list[SearchHit]
    next_cursor: str | None


# --- records -----------------------------------------------------------------------------------------


class RecordDetail(Answer):
    """The ``get_doc`` answer of a ``rec:`` id (``tools/docs.py`` ``get_doc``)."""

    id: str
    authority: str
    audience: str
    labels: list[str]
    title: str
    body: str
    source: str
    source_ref: str
    source_url: str
    occurred_at: str
    written_by: str  # tools/docs.py get_doc: row["written_by"], a principal subject
    outdated: bool
    outdated_at: str
    replaced_by: str | None  # tools/docs.py get_doc: row["replaced_by"]
    note: str | None  # tools/docs.py get_doc: row["outdated_note"]
    row: str
    hub_url: str
    authority_rank: int | None
    lifecycle: Literal["current", "stale", "superseded", "outdated"]
    citation: str
    local_only: bool


# --- datasets ----------------------------------------------------------------------------------------


class DatasetColumn(Answer):
    name: str
    label: str
    type: str
    choices: list[str]
    ref_dataset: str
    source_name: str
    filterable: bool
    embed: bool
    sensitive: bool
    indexed: bool


class DatasetSync(Answer):
    audience: str
    sync_id: Any  # tools/datasets.py _describe: kh.dataset_syncs.sync_id, not narrowed in code
    finished_at: str
    watermark: str


class DatasetInfo(Answer):
    """One entry of ``list_datasets`` (``tools/datasets.py`` ``_describe``)."""

    name: str
    title: str
    description: str
    title_column: str
    audiences: list[str]
    history: bool
    columns: list[DatasetColumn]
    watermark: str
    last_syncs: list[DatasetSync]
    local_only: bool
    rows: int | None = None  # only when one dataset is asked for
    rows_capped: bool | None = None  # only when one dataset is asked for


class SavedQuery(Answer):
    audience: str
    name: str
    dataset: str


class DatasetsAnswer(Answer):
    datasets: list[DatasetInfo]
    saved_queries: list[SavedQuery]


class DatasetRowsParams(Request):
    where: str = Field("", description="JSON filter, as the MCP tool takes it")
    order: list[str] = []
    limit: int = Field(100, ge=1, le=100)
    include_outdated: bool = False
    as_of: str = ""


class DatasetRowsAnswer(Answer):
    """The ``query`` answer (``tools/datasets.py`` ``query``)."""

    dataset: str
    columns: list[str]
    rows: list[list[Any]]  # tools/datasets.py query: to_json_value of each cell, typed by the column
    truncated: bool


# --- reviews -----------------------------------------------------------------------------------------


class ReviewRow(Answer):
    revision: str
    document: str
    title: str
    group: str
    approver_group: str
    policy: str
    number: int
    submitted_at: str
    submitter: str
    content_type: str
    extraction: Extraction | None
    local_only: bool


class ReviewList(Answer):
    items: list[ReviewRow]


class MetaRow(Answer):
    field: str
    published: str
    proposed: str
    changed: bool


class DiffLine(Answer):
    kind: Literal["context", "add", "del", "hunk"]
    text: str


class DiffBlock(Answer):
    lines: list[DiffLine]
    truncated: bool


class ExtractionState(Answer):
    rendition: str
    state: RenditionState
    reasons: list[str]
    figures: dict[str, Any] | None = None  # review/service.py: three quality.metrics keys


class CandidateFinding(Answer):
    """One open finding of a candidate's assessment: where, never a text or a value."""

    check: str | None
    reason: str | None
    page: int | None
    box: list[float] | None


class CandidateAssessment(Answer):
    id: str | None  # the assessment that counts; null: the text is not assessed
    outcome: str  # not_assessed, clear, uncertain or failed ("clear": the checks found nothing)
    derivation_id: str | None
    open_findings: list[CandidateFinding]


class ReviewCandidate(Answer):
    """A second text of the same original beside the shown one, for approvers only (plan 163, 3.9)."""

    rendition: str
    origin: RecognitionKind
    state: Extraction
    reasons: list[str]
    build: str | None  # the index build that fits the text; null while none is ready
    index_ready: bool
    assessment: CandidateAssessment
    hold_reasons: list[HoldReason]
    differences: DiffBlock  # the shown text against this one
    allowed_decisions: list[DecisionValue]
    derivation: str | None


class RollbackTarget(Answer):
    """An earlier text a rollback accepts now, with the ids that decision must name. ``hold_reasons`` lists
    the rules an override must name for it (migration 0047); empty: an ordinary rollback accepts it."""

    rendition: str
    build: str
    assessment: str | None
    origin: RecognitionKind
    first_active_at: str
    hold_reasons: list[HoldReason] = Field(default_factory=list)


class ReviewDetail(Answer):
    revision: str
    document: str
    title: str
    number: int
    state: str  # review/service.py: the revision lifecycle value
    group: str
    approver_group: str
    policy: str
    source: str
    source_ref: str
    submitter: str
    submitter_type: str
    submitted_at: str
    summary: str
    content_type: str
    sha256: str
    authority: str  # the authority the submitter proposed
    meta: list[MetaRow]
    diff: DiffBlock
    extraction: ExtractionState | None
    decisions: list[DecisionValue]
    authorities: list[str]
    digest: str
    local_only: bool
    # plan 163, 3.7 to 3.9. index_ready: the index of the shown text is built (null for authored text);
    # hold_reason: the first strict rule of the policy that holds the text (null: none)
    index_ready: bool | None = None
    hold_reason: HoldReason | None = None
    candidate: ReviewCandidate | None = None
    rollback_targets: list[RollbackTarget] = Field(default_factory=list)


class DecisionRequest(Request):
    decision: DecisionValue
    digest: str
    rendition: str | None = None
    authority: str | None = None
    note: Annotated[str, Field(max_length=2000)] = ""
    # plan 163, 3.9: the ids the person saw. build and assessment belong to the text named by rendition;
    # a stale one answers 409. accept: the explicit accept of a degraded text (promote_candidate, override).
    # default_factory: the schema then names no default, so the generated client keeps them optional
    build: str | None = Field(default_factory=lambda: None)
    assessment: str | None = Field(default_factory=lambda: None)
    derivation: str | None = Field(default_factory=lambda: None)
    accept: bool = Field(default_factory=lambda: False)
    unmet: Annotated[list[HoldReason], Field(max_length=5)] = Field(default_factory=list)
    accepted_findings: Annotated[list[dict[str, Any]], Field(max_length=200)] = Field(default_factory=list)


class DecisionAnswer(Answer):
    state: str  # review/service.py: the revision state after the decision
    revision: str
    number: int
