"""The security policy and the classification of options (plan 163, 3.6; phase p7-profile-security).

The options below are those of Docling 2.159.2; an upgrade that adds an option without a class fails here.
"""

from __future__ import annotations

import gc
import json
from pathlib import Path
from typing import Any, ClassVar, Literal

import pytest
from docling.datamodel.backend_options import (
    EbcdicBackendOptions,
    HTMLBackendOptions,
    LatexBackendOptions,
    MsExcelBackendOptions,
    MsWordBackendOptions,
    PdfBackendOptions,
    ThreadedDoclingParseBackendOptions,
    XBRLBackendOptions,
)
from docling.datamodel.pipeline_options import (
    OcrOptions,
    PdfPipelineOptions,
    PipelineOptions,
    VlmPipelineOptions,
)
from pydantic import ConfigDict, ValidationError, create_model

from kh_convert.profiles import build, classes
from kh_convert.profiles import walk as walk_module
from kh_convert.profiles.security import (
    DEFAULT_POLICY,
    Ceilings,
    SecurityPolicy,
    load_policy,
)

pytestmark = pytest.mark.unit

ROOT = "processing.profiles.p.recognition.application/pdf.options"
GATED = SecurityPolicy(vlm_available=True, gate_route="docvlm")
GRANITE: dict[str, Any] = {
    "images_scale": 2.0,
    "vlm_options": {
        "preset": "granite_docling_v2_2b",
        "engine_options": {"engine_type": "api"},
        "model_spec": {"max_new_tokens": 16384, "temperature": 0.0},
    },
}


def found(problems) -> set[tuple[str, str]]:
    return {(p.path.removeprefix(ROOT).lstrip("."), p.code) for p in problems}


def check(value, model=PdfPipelineOptions, policy=DEFAULT_POLICY, pipeline="standard"):
    return found(policy.check(model, value, ROOT, pipeline=pipeline))


# ---------------------------------------------------------------------------------------------
# classification
# ---------------------------------------------------------------------------------------------


class TestEveryAcceptedOptionIsClassified:
    def test_no_field_of_the_accepted_models_is_unclassified(self):
        assert classes.unclassified() == []

    def test_every_recorded_entry_names_a_reachable_field(self):
        keys = {classes.key(model, name) for model, name, _ in classes.fields()}
        assert set(classes.CLASSES) <= keys
        assert classes.REVIEWED_SWITCHES <= keys

    def test_every_field_has_one_of_the_rules_of_3_6(self):
        rules = {c.rule for _, _, c in classes.fields()}
        assert rules <= {"number", "switch", "model", "open", "typed", "closed"}

    def test_the_accepted_models_reach_the_option_kinds(self):
        names = {m.__name__ for m in classes.reachable()}
        assert {"TesseractCliOcrOptions", "LayoutObjectDetectionOptions", "ApiVlmEngineOptions"} <= names
        assert {"KserveV2OcrOptions", "PictureDescriptionApiOptions"} <= names

    def test_a_typed_map_carries_its_key_table(self):
        typed = classes.classify(PdfPipelineOptions, "ocr_options")
        assert typed.rule == "model"
        from docling.datamodel.pipeline_options import RapidOcrOptions

        params = classes.classify(RapidOcrOptions, "rapidocr_params")
        assert params.rule == "typed" and "Det.box_thresh" in params.keys
        assert not any("path" in key for key in params.keys)


