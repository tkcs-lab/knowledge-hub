"""The pure policy decision (plan 109, 3.3). No I/O: callers load the policy row and the ranks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from knowledge_hub.policy.model import PolicyRow

DENIED = "no ingestion policy permits this write"
AUTHORITY_ABOVE_MAX = "authority above the policy maximum"

# Audit reasons of ``policy_denied``. ``submitter`` is decided by the caller (group membership of the
# submitter); plan 3.3 gives ``evaluate`` no submitter input, so it never returns it.
REASONS = (
    "no_policy",
    "submitter",
    "operation",
    "source",
    "scope",
    "content_type",
    "authority_above_max",
)


@dataclass(frozen=True)
class WriteRequest:
    operation: Literal["create", "update", "withdraw"]
    source: str
    source_ref: str
    content_type: str
    authority: str | None = None
    labels: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    authority: str
    labels: list[str]
    publish: Literal["now", "reduced", "pending"]


def _deny(reason: str, authority: str = "") -> Decision:
    return Decision(False, reason, authority, [], "pending")


def _publish(policy: PolicyRow, operation: str) -> Literal["now", "reduced", "pending"]:
    if operation == "create":
        return "now" if policy.publish == "auto" else "pending"
    if operation == "update":
        on_update = policy.on_update or "approval"
        if on_update == "publish":
            return "now"
        if on_update == "publish_reduced":
            return "reduced"
        return "pending"
    return "now"  # withdraw takes effect at once; the operation set already gated it


def evaluate(policy: PolicyRow | None, request: WriteRequest, ranks: dict[str, int]) -> Decision:
    if policy is None:
        return _deny("no_policy")
    if request.operation not in policy.operations:
        return _deny("operation", policy.authority)
    if request.source not in policy.sources:
        return _deny("source", policy.authority)
    if policy.scope and not any(request.source_ref.startswith(p) for p in policy.scope):
        return _deny("scope", policy.authority)
    if request.content_type not in policy.content_types:
        return _deny("content_type", policy.authority)
    authority = request.authority if request.authority is not None else policy.authority
    rank, limit = ranks.get(authority), ranks.get(policy.max_authority)
    if rank is None or limit is None or rank > limit:  # unknown category: fail closed
        return _deny("authority_above_max", policy.authority)
    labels = list(dict.fromkeys([*policy.labels, *request.labels]))
    return Decision(True, "ok", authority, labels, _publish(policy, request.operation))
