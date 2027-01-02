from __future__ import annotations

import inspect
import json
import math
from typing import Any

import pytest

from knowledge_hub.processing import fingerprints as fp

pytestmark = pytest.mark.unit

RECOGNITION: dict[str, Any] = {
    "contract_major": 2,
    "content_type": "application/pdf",
    "pipeline": "standard",
    "options": {"ocr": {"lang": ["eng", "hun"], "force": False}, "tables": True, "scale": 2.0},
    "versions": {
        "docling": "2.159.2",
        "docling_core": "2.110.0",
        "docling_parse": "5.1.0",
        "docling_ibm_models": "3.4.0",
    },
    "models": [{"id": "layout", "revision": "r1"}, {"id": "tables", "revision": "t1"}],
    "ocr_version": "5.3.0",
    "ocr_data_hashes": {"eng": "e" * 64, "hun": "h" * 64},
    "page_cap": 500,
}
DERIVED: dict[str, Any] = {
    "serializer": "markdown-1",
    "chunker": "hybrid-1",
    "tokenizer": "bge-m3",
    "tokenizer_hash": "t" * 64,
    "token_budget": 512,
    "normalization_version": 1,
    "docling_core": "2.110.0",
}
INDEX: dict[str, Any] = {"provider": "ollama", "model": "bge-m3", "dimension": 1024, "schema_version": 1}
ASSESSMENT: dict[str, Any] = {"quality_version": 1, "check_set_version": 1}
RESULT: dict[str, Any] = {
    "original_sha256": "o" * 64,
    "recognition_fingerprint": "r" * 64,
    "state": "succeeded",
    "pages": [(1, "ok"), (2, "ok")],
    "native_sha256": "n" * 64,
}
DERIVATION: dict[str, Any] = {
    "result": "x" * 64,
    "derived_fingerprint": "d" * 64,
    "markdown_hash": "m" * 64,
    "chunks_hash": "c" * 64,
}
BUILD: dict[str, Any] = {
    "derivation": "v" * 64, "index_fingerprint": "i" * 64, "group": "g1", "embedded": True,
}


# -- canonical ------------------------------------------------------------------------------------------


def test_canonical_form() -> None:
    assert fp.canonical({"b": 1, "a": [2.5, "é"]}) == '{"a":[2.5,"é"],"b":1}'.encode()
    assert fp.canonical({"s": {3, 1, 2}}) == b'{"s":[1,2,3]}'
    assert fp.canonical({"s": frozenset({"b", "a"})}) == b'{"s":["a","b"]}'
    assert fp.canonical((1, 2)) == b"[1,2]"
    assert fp.canonical({"f": 1e22}) == f'{{"f":{1e22!r}}}'.encode()


@pytest.mark.parametrize("value", [math.nan, math.inf, {"a": b"x"}, {1: "a"}, object()])
def test_canonical_refuses_what_has_no_form(value: Any) -> None:
    with pytest.raises((ValueError, TypeError)):
        fp.canonical(value)


# -- configuration fingerprints: stable, and one case per row of the first table -----------------------------


def test_fingerprints_are_stable_over_key_order() -> None:
    reordered = {k: RECOGNITION[k] for k in reversed(list(RECOGNITION))}
    reordered["options"] = {"scale": 2.0, "tables": True, "ocr": {"force": False, "lang": ["eng", "hun"]}}
    reordered["models"] = list(reversed(RECOGNITION["models"]))
    reordered["versions"] = dict(reversed(list(RECOGNITION["versions"].items())))
    assert fp.recognition(**reordered) == fp.recognition(**RECOGNITION)
    assert len(fp.recognition(**RECOGNITION)) == 64


RECOGNITION_CHANGES = {
    "contract major": (("contract_major",), 3),
    "content type": (("content_type",), "image/png"),
    "pipeline": (("pipeline",), "vlm"),
    "resolved option": (("options", "tables"), False),
    "nested option": (("options", "ocr", "lang"), ["eng"]),
    "docling": (("versions", "docling"), "2.160.0"),
    "docling-core": (("versions", "docling_core"), "2.111.0"),
    "docling-parse": (("versions", "docling_parse"), "5.2.0"),
    "docling-ibm-models": (("versions", "docling_ibm_models"), "3.5.0"),
    "model identity": (("models", 0, "id"), "layout-2"),
    "model revision": (("models", 0, "revision"), "r2"),
    "ocr engine version": (("ocr_version",), "5.4.0"),
    "ocr data hash": (("ocr_data_hashes", "hun"), "z" * 64),
    "page cap": (("page_cap",), 100),
}