class TestNewUpstreamOptionThatNeedsReview:
    """Scenario: New upstream option that needs review."""

    @pytest.fixture
    def future(self):
        class FuturePipelineOptions(PipelineOptions):
            __module__ = "docling.datamodel.pipeline_options"

            callback_address: str = ""
            request_labels: dict[str, str] = {}
            channel_options: list[tuple[str, Any]] = []
            hook: Any = None
            cache_dir: Path | None = None
            stream_to_server: bool = False
            transport_mode: Literal["local", "remote"] = "local"

        return FuturePipelineOptions

    DANGEROUS = (
        "callback_address",
        "request_labels",
        "channel_options",
        "hook",
        "cache_dir",
        "stream_to_server",
        "transport_mode",
    )

    def test_each_dangerous_shape_fails_the_classification(self, future):
        assert set(classes.unclassified((future,))) == {f"FuturePipelineOptions.{n}" for n in self.DANGEROUS}

    @pytest.mark.parametrize("name", DANGEROUS)
    def test_each_dangerous_shape_answers_unclassified(self, future, name):
        assert classes.classify(future, name).rule == "unclassified"

    def test_a_profile_that_sets_one_is_refused_with_its_path(self, future):
        value = {"callback_address": "https://203.0.113.9/", "stream_to_server": True, "do_ocr": True}
        problems = DEFAULT_POLICY.check(future, value, ROOT, pipeline="standard")
        assert found(problems) == {
            ("callback_address", "unclassified_option"),
            ("stream_to_server", "unclassified_option"),
        }
        assert all("FuturePipelineOptions" in p.message for p in problems)

    def test_a_switch_declared_again_on_a_subclass_needs_its_own_review(self):
        class RetypedOptions(PdfPipelineOptions):
            __module__ = "docling.datamodel.pipeline_options"

            do_ocr: Literal["yes", "no"] = "yes"

        assert classes.classify(PdfPipelineOptions, "do_ocr").rule == "switch"
        assert classes.classify(RetypedOptions, "do_ocr").rule == "unclassified"

    def test_a_new_kind_with_a_text_option_is_named(self):
        def with_a_new_kind() -> tuple[list[str], set[tuple[str, str]]]:
            class FutureOcrOptions(OcrOptions):
                __module__ = "docling.datamodel.pipeline_options"
                kind: ClassVar[str] = "future_ocr"
                server: str = ""

            walk_module._KINDS.clear()
            value = {"ocr_options": {"kind": "future_ocr", "server": "10.0.0.1"}}
            return classes.unclassified(), check(value)

        try:
            names, problems = with_a_new_kind()
        finally:
            walk_module._KINDS.clear()
            gc.collect()
        assert "FutureOcrOptions.server" in names
        assert problems == {("ocr_options.server", "unclassified_option")}
        assert classes.unclassified() == []  # the kind is gone again: nothing else saw it

    def test_names_are_matched_whole_never_by_a_part(self):
        class NamedOptions(PipelineOptions):
            __module__ = "docling.datamodel.pipeline_options"

            url_count: int = 0
            my_url: str = ""
            headers_text: str = ""

        assert classes.classify(NamedOptions, "url_count").rule == "number"
        assert classes.classify(NamedOptions, "my_url").rule == "unclassified"
        assert classes.classify(NamedOptions, "headers_text").rule == "unclassified"

    def test_a_class_outside_docling_is_never_taken_for_a_reviewed_one(self):
        class PdfPipelineOptions(PipelineOptions):  # the same name, another module
            do_ocr: bool = True

        assert classes.classify(PdfPipelineOptions, "do_ocr").rule == "unclassified"


# ---------------------------------------------------------------------------------------------
# closed options
# ---------------------------------------------------------------------------------------------


