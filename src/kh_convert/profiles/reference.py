"""The reference profiles of the KH16 experiments (plan 163, 3.6, "Reference profiles").

Two read-only profiles keep the configurations of the experiment so that it can be repeated:
``reference-kh16-native`` (``standard`` pipeline) and ``reference-kh16-granite`` (``vlm`` pipeline). They
are data in the profile format, listed in the catalogue under "reference, not a recommendation", and no
default, preset or example configuration selects them. A committed file for each, under
``tests/fixtures/profiles``, holds the complete effective options; a test compares every field, so an
upgrade of Docling that changes a default is seen with the name of the field.

Every value of the plan's table carries one source (``SOURCES``). A value that is not named there and
that the profile does not write is resolved from Docling 2.159.2 and docling-core 2.110.0
(``docling-default``); a default that was resolved is never ``captured``.
"""

from __future__ import annotations

import copy
from typing import Any

PDF = "application/pdf"

NATIVE = "reference-kh16-native"
GRANITE = "reference-kh16-granite"
NAMES = (NATIVE, GRANITE)

LABEL = "reference, not a recommendation"

CAPTURED = "captured"  # the owner read it in the original setup kit of the experiment (O11)
DERIVATION_R6 = "derivation-r6"  # chosen after the recognition, in R6 profile C, used in R7b
DOCLING_DEFAULT = "docling-default"  # resolved from Docling 2.159.2 and docling-core 2.110.0
PINNED_HERE = "pinned-here"  # fixed by this plan; the kit does not prove the experiment used it
SOURCE_NAMES = (CAPTURED, DERIVATION_R6, DOCLING_DEFAULT, PINNED_HERE)

# The later derivation (R6 profile C and R7b), carried by both reference profiles.
_DERIVATION: dict[str, Any] = {
    "chunker": {"kind": "hybrid", "merge_peers": True, "repeat_table_header": True, "max_tokens": 512},
    "serializer": {"kind": "chunking", "table": "markdown", "params": {"compact_tables": False}},
    "tokenizer": {"id": "bge-m3"},
}

# ``enable_remote_services`` and ``allow_external_plugins`` are closed fields: a profile cannot write them,
# not even as false. Both stay false (``enable_remote_services`` for the Granite reference is set by the
# converter for the approved route only), and the fixtures record them with their source.
_NATIVE_OPTIONS: dict[str, Any] = {
    "images_scale": 1.0,
    "do_ocr": True,
    "ocr_options": {
        "kind": "tesseract",
        "lang": ["hun", "eng"],
        "mode": "default",  # force_full_page_ocr false: a deprecated name for mode full_page in 2.159.2
        "scale": 4.0,
        "replace_broken_text_layer": True,
    },
    "do_table_structure": True,
    "table_structure_options": {"kind": "docling_tableformer_v2", "do_cell_matching": False},
    "layout_options": {"kind": "layout_object_detection", "preset": "layout_egret_large"},
    "extract_form_fields": True,
    "form_field_keying": "classifier",
    "generate_page_images": False,
    "generate_picture_images": False,
}

_GRANITE_OPTIONS: dict[str, Any] = {
    "images_scale": 2.0,
    "generate_page_images": False,
    "generate_picture_images": False,
    "force_backend_text": False,
    "vlm_options": {
        "preset": "granite_docling_v2_2b",
        "engine_options": {"engine_type": "api"},
        "model_spec": {
            "max_new_tokens": 16384,
            "temperature": 0.0,
            # operational, in no fingerprint: 600 seconds, one request at a time
            "api_overrides": {"api": {"timeout": 600.0, "concurrency": 1}},
        },
    },
}

PROFILES: dict[str, dict[str, Any]] = {
    NATIVE: {
        # ``backend: {}``: the upstream PDF backend with its default options (no ``enforce_same_font``)
        "recognition": {PDF: {"pipeline": "standard", "options": _NATIVE_OPTIONS, "backend": {}}},
        "derivation": _DERIVATION,
    },
    GRANITE: {
        "recognition": {PDF: {"pipeline": "vlm", "options": _GRANITE_OPTIONS}},
        "derivation": _DERIVATION,
    },
}

# The value of each row of the plan's tables, by path in the effective options (and in ``request`` for
# the parameters that reach the gate; ``derivation`` for the chunker and serializer), with its source.
# Everything else that a fixture holds is ``docling-default`` or, for a model revision, ``pinned-here``.
_API_PARAMS = "vlm_options.model_spec.engine_overrides.api.extra_config.extra_generation_config.api_params"

