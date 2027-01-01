"""Pydantic models of the panel (admin) API (plan 115, 3.8, 3.14).

The answers of the existing routes copy the keys their handlers return today (``panel/api_read.py``,
``panel/api_health.py``, ``panel/api_ops.py``, ``panel/stats.py``); the new reads are those of 3.14. Requests
forbid unknown fields. A value whose type the producing code does not fix is ``Any`` with a comment.
Timestamps are ISO strings.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from knowledge_hub.api.models import Answer, RenditionState, Request, UiConfigAnswer

__all__ = ["UiConfigAnswer"]  # re-exported: GET /api/ui/config has the hub's body

OpState = Literal["running", "done"]
CheckStatus = Literal["ok", "warn", "fail", "n/a"]


# --- existing reads -------------------------------------------------------------------------------------


class AdminMe(Answer):
    """``GET /api/me``."""

    email: str | None  # the signed-in administrator (None only outside a session)
    config_sha256: str | None
    previewable_ops: list[str]  # the operations that accept dry_run


class LabelRow(Answer):
    name: str
    description: str
    archived: bool
    documents: int
    records: int


class LabelList(Answer):
    """``GET /api/labels``."""

    labels: list[LabelRow]
    config_sha256: str | None


class DirectoryRef(Answer):
    members: list[str]
    approvers: list[str]


class GroupStats(Answer):
    """``stats._empty_stats`` and ``group_stats``."""

    documents: dict[str, int]  # per authority
    stale_documents: int
    records: int
    outdated_records: int
    chunks: dict[str, int]  # per authority
    embedded_chunks: int
    document_chars: int
    last_indexed_at: str | None
    last_ingested_at: str | None


class GroupRow(Answer):
    name: str
    archived: bool
    local_only: bool  # kh.yaml
    local_only_applied: bool  # kh.groups.local_only in the database
    members: list[str]
    approvers: list[str]
    directory: dict[str, DirectoryRef]  # per directory provider
    stats: GroupStats


class PersonRow(Answer):
    login: str
    email: str


class GroupList(Answer):
    """``GET /api/groups``."""

    groups: list[GroupRow]
    people: list[PersonRow]
    config_sha256: str | None


class AuthorityRow(Answer):
    name: str
    rank: int
    weight: float
    description: str | None


class AuthorityAnswer(Answer):
    """``GET /api/authority``."""

    authority: list[AuthorityRow]


class PolicyRow(Answer):
    """A ``kh.policies`` row (``api_read.POLICY_COLUMNS``)."""

    name: str
    audience: str
    kind: Literal["record", "document"]
    sources: list[str]
    scope: list[str]
    content_types: list[str]
    authority: str
    max_authority: str
    labels: list[str]
    operations: list[str]
    publish: Literal["auto", "approval"]
    on_update: str | None
    reduced_authority: str | None
    on_source_delete: Literal["withdraw", "keep"]
    approver_group: str


class PolicyList(Answer):
    """``GET /api/policies``."""

    policies: list[PolicyRow]
    applied_digest: str | None
    applied_at: str | None
    config_digest: str
    in_sync: bool


class DatasetColumn(Answer):
    name: str
    type: str
    label: str | None
    choices: list[str]
    ref_dataset: str | None
    source_name: str | None
    filterable: bool
    embed: bool
    sensitive: bool
    indexed: bool


class DatasetAdminRow(Answer):
    name: str
    title: str | None
    description: str | None
    audiences: list[str]
    title_column: str | None
    history: Any  # kh.datasets.history, passed through by stats.dataset_catalog
    max_outdated_percent: Any  # kh.datasets.max_outdated_percent, passed through
    columns: list[DatasetColumn]
    rows_estimate: int | None  # the planner's estimate, None when never analysed


class DatasetRules(Answer):
    """The limits the dataset forms state and check before they send."""

    name_pattern: str
    name_max: int
    title_max: int
    description_max: int
    column_pattern: str
    column_max: int


class DatasetAdminList(Answer):
    """``GET /api/datasets``."""

    datasets: list[DatasetAdminRow]
    audience_options: list[str]  # the active groups of kh.yaml; [] when it cannot be loaded
    rules: DatasetRules


class PipelineJobs(Answer):
    queued: int
    running: int
    done: int
    failed_retrying: int
    failed_dead: int


class PipelineFailedJob(Answer):
    id: int
    kind: str
    attempts: int
    last_error: str
    created_at: str | None
    run_after: str | None
    dead: bool


class PipelineAnswer(Answer):
    """``GET /api/pipeline`` (``stats.pipeline``)."""

    jobs: PipelineJobs
    oldest_queued_age_s: int | None
    stuck_running: int
    failed: list[PipelineFailedJob]
    records_without_chunks: int


class HealthCheck(Answer):
    id: str
    status: CheckStatus
    detail: str


class HealthAnswer(Answer):
    """``GET /api/health``."""

    generated_at: str
    checks: list[HealthCheck]


# --- operations -------------------------------------------------------------------------------------------


class OpRequest(Request):
    """``POST /api/ops``; the keys ``panel/api_ops.py`` reads today (``BODY_KEYS``)."""

    op: str
    args: dict[str, Any]  # validated per operation by panel/ops.py
    dry_run: bool = False  # the preview
    config_sha256: str | None = None
    preview_digest: str | None = None  # digest of the preview; required to apply a lifecycle operation


class OpAccepted(Answer):
    """The 202 answer of ``POST /api/ops``."""

    id: str
    state: Literal["running"]


class OpJob(Answer):
    """``GET /api/ops/{id}`` (``runner.Runner``)."""

    id: str
    op: str
    state: OpState
    ok: bool | None
    exit_code: int | None
    dry_run: bool
    output: str
    restart_expected: bool
    started_at: str
    finished_at: str | None
    preview_digest: str | None  # the digest a finished dry run of a lifecycle operation printed


# --- new reads (3.14) -------------------------------------------------------------------------------------


class RenditionListParams(Request):
    state: RenditionState | None = None
    doc: str | None = Field(None, pattern=r"^doc:[0-9a-f-]{36}$")
    limit: int = Field(50, ge=1, le=200)
    before: str | None = Field(None, description="base64url of '<created_at ISO>|<id>'")


class RenditionRow(Answer):
    id: str
    document: str
    title: str | None
    group: str
    state: RenditionState
    content_type: str | None
    created_at: str
    finished_at: str | None
    reasons: list[str]
    metrics: dict[str, Any]  # kh.renditions.quality, numbers only
    diagnostics_errors: list[str]
    versions: dict[str, Any]  # the converter's /v1/info
    accepted_by: str | None  # approver email when a degraded rendition was accepted


class RenditionPage(Answer):
    """``GET /api/renditions``: keyset on ``created_at, id``."""

    items: list[RenditionRow]
    next: str | None


class AdminDocumentParams(Request):
    audience: str | None = None
    source: str | None = None
    policy: str | None = None
    state: Literal["published", "draft", "withdrawn"] = "published"
    limit: int = Field(40, ge=1, le=40)
    after: str | None = Field(None, pattern=r"^doc:[0-9a-f-]{36}$")


class AdminDocumentRow(Answer):
    """One document of ``GET /api/documents``; no body or excerpt. Local-only rows mask the three texts."""

    id: str
    audience: str
    local_only: bool
    state: Literal["published", "draft", "withdrawn"]
    source: str
    source_ref: str
    source_url: str
    title: str
    policy: str
    authority: str
    published_revision: int | None
    latest_revision: int | None
    revisions: int
    pending: int
    renditions: int
    superseded_by: str | None
    updated_at: str | None
    withdrawn_at: str | None
    purged_at: str | None


class AdminDocumentPage(Answer):
    """``GET /api/documents``: keyset on ``id``."""

    items: list[AdminDocumentRow]
    next: str | None


class KeyRow(Answer):
    """A ``kh.api_keys`` row; the secret hash is never part of it."""

    id: str
    name: str
    group: str
    tools: list[str]
    policy: str | None
    created_by: str
    created_at: str
    expires_at: str | None
    last_used_at: str | None
    revoked_at: str | None


class KeyList(Answer):
    """``GET /api/keys``."""

    items: list[KeyRow]


class AuditParams(Request):
    since: str | None = None
    action: str | None = None
    target: str | None = None
    before: str | None = Field(None, description="base64url of '<at ISO>|<id>'")
    limit: int = Field(50, ge=1, le=200)


class AuditRow(Answer):
    id: int
    at: str
    actor_sub: str | None
    actor_type: str | None
    action: str
    target: str | None
    policy: str | None
    detail: dict[str, Any]  # kh.audit_events.detail


class AuditPage(Answer):
    """``GET /api/audit``."""

    items: list[AuditRow]
    next: str | None


class UsageParams(Request):
    days: int = Field(30, ge=1, le=180)


class UsageDay(Answer):
    day: str
    searches: int
    opens: int
    people: int  # distinct people that day, a number only


class UsageTop(Answer):
    id: str
    title: str | None
    opens: int


class UsageAnswer(Answer):
    """``GET /api/usage``: counts only, no query text and no hash."""

    days: list[UsageDay]
    top_documents: list[UsageTop]


# --- profiles, stages, queue and candidates (plan 163, 3.3, 3.6, 3.8, 3.9) ------------------------------
# None of these answers holds document text: ids, states, codes and numbers, and titles masked for a
# local-only group.


class ProfileRow(Answer):
    """One profile and content type of ``kh.profile_state``."""

    profile: str
    content_type: str
    converter: Literal["native", "enhancement"] | None
    problems: list[Any]  # kh.profile_state.problems: codes the validation wrote
    effective: dict[str, Any]  # the redacted effective configuration (no secret, no document)
    recognition_fingerprint: str | None  # null: not resolved (no converter, or problems)
    derived_fingerprint: str | None
    updated_at: str | None


class ProfileList(Answer):
    """``GET /api/profiles``."""

    profiles: list[ProfileRow]
    catalog: Any | None  # the catalogue row of kh.profile_state (a JSON value), null before the first write
    catalog_updated_at: str | None


class StageRecognition(Answer):
    id: str
    kind: Literal["native", "enhanced", "legacy"]
    profile: str
    fingerprint: str
    attempt: int
    state: Literal["running", "succeeded", "partial", "failed", "abandoned"]
    pages: dict[str, int]  # number of pages per outcome, never a page's content
    created_at: str | None
    finished_at: str | None


class StageCheck(Answer):
    check: str | None
    outcome: str | None
    reason: str | None  # a code
    locators: int  # number of places the check named


class StageAssessment(Answer):
    id: str
    quality_version: int
    outcome: Literal["clear", "uncertain", "failed"]
    applicable: list[str]
    checks: list[StageCheck]
    open_findings: int  # checks that did not pass
    created_at: str | None


class StageBuild(Answer):
    id: str
    state: Literal["building", "ready", "active", "retired", "failed"]
    embedded: bool
    chunks: int | None
    created_at: str | None
    activated_at: str | None


class StageRendition(Answer):
    id: str
    origin: Literal["native", "enhanced"]
    state: RenditionState
    active: bool
    reasons: list[str]
    derived_fingerprint: str | None
    first_active_at: str | None
    created_at: str | None
    recognition: StageRecognition | None
    assessment: StageAssessment | None  # the one that counts: newest row of the newest quality version
    builds: list[StageBuild]


class DocumentStages(Answer):
    """``GET /api/documents/{id}/stages``."""

    document: str
    title: str | None  # masked for a local-only group
    group: str
    active_rendition: str | None
    renditions: list[StageRendition]


class QueueControl(Answer):
    """The four statements of 3.8, each apart, and the fixed sentence about the model server."""

    admission: Literal["on", "off"]
    paused: bool
    draining: bool
    drained: bool
    converter_child: str  # terminated, unknown or none
    upstream_unconfirmed: int  # runs whose upstream request is unconfirmed and not yet noted
    upstream_last: str | None
    upstream_acknowledged_at: str | None
    upstream_acknowledged_by: str | None
    note: str  # the administrator's note on the queue
    waiting: int
    running: int
    oldest_wait_seconds: int
    not_queued: int
    counts: dict[str, int]
    sentence: str


class QueueRow(Answer):
    id: str
    document: str
    title: str | None  # masked for a local-only group
    group: str
    state: Literal["not_queued", "queued", "running", "waiting_runtime", "succeeded", "failed", "cancelled"]
    attempts: int
    not_before: str | None
    reason: str | None  # a code
    requested_by: str
    upstream: Literal["not_contacted", "completed", "unconfirmed"]
    converter_child: Literal["terminated", "unknown"] | None
    created_at: str | None
    updated_at: str | None


class QueueAnswer(Answer):
    """``GET /api/enhancement/queue``: the control, then rows newest first."""

    control: QueueControl
    items: list[QueueRow]
    next: str | None


class QueueParams(Request):
    state: str | None = None
    before: str | None = Field(None, description="base64url of '<at ISO>|<id>'")
    limit: int = Field(50, ge=1, le=200)


class CandidateSide(Answer):
    rendition: str
    origin: Literal["native", "enhanced"]
    state: RenditionState
    build: str | None
    build_state: str | None
    chunks: int | None


class CandidateRow(Answer):
    """A second text of the same original beside the active one, with numbers only."""

    document: str
    title: str | None  # masked for a local-only group
    group: str
    candidate: CandidateSide
    active: CandidateSide | None
    index_ready: bool
    assessment: str | None  # clear, uncertain, failed or not_assessed
    open_findings: int
    checks: int
    created_at: str | None


class CandidateParams(Request):
    before: str | None = Field(None, description="base64url of '<at ISO>|<id>'")
    limit: int = Field(50, ge=1, le=200)


class CandidatePage(Answer):
    """``GET /api/candidates``."""

    items: list[CandidateRow]
    next: str | None