CLOSED_IN_A_PROFILE: list[tuple[type, dict[str, Any], str]] = [
    # addresses, headers, credentials
    (HTMLBackendOptions, {"headers": {"Authorization": "x"}}, "headers"),
    (HTMLBackendOptions, {"headers_allowed_origins": ["https://a.example"]}, "headers_allowed_origins"),
    (HTMLBackendOptions, {"source_uri": "https://a.example/"}, "source_uri"),
    (PdfBackendOptions, {"password": "secret"}, "password"),
    (
        PdfPipelineOptions,
        {"picture_description_options": {"kind": "api", "url": "http://x/"}},
        "picture_description_options.url",
    ),
    (
        PdfPipelineOptions,
        {"picture_description_options": {"kind": "api", "params": {"model": "m"}}},
        "picture_description_options.params",
    ),
    # commands, paths and file names
    (
        PdfPipelineOptions,
        {"ocr_options": {"kind": "tesseract", "tesseract_cmd": "/bin/sh"}},
        "ocr_options.tesseract_cmd",
    ),
    (PdfPipelineOptions, {"ocr_options": {"kind": "tesseract", "path": "/tmp"}}, "ocr_options.path"),
    (PdfPipelineOptions, {"artifacts_path": "/tmp/models"}, "artifacts_path"),
    (
        PdfPipelineOptions,
        {"ocr_options": {"kind": "easyocr", "model_storage_directory": "/tmp"}},
        "ocr_options.model_storage_directory",
    ),
    (
        PdfPipelineOptions,
        {"ocr_options": {"kind": "rapidocr", "det_model_path": "/tmp/d.onnx"}},
        "ocr_options.det_model_path",
    ),
    (
        PdfPipelineOptions,
        {"ocr_options": {"kind": "rapidocr", "rec_keys_path": "/tmp/k.txt"}},
        "ocr_options.rec_keys_path",
    ),
    (
        PdfPipelineOptions,
        {"ocr_options": {"kind": "rapidocr", "font_path": "/tmp/f.ttf"}},
        "ocr_options.font_path",
    ),
    (
        PdfPipelineOptions,
        {
            "layout_options": {
                "kind": "layout_object_detection",
                "engine_options": {"engine_type": "onnxruntime", "model_filename": "x.onnx"},
            }
        },
        "layout_options.engine_options.model_filename",
    ),
    # code loading
    (PdfPipelineOptions, {"allow_external_plugins": True}, "allow_external_plugins"),
    (
        PdfPipelineOptions,
        {
            "code_formula_options": {
                "engine_options": {"engine_type": "transformers", "trust_remote_code": True}
            }
        },
        "code_formula_options.engine_options.trust_remote_code",
    ),
    (
        PdfPipelineOptions,
        {"code_formula_options": {"engine_options": {"engine_type": "vllm", "model_impl": "custom"}}},
        "code_formula_options.engine_options.model_impl",
    ),
    (
        PdfPipelineOptions,
        {"ocr_options": {"kind": "easyocr", "recog_network": "custom"}},
        "ocr_options.recog_network",
    ),
    (
        PdfPipelineOptions,
        {
            "code_formula_options": {
                "model_spec": {"engine_overrides": {"transformers": {"extra_config": {}}}}
            }
        },
        "code_formula_options.model_spec.engine_overrides.transformers.extra_config",
    ),
    # fetching
    (PdfPipelineOptions, {"enable_remote_services": True}, "enable_remote_services"),
    (PdfBackendOptions, {"enable_remote_fetch": True}, "enable_remote_fetch"),
    (PdfBackendOptions, {"enable_local_fetch": True}, "enable_local_fetch"),
    (HTMLBackendOptions, {"fetch_images": True}, "fetch_images"),
    (HTMLBackendOptions, {"render_page": True}, "render_page"),
    (
        PdfPipelineOptions,
        {"ocr_options": {"kind": "easyocr", "download_enabled": True}},
        "ocr_options.download_enabled",
    ),
    # models that are not provisioned
    (
        PdfPipelineOptions,
        {"layout_options": {"kind": "layout_object_detection", "model_spec": {"repo_id": "someone/model"}}},
        "layout_options.model_spec.repo_id",
    ),
    (
        PdfPipelineOptions,
        {"layout_options": {"kind": "layout_object_detection", "model_spec": {"revision": "main"}}},
        "layout_options.model_spec.revision",
    ),
    (
        VlmPipelineOptions,
        {"vlm_options": {"preset": "granite_docling_v2_2b", "model_spec": {"default_repo_id": "someone/m"}}},
        "vlm_options.model_spec.default_repo_id",
    ),
    # whole kinds: KServe, with its gRPC addresses and switches
    (
        PdfPipelineOptions,
        {"ocr_options": {"kind": "kserve_v2_ocr", "grpc_metadata": {"k": "v"}}},
        "ocr_options",
    ),
    (
        PdfPipelineOptions,
        {"ocr_options": {"kind": "kserve_v2_ocr", "grpc_channel_args": [["a", 1]]}},
        "ocr_options",
    ),
    (PdfPipelineOptions, {"ocr_options": {"kind": "kserve_v2_ocr", "grpc_use_tls": False}}, "ocr_options"),
]


