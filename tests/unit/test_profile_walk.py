"""Profiles are checked against Docling's own option models (plan 163, 3.6; phase p6-profile-walk).

The options below are those of Docling 2.159.2 (docling-core 2.110.0); an upgrade that renames one shows here.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from docling.datamodel.pipeline_options import (
    BaseOptions,
    LayoutObjectDetectionOptions,
    PdfPipelineOptions,
    TableStructureV2Options,
    TesseractCliOcrOptions,
    VlmConvertOptions,
    VlmPipelineOptions,
)

from kh_convert.profiles import Problem, ProfileError, build, dump, merge
from kh_convert.profiles import walk as walk_module

pytestmark = pytest.mark.unit

ROOT = "processing.profiles.p.recognition.application/pdf.options"


def problems_of(model, value, path=ROOT) -> list[Problem]:
    with pytest.raises(ProfileError) as info:
        build(model, value, path)
    return list(info.value.problems)


class TestMisspelledOption:
    """Scenario: Misspelled option."""

    def test_misspelled_key_at_depth_one_names_its_path(self):
        found = problems_of(PdfPipelineOptions, {"images_scal": 2.0})
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.images_scal", "unknown_option")]

    def test_misspelled_key_at_depth_three_names_its_path(self):
        value = {"vlm_options": {"preset": "granite_docling_v2_2b", "model_spec": {"max_new_token": 5}}}
        found = problems_of(VlmPipelineOptions, value)
        assert [(p.path, p.code) for p in found] == [
            (f"{ROOT}.vlm_options.model_spec.max_new_token", "unknown_option")
        ]

    def test_misspelled_key_below_a_kind_is_checked_against_that_kind(self):
        found = problems_of(PdfPipelineOptions, {"ocr_options": {"kind": "tesseract", "lanf": ["eng"]}})
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.ocr_options.lanf", "unknown_option")]

    def test_every_problem_is_reported_not_only_the_first(self):
        value = {"imagse_scale": 1, "ocr_options": {"kind": "tesseract", "lanf": 1}, "do_ocr": "maybe"}
        found = problems_of(PdfPipelineOptions, value)
        assert {(p.path.removeprefix(ROOT + "."), p.code) for p in found} == {
            ("imagse_scale", "unknown_option"),
            ("ocr_options.lanf", "unknown_option"),
            ("do_ocr", "invalid_value"),
        }

    def test_a_key_that_is_not_a_map_where_a_map_belongs_is_an_invalid_value(self):
        found = problems_of(PdfPipelineOptions, {"heading_hierarchy_options": 3})
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.heading_hierarchy_options", "invalid_value")]

    def test_options_that_are_not_a_map_are_refused(self):
        found = problems_of(PdfPipelineOptions, ["images_scale"])
        assert [(p.path, p.code) for p in found] == [(ROOT, "invalid_value")]

    def test_no_list_of_option_names_exists_in_the_walk(self):
        source = Path(walk_module.__file__).read_text()
        names = set(PdfPipelineOptions.model_fields) | set(TesseractCliOcrOptions.model_fields)
        # "kind" and "engine_type" are the discriminators of the model, not options of it
        names -= {"kind", "engine_type"}
        quoted = [n for n in names if f'"{n}"' in source or f"'{n}'" in source]
        assert quoted == []


class TestOptionWithoutAFieldOfItsOwn:
    """Scenario: Option without a field of its own."""

    def test_heading_hierarchy_reaches_the_pipeline_options(self):
        built = build(
            PdfPipelineOptions, {"heading_hierarchy_options": {"enabled": True, "max_level": 4}}, ROOT
        )
        assert isinstance(built, PdfPipelineOptions)
        assert built.heading_hierarchy_options.enabled is True
        assert built.heading_hierarchy_options.max_level == 4

    def test_it_appears_in_the_effective_configuration(self):
        built = build(PdfPipelineOptions, {"heading_hierarchy_options": {"enabled": True}}, ROOT)
        effective = dump(built)
        assert effective["heading_hierarchy_options"]["enabled"] is True
        assert "images_scale" in effective  # the complete dump lists what nobody set

    def test_a_nested_option_that_the_product_never_named_is_reached_too(self):
        built = build(PdfPipelineOptions, {"script_position_options": {"enabled": False}}, ROOT)
        assert built.script_position_options.enabled is False


class TestKinds:
    def test_ocr_kind_gives_the_concrete_class_not_the_base(self):
        built = build(
            PdfPipelineOptions, {"ocr_options": {"kind": "tesseract", "lang": ["hun", "eng"]}}, ROOT
        )
        assert type(built.ocr_options) is TesseractCliOcrOptions
        assert built.ocr_options.lang == ["hun", "eng"]

    def test_table_kind_gives_the_concrete_class(self):
        built = build(
            PdfPipelineOptions, {"table_structure_options": {"kind": "docling_tableformer_v2"}}, ROOT
        )
        assert type(built.table_structure_options) is TableStructureV2Options

    def test_a_field_typed_by_a_base_class_needs_a_kind(self):
        found = problems_of(PdfPipelineOptions, {"ocr_options": {"lang": ["eng"]}})
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.ocr_options", "missing_kind")]
        assert "tesseract" in found[0].message

    def test_unknown_kind_lists_the_known_ones(self):
        found = problems_of(PdfPipelineOptions, {"ocr_options": {"kind": "tesseractt"}})
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.ocr_options.kind", "unknown_kind")]
        assert "tesseract" in found[0].message and "easyocr" in found[0].message

    def test_engine_type_picks_the_class_of_an_engine_field(self):
        value = {
            "vlm_options": {
                "preset": "granite_docling_v2_2b",
                "engine_options": {"engine_type": "transformers"},
            }
        }
        built = build(VlmPipelineOptions, value, ROOT)
        assert type(built.vlm_options.engine_options).__name__ == "TransformersVlmEngineOptions"

    def test_one_class_serves_every_api_variant_of_the_engine(self):
        value = {
            "vlm_options": {
                "preset": "granite_docling_v2_2b",
                "engine_options": {"engine_type": "api_openai"},
            }
        }
        built = build(VlmPipelineOptions, value, ROOT)
        assert type(built.vlm_options.engine_options).__name__ == "ApiVlmEngineOptions"
        assert built.vlm_options.engine_options.engine_type.value == "api_openai"

    def test_unknown_engine_type_lists_the_known_ones(self):
        value = {
            "vlm_options": {"preset": "granite_docling_v2_2b", "engine_options": {"engine_type": "cloud"}}
        }
        found = problems_of(VlmPipelineOptions, value)
        assert [(p.path, p.code) for p in found] == [
            (f"{ROOT}.vlm_options.engine_options.engine_type", "unknown_kind")
        ]
        assert "transformers" in found[0].message

    def test_two_concrete_classes_with_one_kind_stop_the_walk(self):
        class Base(BaseOptions):
            pass

        class One(Base):
            kind = "same"

        class Two(Base):
            kind = "same"

        assert One.kind == Two.kind
        with pytest.raises(walk_module.AmbiguousKindError, match="same"):
            walk_module._kinds_of(Base)

    def test_the_real_option_classes_have_no_kind_twice(self):
        for model in (
            PdfPipelineOptions.model_fields["ocr_options"].annotation,
            PdfPipelineOptions.model_fields["layout_options"].annotation,
            PdfPipelineOptions.model_fields["table_structure_options"].annotation,
            PdfPipelineOptions.model_fields["picture_description_options"].annotation,
            VlmConvertOptions.model_fields["engine_options"].annotation,
        ):
            assert walk_module._kinds_of(model).known()


class TestPresets:
    def test_layout_preset_comes_from_the_upstream_registry(self):
        value = {"layout_options": {"kind": "layout_object_detection", "preset": "layout_egret_large"}}
        built = build(PdfPipelineOptions, value, ROOT)
        assert isinstance(built.layout_options, LayoutObjectDetectionOptions)
        assert built.layout_options.model_spec.name == "layout_egret_large"
        assert built.layout_options.model_spec.repo_id == "docling-project/docling-layout-egret-large"

    def test_the_remaining_keys_override_the_preset(self):
        value = {
            "layout_options": {
                "kind": "layout_object_detection",
                "preset": "layout_egret_large",
                "keep_empty_clusters": True,
            }
        }
        built = build(PdfPipelineOptions, value, ROOT)
        assert built.layout_options.keep_empty_clusters is True
        assert built.layout_options.model_spec.name == "layout_egret_large"

    def test_an_override_of_a_part_keeps_the_rest_of_the_preset(self):
        value = {
            "vlm_options": {
                "preset": "granite_docling_v2_2b",
                "engine_options": {"engine_type": "api"},
                "model_spec": {"max_new_tokens": 8192, "temperature": 0.0},
            }
        }
        built = build(VlmPipelineOptions, value, ROOT).vlm_options
        assert type(built).__name__ == "VlmConvertOptions"
        assert built.model_spec.max_new_tokens == 8192
        assert built.model_spec.name == "Granite-Docling-v2-2B"
        assert built.model_spec.stop_strings == ["</doclang>", "<|end_of_text|>"]
        assert built.engine_options.engine_type.value == "api"

    def test_unknown_preset_lists_the_known_ones(self):
        value = {"layout_options": {"kind": "layout_object_detection", "preset": "layout_nope"}}
        found = problems_of(PdfPipelineOptions, value)
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.layout_options.preset", "unknown_preset")]
        assert "layout_egret_large" in found[0].message

    def test_a_misspelled_override_of_a_preset_names_its_path(self):
        value = {
            "layout_options": {"kind": "layout_object_detection", "preset": "layout_egret_large", "x": 1}
        }
        found = problems_of(PdfPipelineOptions, value)
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.layout_options.x", "unknown_option")]

    def test_preset_is_unknown_where_the_class_has_no_presets(self):
        found = problems_of(PdfPipelineOptions, {"ocr_options": {"kind": "tesseract", "preset": "x"}})
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.ocr_options.preset", "unknown_option")]


class TestInvalidValues:
    def test_a_value_of_the_wrong_type_is_invalid_with_the_profile_path(self):
        found = problems_of(PdfPipelineOptions, {"images_scale": "large"})
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.images_scale", "invalid_value")]

    def test_a_wrong_value_below_a_kind_carries_the_whole_path(self):
        found = problems_of(PdfPipelineOptions, {"ocr_options": {"kind": "tesseract", "lang": "eng"}})
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.ocr_options.lang", "invalid_value")]

    def test_a_wrong_enumeration_value_is_invalid(self):
        found = problems_of(PdfPipelineOptions, {"form_field_keying": "psychic"})
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.form_field_keying", "invalid_value")]

    def test_a_list_index_is_part_of_the_path(self):
        found = problems_of(PdfPipelineOptions, {"ocr_options": {"kind": "tesseract", "lang": ["eng", 7]}})
        assert [(p.path, p.code) for p in found] == [(f"{ROOT}.ocr_options.lang[1]", "invalid_value")]


class TestImports:
    def test_the_walk_never_loads_torch(self):
        build(PdfPipelineOptions, {"layout_options": {"kind": "layout_object_detection"}}, ROOT)
        assert "torch" not in sys.modules


class TestRoundTrip:
    def test_native_options_survive_build_and_dump(self):
        value = {
            "images_scale": 2.0,
            "extract_form_fields": True,
            "form_field_keying": "geometric",
            "heading_hierarchy_options": {"enabled": True},
            "ocr_options": {"kind": "tesseract", "lang": ["hun", "eng"], "mode": "default"},
            "layout_options": {"kind": "layout_object_detection", "preset": "layout_egret_large"},
            "table_structure_options": {"kind": "docling_tableformer_v2", "do_cell_matching": False},
        }
        built = build(PdfPipelineOptions, value, ROOT)
        again = build(PdfPipelineOptions, dump(built, exclude_unset=True), ROOT)
        assert dump(again) == dump(built)
        assert type(again.ocr_options) is TesseractCliOcrOptions
        assert again.table_structure_options.do_cell_matching is False

    def test_vlm_options_survive_build_and_dump(self):
        value = {
            "images_scale": 2.0,
            "vlm_options": {
                "preset": "granite_docling_v2_2b",
                "engine_options": {"engine_type": "api"},
                "model_spec": {"max_new_tokens": 16384, "temperature": 0.0},
            },
        }
        built = build(VlmPipelineOptions, value, ROOT)
        again = build(VlmPipelineOptions, dump(built, exclude_unset=True), ROOT)
        assert dump(again) == dump(built)

    def test_the_dump_is_plain_data(self):
        built = build(PdfPipelineOptions, {"ocr_options": {"kind": "tesseract"}}, ROOT)
        assert _plain_only(dump(built))


def _plain_only(value) -> bool:
    if isinstance(value, dict):
        return all(isinstance(k, str) and _plain_only(v) for k, v in value.items())
    if isinstance(value, list):
        return all(_plain_only(v) for v in value)
    return value is None or isinstance(value, str | int | float | bool)


class TestExtends:
    def test_maps_merge_and_lists_and_scalars_replace(self):
        profiles = {
            "base": {
                "recognition": {
                    "pdf": {"pipeline": "standard", "options": {"lang": ["hun", "eng"], "scale": 3.0}}
                },
                "derivation": {"chunker": {"max_tokens": 512}},
            },
            "child": {
                "extends": "base",
                "recognition": {"pdf": {"options": {"lang": ["eng"], "images_scale": 2.0}}},
            },
        }
        merged = merge("child", profiles)
        assert merged == {
            "recognition": {
                "pdf": {
                    "pipeline": "standard",
                    "options": {"lang": ["eng"], "scale": 3.0, "images_scale": 2.0},
                }
            },
            "derivation": {"chunker": {"max_tokens": 512}},
        }

    def test_the_chain_may_have_several_links_and_the_input_is_not_changed(self):
        profiles = {
            "a": {"x": {"v": 1, "w": 1}},
            "b": {"extends": "a", "x": {"v": 2}},
            "c": {"extends": "b", "y": 3},
        }
        assert merge("c", profiles) == {"x": {"v": 2, "w": 1}, "y": 3}
        assert profiles["a"] == {"x": {"v": 1, "w": 1}}

    def test_an_extends_cycle_is_a_problem(self):
        profiles = {"a": {"extends": "b"}, "b": {"extends": "c"}, "c": {"extends": "a"}}
        with pytest.raises(ProfileError) as info:
            merge("a", profiles)
        (problem,) = info.value.problems
        assert problem.code == "extends_cycle"
        assert "a -> b -> c -> a" in problem.message

    def test_a_profile_that_extends_itself_is_a_cycle(self):
        with pytest.raises(ProfileError) as info:
            merge("a", {"a": {"extends": "a"}})
        assert info.value.problems[0].code == "extends_cycle"

    def test_an_unknown_parent_is_a_problem_with_its_path(self):
        with pytest.raises(ProfileError) as info:
            merge("a", {"a": {"extends": "nowhere"}})
        (problem,) = info.value.problems
        assert (problem.path, problem.code) == ("profiles.a.extends", "unknown_extends")

    def test_an_unknown_profile_is_a_problem(self):
        with pytest.raises(ProfileError) as info:
            merge("nope", {})
        assert info.value.problems[0].code == "unknown_profile"