@pytest.mark.parametrize("name", RECOGNITION_CHANGES)
def test_recognition_changes_for_each_listed_input(name: str) -> None:
    path, value = RECOGNITION_CHANGES[name]
    changed = json.loads(json.dumps(RECOGNITION))
    node: Any = changed
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    assert fp.recognition(**changed) != fp.recognition(**RECOGNITION)


def test_recognition_names_only_the_models_a_profile_uses() -> None:
    fewer = {**RECOGNITION, "models": RECOGNITION["models"][:1]}
    assert fp.recognition(**fewer) != fp.recognition(**RECOGNITION)
    with pytest.raises(ValueError):
        fp.recognition(**{**RECOGNITION, "versions": {"docling": "1"}})


DERIVED_CHANGES = {
    "serializer": ("serializer", "markdown-2"),
    "chunker": ("chunker", "hybrid-2"),
    "tokenizer identity": ("tokenizer", "other"),
    "tokenizer hash": ("tokenizer_hash", "u" * 64),
    "token budget": ("token_budget", 256),
    "normalization version": ("normalization_version", 2),
    "docling-core version": ("docling_core", "2.111.0"),
}


@pytest.mark.parametrize("name", DERIVED_CHANGES)
def test_derived_changes_for_each_listed_input(name: str) -> None:
    key, value = DERIVED_CHANGES[name]
    assert fp.derived(**{**DERIVED, key: value}) != fp.derived(**DERIVED)


INDEX_CHANGES = {
    "embedding provider": ("provider", "openai"),
    "embedding model": ("model", "other"),
    "dimension": ("dimension", 768),
    "index schema version": ("schema_version", 2),
}


@pytest.mark.parametrize("name", INDEX_CHANGES)
def test_index_changes_for_each_listed_input(name: str) -> None:
    key, value = INDEX_CHANGES[name]
    assert fp.index(**{**INDEX, key: value}) != fp.index(**INDEX)


ASSESSMENT_CHANGES = {
    "quality version": ("quality_version", 2),
    "check set version": ("check_set_version", 2),
}


@pytest.mark.parametrize("name", ASSESSMENT_CHANGES)
def test_assessment_changes_for_each_listed_input(name: str) -> None:
    key, value = ASSESSMENT_CHANGES[name]
    assert fp.assessment(**{**ASSESSMENT, key: value}) != fp.assessment(**ASSESSMENT)


def test_the_four_fingerprints_never_collide_on_equal_inputs() -> None:
    assert fp.index(provider="a", model="b", dimension=1, schema_version=1) != fp.assessment(
        quality_version=1, check_set_version=1
    )


def test_derived_does_not_depend_on_the_recognition() -> None:
    assert "recognition" not in " ".join(inspect.signature(fp.derived).parameters)


@pytest.mark.parametrize("function", [fp.recognition, fp.derived, fp.index, fp.assessment])
@pytest.mark.parametrize("name", ["address", "url", "token", "timeout", "instance", "batch_size"])
def test_nothing_operational_is_an_input(function: Any, name: str) -> None:
    assert name not in inspect.signature(function).parameters
    with pytest.raises(TypeError):
        function(**{**_inputs_of(function), name: "x"})


def _inputs_of(function: Any) -> dict[str, Any]:
    inputs = {fp.recognition: RECOGNITION, fp.derived: DERIVED, fp.index: INDEX, fp.assessment: ASSESSMENT}
    return inputs[function]


# -- identities: one case per row of the second table -----------------------------------------------------


def test_the_attempt_is_not_an_input_of_any_identity() -> None:
    for function in (fp.result_id, fp.derivation_id, fp.build_key):
        assert not {"attempt", "attempt_id", "recognition_id"} & set(inspect.signature(function).parameters)


def test_native_sha256_is_the_hash_of_the_canonical_document() -> None:
    assert fp.native_sha256({"b": 1, "a": 2}) == fp.native_sha256({"a": 2, "b": 1})
    assert fp.native_sha256({"a": 2}) != fp.native_sha256({"a": 3})
    assert fp.native_sha256({"a": 2}) == fp.sha256_hex(b'{"a":2}')


RESULT_CHANGES = {
    "another original": ("original_sha256", "p" * 64),
    "recognition fingerprint": ("recognition_fingerprint", "q" * 64),
    "final state": ("state", "partial"),
    "outcome of a page": ("pages", [(1, "ok"), (2, "model_error")]),
    "another page": ("pages", [(1, "ok"), (3, "ok")]),
    "native hash": ("native_sha256", "m" * 64),
}


@pytest.mark.parametrize("name", RESULT_CHANGES)
def test_result_id_changes_for_each_listed_input(name: str) -> None:
    key, value = RESULT_CHANGES[name]
    assert fp.result_id(**{**RESULT, key: value}) != fp.result_id(**RESULT)


