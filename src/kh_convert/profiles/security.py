"""The converter's security policy and the filter that holds a profile to it (plan 163, 3.6).

The policy is the administrator's, read-only in the converter (``KHC_SECURITY_FILE``, rendered by
``khctl`` from ``deployment.yaml``): whether the VLM pipeline is available, the approved gate route, the
model inventory, and the ceilings. No profile, document or API call can change it. ``check`` walks a
profile's options with Docling's own models, the way the walk builds them, before anything is built:

- a closed field or kind is ``forbidden_by_policy``, a field without a recorded class
  ``unclassified_option`` (see ``classes``);
- a number above its ceiling is ``over_limit``, never reduced in silence;
- an API engine is legal in one place only, ``vlm_options`` of the ``vlm`` pipeline, and only when the
  policy has a gate route; anywhere else, in ``engine_overrides`` and ``api_overrides`` included, it is
  ``forbidden_by_policy``. A KServe engine is refused everywhere.

Every problem carries the dotted path of the profile value. The built-in default policy offers no VLM
pipeline and no route, so it forbids every profile that sends pages.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from . import classes, walk
from .model import Problem, ProfileError

FORBIDDEN = "forbidden_by_policy"
UNCLASSIFIED = "unclassified_option"
OVER_LIMIT = "over_limit"

# Option classes that send pages to an address (matched by exact name against the class and its bases).
API_KINDS = frozenset({"ApiVlmEngineOptions", "ApiVlmOptions", "PictureDescriptionApiOptions"})
KSERVE_KINDS = frozenset({"KserveV2OptionsMixin"})

# The places of the vlm pipeline where an API engine is legal, as field names from the pipeline's options.
API_PLACES = frozenset(
    {
        ("vlm_options",),
        ("vlm_options", "engine_options"),
        ("vlm_options", "model_spec", "engine_overrides"),
        ("vlm_options", "model_spec", "api_overrides"),
    }
)
OVERRIDE_MAPS = frozenset({"engine_overrides", "api_overrides"})

# The ceiling of each capped option, by exact field name. ``scale`` is the OCR scale on an OCR kind and
# an image scale everywhere else.
FIELD_CEILINGS: Mapping[str, str] = {
    "document_timeout": "document_timeout",
    "num_threads": "threads",
    "parser_threads": "parser_threads",
    "images_scale": "images_scale",
    "layout_batch_size": "batch_size",
    "ocr_batch_size": "batch_size",
    "table_batch_size": "batch_size",
    "batch_size": "batch_size",
    "crop_batch_size": "batch_size",
    "queue_max_size": "queue_size",
    "max_pages_in_flight": "queue_size",
    "max_concurrent_results": "queue_size",
    "concurrency": "concurrency",
    "max_image_pixels": "max_image_pixels",
    "max_new_tokens": "max_new_tokens",
    "max_total_bytes": "archive_bytes",
    "max_file_bytes": "archive_bytes",
    "max_member_count": "archive_members",
}

_STRICT = ConfigDict(strict=True, extra="forbid", frozen=True)


class Ceilings(BaseModel):
    """The largest value a profile or a job may ask for. The defaults admit both reference profiles."""

    model_config = _STRICT

    document_timeout: float = Field(7200.0, gt=0)
    threads: int = Field(16, gt=0)
    parser_threads: int = Field(16, gt=0)
    images_scale: float = Field(4.0, gt=0)
    ocr_scale: float = Field(4.0, gt=0)
    batch_size: int = Field(64, gt=0)
    queue_size: int = Field(1000, gt=0)
    concurrency: int = Field(8, gt=0)
    max_image_pixels: int = Field(178_956_970, gt=0)
    max_new_tokens: int = Field(16384, gt=0)
    pages: int = Field(5000, gt=0)
    archive_bytes: int = Field(1 << 30, gt=0)
    archive_members: int = Field(100_000, gt=0)


class SecurityPolicy(BaseModel):
    """The administrator's security policy of one converter."""

    model_config = _STRICT

    vlm_available: bool = False
    gate_route: str | None = Field(None, min_length=1)
    # the model name of the approved route (converter.enhancement.model): every page to ``gate_route`` names
    # it, whatever name the profile's Docling preset has, so a page and the conformance probe name the same
    # model and the gate's exact match decides both (p32b); only with ``gate_route``
    gate_model: str | None = Field(None, min_length=1, max_length=256)
    # what the administrator declares about the model behind that name (converter.enhancement.model_revision
    # and .model_runtime): the revision of its weights and the release of the runtime that serves it. Both are
    # declarations of the approval, not observations and no attestation of the weights; with ``gate_model``
    # they are the approved identity that the recognition fingerprint of a profile that sends pages names
    gate_model_revision: str | None = Field(None, min_length=1, max_length=200, pattern=r"^[\x21-\x7e]+$")
    gate_model_runtime: str | None = Field(None, min_length=1, max_length=300, pattern=r"^[\x20-\x7e]+$")
    model_paths: tuple[str, ...] = ()
    extra_manifest_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    ceilings: Ceilings = Ceilings()

    @model_validator(mode="after")
    def _declared_with_a_model(self) -> SecurityPolicy:
        if self.gate_model is None and (self.gate_model_revision or self.gate_model_runtime):
            raise ValueError("gate_model_revision and gate_model_runtime need gate_model")
        return self

    def approved_model(self) -> dict[str, Any] | None:
        """The approved identity of the route's model: the name every page names, with the revision and the
        runtime release the administrator declared (null where none is declared). None without a name."""
        if self.gate_model is None:
            return None
        return {
            "name": self.gate_model,
            "revision": self.gate_model_revision,
            "runtime": self.gate_model_runtime,
        }

    @classmethod
    def from_json(cls, text: str | bytes) -> SecurityPolicy:
        """The policy from its JSON text; an unknown key or a value of a wrong type is an error."""
        return cls.model_validate_json(text)

    @classmethod
    def load(cls, path: Path) -> SecurityPolicy:
        """The policy from the file that ``KHC_SECURITY_FILE`` names."""
        return cls.from_json(path.read_bytes())

    @property
    def allows_sends_pages(self) -> bool:
        """Whether a profile may send pages: only through the approved gate route of the VLM pipeline."""
        return self.vlm_available and self.gate_route is not None

    def check(self, model: type[BaseModel], value: Any, path: str, *, pipeline: str) -> list[Problem]:
        """Every problem of the profile ``value`` for ``model`` under this policy; empty when it may run.

        ``value`` is the profile's options after ``extends`` is merged, before the walk builds them.
        """
        return self._run(model, value, path, pipeline, written=True).problems

    def check_effective(self, instance: BaseModel, path: str, *, pipeline: str) -> list[Problem]:
        """Ceilings and the place of API engines in a built configuration, presets' values included."""
        return self._run(type(instance), walk.dump(instance), path, pipeline, written=False).problems

    def sends_pages(self, model: type[BaseModel], value: Any, *, pipeline: str) -> bool:
        """Whether the profile asks for an API engine at the one place where it is legal."""
        return self._run(model, value, "", pipeline, written=True).sends_pages

    def check_operational(self, values: Mapping[str, Any], path: str) -> list[Problem]:
        """Operational numbers named by their ceiling (``pages``, ``document_timeout``, ...)."""
        problems: list[Problem] = []
        known = Ceilings.model_fields
        for name, value in values.items():
            if name not in known:
                problems.append(Problem(walk._join(path, name), UNCLASSIFIED, f"no ceiling named {name!r}"))
                continue
            _limit(self.ceilings, name, value, walk._join(path, name), problems)
        return problems

    def require(self, model: type[BaseModel], value: Any, path: str, *, pipeline: str) -> None:
        """``check`` that raises a ``ProfileError`` with every problem."""
        problems = self.check(model, value, path, pipeline=pipeline)
        if problems:
            raise ProfileError(problems)

    def _run(self, model: type[BaseModel], value: Any, path: str, pipeline: str, *, written: bool) -> _State:
        state = _State(self, pipeline, written)
        if pipeline == "vlm" and not self.vlm_available:
            state.add(path, FORBIDDEN, "the security policy does not offer the vlm pipeline")
        if isinstance(value, Mapping):
            state.model((model,), value, path, ())
        return state


