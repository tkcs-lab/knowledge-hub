"""Resolve a profile for one content type (plan 163, 3.4 and 3.6, steps 1 to 8).

``resolve`` merges ``extends``, walks and builds the options with Docling's own models, holds them to
the security policy, checks that the models are in the inventory and that the format takes the
pipeline, and returns ``Resolved``: the built options, the redacted effective configuration, the
operational part (timeouts, threads, batch sizes) and the inputs of the recognition and derived
fingerprints. Nothing is hashed here, nothing is fetched and no recognizer is imported.

The derivation options (chunker, serializer, tokenizer) are defined here in the minimum that the
fingerprint needs; the derive stage owns what they do.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import metadata
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import catalog, classes, walk
from .inventory import Inventory, ModelEntry
from .model import Problem, ProfileError, Resolved
from .presets import LEGACY, PRESETS
from .security import DEFAULT_POLICY, SecurityPolicy

CONTRACT_MAJOR = 2
NORMALIZATION_VERSION = 1  # the version of the text normalization the chunk files promise
DERIVE_VERSION = 1  # raised with every change of what derive.py writes (plan 163, 3.18)

UNSUPPORTED_COMBINATION = "unsupported_combination"
UNSUPPORTED_CONTENT_TYPE = "unsupported_content_type"
MODEL_UNAVAILABLE = "model_unavailable"
RESERVED_NAME = "reserved_name"

TOKENIZERS: Mapping[str, str] = {"bge-m3": "BAAI/bge-m3"}

TESSDATA = "github.com/tesseract-ocr/tessdata_best"
TESSERACT_CONFIG = "github.com/tesseract-ocr/tesseract"
TESSERACT_KINDS = frozenset({"tesseract", "tesserocr"})
TABLE_MODELS: Mapping[str, str] = {
    "docling_tableformer": "docling-project/docling-models",
    "docling_tableformer_v2": "docling-project/TableFormerV2",
}
FORM_MODEL = "docling-project/docling-form-field-classifier"

# Values that cannot change the output: they go to ``operational``, never into a fingerprint.
OPERATIONAL_NAMES = frozenset(
    {
        "accelerator_options",
        "document_timeout",
        "timeout",
        "parser_threads",
        "ocr_batch_size",
        "layout_batch_size",
        "table_batch_size",
        "batch_size",
        "crop_batch_size",
        "batch_polling_interval_seconds",
        "queue_max_size",
        "max_pages_in_flight",
        "max_concurrent_results",
        "concurrency",
        "stage_shutdown_timeout_seconds",
    }
)

# Addresses, headers, credentials and paths never appear in an effective configuration.
HIDDEN_NAMES = frozenset(
    name for name, reason in classes.CLOSED_NAMES.items() if reason in (classes.ADDRESSES, classes.PATHS)
)

# Docling's enrichments: the switch and the options that name the model it needs.
ENRICHMENTS: Mapping[str, str] = {
    "do_picture_classification": "picture_classification_options",
    "do_picture_description": "picture_description_options",
    "do_chart_extraction": "chart_extraction_options",
    "do_code_enrichment": "code_formula_options",
    "do_formula_enrichment": "code_formula_options",
}

_PACKAGES = ("docling-slim", "docling-core", "docling-parse", "docling-ibm-models")


# ---------------------------------------------------------------------------------------------
# derivation options (defined here until the derive stage owns them)
# ---------------------------------------------------------------------------------------------

_STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)


class ChunkerOptions(BaseModel):
    model_config = _STRICT

    kind: Literal["hybrid"] = "hybrid"
    merge_peers: bool = True
    repeat_table_header: bool = True
    max_tokens: int = Field(512, gt=0, le=8192)


class SerializerParams(BaseModel):
    model_config = _STRICT

    compact_tables: bool = False


class SerializerOptions(BaseModel):
    model_config = _STRICT

    kind: Literal["chunking"] = "chunking"
    table: Literal["markdown", "triplets"] = "markdown"
    params: SerializerParams = SerializerParams()


class TokenizerOptions(BaseModel):
    model_config = _STRICT

    id: str = "bge-m3"


class DerivationOptions(BaseModel):
    model_config = _STRICT

    chunker: ChunkerOptions = ChunkerOptions()
    serializer: SerializerOptions = SerializerOptions()
    tokenizer: TokenizerOptions = TokenizerOptions()


@dataclass(frozen=True)
class Built:
    """What ``Resolved.options`` holds: the built pipeline and backend options and the derivation."""

    pipeline: BaseModel | None
    backend: BaseModel | None
    derivation: DerivationOptions | None


# ---------------------------------------------------------------------------------------------
# resolve
# ---------------------------------------------------------------------------------------------


def resolve(
    name: str,
    content_type: str,
    profiles: Mapping[str, Any] | None = None,
    *,
    policy: SecurityPolicy = DEFAULT_POLICY,
    inventory: Inventory,
    ocr_version: str | None = None,
) -> Resolved:
    """Resolve profile ``name`` (a built-in preset or one of ``profiles``) for ``content_type``.

    Raises ``ProfileError`` carrying every problem found. ``ocr_version`` is the version string of
    the OCR engine binary as the caller read it; it is one input of the recognition fingerprint.
    """
    book = _book(profiles)
    merged = _merged(name, book)
    here = f"processing.profiles.{name}"
    if merged.get("legacy") is True:
        return _legacy(name, content_type, merged, here)
    problems: list[Problem] = [
        Problem(f"{here}.{key}", "unknown_option", f"a profile has no option {key!r}")
        for key in sorted(set(merged) - {"recognition", "derivation"})
    ]
    rec = (merged.get("recognition") or {}).get(content_type)
    if rec is None:
        problems.append(
            Problem(
                f"{here}.recognition.{content_type}",
                UNSUPPORTED_CONTENT_TYPE,
                "the profile has no recognition for this content type",
            )
        )
        raise ProfileError(problems)
    base = f"{here}.recognition.{content_type}"
    pipeline, options, backend = _entry(rec, base, content_type, problems)
    if problems:
        raise ProfileError(problems)
    option_model, backend_model = catalog._routes()[content_type][pipeline]

    options = _local_defaults(options)
    found: list[Problem] = []
    found += policy.check(option_model, options, f"{base}.options", pipeline=pipeline)
    if backend is not None and backend_model is not None:
        found += policy.check(backend_model, backend, f"{base}.backend", pipeline=pipeline)
    built_options = _build(option_model, options, f"{base}.options", found)
    built_backend = _build(backend_model, backend, f"{base}.backend", found) if backend is not None else None
    derivation = _derivation(merged.get("derivation") or {}, f"{here}.derivation", found)
    if found:
        raise ProfileError(_unique(found))
    assert built_options is not None  # noqa: S101  # no problem found means every build succeeded

    found += policy.check_effective(built_options, f"{base}.options", pipeline=pipeline)
    if built_backend is not None:
        found += policy.check_effective(built_backend, f"{base}.backend", pipeline=pipeline)
    _pin(built_options, inventory)
    effective_options = walk.dump(built_options)
    used = _used_models(effective_options, pipeline, inventory, f"{base}.options", found)
    tokenizer = (
        _tokenizer(derivation, inventory, f"{here}.derivation.tokenizer", found) if derivation else None
    )
    if found:
        raise ProfileError(_unique(found))
    assert derivation is not None  # noqa: S101

    operational: dict[str, Any] = {}
    shown = _redact(_route_by_identity(effective_options, inventory), "", operational)
    shown_backend = _redact(walk.dump(built_backend), "backend", operational) if built_backend else None
    sends = policy.sends_pages(option_model, options, pipeline=pipeline)
    recognition = {
        "contract": CONTRACT_MAJOR,
        "content_type": content_type,
        "pipeline": pipeline,
        "options": shown,
        "backend": shown_backend,
        "versions": _versions(),
        "models": sorted(
            ({"repo_id": e.repo_id, "revision": e.revision} for e in used.models), key=lambda m: m["repo_id"]
        ),
        "ocr": used.ocr,
        "page_cap": policy.ceilings.pages,
    }
    if used.ocr is not None:
        recognition["ocr"] = {**used.ocr, "version": ocr_version}
    route_model = _route_model(effective_options, policy, inventory) if sends else None
    if route_model is not None:
        # only a profile that sends pages has it, so no native fingerprint changes (IR05)
        recognition["route_model"] = route_model
    derived_chunker = derivation.chunker.model_dump()
    budget = derived_chunker.pop("max_tokens")
    derived = {
        "serializer": derivation.serializer.model_dump(),
        "chunker": derived_chunker,
        "tokenizer": tokenizer,
        "token_budget": budget,
        "normalization_version": NORMALIZATION_VERSION,
        "derive_version": DERIVE_VERSION,
        "docling_core": _versions()["docling-core"],
    }
    effective = {
        "profile": name,
        "content_type": content_type,
        "pipeline": pipeline,
        "recognition": {"options": shown, "backend": shown_backend},
        "derivation": derivation.model_dump(),
        "sends_pages": sends,
    }
    if route_model is not None:
        effective["route_model"] = route_model
    return Resolved(
        profile=name,
        content_type=content_type,
        pipeline=pipeline,
        options=Built(built_options, built_backend, derivation),
        operational=operational,
        sends_pages=sends,
        models=(*used.models, *_tokenizer_entries(derivation, inventory)),
        effective=effective,
        recognition_input=recognition,
        derived_input=derived,
    )


# ---------------------------------------------------------------------------------------------
# steps 1 and 2: the book, extends, the entry of a content type
# ---------------------------------------------------------------------------------------------


def _book(profiles: Mapping[str, Any] | None) -> dict[str, Any]:
    clash = sorted(set(profiles or {}) & set(PRESETS))
    if clash:
        raise ProfileError(
            [
                Problem(f"processing.profiles.{n}", RESERVED_NAME, "the name belongs to a built-in preset")
                for n in clash
            ]
        )
    return {**copy.deepcopy(dict(profiles or {})), **copy.deepcopy(PRESETS)}


def _merged(name: str, book: Mapping[str, Any]) -> dict[str, Any]:
    merged = walk.merge(name, book)  # extends of the profile; also finds an unknown name or a cycle
    if "derivation" in merged:
        merged["derivation"] = _derivation_of(name, book, ())
    return merged


def _derivation_of(name: str, book: Mapping[str, Any], trail: tuple[str, ...]) -> dict[str, Any]:
    """The derivation of ``name``: the parent's first, then a nested ``extends`` (which starts over from
    the profile it names), then the profile's own keys."""
    if name in trail:
        cycle = " -> ".join([*trail[trail.index(name) :], name])
        raise ProfileError(
            [Problem(f"processing.profiles.{trail[-1]}.derivation.extends", "extends_cycle", cycle)]
        )
    body = book[name]
    parent = body.get("extends")
    acc = _derivation_of(parent, book, (*trail, name)) if isinstance(parent, str) else {}
    own = body.get("derivation")
    if not isinstance(own, Mapping):
        return acc
    if "extends" in own:
        target = own["extends"]
        if not isinstance(target, str) or target not in book:
            where = f"processing.profiles.{name}.derivation.extends"
            raise ProfileError([Problem(where, "unknown_extends", f"no profile named {target!r}")])
        acc = _derivation_of(target, book, (*trail, name))
    return walk._merge_maps(acc, {k: v for k, v in own.items() if k != "extends"})