def test_result_id_of_a_partial_and_a_complete_result_with_equal_bytes_differ() -> None:
    partial = fp.result_id(**{**RESULT, "state": "partial"})
    complete = fp.result_id(**RESULT)
    assert partial != complete


def test_result_id_changes_with_one_character_of_the_native_document() -> None:
    one = fp.native_sha256({"text": "abcd"})
    other = fp.native_sha256({"text": "abce"})
    first = fp.result_id(**{**RESULT, "native_sha256": one})
    assert first != fp.result_id(**{**RESULT, "native_sha256": other})


def test_result_id_is_stable_over_the_order_of_pages_and_a_failed_result_has_one() -> None:
    assert fp.result_id(**{**RESULT, "pages": [(2, "ok"), (1, "ok")]}) == fp.result_id(**RESULT)
    failed = fp.result_id(**{**RESULT, "state": "failed", "pages": [], "native_sha256": None})
    assert failed not in {fp.result_id(**RESULT)}


DERIVATION_CHANGES = {
    "another result": ("result", "y" * 64),
    "derived fingerprint": ("derived_fingerprint", "e" * 64),
    "Markdown": ("markdown_hash", fp.markdown_sha256("# other\n")),
    "chunk file": ("chunks_hash", "f" * 64),
}


@pytest.mark.parametrize("name", DERIVATION_CHANGES)
def test_derivation_id_changes_for_each_listed_input(name: str) -> None:
    key, value = DERIVATION_CHANGES[name]
    assert fp.derivation_id(**{**DERIVATION, key: value}) != fp.derivation_id(**DERIVATION)


def _chunk(**kw: Any) -> dict[str, Any]:
    return {
        "text": "text", "embed_text": "Heading\ntext", "headings": ["Heading"], "page_from": 1, "page_to": 1,
        "boxes": [[1, 0.0, 0.0, 1.0, 1.0]], **kw,
    }


CHUNK_CHANGES = {
    "text": {"text": "tex"},
    "embedding text": {"embed_text": "Other\ntext"},
    "headings": {"headings": ["Other"]},
    "page": {"page_to": 2},
    "box": {"boxes": [[1, 0.0, 0.0, 2.0, 1.0]]},
}


@pytest.mark.parametrize("name", CHUNK_CHANGES)
def test_the_chunk_file_hash_and_the_derivation_follow_each_part_of_a_chunk(name: str) -> None:
    base = fp.chunks_sha256([_chunk()])
    other = fp.chunks_sha256([_chunk(**CHUNK_CHANGES[name])])
    assert other != base
    assert fp.derivation_id(**{**DERIVATION, "chunks_hash": other}) != fp.derivation_id(
        **{**DERIVATION, "chunks_hash": base}
    )


def test_the_chunk_file_hash_follows_order_and_ignores_the_token_count() -> None:
    one, two = _chunk(), _chunk(text="two")
    assert fp.chunks_sha256([one, two]) != fp.chunks_sha256([two, one])
    assert fp.chunks_sha256([{**one, "tokens": 3}]) == fp.chunks_sha256([{**one, "tokens": 9}])


def test_the_markdown_hash_is_of_its_utf8_bytes() -> None:
    assert fp.markdown_sha256("é") == fp.sha256_hex("é".encode())


def test_rendition_hash_depends_on_the_bytes_only() -> None:
    base = fp.rendition_hash(markdown_hash="m" * 64, chunks_hash="c" * 64)
    assert base == fp.rendition_hash(chunks_hash="c" * 64, markdown_hash="m" * 64)
    assert base != fp.rendition_hash(markdown_hash="n" * 64, chunks_hash="c" * 64)
    assert base != fp.rendition_hash(markdown_hash="m" * 64, chunks_hash="d" * 64)


BUILD_CHANGES = {
    "derivation": ("derivation", "w" * 64),
    "index fingerprint": ("index_fingerprint", "j" * 64),
    "group": ("group", "g2"),
    "embedded or not": ("embedded", False),
}


@pytest.mark.parametrize("name", BUILD_CHANGES)
def test_build_key_changes_for_each_listed_input(name: str) -> None:
    key, value = BUILD_CHANGES[name]
    assert fp.build_key(**{**BUILD, key: value}) != fp.build_key(**BUILD)


def test_identities_of_different_kinds_differ_for_equal_hashes() -> None:
    same = "s" * 64
    assert fp.rendition_hash(markdown_hash=same, chunks_hash=same) != fp.derivation_id(
        result=same, derived_fingerprint=same, markdown_hash=same, chunks_hash=same
    )
