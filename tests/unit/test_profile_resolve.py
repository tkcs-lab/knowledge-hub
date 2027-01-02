"""Presets, effective configuration and fingerprint inputs (plan 163, 3.4 and 3.6; phase p8-profile-resolve).

Scenarios "Engine and models change by configuration", "Unsupported combination", "Secrets are not
shown", "Serializer change" and "Unused model changes" of the processing-profiles spec. Every test works
by configuration only: no model is loaded and no page is read.
"""

from __future__ import annotations

import copy
import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from kh_convert.profiles import classes, presets
from kh_convert.profiles import resolve as resolve_module
from kh_convert.profiles.catalog import DOCX
from kh_convert.profiles.inventory import Inventory, ModelEntry, load_manifest
from kh_convert.profiles.model import ProfileError
from kh_convert.profiles.resolve import DERIVE_VERSION, HIDDEN_NAMES, resolve
from kh_convert.profiles.security import DEFAULT_POLICY, SecurityPolicy

pytestmark = pytest.mark.unit

PDF = "application/pdf"
ROOT = Path(__file__).resolve().parents[2]
INVENTORY = Inventory(load_manifest(ROOT / "convert" / "models.json"))
GATED = SecurityPolicy(vlm_available=True, gate_route="docvlm")
ABOVE = "f" * 40


def run(profile: dict[str, Any] | None = None, *, base: str = "native-quality", ct: str = PDF, **kw: Any):
    """Resolve a profile ``p`` that extends ``base`` and adds ``profile``."""
    book = {"p": {"extends": base, **(profile or {})}}
    kw.setdefault("inventory", INVENTORY)
    return resolve("p", ct, book, **kw)


def options(**over: Any) -> dict[str, Any]:
    return {"recognition": {PDF: {"pipeline": "standard", "options": over}}}


def derivation(**over: Any) -> dict[str, Any]:
    return {"derivation": over}


def codes(exc: pytest.ExceptionInfo[ProfileError]) -> set[tuple[str, str]]:
    return {(p.path.rsplit(".", 1)[-1], p.code) for p in exc.value.problems}


def without(inventory: Inventory, repo: str) -> Inventory:
    return dataclasses.replace(inventory, entries=tuple(e for e in inventory.entries if e.repo_id != repo))


def changed(inventory: Inventory, repo: str) -> Inventory:
    entries = tuple(
        dataclasses.replace(e, revision=ABOVE) if e.repo_id == repo else e for e in inventory.entries
    )
    return dataclasses.replace(inventory, entries=entries)


def same_recognition(a, b) -> bool:
    return a.recognition_input == b.recognition_input


def same_derived(a, b) -> bool:
    return a.derived_input == b.derived_input


@pytest.fixture(scope="module")
def base():
    return run()


# ---------------------------------------------------------------------------------------------
# presets
# ---------------------------------------------------------------------------------------------


def test_exactly_the_six_built_in_names_exist() -> None:
    names = (
        "legacy-v1",
        "native-standard",
        "native-quality",
        "granite-full",
        "reference-kh16-native",
        "reference-kh16-granite",
    )
    assert set(presets.PRESETS) == set(names)
    assert presets.NAMES == names


def test_legacy_v1_is_a_marker_and_accepts_no_options() -> None:
    resolved = resolve("legacy-v1", PDF, inventory=INVENTORY)
    assert resolved.pipeline == "legacy"
    assert resolved.effective["legacy"] is True
    with pytest.raises(ProfileError) as exc:
        run(options(images_scale=2.0), base="legacy-v1")
    assert ("recognition", "unknown_option") in codes(exc)


@pytest.mark.parametrize("preset", ["native-standard", "native-quality"])
def test_every_native_preset_resolves_for_every_content_type(preset: str) -> None:
    for ct in presets.PRESETS[preset]["recognition"]:
        assert resolve(preset, ct, inventory=INVENTORY).profile == preset


def test_the_native_default_policy_refuses_granite_full() -> None:
    with pytest.raises(ProfileError) as exc:
        resolve("granite-full", PDF, inventory=INVENTORY)
    assert {code for _, code in codes(exc)} == {"forbidden_by_policy"}


def test_granite_full_sends_pages_under_a_gated_policy() -> None:
    resolved = resolve("granite-full", PDF, policy=GATED, inventory=INVENTORY)
    assert resolved.sends_pages is True
    assert resolved.pipeline == "vlm"
    assert [m.repo_id for m in resolved.models if m.external] == ["ibm-granite/granite-docling-v2-2b"]