def _legacy(name: str, content_type: str, merged: dict[str, Any], here: str) -> Resolved:
    extra = sorted(set(merged) - {"legacy"})
    if extra:
        raise ProfileError(
            [Problem(f"{here}.{k}", "unknown_option", f"{LEGACY} accepts no options") for k in extra]
        )
    return Resolved(
        profile=name,
        content_type=content_type,
        pipeline="legacy",
        options=Built(None, None, None),
        effective={"profile": name, "content_type": content_type, "pipeline": "legacy", "legacy": True},
        recognition_input={"contract": CONTRACT_MAJOR, "content_type": content_type, "pipeline": "legacy"},
        derived_input={"legacy": True},
    )


def _entry(rec: Any, base: str, content_type: str, problems: list[Problem]) -> tuple[str, Any, Any]:
    routes = catalog._routes().get(content_type)
    if routes is None:
        problems.append(Problem(base, UNSUPPORTED_CONTENT_TYPE, "the hub does not accept this content type"))
        return "", {}, None
    if not isinstance(rec, Mapping):
        problems.append(Problem(base, "invalid_value", "a recognition entry must be a map"))
        return "", {}, None
    problems += [
        Problem(f"{base}.{key}", "unknown_option", f"a recognition entry has no option {key!r}")
        for key in sorted(set(rec) - {"pipeline", "options", "backend"})
    ]
    pipeline = rec.get("pipeline")
    if pipeline not in routes:
        problems.append(
            Problem(
                f"{base}.pipeline",
                UNSUPPORTED_COMBINATION,
                f"{content_type} does not take the pipeline {pipeline!r}; it takes: "
                + ", ".join(sorted(routes)),
            )
        )
        return "", {}, None
    backend = rec.get("backend")
    if backend is not None and routes[pipeline][1] is None:
        problems.append(
            Problem(
                f"{base}.backend",
                UNSUPPORTED_COMBINATION,
                f"the pipeline {pipeline!r} has no backend options",
            )
        )
    return pipeline, rec.get("options") or {}, backend