DEFAULT_POLICY = SecurityPolicy()


def load_policy(path: Path | None) -> SecurityPolicy:
    """The policy at ``path``; the built-in default, which forbids sending pages, without one."""
    if path is None:
        return DEFAULT_POLICY
    try:
        return SecurityPolicy.load(path)
    except (OSError, ValidationError, json.JSONDecodeError) as exc:
        raise ValueError(f"the security policy cannot be read: {type(exc).__name__}") from None


# ---------------------------------------------------------------------------------------------
# the walk of the filter
# ---------------------------------------------------------------------------------------------


def _upstream_names(cls: type) -> set[str]:
    return {c.__name__ for c in cls.__mro__ if c.__module__.split(".")[0] == "docling"}


def _limit(ceilings: Ceilings, ceiling: str, value: Any, path: str, problems: list[Problem]) -> None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return  # None leaves the default; another type is for the upstream validation
    cap = getattr(ceilings, ceiling)
    if value > cap:
        problems.append(Problem(path, OVER_LIMIT, f"{value} is above the ceiling {ceiling} of {cap}"))


def _engine_word(value: Any) -> str:
    return str(getattr(value, "value", value))


@dataclass
class _State:
    policy: SecurityPolicy
    pipeline: str
    written: bool
    problems: list[Problem] = field(default_factory=list)
    sends_pages: bool = False

    def add(self, path: str, code: str, message: str) -> None:
        self.problems.append(Problem(path, code, message))

    def _api_place(self, trail: tuple[str, ...]) -> bool:
        return self.pipeline == "vlm" and trail in API_PLACES

    def _api(self, trail: tuple[str, ...], path: str, what: str) -> None:
        if not self._api_place(trail):
            self.add(path, FORBIDDEN, f"{what} is accepted only at vlm_options of the vlm pipeline")
        elif not self.policy.allows_sends_pages:
            self.add(path, FORBIDDEN, f"the security policy forbids {what}: no approved route")
        else:
            self.sends_pages = True

    def model(
        self, models: tuple[type[BaseModel], ...], value: Mapping[str, Any], path: str, trail: tuple[str, ...]
    ) -> None:
        scratch: list[Problem] = []
        cls = walk._pick(models, dict(value), path, scratch)
        if cls is None:
            return  # an unknown or missing kind: the walk reports it
        names = _upstream_names(cls)
        if names & KSERVE_KINDS:
            self.add(path, FORBIDDEN, f"{cls.__name__}: a KServe engine is never accepted")
            return
        if names & API_KINDS:
            self._api(trail, path, f"an API engine ({cls.__name__})")
        reason = classes.closed_kind(cls)
        if reason is not None:
            if self.written:
                self.add(path, FORBIDDEN, f"{cls.__name__} is closed: {reason}")
            return
        fields = cls.model_fields
        for name, raw in value.items():
            if name not in fields:
                continue  # kind, preset or an unknown option: the walk handles each
            self.field(cls, name, raw, walk._join(path, name), (*trail, name))

    def field(self, cls: type[BaseModel], name: str, raw: Any, path: str, trail: tuple[str, ...]) -> None:
        found = classes.classify(cls, name)
        if found.rule == "closed":
            if self.written:
                self.add(path, FORBIDDEN, f"{name} is closed: {found.reason}")
            return
        if found.rule == "unclassified":
            if self.written:
                self.add(path, UNCLASSIFIED, f"{cls.__name__}.{name} has no recorded class: {found.reason}")
            return
        if found.rule == "number":
            self.number(cls, name, raw, path)
        elif found.rule == "typed":
            self.typed(found, raw, path)
        elif found.rule == "model":
            self.nested(walk._plan(cls.model_fields[name].annotation), name, raw, path, trail)

    def number(self, cls: type[BaseModel], name: str, raw: Any, path: str) -> None:
        ceiling = FIELD_CEILINGS.get(name)
        if name == "scale":
            ceiling = "ocr_scale" if "OcrOptions" in _upstream_names(cls) else "images_scale"
        if ceiling is not None:
            _limit(self.policy.ceilings, ceiling, raw, path, self.problems)

    def typed(self, found: classes.Classification, raw: Any, path: str) -> None:
        if not isinstance(raw, Mapping):
            return  # the upstream validation names a wrong type
        for key, item in raw.items():
            where = walk._join(path, key)
            spec = found.keys.get(key)
            if spec is None:
                if self.written:
                    self.add(where, UNCLASSIFIED, f"{key!r} is not in the key table: {found.reason}")
                continue
            if not classes.fits(item, spec):
                self.add(where, "invalid_value", f"{key!r} takes {', '.join(map(_spec_name, spec))}")
            elif key in FIELD_CEILINGS:
                _limit(self.policy.ceilings, FIELD_CEILINGS[key], item, where, self.problems)

    def nested(self, plan: walk._Plan | None, name: str, raw: Any, path: str, trail: tuple[str, ...]) -> None:
        """A value of model shape, laid out as the walk lays it out (``walk._plan`` of the annotation)."""
        if plan is None:
            return
        if plan.shape == "model":
            if isinstance(raw, Mapping):
                self.model(plan.models, raw, path, trail)
        elif plan.shape == "seq" and isinstance(raw, list | tuple):
            for index, item in enumerate(raw):
                self.nested(plan.inner, name, item, walk._join(path, index), trail)
        elif plan.shape == "map" and isinstance(raw, Mapping):
            for key, item in raw.items():
                where = walk._join(path, _engine_word(key))
                if name in OVERRIDE_MAPS:
                    self.override(_engine_word(key), where, trail)
                self.nested(plan.inner, name, item, where, trail)

    def override(self, engine: str, path: str, trail: tuple[str, ...]) -> None:
        """A key of ``engine_overrides`` or ``api_overrides`` that names an engine."""
        if not self.written:
            return  # a preset's own overrides for engines it does not run are no request
        if "kserve" in engine:
            self.add(path, FORBIDDEN, "a KServe engine is never accepted")
        elif engine.startswith("api"):
            self._api(trail, path, f"an API engine ({engine})")


def _spec_name(item: Any) -> str:
    return item.__name__ if isinstance(item, type) else repr(item)
