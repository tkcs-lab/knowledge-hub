"""Authority categories and ingestion policies as written in ``kh.yaml`` (plan 109, 3.2 and 3.3).

Pure data. Cross-references (groups, labels, categories) are checked by ``KhConfig``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from knowledge_hub.processing.profiles import EnhancementPolicy

AUTHORITY_NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,30}")
POLICY_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
SOURCE_RE = re.compile(r"[a-z0-9][a-z0-9:._-]{0,99}")

MAX_AUTHORITY_CATEGORIES = 10

Operation = Literal["create", "update", "withdraw"]
OPERATIONS: tuple[str, ...] = ("create", "update", "withdraw")


class AuthorityCategory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rank: int = Field(ge=1, le=100)
    weight: float = Field(gt=0, le=10)
    description: str = Field("", max_length=200)


def default_authority() -> dict[str, AuthorityCategory]:
    return {
        "authoritative": AuthorityCategory(rank=3, weight=1.0),
        "reference": AuthorityCategory(rank=2, weight=0.7),
        "unverified": AuthorityCategory(rank=1, weight=0.4),
    }


class PolicyConfig(BaseModel):
    """One ``policies:`` entry. ``None`` means "the default of plan 3.3", resolved by ``KhConfig``."""

    model_config = ConfigDict(extra="forbid")
    group: str
    kind: Literal["record", "document"]
    sources: list[str]
    scope: list[str] = []
    content_types: list[str] = Field(default_factory=lambda: ["text/plain", "text/markdown"])
    authority: str | None = None
    max_authority: str | None = None
    labels: list[str] = []
    operations: list[Operation] = Field(default_factory=lambda: list(OPERATIONS))  # type: ignore[arg-type]
    publish: Literal["auto", "approval"] = "approval"
    on_update: Literal["publish", "publish_reduced", "approval"] | None = None
    reduced_authority: str | None = None
    on_source_delete: Literal["withdraw", "keep"] = "withdraw"
    approvers: str | None = None
    processing: str | None = None
    verification: Literal["none", "required"] = "none"
    override_approvers: str | None = None
    enhancement: EnhancementPolicy = Field(default_factory=EnhancementPolicy)

    @model_validator(mode="after")
    def _processing_rules(self) -> PolicyConfig:
        if self.verification == "required" and self.enhancement.promotion == "auto":
            raise ValueError("verification required cannot go with promotion auto")
        return self


@dataclass(frozen=True)
class PolicyRow:
    """A row of ``kh.policies`` (plan 3.3), fully resolved."""

    name: str
    audience: str
    kind: str
    sources: tuple[str, ...]
    scope: tuple[str, ...]
    content_types: tuple[str, ...]
    authority: str
    max_authority: str
    labels: tuple[str, ...]
    operations: tuple[str, ...]
    publish: str
    on_update: str | None
    reduced_authority: str | None
    on_source_delete: str
    approver_group: str