def _route_policy(model: str | None = "model-a", **kw: Any) -> SecurityPolicy:
    route = kw.pop("gate_route", "docvlm")
    return SecurityPolicy(vlm_available=True, gate_route=route, gate_model=model, **kw)


def test_the_approved_model_of_the_enhancement_route_is_a_recognition_input() -> None:
    """Spec processing-profiles, "Model behind the enhancement route changes" (IR05): the name, the declared
    revision and the declared runtime of the approved route's model are in the recognition input, so a result
    made under another identity is not reused."""
    first = resolve("granite-full", PDF, policy=_route_policy("model-a"), inventory=INVENTORY)
    for other in (
        _route_policy("model-b"),
        _route_policy("model-a", gate_model_revision="1188de9c73d1944d15bbd03ea8691fffe9d1ac09"),
        _route_policy("model-a", gate_model_runtime="MLX-VLM 0.8.6"),
    ):
        second = resolve("granite-full", PDF, policy=other, inventory=INVENTORY)
        assert not same_recognition(first, second)
        assert first.derived_input == second.derived_input
    shown = first.recognition_input["route_model"]
    assert shown["approved"] == {"name": "model-a", "revision": None, "runtime": None}
    assert shown["selected"] == "approved" and shown["attestation"] == "none"
    assert first.effective["route_model"] == shown


def test_configured_and_approved_identities_stay_distinct() -> None:
    """The preset's model (configured) and the policy's (approved) are two entries; without an approved name
    the requests name the preset's, and the input says so."""
    declared = _route_policy(
        "ibm-granite/granite-docling-v2-2b",
        gate_model_revision="1188de9c73d1944d15bbd03ea8691fffe9d1ac09",
        gate_model_runtime="Python 3.15.3 arm64; MLX 0.33.0; MLX-VLM 0.8.6; Transformers 5.27.1",
    )
    got = resolve("granite-full", PDF, policy=declared, inventory=INVENTORY).recognition_input["route_model"]
    assert got["approved"] == {
        "name": "ibm-granite/granite-docling-v2-2b",
        "revision": "1188de9c73d1944d15bbd03ea8691fffe9d1ac09",
        "runtime": "Python 3.15.3 arm64; MLX 0.33.0; MLX-VLM 0.8.6; Transformers 5.27.1",
    }
    assert set(got["configured"]) == {"repo_id", "revision"} and got["configured"]["repo_id"]
    unnamed = resolve("granite-full", PDF, policy=_route_policy(None), inventory=INVENTORY)
    assert unnamed.recognition_input["route_model"]["approved"] is None
    assert unnamed.recognition_input["route_model"]["selected"] == "configured"
    assert not same_recognition(unnamed, resolve("granite-full", PDF, policy=declared, inventory=INVENTORY))


def test_an_operational_change_of_the_route_changes_no_fingerprint() -> None:
    """The address of the route is operational (and the token is never in the policy): a new address or a
    rotated key with the same approved model keeps the recognition input, and native profiles have no
    route model at all."""
    first = resolve("granite-full", PDF, policy=_route_policy("model-a"), inventory=INVENTORY)
    elsewhere = _route_policy("model-a", gate_route="https://other.test/v1")
    moved = resolve("granite-full", PDF, policy=elsewhere, inventory=INVENTORY)
    assert first.recognition_input == moved.recognition_input
    assert "docvlm" not in json.dumps(first.recognition_input) + json.dumps(first.effective)
    native = resolve("native-quality", PDF, policy=_route_policy("model-a"), inventory=INVENTORY)
    assert "route_model" not in native.recognition_input and "route_model" not in native.effective
    assert native.recognition_input == resolve("native-quality", PDF, inventory=INVENTORY).recognition_input


def test_a_declared_revision_or_runtime_needs_a_model_name() -> None:
    with pytest.raises(ValueError, match="need gate_model"):
        SecurityPolicy(vlm_available=True, gate_route="docvlm", gate_model_revision="abc")
    with pytest.raises(ValueError):
        SecurityPolicy(gate_model="m", gate_model_revision="has space")


# ---------------------------------------------------------------------------------------------
# engine and models change by configuration: one test per option family
# ---------------------------------------------------------------------------------------------


