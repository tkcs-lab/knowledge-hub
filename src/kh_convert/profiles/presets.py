"""The built-in presets of the converter, as data in the profile format (plan 163, 3.6).

A preset is a profile that ships with the image. It uses Docling's own option names and presets
(``preset: layout_egret_large``), never a Knowledge Hub field. ``legacy-v1`` is a marker only: it
selects today's converter path and accepts no options. The two reference profiles of the KH16
experiments (``reference.py``) are built-in names too, reserved like the presets; no preset extends them
and no default selects them.
"""

from __future__ import annotations

import copy
from typing import Any

from . import reference
from .catalog import DOCX, IMAGES, PPTX, XLSX

PDF = "application/pdf"
HTML = "text/html"

LEGACY = "legacy-v1"
NATIVE_STANDARD = "native-standard"
NATIVE_QUALITY = "native-quality"
GRANITE_FULL = "granite-full"

NAMES = (LEGACY, NATIVE_STANDARD, NATIVE_QUALITY, GRANITE_FULL, *reference.NAMES)

_PAGED = (PDF, *IMAGES)
_SIMPLE = (DOCX, PPTX, XLSX, HTML)

# The derivation that every native preset shares; the serializer writes Markdown tables.
_DERIVATION: dict[str, Any] = {
    "chunker": {"kind": "hybrid", "merge_peers": True, "repeat_table_header": True, "max_tokens": 512},
    "serializer": {"kind": "chunking", "table": "markdown", "params": {"compact_tables": False}},
    "tokenizer": {"id": "bge-m3"},
}


def _recognition(
    paged: dict[str, Any], backend: dict[str, Any] | None = None, simple: bool = True
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for mime in _PAGED:
        entry: dict[str, Any] = {"pipeline": paged["pipeline"], "options": copy.deepcopy(paged["options"])}
        if backend and mime == PDF:
            entry["backend"] = copy.deepcopy(backend)
        out[mime] = entry
    if simple:
        for mime in _SIMPLE:
            out[mime] = {"pipeline": "simple", "options": {}}
    return out


_STANDARD_OPTIONS: dict[str, Any] = {
    "images_scale": 1.0,
    "do_ocr": True,
    "ocr_options": {"kind": "tesseract", "lang": ["hun", "eng"], "mode": "default"},
    "do_table_structure": True,
    "table_structure_options": {"kind": "docling_tableformer", "do_cell_matching": True},
    "extract_form_fields": True,
}

_QUALITY_OPTIONS: dict[str, Any] = {
    "images_scale": 2.0,
    "do_ocr": True,
    "ocr_options": {"kind": "tesseract", "lang": ["hun", "eng"], "mode": "default", "scale": 3.0},
    "do_table_structure": True,
    "table_structure_options": {"kind": "docling_tableformer_v2", "do_cell_matching": True},
    "layout_options": {"kind": "layout_object_detection", "preset": "layout_egret_large"},
    "extract_form_fields": True,
    "form_field_keying": "geometric",
    "heading_hierarchy_options": {"enabled": True},
}

_GRANITE_OPTIONS: dict[str, Any] = {
    "images_scale": 2.0,
    # as the Granite reference (F3): the pipeline renders each page for the request either way; false keeps
    # the page images out of the native document, so the two differ in operational values only
    "generate_page_images": False,
    "vlm_options": {
        "preset": "granite_docling_v2_2b",
        "engine_options": {"engine_type": "api"},
        "model_spec": {"max_new_tokens": 16384, "temperature": 0.0},
    },
}

PRESETS: dict[str, dict[str, Any]] = {
    LEGACY: {"legacy": True},
    NATIVE_STANDARD: {
        "recognition": _recognition({"pipeline": "standard", "options": _STANDARD_OPTIONS}),
        "derivation": copy.deepcopy(_DERIVATION),
    },
    NATIVE_QUALITY: {
        "recognition": _recognition(
            {"pipeline": "standard", "options": _QUALITY_OPTIONS}, backend={"enforce_same_font": True}
        ),
        "derivation": copy.deepcopy(_DERIVATION),
    },
    GRANITE_FULL: {
        "recognition": _recognition({"pipeline": "vlm", "options": _GRANITE_OPTIONS}, simple=False),
        "derivation": {"extends": NATIVE_QUALITY},
    },
    **reference.profiles(),
}


def presets() -> dict[str, dict[str, Any]]:
    """A copy of the built-in presets, safe to merge with configured profiles."""
    return copy.deepcopy(PRESETS)
