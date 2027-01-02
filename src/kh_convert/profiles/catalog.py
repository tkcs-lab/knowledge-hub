"""The catalogue of options (plan 163, 3.6, "Which options are open"; ``GET /v2/catalog``).

For the installed Docling it lists, per content type, pipeline and stage, the option models a profile may
write, and for each model its kind, presets, defaults and JSON schema, and for each field the class it has
in ``classes``: open, typed (with its key table), a number, a reviewed switch, an option model, or closed
with its reason. Every field of every reachable model appears exactly once, under ``Class.field``; a field
without a class makes the catalogue refuse to build, so an upgrade cannot hide unreviewed options.

The upstream JSON schema omits the discriminator of a kind (``kind`` is a class variable, not a field), so
it is added, with the field it is read from. The status of each preset's model comes from the inventory:
a preset whose model is not provisioned is listed and marked, never silently dropped.
"""

from __future__ import annotations

import hashlib
import json
import warnings
from collections.abc import Mapping
from importlib import metadata
from typing import Any

from pydantic import BaseModel
from pydantic.json_schema import GenerateJsonSchema

from . import classes, walk
from .inventory import Inventory
from .security import SecurityPolicy

SCHEMA_VERSION = 1

IMAGES = ("image/png", "image/jpeg", "image/tiff")
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# content type -> pipeline -> (root of the pipeline options, root of the backend options or None)
STAGE = "recognition"


def _routes() -> dict[str, dict[str, tuple[type[BaseModel], type[BaseModel] | None]]]:
    from docling.datamodel.backend_options import (
        HTMLBackendOptions,
        MsExcelBackendOptions,
        MsPowerpointBackendOptions,
        MsWordBackendOptions,
        PdfBackendOptions,
    )
    from docling.datamodel.pipeline_options import (
        ConvertPipelineOptions,
        PdfPipelineOptions,
        VlmPipelineOptions,
    )

    paged = {"standard": (PdfPipelineOptions, None), "vlm": (VlmPipelineOptions, None)}
    return {
        "application/pdf": {
            "standard": (PdfPipelineOptions, PdfBackendOptions),
            "vlm": (VlmPipelineOptions, PdfBackendOptions),
        },
        **{mime: dict(paged) for mime in IMAGES},
        DOCX: {"simple": (ConvertPipelineOptions, MsWordBackendOptions)},
        PPTX: {"simple": (ConvertPipelineOptions, MsPowerpointBackendOptions)},
        XLSX: {"simple": (ConvertPipelineOptions, MsExcelBackendOptions)},
        "text/html": {"simple": (ConvertPipelineOptions, HTMLBackendOptions)},
    }


class _Schema(GenerateJsonSchema):
    """A field that JSON cannot describe (a class instance) is written as ``{}`` instead of failing."""

    def handle_invalid_for_json_schema(self, schema: Any, error_info: str) -> Any:  # noqa: ARG002
        return {"description": "not expressible as JSON schema"}


def _discriminator(cls: type[BaseModel]) -> dict[str, str] | None:
    kind = vars(cls).get("kind")
    if isinstance(kind, str) and kind:
        return {"field": "kind", "value": kind}
    engine = cls.model_fields.get("engine_type")
    if engine is not None and walk._engine_claims(cls)[0]:
        return {"field": "engine_type", "value": walk._engine_claims(cls)[0][0]}
    return None