def test_ocr_languages_change_the_effective_options_and_the_recognition_input(base) -> None:
    other = run(options(ocr_options={"kind": "tesseract", "lang": ["eng"]}))
    assert other.effective["recognition"]["options"]["ocr_options"]["lang"] == ["eng"]
    assert not same_recognition(base, other)
    assert set(other.recognition_input["ocr"]["data"]) == {"eng.traineddata", "tessdata/configs/tsv"}
    assert same_derived(base, other)


def test_ocr_options_change_the_recognition_input(base) -> None:
    other = run(options(ocr_options={"kind": "tesseract", "scale": 4.0, "replace_broken_text_layer": True}))
    shown = other.effective["recognition"]["options"]["ocr_options"]
    assert (shown["scale"], shown["replace_broken_text_layer"]) == (4.0, True)
    assert not same_recognition(base, other)


def test_ocr_engine_change_by_kind(base) -> None:
    other = run(options(ocr_options={"kind": "tesserocr"}))
    assert other.effective["recognition"]["options"]["ocr_options"]["kind"] == "tesserocr"
    assert other.recognition_input["ocr"]["engine"] == "tesserocr"
    assert not same_recognition(base, other)


def test_an_ocr_engine_without_provisioned_data_is_model_unavailable() -> None:
    with pytest.raises(ProfileError) as exc:
        run(options(ocr_options={"kind": "easyocr"}))
    assert ("kind", "model_unavailable") in codes(exc)


def test_an_ocr_language_without_data_is_model_unavailable() -> None:
    with pytest.raises(ProfileError) as exc:
        run(options(ocr_options={"kind": "tesseract", "lang": ["fra"]}))
    assert ("lang", "model_unavailable") in codes(exc)


def test_the_ocr_version_is_an_input(base) -> None:
    other = run(ocr_version="5.5.0")
    assert other.recognition_input["ocr"]["version"] == "5.5.0"
    assert not same_recognition(base, other)


def test_layout_model_change_pins_the_commit_of_the_inventory(base) -> None:
    other = run(options(layout_options={"kind": "layout_object_detection", "preset": "layout_heron_default"}))
    before = base.effective["recognition"]["options"]["layout_options"]["model_spec"]
    after = other.effective["recognition"]["options"]["layout_options"]["model_spec"]
    assert before["repo_id"] == "docling-project/docling-layout-egret-large"
    assert after["repo_id"] == "docling-project/docling-layout-heron"
    assert before["revision"] == INVENTORY.find(before["repo_id"]).revision
    assert after["revision"] == INVENTORY.find(after["repo_id"]).revision
    assert not same_recognition(base, other)


def test_the_revision_main_of_a_used_model_never_survives(base) -> None:
    granite = resolve("granite-full", PDF, policy=GATED, inventory=INVENTORY)
    for resolved in (base, run(base="native-standard"), granite):
        for model in resolved.recognition_input["models"]:
            assert model["revision"] == INVENTORY.find(model["repo_id"]).revision
    options = granite.options.pipeline.vlm_options
    assert options.model_spec.revision == INVENTORY.find("ibm-granite/granite-docling-v2-2b").revision
    layout = base.options.pipeline.layout_options.model_spec
    assert layout.revision == INVENTORY.find(layout.repo_id).revision


def test_a_layout_model_outside_the_inventory_is_model_unavailable() -> None:
    with pytest.raises(ProfileError) as exc:
        run(inventory=without(INVENTORY, "docling-project/docling-layout-egret-large"))
    assert any(code == "model_unavailable" for _, code in codes(exc))


def test_table_model_change(base) -> None:
    other = run(options(table_structure_options={"kind": "docling_tableformer"}))
    assert (
        other.effective["recognition"]["options"]["table_structure_options"]["kind"] == "docling_tableformer"
    )
    assert {m["repo_id"] for m in other.recognition_input["models"]} >= {"docling-project/docling-models"}
    assert not same_recognition(base, other)


def test_table_model_settings_change(base) -> None:
    other = run(
        options(table_structure_options={"kind": "docling_tableformer_v2", "do_cell_matching": False})
    )
    assert other.effective["recognition"]["options"]["table_structure_options"]["do_cell_matching"] is False
    assert not same_recognition(base, other)


def test_switching_the_table_model_off_drops_it_from_the_models() -> None:
    off = run(options(do_table_structure=False))
    assert "docling-project/TableFormerV2" not in {m["repo_id"] for m in off.recognition_input["models"]}


