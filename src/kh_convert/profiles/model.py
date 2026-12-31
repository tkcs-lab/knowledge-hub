"""The value types of profile resolution (plan 163, 3.14)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Problem:
    """One thing wrong in a profile: where (a dotted path), what (a stable code) and a message."""

    path: str
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"path": self.path, "code": self.code, "message": self.message}


class ProfileError(Exception):
    """A profile that cannot be used; carries every problem found, never only the first."""

    def __init__(self, problems: list[Problem] | tuple[Problem, ...]) -> None:
        self.problems: tuple[Problem, ...] = tuple(problems)
        super().__init__("; ".join(f"{p.path}: {p.code}: {p.message}" for p in self.problems))


@dataclass(frozen=True)
class Resolved:
    """A profile resolved for one content type: the built options and everything the identities need."""

    profile: str
    content_type: str
    pipeline: str
    options: Any
    operational: dict[str, Any] = field(default_factory=dict)
    sends_pages: bool = False
    models: tuple[Any, ...] = ()
    effective: dict[str, Any] = field(default_factory=dict)
    recognition_input: dict[str, Any] = field(default_factory=dict)
    derived_input: dict[str, Any] = field(default_factory=dict)
