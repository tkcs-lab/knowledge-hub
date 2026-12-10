"""The OpenAPI 3.1 document of a route list (plan 115, 3.8). Deterministic: every dict is sorted by key."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, TypeAdapter

from knowledge_hub.api.contract import ApiRoute
from knowledge_hub.api.models import ErrorAnswer

_REF = "#/components/schemas/{model}"
_PATH_PARAM = re.compile(r"\{([^}]+)\}")


def _schema(model: type[BaseModel], components: dict[str, Any]) -> dict[str, Any]:
    """The schema of ``model`` with its definitions lifted into ``components``."""
    schema = TypeAdapter(model).json_schema(ref_template=_REF)
    for name, definition in schema.pop("$defs", {}).items():
        components[name] = definition
    components[model.__name__] = schema
    return {"$ref": _REF.format(model=model.__name__)}


def _query_parameters(model: type[BaseModel], components: dict[str, Any]) -> list[dict[str, Any]]:
    _schema(model, components)
    props = components[model.__name__].get("properties", {})
    required = set(components[model.__name__].get("required", []))
    return [
        {"in": "query", "name": name, "required": name in required, "schema": prop}
        for name, prop in props.items()
    ]


def _sort(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _sort(value[k]) for k in sorted(value)}
    if isinstance(value, list):
        return [_sort(v) for v in value]
    return value


def build_openapi(routes: list[ApiRoute], title: str) -> dict[str, Any]:
    components: dict[str, Any] = {}
    paths: dict[str, dict[str, Any]] = {}
    for route in routes:
        parameters: list[dict[str, Any]] = [
            {"in": "path", "name": name, "required": True, "schema": {"type": "string", "format": "uuid"}}
            if name in ("id", "rev")
            else {"in": "path", "name": name, "required": True, "schema": {"type": "string"}}
            for name in _PATH_PARAM.findall(route.path)
        ]
        if route.params_model is not None:
            parameters += _query_parameters(route.params_model, components)
        responses: dict[str, Any] = {
            "default": {
                "description": "Error",
                "content": {"application/json": {"schema": _schema(ErrorAnswer, components)}},
            }
        }
        if route.answer_model is None:
            responses["200"] = {
                "description": "The original bytes",
                "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
            }
        else:
            responses["200"] = {
                "description": "OK",
                "content": {"application/json": {"schema": _schema(route.answer_model, components)}},
            }
        operation: dict[str, Any] = {
            "summary": route.summary,
            "operationId": _operation_id(route),
            "parameters": parameters,
            "responses": responses,
        }
        if route.body_model is not None:
            operation["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": _schema(route.body_model, components)}},
            }
        paths.setdefault(route.path, {})[route.method.lower()] = operation
    doc = {
        "openapi": "3.1.0",
        "info": {"title": title, "version": "1"},
        "paths": paths,
        "components": {"schemas": components},
    }
    return _sort(doc)  # type: ignore[no-any-return]


def _operation_id(route: ApiRoute) -> str:
    words = re.sub(r"\{([^}]+)\}", r"by_\1", route.path.removeprefix("/api/v1/"))
    return route.method.lower() + "_" + re.sub(r"\W+", "_", words).strip("_")