class TestForbiddenOption:
    """Scenario: Forbidden option."""

    @pytest.mark.parametrize(("model", "value", "path"), CLOSED_IN_A_PROFILE, ids=lambda x: str(x)[:40])
    def test_each_closed_example_is_refused_with_its_path(self, model, value, path):
        pipeline = "vlm" if model is VlmPipelineOptions else "standard"
        assert (path, "forbidden_by_policy") in check(value, model, GATED, pipeline)

    @pytest.mark.parametrize("name", sorted(classes.CLOSED_NAMES))
    def test_every_closed_name_is_closed_whatever_its_type(self, name):
        carrier = create_model(
            "Carrier",
            __config__=ConfigDict(protected_namespaces=()),
            __module__="docling.datamodel.pipeline_options",
            **{name: (int, 0)},
        )
        assert classes.classify(carrier, name).rule == "closed"
        for model, field_name, found_class in classes.fields():
            if field_name == name:
                assert found_class.rule == "closed", f"{model.__name__}.{name}"

    @pytest.mark.parametrize(
        ("model", "name"),
        [
            ("InlineVlmOptions", "custom_stopping_criteria"),
            ("ApiVlmOptions", "custom_stopping_criteria"),
            ("ApiVlmOptions", "url"),
            ("VllmVlmEngineOptions", "model_impl"),
            ("EngineModelConfig", "extra_config"),
            ("ChartExtractionModelOptions", "model"),
            ("HTMLBackendOptions", "render_wait_until"),
        ],
    )
    def test_closed_fields_of_models_a_profile_reaches_only_by_type(self, model, name):
        by_name = {m.__name__: m for m in classes.reachable()}
        assert classes.classify(by_name[model], name).rule == "closed"

    @pytest.mark.parametrize(
        ("model", "name"),
        [
            (LatexBackendOptions, "tikz_engine"),
            (LatexBackendOptions, "tikz_engine_trusted_input"),
            (LatexBackendOptions, "tikz_engine_timeout"),
            (LatexBackendOptions, "tikz_engine_allow_shell_escape"),
            (LatexBackendOptions, "source_uri"),
            (EbcdicBackendOptions, "layout_file"),
            (XBRLBackendOptions, "taxonomy"),
        ],
    )
    def test_closed_names_of_formats_the_hub_does_not_accept(self, model, name):
        assert classes.classify(model, name).rule == "closed"

    @pytest.mark.parametrize("model", [LatexBackendOptions, EbcdicBackendOptions, XBRLBackendOptions])
    def test_the_options_of_formats_the_hub_does_not_accept_are_closed(self, model):
        assert all(classes.classify(model, name).rule == "closed" for name in model.model_fields)
        assert check({"kind": model.model_fields["kind"].default}, model) == {("", "forbidden_by_policy")}

    def test_a_closed_value_is_refused_however_harmless_it_looks(self):
        assert check({"enable_remote_services": False, "allow_external_plugins": False}) == {
            ("enable_remote_services", "forbidden_by_policy"),
            ("allow_external_plugins", "forbidden_by_policy"),
        }

    def test_every_problem_is_reported_at_once(self):
        value = {
            "artifacts_path": "/x",
            "ocr_options": {"kind": "tesseract", "tesseract_cmd": "sh", "lang": ["hun", "eng"]},
            "images_scale": 99,
        }
        assert check(value) == {
            ("artifacts_path", "forbidden_by_policy"),
            ("ocr_options.tesseract_cmd", "forbidden_by_policy"),
            ("images_scale", "over_limit"),
        }

    def test_an_open_profile_passes(self):
        value = {
            "images_scale": 2.0,
            "extract_form_fields": True,
            "form_field_keying": "geometric",
            "heading_hierarchy_options": {"enabled": True},
            "ocr_options": {"kind": "tesseract", "lang": ["hun", "eng"], "mode": "auto", "scale": 3.0},
            "layout_options": {"kind": "layout_object_detection", "preset": "layout_egret_large"},
            "table_structure_options": {"kind": "docling_tableformer_v2", "do_cell_matching": True},
        }
        assert check(value) == set()
        assert check({"enforce_same_font": True}, PdfBackendOptions) == set()

    def test_the_check_runs_before_anything_is_built(self, monkeypatch):
        def refuse(*_args, **_kwargs):
            raise AssertionError("an option model was built")

        monkeypatch.setattr(PdfPipelineOptions, "model_validate", refuse)
        assert check({"artifacts_path": "/x"}) == {("artifacts_path", "forbidden_by_policy")}