def _local_defaults(options: Any) -> Any:
    """The transformers engine of the VLM loads in 8 bit by default, which needs a library that the
    image does not carry: a profile that picks it gets ``load_in_8bit: false`` unless it says otherwise."""
    if not isinstance(options, dict):
        return options
    engine = (options.get("vlm_options") or {}).get("engine_options")
    if isinstance(engine, dict) and engine.get("engine_type") == "transformers":
        options = copy.deepcopy(options)
        options["vlm_options"]["engine_options"].setdefault("load_in_8bit", False)
    return options


def _build(model: type[BaseModel] | None, value: Any, path: str, problems: list[Problem]) -> BaseModel | None:
    if model is None:
        return None
    try:
        return walk.build(model, value, path)
    except ProfileError as exc:
        problems.extend(exc.problems)
        return None


def _derivation(value: Any, path: str, problems: list[Problem]) -> DerivationOptions | None:
    if not isinstance(value, Mapping):
        problems.append(Problem(path, "invalid_value", "derivation must be a map"))
        return None
    try:
        derivation = DerivationOptions.model_validate(dict(value))
    except ValidationError as exc:
        problems.extend(walk._map_errors(exc, path, set()))
        return None
    ident = derivation.tokenizer.id
    if ident not in TOKENIZERS:
        known = ", ".join(sorted(TOKENIZERS))
        problems.append(
            Problem(f"{path}.tokenizer.id", "unknown_kind", f"unknown tokenizer {ident!r}; known: {known}")
        )
        return None
    return derivation