def schema_of(cls: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema of an option model with its discriminator added."""
    document = cls.model_json_schema(schema_generator=_Schema)
    found = _discriminator(cls)
    if found is not None:
        document.setdefault("properties", {})[found["field"]] = {
            "const": found["value"],
            "type": "string",
            "description": "selects this model; written as the first key of the options",
        }
        document["x-discriminator"] = found
    return document


def _defaults(cls: type[BaseModel]) -> dict[str, Any] | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)  # upstream names its own deprecated fields
            return walk.dump(cls())
    except Exception:  # noqa: BLE001  # a model with a required field has no default instance
        return None


def _presets(cls: type, inventory: Inventory) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for preset in list(getattr(cls, "list_presets", lambda: [])()):
        spec = getattr(preset, "model_spec", None)
        repo = getattr(spec, "repo_id", None) or getattr(spec, "default_repo_id", None)
        revision = getattr(spec, "revision", None)
        status = inventory.status(repo, revision)
        entry = inventory.find(repo) if repo else None
        engine = getattr(preset, "default_engine_type", None)
        out.append(
            {
                "id": preset.preset_id,
                "name": getattr(preset, "name", preset.preset_id),
                "description": getattr(preset, "description", ""),
                "default_engine": str(getattr(engine, "value", engine)) if engine is not None else None,
                "model": {
                    "repo_id": repo,
                    "revision": entry.revision if entry is not None else revision,
                    "status": status,
                },
                "available": status in ("none", "provisioned", "external"),
                **({} if status in ("none", "provisioned", "external") else {"problem": "model_unavailable"}),
            }
        )
    return sorted(out, key=lambda p: p["id"])


def _field(model: type[BaseModel], name: str) -> dict[str, Any]:
    found = classes.classify(model, name)
    if found.rule == "unclassified":
        raise ValueError(f"{model.__name__}.{name} has no recorded class: {found.reason}")
    entry: dict[str, Any] = {"rule": found.rule, "reason": found.reason}
    if found.keys:
        entry["keys"] = {k: [getattr(t, "__name__", t) for t in spec] for k, spec in found.keys.items()}
    if found.rule == "model":
        kinds: dict[str, list[str]] = {}
        for declared in classes.models_of(model.model_fields[name].annotation):
            kinds[declared.__name__] = walk._kinds_of(declared).known()
        entry["kinds"] = kinds
    return entry


def _model(cls: type[BaseModel], inventory: Inventory) -> dict[str, Any]:
    reason = classes.closed_kind(cls)
    entry: dict[str, Any] = {
        "discriminator": _discriminator(cls),
        "closed": reason,
        "fields": {name: _field(cls, name) for name in cls.model_fields},
        "defaults": None if reason else _defaults(cls),
        "schema": schema_of(cls),
    }
    presets = [] if reason else _presets(cls, inventory)
    if presets:
        entry["presets"] = presets
    return entry


def catalog(
    policy: SecurityPolicy, inventory: Inventory, roots: tuple[type[BaseModel], ...] | None = None
) -> dict[str, Any]:
    """The catalogue of the installed version under ``policy`` and ``inventory``; plain JSON data."""
    routes = _routes()
    shown = roots or tuple(
        dict.fromkeys(r for pipelines in routes.values() for pair in pipelines.values() for r in pair if r)
    )
    models = {m.__name__: _model(m, inventory) for m in classes.reachable(shown)}
    content_types: dict[str, Any] = {}
    for mime, pipelines in routes.items():
        content_types[mime] = {"pipelines": {}}
        for pipeline, (options, backend) in pipelines.items():
            offered = pipeline != "vlm" or policy.vlm_available
            content_types[mime]["pipelines"][pipeline] = {
                "available": offered,
                **(
                    {}
                    if offered
                    else {"problem": "forbidden_by_policy", "reason": "the security policy does not offer it"}
                ),
                "stages": {
                    STAGE: {
                        "options": options.__name__,
                        "backend": backend.__name__ if backend else None,
                        "classes": sorted(
                            m.__name__ for m in classes.reachable(tuple(r for r in (options, backend) if r))
                        ),
                    }
                },
            }
    closed = {
        f"{name}.{field}": data["reason"]
        for name, model in models.items()
        for field, data in model["fields"].items()
        if data["rule"] == "closed"
    }
    return {
        "schema": SCHEMA_VERSION,
        "versions": {
            "docling": metadata.version("docling-slim"),
            "docling-core": metadata.version("docling-core"),
        },
        "policy": {
            "vlm_available": policy.vlm_available,
            "sends_pages_allowed": policy.allows_sends_pages,
            "ceilings": policy.ceilings.model_dump(),
        },
        "models": inventory.describe(),
        "content_types": content_types,
        "classes": models,
        "closed": dict(sorted(closed.items())),
        "closed_kinds": dict(classes.CLOSED_KINDS),
    }


def catalog_hash(document: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of a catalogue (sorted keys, no spaces, UTF-8)."""
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