class TestTypedMaps:
    def test_a_known_key_of_the_right_type_passes(self):
        value = {
            "vlm_options": {
                "preset": "granite_docling_v2_2b",
                "model_spec": {"extra_generation_config": {"skip_special_tokens": False}},
            }
        }
        assert check(value, VlmPipelineOptions, GATED, "vlm") == set()

    def test_an_unknown_key_is_unclassified(self):
        value = {"ocr_options": {"kind": "rapidocr", "rapidocr_params": {"Det.model_path": "/x"}}}
        assert check(value) == {("ocr_options.rapidocr_params.Det.model_path", "unclassified_option")}

    def test_a_key_that_calls_an_api_is_not_in_the_table(self):
        value = {
            "vlm_options": {
                "preset": "granite_docling_v2_2b",
                "model_spec": {"extra_generation_config": {"api_params": {"x": 1}}},
            }
        }
        assert ("vlm_options.model_spec.extra_generation_config.api_params", "unclassified_option") in check(
            value, VlmPipelineOptions, GATED, "vlm"
        )

    def test_a_value_of_the_wrong_type_is_invalid(self):
        value = {"ocr_options": {"kind": "rapidocr", "rapidocr_params": {"Det.box_thresh": "high"}}}
        assert check(value) == {("ocr_options.rapidocr_params.Det.box_thresh", "invalid_value")}
        assert (
            classes.fits(True, (bool,))
            and not classes.fits(True, (int,))
            and classes.fits("auto", (bool, "auto"))
        )


# ---------------------------------------------------------------------------------------------
# one way out only
# ---------------------------------------------------------------------------------------------


API_ELSEWHERE: list[tuple[type, str, dict[str, Any], str]] = [
    (
        PdfPipelineOptions,
        "standard",
        {"code_formula_options": {"engine_options": {"engine_type": "api"}}},
        "code_formula_options.engine_options",
    ),
    (
        PdfPipelineOptions,
        "standard",
        {"chart_extraction_options": {"engine_options": {"engine_type": "api_openai"}}},
        "chart_extraction_options.engine_options",
    ),
    (
        VlmPipelineOptions,
        "vlm",
        {"chart_extraction_options": {"engine_options": {"engine_type": "api"}}},
        "chart_extraction_options.engine_options",
    ),
    (
        PdfPipelineOptions,
        "standard",
        {"picture_description_options": {"kind": "api"}},
        "picture_description_options",
    ),
    (
        VlmPipelineOptions,
        "vlm",
        {"picture_description_options": {"kind": "api"}},
        "picture_description_options",
    ),
    (
        PdfPipelineOptions,
        "standard",
        {
            "picture_description_options": {
                "kind": "picture_description_vlm_engine",
                "engine_options": {"engine_type": "api_ollama"},
            }
        },
        "picture_description_options.engine_options",
    ),
    (
        VlmPipelineOptions,
        "standard",
        {"vlm_options": {"engine_options": {"engine_type": "api"}}},
        "vlm_options.engine_options",
    ),
]
KSERVE: list[tuple[dict[str, Any], str]] = [
    ({"ocr_options": {"kind": "kserve_v2_ocr"}}, "ocr_options"),
    (
        {
            "layout_options": {
                "kind": "layout_object_detection",
                "engine_options": {"engine_type": "api_kserve_v2"},
            }
        },
        "layout_options.engine_options",
    ),
    (
        {"picture_classification_options": {"engine_options": {"engine_type": "api_kserve_v2"}}},
        "picture_classification_options.engine_options",
    ),
    (
        {
            "layout_options": {
                "kind": "layout_object_detection",
                "model_spec": {"engine_overrides": {"api_kserve_v2": {}}},
            }
        },
        "layout_options.model_spec.engine_overrides.api_kserve_v2",
    ),
]
HIDDEN: list[tuple[type, str, dict[str, Any], str]] = [
    (
        PdfPipelineOptions,
        "standard",
        {"code_formula_options": {"model_spec": {"engine_overrides": {"api": {"torch_dtype": "bfloat16"}}}}},
        "code_formula_options.model_spec.engine_overrides.api",
    ),
    (
        PdfPipelineOptions,
        "standard",
        {"code_formula_options": {"model_spec": {"api_overrides": {"api_openai": {"timeout": 30}}}}},
        "code_formula_options.model_spec.api_overrides.api_openai",
    ),
    (
        VlmPipelineOptions,
        "vlm",
        {
            "picture_description_options": {
                "kind": "picture_description_vlm_engine",
                "model_spec": {"api_overrides": {"api": {"concurrency": 1}}},
            }
        },
        "picture_description_options.model_spec.api_overrides.api",
    ),
    (
        VlmPipelineOptions,
        "vlm",
        {"chart_extraction_options": {"model_spec": {"engine_overrides": {"api_lmstudio": {}}}}},
        "chart_extraction_options.model_spec.engine_overrides.api_lmstudio",
    ),
]


