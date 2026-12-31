"""Check a profile's options against Docling's own option models (plan 163, 3.6 and 3.14).

The walk never holds a list of option names: the fields come from ``model_fields`` of the installed
Docling at every depth, the kinds from the concrete subclasses of the option base classes. A new
option, kind or engine in an upgrade therefore needs no change here. Nothing in this module imports
a table or layout factory (they need torch); the option models alone are enough.
"""

from __future__ import annotations

import copy
import enum
import types
import typing
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel, ValidationError

from .model import Problem, ProfileError

# The modules that define option classes. Importing them registers their subclasses; none of them
# imports torch. This is a list of modules, not of option names.
_OPTION_MODULES = (
    "docling.datamodel.pipeline_options",
    "docling.datamodel.vlm_engine_options",
    "docling.datamodel.object_detection_engine_options",
    "docling.datamodel.image_classification_engine_options",
)

_FAILED = object()


class AmbiguousKindError(RuntimeError):
    """Two concrete classes answer to one kind below one base class: an upgrade changed the model."""


# ---------------------------------------------------------------------------------------------
# extends
# ---------------------------------------------------------------------------------------------


def _merge_maps(base: dict[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), dict):
            out[key] = _merge_maps(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def merge(name: str, profiles: Mapping[str, Any]) -> dict[str, Any]:
    """The profile ``name`` with its ``extends`` chain merged: maps merge, lists and scalars replace.

    ``profiles`` holds the built-in presets and the configured profiles under one namespace. A cycle
    and an unknown parent are problems, never silently cut.
    """
    chain: list[str] = []
    current = name
    while True:
        if current not in profiles:
            if current == name:
                problem = Problem(f"profiles.{name}", "unknown_profile", f"no profile named {name!r}")
                raise ProfileError([problem])
            child = chain[-1]
            raise ProfileError(
                [Problem(f"profiles.{child}.extends", "unknown_extends", f"no profile named {current!r}")]
            )
        if current in chain:
            cycle = " -> ".join([*chain[chain.index(current) :], current])
            raise ProfileError(
                [Problem(f"profiles.{chain[-1]}.extends", "extends_cycle", f"extends forms a cycle: {cycle}")]
            )
        body = profiles[current]
        if not isinstance(body, Mapping):
            raise ProfileError([Problem(f"profiles.{current}", "invalid_value", "a profile must be a map")])
        chain.append(current)
        parent = body.get("extends")
        if parent is None:
            break
        if not isinstance(parent, str):
            raise ProfileError(
                [Problem(f"profiles.{current}.extends", "invalid_value", "extends must be a profile name")]
            )
        current = parent
    merged: dict[str, Any] = {}
    for profile in reversed(chain):
        merged = _merge_maps(merged, {k: v for k, v in profiles[profile].items() if k != "extends"})
    return merged


# ---------------------------------------------------------------------------------------------
# kinds
# ---------------------------------------------------------------------------------------------


def _load_option_modules() -> None:
    import importlib

    for module in _OPTION_MODULES:
        importlib.import_module(module)


def _is_model(tp: Any) -> bool:
    return isinstance(tp, type) and issubclass(tp, BaseModel)


def _own_kind(cls: type[BaseModel]) -> str | None:
    kind = vars(cls).get("kind")
    return kind if isinstance(kind, str) and kind else None


def _engine_claims(cls: type[BaseModel]) -> tuple[list[str], list[str]]:
    """(exact, loose) values of ``engine_type`` that this class answers to.

    A ``Literal`` field claims its values exactly. A field typed by the whole enumeration (the API
    class serves several variants) claims, loosely, the values that no exact class takes.
    """
    if "engine_type" not in getattr(cls, "__annotations__", {}):
        return [], []
    info = cls.model_fields.get("engine_type")
    if info is None:
        return [], []
    annotation = info.annotation
    if get_origin(annotation) is Literal:
        return [str(getattr(v, "value", v)) for v in get_args(annotation)], []
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return [], [str(m.value) for m in annotation]
    return [], []


def _subclasses(base: type[BaseModel]) -> list[type[BaseModel]]:
    seen: list[type[BaseModel]] = []
    stack = [base]
    while stack:
        cls = stack.pop()
        if cls in seen:
            continue
        seen.append(cls)
        stack.extend(cls.__subclasses__())
    return seen


@dataclass
class _Kinds:
    """The concrete classes that may stand in for one declared base class."""

    base: type[BaseModel]
    by_kind: dict[str, type[BaseModel]] = field(default_factory=dict)
    by_engine: dict[str, type[BaseModel]] = field(default_factory=dict)

    def known(self) -> list[str]:
        return sorted({*self.by_kind, *self.by_engine})

    @property
    def empty(self) -> bool:
        return not self.by_kind and not self.by_engine

    @property
    def base_is_concrete(self) -> bool:
        return self.base in self.by_kind.values() or self.base in self.by_engine.values()


_KINDS: dict[type[BaseModel], _Kinds] = {}


def _kinds_of(base: type[BaseModel]) -> _Kinds:
    cached = _KINDS.get(base)
    if cached is not None:
        return cached
    _load_option_modules()
    kinds = _Kinds(base)
    loose: dict[str, list[type[BaseModel]]] = {}
    for cls in _subclasses(base):
        kind = _own_kind(cls)
        if kind is not None:
            if kind in kinds.by_kind:
                raise AmbiguousKindError(
                    f"{kinds.by_kind[kind].__name__} and {cls.__name__} both have kind {kind!r}"
                    f" below {base.__name__}"
                )
            kinds.by_kind[kind] = cls
        exact, wide = _engine_claims(cls)
        for value in exact:
            if value in kinds.by_engine:
                raise AmbiguousKindError(
                    f"{kinds.by_engine[value].__name__} and {cls.__name__} both have engine_type {value!r}"
                    f" below {base.__name__}"
                )
            kinds.by_engine[value] = cls
        if cls is not base:
            for value in wide:
                loose.setdefault(value, []).append(cls)
    for value, classes in loose.items():
        if value in kinds.by_engine:
            continue
        if len(classes) > 1:
            names = " and ".join(c.__name__ for c in classes)
            raise AmbiguousKindError(f"{names} both take engine_type {value!r} below {base.__name__}")
        kinds.by_engine[value] = classes[0]
    _KINDS[base] = kinds
    return kinds


# ---------------------------------------------------------------------------------------------
# annotations
# ---------------------------------------------------------------------------------------------


@dataclass
class _Plan:
    shape: str  # model, seq, map
    models: tuple[type[BaseModel], ...] = ()
    inner: _Plan | None = None


def _plan(annotation: Any) -> _Plan | None:
    """Where in a field's type a model that the profile may set sits; None for a plain value."""
    origin = get_origin(annotation)
    if origin is typing.Annotated:
        return _plan(get_args(annotation)[0])
    if origin is Union or origin is types.UnionType:
        members = [a for a in get_args(annotation) if a is not type(None)]
        models = tuple(m for m in members if _is_model(m))
        if models:
            return _Plan("model", models)
        for member in members:
            inner = _plan(member)
            if inner is not None:
                return inner
        return None
    if origin in (list, set, frozenset, tuple, typing.Sequence):
        args = get_args(annotation)
        inner = _plan(args[0]) if args else None
        return _Plan("seq", inner=inner) if inner else None
    if origin is dict or origin is Mapping:
        args = get_args(annotation)
        inner = _plan(args[1]) if len(args) == 2 else None
        return _Plan("map", inner=inner) if inner else None
    if _is_model(annotation):
        return _Plan("model", (annotation,))
    return None


# ---------------------------------------------------------------------------------------------
# the walk
# ---------------------------------------------------------------------------------------------


def _join(path: str, key: Any) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else str(key)


def _discriminator(value: Mapping[str, Any]) -> tuple[str, str] | None:
    for key in ("kind", "engine_type"):
        if key in value:
            raw = value[key]
            return key, str(getattr(raw, "value", raw))
    return None


def _pick(models: tuple[type[BaseModel], ...], value: dict[str, Any], path: str, problems: list[Problem]):
    """The concrete class that this map stands for, or None after a problem was recorded."""
    tables = [_kinds_of(m) for m in models]
    default = next((m for m, t in zip(models, tables, strict=True) if t.base_is_concrete), None)
    disc = _discriminator(value)
    if all(t.empty for t in tables):
        return models[0]
    if disc is None:
        if default is not None:
            return default
        known = sorted({k for t in tables for k in t.known()})
        problems.append(
            Problem(path, "missing_kind", f"needs kind or engine_type; known: {', '.join(known)}")
        )
        return None
    key, wanted = disc
    for table in tables:
        found = (table.by_kind if key == "kind" else table.by_engine).get(wanted)
        if found is not None:
            return found
    # The other axis may name it (a kind for an engine class is unusual but harmless to try).
    for table in tables:
        found = (table.by_engine if key == "kind" else table.by_kind).get(wanted)
        if found is not None:
            return found
    known = sorted({k for t in tables for k in t.known()})
    problems.append(
        Problem(_join(path, key), "unknown_kind", f"unknown {key} {wanted!r}; known: {', '.join(known)}")
    )
    return None


def _convert(plan: _Plan, value: Any, path: str, problems: list[Problem]) -> Any:
    if plan.shape == "model":
        if isinstance(value, dict):
            return _build_map(plan.models, value, path, problems)
        return value  # None, an instance or a wrong type: the upstream validation names it
    if plan.shape == "seq" and isinstance(value, list | tuple) and plan.inner is not None:
        items = [_convert(plan.inner, v, _join(path, i), problems) for i, v in enumerate(value)]
        return _FAILED if any(i is _FAILED for i in items) else items
    if plan.shape == "map" and isinstance(value, dict) and plan.inner is not None:
        out = {k: _convert(plan.inner, v, _join(path, k), problems) for k, v in value.items()}
        return _FAILED if any(i is _FAILED for i in out.values()) else out
    return value


def _discriminator_of(instance: BaseModel) -> tuple[str, str] | None:
    kind = _own_kind(type(instance)) or getattr(type(instance), "kind", None)
    if isinstance(kind, str) and kind:
        return "kind", kind
    engine = getattr(instance, "engine_type", None)
    if engine is not None:
        return "engine_type", str(getattr(engine, "value", engine))
    return None


def _overlay(existing: Any, value: Any) -> Any:
    """A preset's own value with the profile's keys laid over it; another kind replaces it whole."""
    if not isinstance(existing, BaseModel) or not isinstance(value, dict):
        return value
    disc = _discriminator(value)
    mine = _discriminator_of(existing)
    if disc is not None and mine is not None and disc[1] != mine[1]:
        return value
    base = dump(existing)
    if mine is not None:
        base.pop("kind", None)
        if mine[0] == "kind":
            base["kind"] = mine[1]
    merged = copy.deepcopy(base)
    for key, sub in value.items():
        merged[key] = _overlay_value(getattr(existing, key, None), merged.get(key), sub)
    return merged


def _overlay_value(existing: Any, current: Any, value: Any) -> Any:
    if isinstance(existing, BaseModel) and isinstance(value, dict):
        return _overlay(existing, value)
    if isinstance(current, dict) and isinstance(value, dict):
        return _merge_maps(current, value)
    return value


def _map_errors(exc: ValidationError, path: str, skip: set[str]) -> list[Problem]:
    out: list[Problem] = []
    for err in exc.errors():
        loc = err.get("loc", ())
        if loc and str(loc[0]) in skip and err.get("type") == "missing":
            continue
        where = path
        for part in loc:
            where = _join(where, part)
        code = "unknown_option" if err.get("type") == "extra_forbidden" else "invalid_value"
        out.append(Problem(where, code, str(err.get("msg", "invalid value"))))
    return out


def _build_map(
    models: tuple[type[BaseModel], ...], value: dict[str, Any], path: str, problems: list[Problem]
) -> Any:
    cls = _pick(models, value, path, problems)
    if cls is None:
        return _FAILED
    body = dict(value)
    if any(not _kinds_of(m).empty for m in models):
        body.pop("kind", None)  # a discriminator, not a field; the class was chosen by it
    return _build_class(cls, body, path, problems)


def _build_class(cls: type[BaseModel], value: dict[str, Any], path: str, problems: list[Problem]) -> Any:
    body = dict(value)
    fields = cls.model_fields
    preset: Any = None
    has_preset = hasattr(cls, "from_preset") and "preset" not in fields and "preset" in body
    if has_preset:
        preset = body.pop("preset")
    base_instance = None
    if has_preset:
        base_instance = _from_preset(cls, preset, {}, path, problems)
        if base_instance is None:
            return _FAILED
    failed: set[str] = set()
    converted: dict[str, Any] = {}
    start = len(problems)
    for key, raw in body.items():
        if key not in fields:
            message = f"{cls.__name__} has no option {key!r}"
            problems.append(Problem(_join(path, key), "unknown_option", message))
            failed.add(key)
            continue
        if base_instance is not None:
            raw = _overlay_value(getattr(base_instance, key, None), None, raw)
        plan = _plan(fields[key].annotation)
        item = _convert(plan, raw, _join(path, key), problems) if plan is not None else raw
        if item is _FAILED:
            failed.add(key)
        else:
            converted[key] = item
    if has_preset:
        if len(problems) > start:
            return _FAILED
        return _from_preset(cls, preset, converted, path, problems) or _FAILED
    try:
        instance = cls.model_validate(converted)
    except ValidationError as exc:
        found = _map_errors(exc, path, failed)
        problems.extend(found)
        return _FAILED
    return _FAILED if len(problems) > start else instance


def _from_preset(
    cls: type[BaseModel], preset: Any, overrides: dict[str, Any], path: str, problems: list[Problem]
) -> BaseModel | None:
    where = _join(path, "preset")
    ids = list(getattr(cls, "list_preset_ids", lambda: [])())
    if not isinstance(preset, str) or (ids and preset not in ids):
        problems.append(
            Problem(where, "unknown_preset", f"unknown preset {preset!r}; known: {', '.join(sorted(ids))}")
        )
        return None
    try:
        return cls.from_preset(preset, **overrides)  # type: ignore[attr-defined]
    except ValidationError as exc:
        problems.extend(_map_errors(exc, path, set()))
    except (KeyError, ValueError, TypeError) as exc:
        problems.append(Problem(path, "invalid_value", str(exc)))
    return None


def build(model: type[BaseModel], value: Any, path: str) -> BaseModel:
    """Build ``model`` from a profile's ``value``; every problem, not the first, in one ``ProfileError``.

    ``path`` is the dotted place of ``value`` in the profile, the prefix of every problem path.
    """
    problems: list[Problem] = []
    if not isinstance(value, dict):
        raise ProfileError([Problem(path, "invalid_value", "options must be a map")])
    result = _build_map((model,), value, path, problems)
    if problems or result is _FAILED:
        raise ProfileError(problems or [Problem(path, "invalid_value", "options cannot be built")])
    return result


# ---------------------------------------------------------------------------------------------
# dump
# ---------------------------------------------------------------------------------------------


def _plain(value: Any, unset: bool) -> Any:
    if isinstance(value, BaseModel):
        return dump(value, exclude_unset=unset)
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, dict):
        return {str(_plain(k, unset)): _plain(v, unset) for k, v in value.items()}
    if isinstance(value, set | frozenset):
        return sorted((_plain(v, unset) for v in value), key=repr)
    if isinstance(value, list | tuple):
        return [_plain(v, unset) for v in value]
    if isinstance(value, PurePath):
        return str(value)
    if hasattr(value, "unicode_string") and callable(value.unicode_string):
        return str(value)
    return value


def dump(instance: BaseModel, *, exclude_unset: bool = False) -> dict[str, Any]:
    """The instance as plain data; ``kind`` is written where the class has one.

    The complete dump is the effective configuration. ``exclude_unset`` leaves out what nobody set, so
    the result is what ``build`` accepts again: a default that is an instance of a subclass without a
    kind of its own has no name in a profile.
    """
    out: dict[str, Any] = {}
    kind = getattr(type(instance), "kind", None)
    if isinstance(kind, str) and kind:
        out["kind"] = kind
    names = set(type(instance).model_fields)
    if exclude_unset:
        names = (instance.model_fields_set & names) | ({"engine_type"} & names)  # engine_type names the class
    for name in type(instance).model_fields:
        if name in names:
            out[name] = _plain(instance.__dict__[name], exclude_unset)  # not getattr: deprecated fields warn
    return out