def derivation_options(name: str, profiles: Mapping[str, Any] | None = None) -> DerivationOptions:
    """The derivation of profile ``name`` (a built-in preset or one of ``profiles``), for the derive stage.

    It needs neither a content type, a policy nor an inventory: the derivation does not depend on the
    recognition. Raises ``ProfileError`` for an unknown name or an invalid derivation.
    """
    book = _book(profiles)
    here = f"processing.profiles.{name}"
    if name not in book:
        raise ProfileError([Problem(here, "unknown_profile", f"no profile named {name!r}")])
    found: list[Problem] = []
    derivation = _derivation(_derivation_of(name, book, ()), f"{here}.derivation", found)
    if derivation is None:
        raise ProfileError(_unique(found))
    return derivation


def _unique(problems: list[Problem]) -> list[Problem]:
    return list(dict.fromkeys(problems))


# ---------------------------------------------------------------------------------------------
# step 7: availability, the pinned commits
# ---------------------------------------------------------------------------------------------


def _pin(node: Any, inventory: Inventory) -> None:
    """Replace the revision ``main`` of every upstream preset by the inventory's commit, in place."""
    if isinstance(node, BaseModel):
        values = node.__dict__
        repo = values.get("repo_id") or values.get("default_repo_id")
        if isinstance(repo, str) and values.get("revision") in (None, "main"):
            entry = inventory.find(repo)
            if entry is not None:
                values["revision"] = entry.revision
        children: Any = values.values()
    elif isinstance(node, dict):
        children = node.values()
    elif isinstance(node, list | tuple):
        children = node
    else:
        return
    for child in children:
        _pin(child, inventory)