class TestOneWayOutOnly:
    @pytest.mark.parametrize(("model", "pipeline", "value", "path"), API_ELSEWHERE, ids=lambda x: str(x)[:40])
    def test_an_api_engine_outside_vlm_options_is_refused_with_its_path(self, model, pipeline, value, path):
        assert (path, "forbidden_by_policy") in check(value, model, GATED, pipeline)
        assert not GATED.sends_pages(model, value, pipeline=pipeline)

    @pytest.mark.parametrize(("value", "path"), KSERVE, ids=lambda x: str(x)[:40])
    def test_a_kserve_engine_is_refused_everywhere(self, value, path):
        assert (path, "forbidden_by_policy") in check(value, PdfPipelineOptions, GATED, "standard")

    @pytest.mark.parametrize(("model", "pipeline", "value", "path"), HIDDEN, ids=lambda x: str(x)[:40])
    def test_an_api_engine_hidden_in_overrides_is_refused(self, model, pipeline, value, path):
        assert (path, "forbidden_by_policy") in check(value, model, GATED, pipeline)

    def test_an_api_engine_at_vlm_options_of_the_vlm_pipeline_sends_pages(self):
        assert check(GRANITE, VlmPipelineOptions, GATED, "vlm") == set()
        assert GATED.sends_pages(VlmPipelineOptions, GRANITE, pipeline="vlm")
        overrides = {
            "vlm_options": {
                "preset": "granite_docling_v2_2b",
                "engine_options": {"engine_type": "api"},
                "model_spec": {"api_overrides": {"api": {"concurrency": 2}}},
            }
        }
        assert check(overrides, VlmPipelineOptions, GATED, "vlm") == set()

    def test_a_local_engine_sends_no_pages(self):
        local = {
            "vlm_options": {
                "preset": "granite_docling_v2_2b",
                "engine_options": {"engine_type": "transformers"},
            }
        }
        assert check(local, VlmPipelineOptions, GATED, "vlm") == set()
        assert not GATED.sends_pages(VlmPipelineOptions, local, pipeline="vlm")

    def test_the_built_in_default_forbids_sending_pages(self):
        assert not DEFAULT_POLICY.allows_sends_pages
        assert check(GRANITE, VlmPipelineOptions, DEFAULT_POLICY, "vlm") == {
            ("", "forbidden_by_policy"),
            ("vlm_options.engine_options", "forbidden_by_policy"),
        }
        assert load_policy(None) is DEFAULT_POLICY

    def test_a_route_without_the_vlm_pipeline_sends_nothing(self):
        policy = SecurityPolicy(vlm_available=False, gate_route="docvlm")
        assert ("", "forbidden_by_policy") in check(GRANITE, VlmPipelineOptions, policy, "vlm")
        assert not policy.allows_sends_pages

    def test_the_vlm_pipeline_without_a_route_runs_only_local_engines(self):
        policy = SecurityPolicy(vlm_available=True)
        assert check(GRANITE, VlmPipelineOptions, policy, "vlm") == {
            ("vlm_options.engine_options", "forbidden_by_policy")
        }

    def test_the_address_of_the_api_engine_stays_closed_at_its_one_place(self):
        value = {
            "vlm_options": {
                "preset": "granite_docling_v2_2b",
                "engine_options": {
                    "engine_type": "api",
                    "url": "http://203.0.113.9/",
                    "headers": {"a": "b"},
                    "params": {"model": "m"},
                },
            }
        }
        assert check(value, VlmPipelineOptions, GATED, "vlm") == {
            ("vlm_options.engine_options.url", "forbidden_by_policy"),
            ("vlm_options.engine_options.headers", "forbidden_by_policy"),
            ("vlm_options.engine_options.params", "forbidden_by_policy"),
        }

    def test_the_built_configuration_is_checked_with_the_values_of_its_preset(self):
        instance = build(VlmPipelineOptions, GRANITE, ROOT)
        assert GATED.check_effective(instance, ROOT, pipeline="vlm") == []
        assert found(DEFAULT_POLICY.check_effective(instance, ROOT, pipeline="vlm")) == {
            ("", "forbidden_by_policy"),
            ("vlm_options.engine_options", "forbidden_by_policy"),
        }
        small = GATED.model_copy(update={"ceilings": Ceilings(max_new_tokens=8192)})
        assert found(small.check_effective(instance, ROOT, pipeline="vlm")) == {
            ("vlm_options.model_spec.max_new_tokens", "over_limit")
        }

    def test_upstream_defaults_fit_the_default_policy(self):
        for model in classes.accepted_roots():
            if model is not VlmPipelineOptions:
                assert DEFAULT_POLICY.check_effective(model(), ROOT, pipeline="standard") == []