def test_form_extraction_change(base) -> None:
    off = run(options(extract_form_fields=False))
    assert off.effective["recognition"]["options"]["extract_form_fields"] is False
    assert not same_recognition(base, off)
    classifier = run(options(form_field_keying="classifier"))
    ids = {m["repo_id"] for m in classifier.recognition_input["models"]}
    assert "docling-project/docling-form-field-classifier" in ids
    assert "docling-project/docling-form-field-classifier" not in {
        m["repo_id"] for m in base.recognition_input["models"]
    }
    assert not same_recognition(base, classifier)


def test_image_scale_change(base) -> None:
    other = run(options(images_scale=3.0))
    assert other.effective["recognition"]["options"]["images_scale"] == 3.0
    assert not same_recognition(base, other)
    assert same_derived(base, other)


def test_image_scale_above_the_ceiling_is_over_limit() -> None:
    with pytest.raises(ProfileError) as exc:
        run(options(images_scale=9.0))
    assert ("images_scale", "over_limit") in codes(exc)


def vlm(**over: Any) -> dict[str, Any]:
    body = copy.deepcopy(presets.PRESETS["granite-full"]["recognition"][PDF]["options"])
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(body.get(key), dict):
            body[key] = {**body[key], **value}
        else:
            body[key] = value
    return {"recognition": {PDF: {"pipeline": "vlm", "options": body}}}


def gated(profile: dict[str, Any], **kw: Any):
    return run(profile, base="granite-full", policy=GATED, **kw)


def test_vlm_generation_options_change() -> None:
    base = gated({})
    other = gated(vlm(vlm_options={"model_spec": {"temperature": 0.5, "max_new_tokens": 8192}}))
    spec = other.effective["recognition"]["options"]["vlm_options"]["model_spec"]
    assert (spec["temperature"], spec["max_new_tokens"]) == (0.5, 8192)
    assert not same_recognition(base, other)


def test_vlm_pipeline_options_change() -> None:
    base = gated({})
    other = gated(vlm(images_scale=3.0, force_backend_text=True))
    shown = other.effective["recognition"]["options"]
    assert (shown["images_scale"], shown["force_backend_text"]) == (3.0, True)
    assert not same_recognition(base, other)


def test_vlm_preset_change_needs_the_model_in_the_inventory() -> None:
    with pytest.raises(ProfileError) as exc:
        gated(vlm(vlm_options={"preset": "granite_docling_v2_500m"}))
    assert any(code == "model_unavailable" for _, code in codes(exc))
    entry = ModelEntry("ibm-granite/granite-docling-v2-500m", ABOVE, (), "external")
    wider = dataclasses.replace(INVENTORY, entries=(*INVENTORY.entries, entry))
    other = gated(vlm(vlm_options={"preset": "granite_docling_v2_500m"}), inventory=wider)
    assert "ibm-granite/granite-docling-v2-500m" in {m["repo_id"] for m in other.recognition_input["models"]}
    assert not same_recognition(gated({}), other)


def test_the_transformers_engine_of_the_vlm_does_not_load_in_8_bit() -> None:
    other = gated(vlm(vlm_options={"engine_options": {"engine_type": "transformers"}}))
    engine = other.effective["recognition"]["options"]["vlm_options"]["engine_options"]
    assert engine["load_in_8bit"] is False
    assert other.sends_pages is False


def test_tokenizer_change_changes_the_derived_input_only(base) -> None:
    changed_inventory = changed(INVENTORY, "BAAI/bge-m3")
    other = run(inventory=changed_inventory)
    assert other.derived_input["tokenizer"]["revision"] == ABOVE
    assert not same_derived(base, other)
    assert same_recognition(base, other)


def test_an_unknown_tokenizer_names_the_known_ones() -> None:
    with pytest.raises(ProfileError) as exc:
        run(derivation(tokenizer={"id": "nope"}))
    (problem,) = exc.value.problems
    assert problem.code == "unknown_kind"
    assert "bge-m3" in problem.message


def test_chunker_change_changes_the_derived_input_only(base) -> None:
    other = run(derivation(chunker={"merge_peers": False}))
    assert other.effective["derivation"]["chunker"]["merge_peers"] is False
    assert not same_derived(base, other)
    assert same_recognition(base, other)