@dataclass(frozen=True)
class _Used:
    models: tuple[ModelEntry, ...]
    ocr: dict[str, Any] | None


def _spec_repo(options: Any) -> str | None:
    spec = options.get("model_spec") if isinstance(options, dict) else None
    if isinstance(spec, dict):
        repo = spec.get("repo_id") or spec.get("default_repo_id")
        return repo if isinstance(repo, str) else None
    return None


def _used_models(
    options: dict[str, Any], pipeline: str, inventory: Inventory, path: str, problems: list[Problem]
) -> _Used:
    """The models and the OCR data that this configuration uses; a missing one is ``model_unavailable``."""
    wanted: list[tuple[str, str]] = []  # (repo, where)
    ocr: dict[str, Any] | None = None
    if pipeline == "vlm":
        repo = _spec_repo(options.get("vlm_options"))
        if repo:
            wanted.append((repo, f"{path}.vlm_options"))
    if pipeline == "standard":
        layout = _spec_repo(options.get("layout_options"))
        if layout:
            wanted.append((layout, f"{path}.layout_options"))
        if options.get("do_table_structure"):
            kind = (options.get("table_structure_options") or {}).get("kind")
            if kind in TABLE_MODELS:
                wanted.append((TABLE_MODELS[kind], f"{path}.table_structure_options"))
        if options.get("extract_form_fields") and options.get("form_field_keying") == "classifier":
            wanted.append((FORM_MODEL, f"{path}.form_field_keying"))
        if options.get("do_ocr"):
            ocr = _ocr(options.get("ocr_options") or {}, inventory, f"{path}.ocr_options", problems)
        for switch, block in ENRICHMENTS.items():
            repo = _spec_repo(options.get(block))
            if options.get(switch) and repo:
                wanted.append((repo, f"{path}.{block}"))
    entries: list[ModelEntry] = []
    for repo, where in wanted:
        found = inventory.find(repo)
        if found is None:
            problems += inventory.check(repo, None, where)
        elif found not in entries:
            entries.append(found)
    return _Used(tuple(entries), ocr)


def _ocr(
    options: dict[str, Any], inventory: Inventory, path: str, problems: list[Problem]
) -> dict[str, Any] | None:
    kind = options.get("kind")
    if kind not in TESSERACT_KINDS:
        problems.append(
            Problem(f"{path}.kind", MODEL_UNAVAILABLE, f"the OCR engine {kind!r} has no provisioned data")
        )
        return None
    languages = [str(lang) for lang in options.get("lang") or []]
    data = inventory.find(TESSDATA)
    config = inventory.find(TESSERACT_CONFIG)
    for repo, entry in ((TESSDATA, data), (TESSERACT_CONFIG, config)):
        if entry is None:
            problems += inventory.check(repo, None, f"{path}.kind")
    if data is None or config is None:
        return None
    hashes = {f.path: f.sha256 for f in data.files if f.path.split(".")[0] in languages}
    for lang in languages:
        if f"{lang}.traineddata" not in hashes:
            problems.append(Problem(f"{path}.lang", MODEL_UNAVAILABLE, f"no language data for {lang!r}"))
    hashes.update({f.path: f.sha256 for f in config.files})
    return {
        "engine": kind,
        "revisions": {TESSDATA: data.revision, TESSERACT_CONFIG: config.revision},
        "data": dict(sorted(hashes.items())),
    }