SOURCES: dict[str, dict[str, str]] = {
    NATIVE: {
        "do_ocr": CAPTURED,
        "ocr_options.kind": CAPTURED,
        "ocr_options.lang": CAPTURED,
        "ocr_options.scale": CAPTURED,
        "ocr_options.replace_broken_text_layer": CAPTURED,
        "ocr_options.mode": CAPTURED,
        "ocr_options.psm": DOCLING_DEFAULT,
        "ocr_options.embed_render_dpi": DOCLING_DEFAULT,
        "do_table_structure": CAPTURED,
        "table_structure_options.kind": CAPTURED,
        "table_structure_options.do_cell_matching": CAPTURED,
        "layout_options.kind": CAPTURED,
        "layout_options.model_spec.name": CAPTURED,
        "extract_form_fields": CAPTURED,
        "form_field_keying": CAPTURED,
        "enable_remote_services": CAPTURED,
        "allow_external_plugins": CAPTURED,
        "generate_page_images": CAPTURED,
        "generate_picture_images": CAPTURED,
        "images_scale": DOCLING_DEFAULT,
        "backend": CAPTURED,  # the upstream default with its default options
        "derivation.chunker": DERIVATION_R6,
        "derivation.serializer": DERIVATION_R6,
        "derivation.tokenizer": DERIVATION_R6,
    },
    GRANITE: {
        "vlm_options.engine_options.engine_type": CAPTURED,
        "vlm_options.model_spec.default_repo_id": CAPTURED,
        "vlm_options.model_spec.revision": CAPTURED,
        "vlm_options.engine_options.model.repo_id": CAPTURED,
        "vlm_options.engine_options.model.revision": CAPTURED,
        "vlm_options.model_spec.max_new_tokens": CAPTURED,
        "vlm_options.model_spec.temperature": CAPTURED,
        _API_PARAMS: CAPTURED,
        "images_scale": CAPTURED,
        "force_backend_text": CAPTURED,
        "enable_remote_services": CAPTURED,
        "allow_external_plugins": CAPTURED,
        "generate_page_images": CAPTURED,
        "generate_picture_images": CAPTURED,
        "vlm_options.model_spec.prompt": DOCLING_DEFAULT,
        "vlm_options.model_spec.stop_strings": DOCLING_DEFAULT,
        "vlm_options.scale": DOCLING_DEFAULT,
        "vlm_options.max_size": DOCLING_DEFAULT,
        "vlm_options.batch_size": DOCLING_DEFAULT,
        "request.max_tokens": CAPTURED,
        "request.temperature": CAPTURED,
        "request.skip_special_tokens": CAPTURED,
        "request.include_stop_str_in_output": CAPTURED,
        "request.timeout": CAPTURED,
        "request.concurrency": CAPTURED,
        "request.prompt": DOCLING_DEFAULT,
        "request.stop": DOCLING_DEFAULT,
        "output": CAPTURED,  # the DocLang document of the model, without content repair
        "derivation.chunker": DERIVATION_R6,
        "derivation.serializer": DERIVATION_R6,
        "derivation.tokenizer": DERIVATION_R6,
    },
}

# The model revisions of the layout, table and form models and the commit of the language data are the
# ones of 3.13 of the plan, which the model inventory pins.
PINNED_REVISIONS = PINNED_HERE

# The parameters of a request to the gate, as the converter sends them (plan 3.6, Granite table).
GRANITE_REQUEST: dict[str, Any] = {
    "max_tokens": 16384,
    "temperature": 0.0,
    "skip_special_tokens": False,
    "include_stop_str_in_output": True,
    "stop": ["</doclang>", "<|end_of_text|>"],
    "prompt": "<doclang>",
    "response_format": "doclang",
    "timeout": 600.0,
    "concurrency": 1,
}

# What the successful batch ran with. They are no production default, selecting a reference profile does
# not apply them, and they are in no fingerprint: ``resolve()`` does not read this, ``show`` prints it.
OPERATIONAL_REFERENCE: dict[str, dict[str, Any]] = {
    "document_timeout_seconds": {"value": 5400, "source": CAPTURED},
    "converter_timeout_seconds": {"value": 6000, "source": CAPTURED},
    "memory_gb": {"value": 10, "source": CAPTURED},
    "cpus": {"value": 3, "source": CAPTURED},
}

# The derivation of R3 and R3a, before R6 profile C chose the Markdown serializer. It is repeated by a
# profile that extends a reference and writes ``serializer: {table: triplets}``: only the derived
# fingerprint changes, so no recognition runs again.
HISTORICAL_DERIVATION: dict[str, Any] = {
    "settings": {
        "chunker": {"kind": "hybrid", "merge_peers": True, "repeat_table_header": True, "max_tokens": 512},
        "tokenizer": {"id": "bge-m3"},
        "serializer": {"kind": "chunking", "table": "triplets"},
    },
    "sources": {
        "chunker": CAPTURED,
        "tokenizer": CAPTURED,
        "serializer": DOCLING_DEFAULT,  # TripletTableSerializer, the default in docling-core 2.110.0
    },
    "repeat_with": {"serializer": {"table": "triplets"}},
}


def profiles() -> dict[str, dict[str, Any]]:
    """A copy of the two reference profiles."""
    return copy.deepcopy(PROFILES)


def source_of(profile: str, path: str, value: Any = None) -> str:
    """The source of the value at ``path`` (the longest recorded prefix wins). A revision that is set and
    not named in ``SOURCES`` is ``pinned-here``; every other value is ``docling-default``."""
    table = SOURCES[profile]
    parts = path.split(".")
    for end in range(len(parts), 0, -1):
        hit = table.get(".".join(parts[:end]))
        if hit:
            return hit
    return PINNED_HERE if parts[-1] == "revision" and value is not None else DOCLING_DEFAULT