# ---------------------------------------------------------------------------------------------
# ceilings
# ---------------------------------------------------------------------------------------------


OVER_LIMIT: list[tuple[str, type, str, dict[str, Any], str]] = [
    ("document_timeout", PdfPipelineOptions, "standard", {"document_timeout": 7201}, "document_timeout"),
    (
        "threads",
        PdfPipelineOptions,
        "standard",
        {"accelerator_options": {"num_threads": 17}},
        "accelerator_options.num_threads",
    ),
    (
        "parser_threads",
        ThreadedDoclingParseBackendOptions,
        "standard",
        {"parser_threads": 17},
        "parser_threads",
    ),
    ("images_scale", PdfPipelineOptions, "standard", {"images_scale": 4.5}, "images_scale"),
    (
        "ocr_scale",
        PdfPipelineOptions,
        "standard",
        {"ocr_options": {"kind": "tesseract", "scale": 4.5}},
        "ocr_options.scale",
    ),
    ("batch_size", PdfPipelineOptions, "standard", {"layout_batch_size": 65}, "layout_batch_size"),
    ("queue_size", PdfPipelineOptions, "standard", {"queue_max_size": 1001}, "queue_max_size"),
    (
        "concurrency",
        VlmPipelineOptions,
        "vlm",
        {
            "vlm_options": {
                "preset": "granite_docling_v2_2b",
                "engine_options": {"engine_type": "api", "concurrency": 9},
            }
        },
        "vlm_options.engine_options.concurrency",
    ),
    (
        "max_image_pixels",
        PdfBackendOptions,
        "standard",
        {"max_image_pixels": 178_956_971},
        "max_image_pixels",
    ),
    (
        "max_new_tokens",
        VlmPipelineOptions,
        "vlm",
        {"vlm_options": {"preset": "granite_docling_v2_2b", "model_spec": {"max_new_tokens": 16385}}},
        "vlm_options.model_spec.max_new_tokens",
    ),
    (
        "archive_bytes",
        MsWordBackendOptions,
        "standard",
        {"max_total_bytes": (1 << 30) + 1},
        "max_total_bytes",
    ),
    ("archive_members", MsExcelBackendOptions, "standard", {"max_member_count": 100_001}, "max_member_count"),
]