def _tokenizer_entries(derivation: DerivationOptions, inventory: Inventory) -> tuple[ModelEntry, ...]:
    entry = inventory.find(TOKENIZERS.get(derivation.tokenizer.id, ""))
    return (entry,) if entry is not None else ()


def _tokenizer(
    derivation: DerivationOptions | None, inventory: Inventory, path: str, problems: list[Problem]
) -> dict[str, Any] | None:
    if derivation is None:
        return None
    ident = derivation.tokenizer.id
    entry = inventory.find(TOKENIZERS[ident])
    if entry is None:
        problems += inventory.check(TOKENIZERS[ident], None, f"{path}.id")
        return None
    return {
        "id": ident,
        "repo_id": entry.repo_id,
        "revision": entry.revision,
        "files": {f.path: f.sha256 for f in sorted(entry.files, key=lambda f: f.path)},
    }


# ---------------------------------------------------------------------------------------------
# step 8: the redacted effective configuration
# ---------------------------------------------------------------------------------------------


def _route_by_identity(options: dict[str, Any], inventory: Inventory) -> dict[str, Any]:
    """The route of an API engine is the administrator's; the configuration shows the model instead."""
    out = copy.deepcopy(options)
    vlm = out.get("vlm_options")
    engine = vlm.get("engine_options") if isinstance(vlm, dict) else None
    if isinstance(engine, dict) and engine.get("engine_type") == "api":
        repo = _spec_repo(vlm)
        entry = inventory.find(repo) if repo else None
        vlm["engine_options"] = {
            "engine_type": "api",
            "model": {"repo_id": repo, "revision": entry.revision if entry else None},
        }
    return out


def _route_model(options: dict[str, Any], policy: SecurityPolicy, inventory: Inventory) -> dict[str, Any]:
    """The identity of the model that the pages of the enhancement route go to, in three distinct parts.

    - ``configured``: the model of the profile's Docling preset, with the revision the inventory pins;
    - ``approved``: the name, revision and runtime release of the security policy (the administrator's
      declaration, ``SecurityPolicy.approved_model``), or null;
    - ``selected``: which of the two the route's requests name. Every page names ``approved.name`` when the
      policy has one (``recognize._route_params``), else the preset's name.

    Nothing here is observed from the model and nothing attests its weights (``attestation: none``). The
    address and the token of the route are not part of it: a changed key or a rotated token changes no
    fingerprint, a changed model name, revision or runtime does."""
    vlm = options.get("vlm_options")
    repo = _spec_repo(vlm)
    entry = inventory.find(repo) if repo else None
    approved = policy.approved_model()
    return {
        "configured": {"repo_id": repo, "revision": entry.revision if entry else None},
        "approved": approved,
        "selected": "approved" if approved is not None else "configured",
        "attestation": "none",
    }


def _redact(node: Any, path: str, operational: dict[str, Any]) -> Any:
    """Drop addresses, headers and paths; move what cannot change the output to ``operational``."""
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for key, value in node.items():
            where = f"{path}.{key}" if path else key
            if key in HIDDEN_NAMES:
                continue
            if key in OPERATIONAL_NAMES:
                operational[where] = value
                continue
            out[key] = _redact(value, where, operational)
        return out
    if isinstance(node, list):
        return [_redact(item, path, operational) for item in node]
    return node


def _versions() -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for package in _PACKAGES:
        try:
            out["docling" if package == "docling-slim" else package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            out["docling" if package == "docling-slim" else package] = None
    return out


__all__ = ["Built", "DerivationOptions", "derivation_options", "resolve"]
