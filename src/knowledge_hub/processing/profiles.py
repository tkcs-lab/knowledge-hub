"""The ``processing:`` block of ``kh.yaml`` and the enhancement block of a policy (plan 163, 3.6, 3.8).

Pure data. A profile's option trees stay opaque here: the converter's resolver checks them against the
upstream models. This module only names profiles and says which one a policy selects.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PRESET_NAMES: tuple[str, ...] = (
    "legacy-v1",
    "native-standard",
    "native-quality",
    "granite-full",
    "reference-kh16-native",
    "reference-kh16-granite",
)
DEFAULT_PROFILE = "legacy-v1"
PROFILE_NAME_RE = re.compile(r"[a-z0-9-]{1,40}")
CONTENT_TYPE_RE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]{0,126}/[a-z0-9][a-z0-9!#$&^_.+-]{0,126}")

AUTO_REQUIRES = ("source_text_layer", "no_form_controls", "recognitions_agree")
MAX_PROFILES = 50


def known_profile(name: str, profiles: dict[str, Any]) -> bool:
    return name in PRESET_NAMES or name in profiles


class ProfilesConfig(BaseModel):
    """``processing:`` of ``kh.yaml``: a default profile per content type and the administrator's profiles."""

    model_config = ConfigDict(extra="forbid")
    defaults: dict[str, str] = Field(default_factory=dict)
    profiles: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _rules(self) -> ProfilesConfig:
        if len(self.profiles) > MAX_PROFILES:
            raise ValueError(f"processing.profiles has more than {MAX_PROFILES} entries")
        for name in self.profiles:
            if not PROFILE_NAME_RE.fullmatch(name):
                raise ValueError(f"processing.profiles.{name}: the name must be 1-40 of a-z, 0-9 and -")
            if name in PRESET_NAMES:
                raise ValueError(f"processing.profiles.{name}: the name belongs to a built-in profile")
        for content_type, name in self.defaults.items():
            if not CONTENT_TYPE_RE.fullmatch(content_type):
                raise ValueError(f"processing.defaults.{content_type}: not a content type")
            if not known_profile(name, self.profiles):
                raise ValueError(f"processing.defaults.{content_type}: unknown profile {name!r}")
        return self


class EnhancementPolicy(BaseModel):
    """``policies.<name>.enhancement`` (3.8). ``provisional`` not written means ``hold``."""

    model_config = ConfigDict(extra="forbid")
    mode: Literal["off", "on_request", "automatic"] = "off"
    profile: str | None = None
    provisional: Literal["hold", "allow"] = "hold"
    promotion: Literal["review", "auto"] = "review"
    auto_requires: list[Literal["source_text_layer", "no_form_controls", "recognitions_agree"]] = Field(
        default_factory=list
    )

    @field_validator("auto_requires")
    @classmethod
    def _unique(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values):
            raise ValueError("auto_requires lists a condition twice")
        return values

    @field_validator("profile")
    @classmethod
    def _profile(cls, value: str | None) -> str | None:
        if value is not None and not PROFILE_NAME_RE.fullmatch(value):
            raise ValueError(f"profile {value!r} is not a valid profile name")
        return value

    @model_validator(mode="after")
    def _rules(self) -> EnhancementPolicy:
        if self.mode != "off" and self.profile is None:
            raise ValueError(f"enhancement mode {self.mode} needs a profile")
        return self


def profile_for(content_type: str, policy: Any, profiles: ProfilesConfig | None = None) -> str:
    """The profile for a document: the policy's own, else the default for its content type, else legacy-v1."""
    chosen = getattr(policy, "processing", None)
    if chosen:
        return chosen
    if profiles is not None:
        named = profiles.defaults.get(content_type)
        if named:
            return named
    return DEFAULT_PROFILE
