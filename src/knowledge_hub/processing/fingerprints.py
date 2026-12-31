"""Fingerprints and identities of the staged pipeline (plan 3.4).

A configuration fingerprint says how a stage was asked to work and never names a result. An identity says
what happened. All are SHA-256 of canonical JSON. The hub computes the identities itself from the bytes it
received; nothing here takes a hash from the converter on trust.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

_RECOGNITION_VERSIONS = ("docling", "docling_core", "docling_parse", "docling_ibm_models")


def _plain(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("a non-finite number has no canonical form")
        return value
    if isinstance(value, Mapping):
        if not all(isinstance(k, str) for k in value):
            raise TypeError("canonical JSON keys are strings")
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted((_plain(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    raise TypeError(f"no canonical form for {type(value).__name__}")


def canonical(value: Any) -> bytes:
    """Sorted keys, no spaces, UTF-8, floats by ``repr``, sets sorted."""
    return json.dumps(
        _plain(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _digest(kind: str, body: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical({"kind": kind, **body})).hexdigest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def recognition(
    *,
    contract_major: int,
    content_type: str,
    pipeline: str,
    options: Mapping[str, Any],
    versions: Mapping[str, str],
    models: Iterable[Mapping[str, str]],
    ocr_version: str,
    ocr_data_hashes: Mapping[str, str],
    page_cap: int,
) -> str:
    """``options`` are the resolved options after presets and defaults; ``models`` only those the
    profile uses (a changed unused model changes nothing)."""
    missing = [k for k in _RECOGNITION_VERSIONS if k not in versions]
    if missing:
        raise ValueError(f"missing versions: {', '.join(missing)}")
    return _digest(
        "recognition",
        {
            "contract_major": contract_major,
            "content_type": content_type,
            "pipeline": pipeline,
            "options": options,
            "versions": {k: versions[k] for k in _RECOGNITION_VERSIONS},
            "models": sorted(
                ({"id": m["id"], "revision": m["revision"]} for m in models),
                key=lambda m: (m["id"], m["revision"]),
            ),
            "ocr": {"version": ocr_version, "data": ocr_data_hashes},
            "page_cap": page_cap,
        },
    )


def derived(
    *,
    serializer: str,
    chunker: str,
    tokenizer: str,
    tokenizer_hash: str,
    token_budget: int,
    normalization_version: int,
    docling_core: str,
) -> str:
    """Independent of the recognition: the same native document derives to the same files."""
    return _digest(
        "derived",
        {
            "serializer": serializer,
            "chunker": chunker,
            "tokenizer": tokenizer,
            "tokenizer_hash": tokenizer_hash,
            "token_budget": token_budget,
            "normalization_version": normalization_version,
            "docling_core": docling_core,
        },
    )


def index(*, provider: str, model: str, dimension: int, schema_version: int) -> str:
    return _digest(
        "index",
        {"provider": provider, "model": model, "dimension": dimension, "schema_version": schema_version},
    )


def assessment(*, quality_version: int, check_set_version: int) -> str:
    return _digest("assessment", {"quality_version": quality_version, "check_set_version": check_set_version})


def native_sha256(document: Any) -> str:
    """The hash of the canonical native document (before compression); ``document`` is the parsed JSON."""
    return sha256_hex(canonical(document))


def result_id(
    *,
    original_sha256: str,
    recognition_fingerprint: str,
    state: str,
    pages: Sequence[tuple[int, str]],
    native_sha256: str | None,
) -> str:
    """What a derivation is made from. ``state`` is in it, so a partial result never shares an id with a
    complete one, and a failed one (no native document) has its own."""
    return _digest(
        "result",
        {
            "original": original_sha256,
            "recognition": recognition_fingerprint,
            "state": state,
            "pages": sorted([page, outcome] for page, outcome in pages),
            "native": native_sha256,
        },
    )


def markdown_sha256(markdown: str) -> str:
    return sha256_hex(markdown.encode("utf-8"))


def chunks_sha256(chunks: Sequence[Mapping[str, Any]]) -> str:
    """The hash of the chunk file: text, embedding text, headings and places of each chunk, in order."""
    return sha256_hex(
        canonical(
            [
                {
                    "text": c["text"],
                    "embed_text": c["embed_text"],
                    "headings": list(c["headings"]),
                    "page_from": c["page_from"],
                    "page_to": c["page_to"],
                    "boxes": [list(b) for b in c["boxes"]],
                }
                for c in chunks
            ]
        )
    )


def derivation_id(
    *, result: str, derived_fingerprint: str, markdown_hash: str, chunks_hash: str
) -> str:
    """What an assessment, a verification and a promotion speak about."""
    return _digest(
        "derivation",
        {
            "result": result,
            "derived": derived_fingerprint,
            "markdown": markdown_hash,
            "chunks": chunks_hash,
        },
    )


def rendition_hash(*, markdown_hash: str, chunks_hash: str) -> str:
    """The hash in the name of a derived file: it depends on the bytes only, so two results that derive to
    the same files name the same objects and no name is ever written twice with other content."""
    return _digest("rendition", {"markdown": markdown_hash, "chunks": chunks_hash})


def build_key(*, derivation: str, index_fingerprint: str, group: str, embedded: bool) -> str:
    """What search shows (the ``build`` row of the identity table)."""
    return _digest(
        "build",
        {"derivation": derivation, "index": index_fingerprint, "group": group, "embedded": embedded},
    )