class TestCeilings:
    @pytest.mark.parametrize(
        ("ceiling", "model", "pipeline", "value", "path"), OVER_LIMIT, ids=lambda x: str(x)[:30]
    )
    def test_one_value_over_each_ceiling_is_refused_with_its_path(
        self, ceiling, model, pipeline, value, path
    ):
        problems = GATED.check(model, value, ROOT, pipeline=pipeline)
        assert found(problems) == {(path, "over_limit")}
        assert ceiling in problems[0].message

    def test_pages_are_capped_as_an_operational_value(self):
        assert found(GATED.check_operational({"pages": 5001}, ROOT)) == {("pages", "over_limit")}
        assert GATED.check_operational({"pages": 5000, "document_timeout": 7200}, ROOT) == []
        assert found(GATED.check_operational({"page": 1}, ROOT)) == {("page", "unclassified_option")}

    def test_every_ceiling_has_a_test(self):
        assert {row[0] for row in OVER_LIMIT} | {"pages"} == set(Ceilings.model_fields)

    def test_a_value_over_the_ceiling_inside_a_typed_map_is_refused(self):
        value = {
            "vlm_options": {
                "preset": "granite_docling_v2_2b",
                "model_spec": {"extra_generation_config": {"max_new_tokens": 99999}},
            }
        }
        assert check(value, VlmPipelineOptions, GATED, "vlm") == {
            ("vlm_options.model_spec.extra_generation_config.max_new_tokens", "over_limit")
        }

    def test_the_shipped_ceilings_admit_the_reference_values(self):
        native = {
            "document_timeout": 5400,
            "images_scale": 1.0,
            "ocr_options": {"kind": "tesseract", "scale": 4.0, "lang": ["hun", "eng"]},
        }
        assert check(native) == set()
        assert check(GRANITE, VlmPipelineOptions, GATED, "vlm") == set()

    def test_an_administrator_may_lower_a_ceiling(self):
        policy = SecurityPolicy(ceilings=Ceilings(images_scale=1.0))
        assert check({"images_scale": 2.0}, policy=policy) == {("images_scale", "over_limit")}


# ---------------------------------------------------------------------------------------------
# the policy file
# ---------------------------------------------------------------------------------------------


class TestPolicyFile:
    def test_a_policy_is_loaded_from_json(self, tmp_path):
        path = tmp_path / "security.json"
        path.write_text(
            json.dumps(
                {
                    "vlm_available": True,
                    "gate_route": "docvlm",
                    "model_paths": ["/models/extra"],
                    "extra_manifest_sha256": "a" * 64,
                    "ceilings": {"max_new_tokens": 8192, "document_timeout": 3600},
                }
            )
        )
        policy = load_policy(path)
        assert policy.allows_sends_pages
        assert policy.model_paths == ("/models/extra",)
        assert policy.ceilings.max_new_tokens == 8192 and policy.ceilings.pages == 5000

    @pytest.mark.parametrize(
        "body",
        [
            {"vlm_available": "yes"},
            {"vlm_avialable": True},
            {"ceilings": {"pages": "many"}},
            {"ceilings": {"page": 3}},
            {"extra_manifest_sha256": "not-a-hash"},
            {"gate_route": ""},
        ],
    )
    def test_a_policy_is_strict(self, body):
        with pytest.raises(ValidationError):
            SecurityPolicy.from_json(json.dumps(body))

    def test_an_unreadable_policy_file_names_no_content(self, tmp_path):
        path = tmp_path / "security.json"
        path.write_text('{"gate_route": "secret-route", "x": 1}')
        with pytest.raises(ValueError) as info:
            load_policy(path)
        assert "secret-route" not in str(info.value)
        with pytest.raises(ValueError):
            load_policy(tmp_path / "missing.json")

    def test_a_policy_cannot_be_changed_once_read(self):
        with pytest.raises(ValidationError):
            DEFAULT_POLICY.vlm_available = True  # type: ignore[misc]