def test_repeated_table_headings_change_the_derived_input_only(base) -> None:
    other = run(derivation(chunker={"repeat_table_header": False}))
    assert not same_derived(base, other)
    assert same_recognition(base, other)


def test_token_budget_change_changes_the_derived_input_only(base) -> None:
    other = run(derivation(chunker={"max_tokens": 256}))
    assert other.derived_input["token_budget"] == 256
    assert not same_derived(base, other)
    assert same_recognition(base, other)


def test_serializer_change_leaves_the_recognition_input_equal(base) -> None:
    triplets = run(derivation(serializer={"table": "triplets"}))
    assert triplets.effective["derivation"]["serializer"]["table"] == "triplets"
    assert same_recognition(base, triplets)
    assert not same_derived(base, triplets)
    compact = run(derivation(serializer={"params": {"compact_tables": True}}))
    assert same_recognition(base, compact)
    assert not same_derived(base, compact)


def test_a_derivation_option_that_does_not_exist_is_unknown() -> None:
    with pytest.raises(ProfileError) as exc:
        run(derivation(chunker={"overlap": 3}))
    assert ("overlap", "unknown_option") in codes(exc)


def test_a_nested_derivation_extends_takes_the_derivation_of_another_profile() -> None:
    resolved = resolve(
        "child",
        PDF,
        {
            "child": {"extends": "native-standard", "derivation": {"extends": "base2"}},
            "base2": {"derivation": {"chunker": {"max_tokens": 128}}},
        },
        inventory=INVENTORY,
    )
    assert resolved.derived_input["token_budget"] == 128


# ---------------------------------------------------------------------------------------------
# unused model changes, operational values, secrets
# ---------------------------------------------------------------------------------------------


def test_a_changed_unused_model_changes_neither_input(base) -> None:
    for repo in ("ibm-granite/granite-docling-v2-2b", "docling-project/docling-layout-heron"):
        other = run(inventory=changed(INVENTORY, repo))
        assert same_recognition(base, other)
        assert same_derived(base, other)


def test_a_changed_used_model_changes_the_recognition_input(base) -> None:
    other = run(inventory=changed(INVENTORY, "docling-project/docling-layout-egret-large"))
    assert not same_recognition(base, other)
    assert same_derived(base, other)


def test_operational_values_are_in_no_input(base) -> None:
    other = run(
        options(
            document_timeout=600.0,
            accelerator_options={"num_threads": 2},
            layout_batch_size=2,
            ocr_batch_size=2,
            table_batch_size=2,
        )
    )
    assert same_recognition(base, other)
    assert same_derived(base, other)
    assert other.operational["document_timeout"] == 600.0
    assert other.operational["accelerator_options"]["num_threads"] == 2
    assert other.operational["layout_batch_size"] == 2
    assert "document_timeout" not in json.dumps(other.effective)


def test_granite_operational_values_are_the_presets_and_not_in_an_input() -> None:
    resolved = resolve("granite-full", PDF, policy=GATED, inventory=INVENTORY)
    keys = {k.rsplit(".", 1)[-1]: v for k, v in resolved.operational.items()}
    assert keys["timeout"] == 180.0
    assert keys["concurrency"] == 4
    for part in (resolved.recognition_input, resolved.derived_input):
        assert "timeout" not in json.dumps(part)


def keys_of(node: Any) -> set[str]:
    if isinstance(node, dict):
        return set(node) | {k for v in node.values() for k in keys_of(v)}
    if isinstance(node, list):
        return {k for v in node for k in keys_of(v)}
    return set()


def strings_of(node: Any) -> list[str]:
    if isinstance(node, dict):
        return [s for v in node.values() for s in strings_of(v)]
    if isinstance(node, list):
        return [s for v in node for s in strings_of(v)]
    return [node] if isinstance(node, str) else []


@pytest.mark.parametrize(
    "resolved",
    [
        resolve("granite-full", PDF, policy=GATED, inventory=INVENTORY),
        resolve("native-quality", PDF, inventory=INVENTORY),
        resolve("native-standard", "image/png", inventory=INVENTORY),
    ],
    ids=["granite-full", "native-quality", "native-standard"],
)
def test_no_effective_output_holds_an_address_header_or_key(resolved) -> None:
    # the serializer's own ``params`` of the derivation is no Docling option and holds no address
    recognition = resolved.effective.get("recognition", resolved.effective)
    for part in (recognition, resolved.recognition_input, resolved.operational):
        assert not keys_of(part) & HIDDEN_NAMES
    for part in (
        resolved.effective,
        resolved.recognition_input,
        resolved.derived_input,
        resolved.operational,
    ):
        assert not [s for s in strings_of(part) if "://" in s or s.startswith("localhost")]
    assert {"url", "headers", "params", "tesseract_cmd", "path"} <= HIDDEN_NAMES


