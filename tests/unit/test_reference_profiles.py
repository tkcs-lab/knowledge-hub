"""The KH16 reference profiles (plan 163, 3.6; phase p8b-reference-profiles).

Scenarios "Reference profile" and "Historical derivation" of the processing-profiles spec. Every test works
by configuration only: no model is loaded and no page is read. The fixture files hold the complete effective
options; a changed upstream default fails with the name of the field.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from docling.datamodel.pipeline_options import PdfPipelineOptions, TesseractCliOcrOptions

from kh_convert.profiles import catalog, presets, reference
from kh_convert.profiles.inventory import Inventory, load_manifest
from kh_convert.profiles.resolve import HIDDEN_NAMES, OPERATIONAL_NAMES, resolve
from kh_convert.profiles.security import Ceilings, SecurityPolicy

pytestmark = pytest.mark.unit

PDF = "application/pdf"
ROOT = Path(__file__).resolve().parents[2]
INVENTORY = Inventory(load_manifest(ROOT / "convert" / "models.json"))
GATED = SecurityPolicy(vlm_available=True, gate_route="docvlm")
NATIVE, GRANITE = reference.NATIVE, reference.GRANITE
FIXTURES = ROOT / "tests" / "fixtures" / "profiles"


def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def flat(node: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(node, dict) and node:
        for key, value in node.items():
            yield from flat(value, f"{path}.{key}" if path else key)
    else:
        yield path, node


def effective(name: str, profiles: dict[str, Any] | None = None):
    return resolve(name, PDF, profiles, policy=GATED, inventory=INVENTORY)


def differences(a: str, b: str) -> set[str]:
    left = dict(flat(effective(a).effective["recognition"]))
    right = dict(flat(effective(b).effective["recognition"]))
    return {k for k in left.keys() | right.keys() if left.get(k, "<none>") != right.get(k, "<none>")}


def changed_fields(name: str) -> list[str]:
    """The fields of the effective options that differ from the committed file, by name."""
    file = fixture(name)
    resolved = effective(name)
    now = dict(flat({"options": resolved.effective["recognition"]["options"]}))
    now.update(dict(flat({"backend": resolved.effective["recognition"]["backend"]})))
    was = dict(flat({"options": file["options"]}))
    was.update(dict(flat({"backend": file["backend"]})))
    return sorted(k for k in now.keys() | was.keys() if now.get(k, "<none>") != was.get(k, "<none>"))


# The table of 3.6, written once more here so that a change of the sources in reference.py is seen.
NATIVE_TABLE = {
    "do_ocr": "captured",
    "ocr_options.kind": "captured",
    "ocr_options.lang": "captured",
    "ocr_options.scale": "captured",
    "ocr_options.replace_broken_text_layer": "captured",
    "ocr_options.mode": "captured",
    "ocr_options.psm": "docling-default",
    "ocr_options.embed_render_dpi": "docling-default",
    "do_table_structure": "captured",
    "table_structure_options.kind": "captured",
    "table_structure_options.do_cell_matching": "captured",
    "layout_options.kind": "captured",
    "layout_options.model_spec.name": "captured",
    "extract_form_fields": "captured",
    "form_field_keying": "captured",
    "backend": "captured",
    "enable_remote_services": "captured",
    "allow_external_plugins": "captured",
    "generate_page_images": "captured",
    "generate_picture_images": "captured",
    "images_scale": "docling-default",
    "derivation.chunker": "derivation-r6",
    "derivation.serializer": "derivation-r6",
    "derivation.tokenizer": "derivation-r6",
}
_API_PARAMS = "vlm_options.model_spec.engine_overrides.api.extra_config.extra_generation_config.api_params"
GRANITE_TABLE = {
    "vlm_options.engine_options.engine_type": "captured",
    "vlm_options.model_spec.default_repo_id": "captured",
    "vlm_options.model_spec.revision": "captured",
    "vlm_options.engine_options.model.repo_id": "captured",
    "vlm_options.engine_options.model.revision": "captured",
    "vlm_options.model_spec.max_new_tokens": "captured",
    "vlm_options.model_spec.temperature": "captured",
    _API_PARAMS: "captured",
    "images_scale": "captured",
    "force_backend_text": "captured",
    "enable_remote_services": "captured",
    "allow_external_plugins": "captured",
    "generate_page_images": "captured",
    "generate_picture_images": "captured",
    "vlm_options.model_spec.prompt": "docling-default",
    "vlm_options.model_spec.stop_strings": "docling-default",
    "vlm_options.scale": "docling-default",
    "vlm_options.max_size": "docling-default",
    "vlm_options.batch_size": "docling-default",
    "request.max_tokens": "captured",
    "request.temperature": "captured",
    "request.skip_special_tokens": "captured",
    "request.include_stop_str_in_output": "captured",
    "request.timeout": "captured",
    "request.concurrency": "captured",
    "request.prompt": "docling-default",
    "request.stop": "docling-default",
    "output": "captured",
    "derivation.chunker": "derivation-r6",
    "derivation.serializer": "derivation-r6",
    "derivation.tokenizer": "derivation-r6",
}


# ---------------------------------------------------------------------------------------------
# the files and the effective configuration
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", reference.NAMES)
def test_the_effective_configuration_equals_the_file_field_by_field(name: str) -> None:
    assert changed_fields(name) == []
    file = fixture(name)
    resolved = effective(name)
    assert file["profile"] == name
    assert file["label"] == "reference, not a recommendation"
    assert file["options"] == resolved.effective["recognition"]["options"]
    assert file["backend"] == resolved.effective["recognition"]["backend"]
    assert file["derivation"] == resolved.effective["derivation"]


@pytest.mark.parametrize("name", reference.NAMES)
def test_the_file_holds_the_complete_options_with_a_source_for_every_value(name: str) -> None:
    file = fixture(name)
    leaves = {p for p, _ in flat(file["options"])}
    model, _ = catalog._routes()[PDF][file["pipeline"]]
    hidden = HIDDEN_NAMES | OPERATIONAL_NAMES
    fields = {n for n, f in model.model_fields.items() if not f.exclude and n not in hidden}
    assert fields <= set(file["options"]), sorted(fields - set(file["options"]))
    assert {"images_scale", "enable_remote_services", "allow_external_plugins"} <= leaves
    expected = {p for p in leaves}
    expected |= {"backend." + p for p, _ in flat(file["backend"]) if file["backend"]}
    expected |= {"derivation." + p for p, _ in flat(file["derivation"])}
    expected |= {"request." + p for p in file.get("request", {})}
    assert expected <= set(file["sources"])
    assert set(file["sources"].values()) <= set(reference.SOURCE_NAMES)


@pytest.mark.parametrize("name", reference.NAMES)
def test_a_resolved_default_is_never_marked_captured(name: str) -> None:
    file = fixture(name)
    table = NATIVE_TABLE if name == NATIVE else GRANITE_TABLE
    for path, source in file["sources"].items():
        listed = any(path == k or path.startswith(k + ".") for k in table)
        if not listed:
            assert source in ("docling-default", "pinned-here"), path
        else:
            key = max((k for k in table if path == k or path.startswith(k + ".")), key=len)
            assert source == table[key], path
    assert reference.source_of(name, "picture_description_options.prompt") == "docling-default"


def test_the_sources_in_reference_py_equal_those_of_the_plan() -> None:
    assert reference.SOURCES[NATIVE] == NATIVE_TABLE
    assert reference.SOURCES[GRANITE] == GRANITE_TABLE
    assert reference.SOURCE_NAMES == ("captured", "derivation-r6", "docling-default", "pinned-here")
    assert reference.OPERATIONAL_REFERENCE == {
        "document_timeout_seconds": {"value": 5400, "source": "captured"},
        "converter_timeout_seconds": {"value": 6000, "source": "captured"},
        "memory_gb": {"value": 10, "source": "captured"},
        "cpus": {"value": 3, "source": "captured"},
    }


def test_the_revisions_that_this_plan_fixes_are_pinned_here() -> None:
    sources = fixture(NATIVE)["sources"]
    assert sources["layout_options.model_spec.revision"] == "pinned-here"
    assert fixture(GRANITE)["sources"]["vlm_options.model_spec.revision"] == "captured"


# ---------------------------------------------------------------------------------------------
# the values of the native reference, by name
# ---------------------------------------------------------------------------------------------


def test_the_native_reference_values() -> None:
    options = effective(NATIVE).effective["recognition"]["options"]
    ocr = options["ocr_options"]
    assert effective(NATIVE).pipeline == "standard"
    assert options["do_ocr"] is True
    assert ocr["kind"] == "tesseract"
    assert ocr["lang"] == ["hun", "eng"]
    assert ocr["scale"] == 4.0
    assert ocr["replace_broken_text_layer"] is True
    assert ocr["mode"] == "default"  # force_full_page_ocr false: the deprecated name of mode full_page
    assert ocr["psm"] is None
    assert ocr["embed_render_dpi"] is True
    assert options["table_structure_options"]["do_cell_matching"] is False
    assert options["table_structure_options"]["kind"] == "docling_tableformer_v2"
    assert options["layout_options"]["model_spec"]["name"] == "layout_egret_large"
    assert options["extract_form_fields"] is True
    assert options["form_field_keying"] == "classifier"
    assert options["images_scale"] == 1.0
    assert options["heading_hierarchy_options"]["enabled"] is False
    for switch in (
        "enable_remote_services",
        "allow_external_plugins",
        "generate_page_images",
        "generate_picture_images",
    ):
        assert options[switch] is False, switch


def test_the_granite_reference_values() -> None:
    resolved = effective(GRANITE)
    options = resolved.effective["recognition"]["options"]
    vlm = options["vlm_options"]
    spec = vlm["model_spec"]
    request = fixture(GRANITE)["request"]
    assert resolved.pipeline == "vlm"
    assert resolved.sends_pages is True
    assert vlm["engine_options"]["engine_type"] == "api"
    assert vlm["engine_options"]["model"] == {
        "repo_id": "ibm-granite/granite-docling-v2-2b",
        "revision": "1188de9c73d1944d15bbd03ea8691fffe9d1ac09",
    }
    assert options["images_scale"] == 2.0
    assert options["force_backend_text"] is False
    for switch in (
        "enable_remote_services",
        "allow_external_plugins",
        "generate_page_images",
        "generate_picture_images",
    ):
        assert options[switch] is False, (
            switch
        )  # enable_remote_services is set by the converter, not the profile
    assert spec["max_new_tokens"] == request["max_tokens"] == 16384
    assert spec["temperature"] == request["temperature"] == 0.0
    assert spec["stop_strings"] == request["stop"] == ["</doclang>", "<|end_of_text|>"]
    assert spec["prompt"] == request["prompt"] == "<doclang>"
    assert spec["response_format"] == request["response_format"] == "doclang"
    api_params = spec["engine_overrides"]["api"]["extra_config"]["extra_generation_config"]["api_params"]
    assert api_params == {"skip_special_tokens": False, "include_stop_str_in_output": True}
    assert request["skip_special_tokens"] is False
    assert request["include_stop_str_in_output"] is True
    assert (vlm["scale"], vlm["max_size"]) == (2.0, None)
    assert resolved.operational["vlm_options.batch_size"] == 1
    # request timeout 600 and concurrency 1: operational, in no fingerprint
    assert resolved.operational["vlm_options.model_spec.api_overrides.api.timeout"] == 600.0
    assert resolved.operational["vlm_options.model_spec.api_overrides.api.concurrency"] == 1
    assert request["timeout"] == 600.0 and request["concurrency"] == 1


def test_both_references_carry_the_later_derivation() -> None:
    for name in reference.NAMES:
        derivation = effective(name).effective["derivation"]
        assert derivation["serializer"]["table"] == "markdown"
        assert derivation["chunker"] == {
            "kind": "hybrid",
            "merge_peers": True,
            "repeat_table_header": True,
            "max_tokens": 512,
        }
        assert derivation["tokenizer"] == {"id": "bge-m3"}


# ---------------------------------------------------------------------------------------------
# a changed upstream default is seen, with the name of the field
# ---------------------------------------------------------------------------------------------


@pytest.fixture
def upstream_default(monkeypatch: pytest.MonkeyPatch):
    classes = []

    def patch(cls: type, field: str, value: Any) -> None:
        monkeypatch.setattr(cls.model_fields[field], "default", value)
        cls.model_rebuild(force=True)
        classes.append(cls)

    yield patch
    monkeypatch.undo()
    for cls in classes:
        cls.model_rebuild(force=True)


def test_a_changed_upstream_default_fails_with_the_name_of_the_field(upstream_default) -> None:
    assert changed_fields(NATIVE) == []
    # the profile writes images_scale itself; defaults it does not write are the real probe
    upstream_default(PdfPipelineOptions, "force_backend_text", True)
    upstream_default(TesseractCliOcrOptions, "embed_render_dpi", False)
    changed = changed_fields(NATIVE)
    assert "options.force_backend_text" in changed
    assert "options.ocr_options.embed_render_dpi" in changed
    with pytest.raises(AssertionError, match="options.ocr_options.embed_render_dpi"):
        assert changed == [], f"differs from the file: {changed}"


def test_the_test_restores_the_upstream_defaults() -> None:
    assert PdfPipelineOptions().force_backend_text is False
    assert changed_fields(NATIVE) == []


# ---------------------------------------------------------------------------------------------
# the references and the presets
# ---------------------------------------------------------------------------------------------


def test_native_quality_differs_from_the_native_reference_as_the_table_says() -> None:
    assert differences("native-quality", NATIVE) == {
        "options.images_scale",
        "options.ocr_options.scale",
        "options.ocr_options.replace_broken_text_layer",
        "options.table_structure_options.do_cell_matching",
        "options.form_field_keying",
        "options.heading_hierarchy_options.enabled",
    }
    quality = effective("native-quality").effective["recognition"]["options"]
    assert (quality["images_scale"], quality["ocr_options"]["scale"]) == (2.0, 3.0)
    assert quality["ocr_options"]["replace_broken_text_layer"] is False
    assert quality["table_structure_options"]["do_cell_matching"] is True
    assert quality["form_field_keying"] == "geometric"
    assert quality["heading_hierarchy_options"]["enabled"] is True


def test_the_ocr_mode_and_the_pdf_backend_rows_of_the_table_in_2_159_2() -> None:
    # 'auto' does not exist in 2.159.2: native-quality writes 'default', as the reference does; and the
    # upstream backend default already is enforce_same_font true, so those two rows cannot differ.
    quality = effective("native-quality").effective["recognition"]
    ref = effective(NATIVE).effective["recognition"]
    assert quality["options"]["ocr_options"]["mode"] == ref["options"]["ocr_options"]["mode"] == "default"
    assert quality["backend"] == ref["backend"]
    assert ref["backend"]["enforce_same_font"] is True


def test_granite_full_differs_from_the_granite_reference_as_the_table_says() -> None:
    # F3: no recognition option differs (generate_page_images is false in both; upstream's default is true)
    assert differences("granite-full", GRANITE) == set()
    assert effective("granite-full").effective["recognition"]["options"]["generate_page_images"] is False
    full = effective("granite-full")
    ref = effective(GRANITE)
    assert full.operational["vlm_options.model_spec.api_overrides.api.timeout"] == 180.0
    assert full.operational["vlm_options.model_spec.api_overrides.api.concurrency"] == 4
    assert ref.operational["vlm_options.model_spec.api_overrides.api.timeout"] == 600.0
    assert ref.operational["vlm_options.model_spec.api_overrides.api.concurrency"] == 1
    assert full.effective["derivation"] == ref.effective["derivation"]
    options = full.effective["recognition"]["options"]["vlm_options"]
    assert options["model_spec"]["max_new_tokens"] == 16384


def test_no_preset_and_no_default_names_a_reference_profile() -> None:
    for name, body in presets.PRESETS.items():
        if name in reference.NAMES:
            continue
        assert "reference-kh16" not in json.dumps(body), name
    assert "reference-kh16" not in Path(presets.__file__).read_text().replace("reference.NAMES", "")
    for path in (ROOT / "deploy").rglob("*.y*ml"):
        live = [ln for ln in path.read_text().splitlines() if not ln.lstrip().startswith("#")]
        assert "reference-kh16" not in "\n".join(live), path


def test_the_reference_names_are_reserved_like_the_presets() -> None:
    from kh_convert.profiles.model import ProfileError

    with pytest.raises(ProfileError) as exc:
        resolve(NATIVE, PDF, {NATIVE: {"extends": "native-standard"}}, inventory=INVENTORY)
    assert {p.code for p in exc.value.problems} == {"reserved_name"}


# ---------------------------------------------------------------------------------------------
# operational numbers
# ---------------------------------------------------------------------------------------------


def test_the_four_operational_numbers_are_in_no_fingerprint_and_change_no_option(monkeypatch) -> None:
    before = {n: effective(n) for n in reference.NAMES}
    monkeypatch.setattr(
        reference,
        "OPERATIONAL_REFERENCE",
        {k: {**v, "value": v["value"] + 1} for k, v in reference.OPERATIONAL_REFERENCE.items()},
    )
    for name, old in before.items():
        new = effective(name)
        assert new.effective == old.effective
        assert new.recognition_input == old.recognition_input
        assert new.derived_input == old.derived_input
        assert new.operational == old.operational
    monkeypatch.undo()
    for resolved in before.values():
        text = json.dumps([resolved.recognition_input, resolved.derived_input], default=str)
        for key in ("5400", "6000"):
            assert f": {key}" not in text and f"[{key}" not in text
        assert "memory" not in text and "cpus" not in text
        assert resolved.operational.get("document_timeout") is None  # resolve() does not read it


def test_a_document_timeout_written_by_a_profile_is_operational_only() -> None:
    book = {
        "slow": {
            "extends": NATIVE,
            "recognition": {PDF: {"pipeline": "standard", "options": {"document_timeout": 5400}}},
        }
    }
    slow = effective("slow", book)
    plain = effective(NATIVE)
    assert slow.operational["document_timeout"] == 5400
    assert slow.recognition_input == plain.recognition_input
    assert "document_timeout" not in json.dumps(slow.recognition_input)


def test_the_shipped_ceilings_accept_both_references() -> None:
    ceilings = Ceilings()
    assert ceilings.document_timeout >= reference.OPERATIONAL_REFERENCE["document_timeout_seconds"]["value"]
    assert ceilings.document_timeout >= 7200
    for name in reference.NAMES:
        effective(name)  # no over_limit under the shipped ceilings
    dump = ceilings.model_dump()
    assert dump["images_scale"] >= 2.0
    assert dump["ocr_scale"] >= 4.0
    assert dump["max_new_tokens"] >= 16384


# ---------------------------------------------------------------------------------------------
# the historical derivation
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", reference.NAMES)
def test_the_triplet_form_changes_the_derived_input_only(name: str) -> None:
    book = {
        "history": {
            "extends": name,
            "derivation": {"serializer": reference.HISTORICAL_DERIVATION["repeat_with"]["serializer"]},
        }
    }
    ref = effective(name)
    old = effective("history", book)
    assert old.derived_input["serializer"]["table"] == "triplets"
    assert old.recognition_input == ref.recognition_input
    assert old.derived_input != ref.derived_input
    assert {k for k in old.derived_input if old.derived_input[k] != ref.derived_input[k]} == {"serializer"}


def test_the_historical_derivation_of_r3_is_recorded_with_its_sources() -> None:
    history = reference.HISTORICAL_DERIVATION
    assert history["settings"]["chunker"] == {
        "kind": "hybrid",
        "merge_peers": True,
        "repeat_table_header": True,
        "max_tokens": 512,
    }
    assert history["settings"]["tokenizer"] == {"id": "bge-m3"}
    assert history["settings"]["serializer"]["table"] == "triplets"
    assert history["sources"] == {
        "chunker": "captured",
        "tokenizer": "captured",
        "serializer": "docling-default",
    }
    book = {"h": {"extends": NATIVE, "derivation": {"serializer": history["settings"]["serializer"]}}}
    assert effective("h", book).derived_input["serializer"]["table"] == "triplets"
    assert copy.deepcopy(history) == history