def test_the_route_of_the_gate_is_replaced_by_the_model_identity() -> None:
    resolved = resolve("granite-full", PDF, policy=GATED, inventory=INVENTORY)
    engine = resolved.effective["recognition"]["options"]["vlm_options"]["engine_options"]
    assert engine == {
        "engine_type": "api",
        "model": {
            "repo_id": "ibm-granite/granite-docling-v2-2b",
            "revision": INVENTORY.find("ibm-granite/granite-docling-v2-2b").revision,
        },
    }
    assert "docvlm" not in json.dumps(resolved.effective)


def test_a_profile_cannot_write_an_address() -> None:
    with pytest.raises(ProfileError) as exc:
        gated(vlm(vlm_options={"engine_options": {"engine_type": "api", "url": "https://x.example/v1"}}))
    assert ("url", "forbidden_by_policy") in codes(exc)


def test_closed_names_that_are_hidden_are_only_addresses_and_paths() -> None:
    assert all(classes.CLOSED_NAMES[n] in (classes.ADDRESSES, classes.PATHS) for n in HIDDEN_NAMES)


# ---------------------------------------------------------------------------------------------
# unsupported combination, other refusals
# ---------------------------------------------------------------------------------------------


def test_a_docx_with_the_vlm_pipeline_is_refused() -> None:
    profile = {"recognition": {DOCX: {"pipeline": "vlm", "options": {}}}}
    with pytest.raises(ProfileError) as exc:
        run(profile, policy=GATED, ct=DOCX)
    (problem,) = exc.value.problems
    assert problem.code == "unsupported_combination"
    assert problem.path.endswith(f"recognition.{DOCX}.pipeline")
    assert "simple" in problem.message


def test_the_simple_pipeline_is_not_taken_by_a_pdf() -> None:
    with pytest.raises(ProfileError) as exc:
        run({"recognition": {PDF: {"pipeline": "simple", "options": {}}}})
    assert ("pipeline", "unsupported_combination") in codes(exc)


def test_a_content_type_without_recognition_is_refused() -> None:
    with pytest.raises(ProfileError) as exc:
        resolve("granite-full", DOCX, policy=GATED, inventory=INVENTORY)
    assert {code for _, code in codes(exc)} == {"unsupported_content_type"}


def test_unknown_options_and_every_other_problem_are_reported_together() -> None:
    with pytest.raises(ProfileError) as exc:
        run({**options(images_scale=9.0, nonsense=1), **derivation(tokenizer={"id": "nope"})})
    found = codes(exc)
    assert {("images_scale", "over_limit"), ("nonsense", "unknown_option"), ("id", "unknown_kind")} <= found


def test_a_profile_cannot_take_the_name_of_a_preset() -> None:
    with pytest.raises(ProfileError) as exc:
        resolve("native-quality", PDF, {"native-quality": {}}, inventory=INVENTORY)
    assert {code for _, code in codes(exc)} == {"reserved_name"}


def test_the_recognition_input_names_the_versions_and_the_page_cap(base) -> None:
    rec = base.recognition_input
    assert rec["contract"] == 2
    assert (rec["content_type"], rec["pipeline"]) == (PDF, "standard")
    assert rec["page_cap"] == DEFAULT_POLICY.ceilings.pages
    assert set(rec["versions"]) == {"docling", "docling-core", "docling-parse", "docling-ibm-models"}
    assert rec["versions"]["docling"] == "2.159.2"
    cap = run(policy=SecurityPolicy(ceilings={"pages": 10}))
    assert cap.recognition_input["page_cap"] == 10
    assert not same_recognition(base, cap)


def test_the_derived_input_holds_the_derive_version_and_only_it_moves(base, monkeypatch) -> None:
    assert base.derived_input["derive_version"] == DERIVE_VERSION
    monkeypatch.setattr(resolve_module, "DERIVE_VERSION", DERIVE_VERSION + 1)
    other = run()
    assert other.derived_input["derive_version"] == DERIVE_VERSION + 1
    assert not same_derived(base, other)
    assert same_recognition(base, other)
