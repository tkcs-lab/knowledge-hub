"""kh-convert recognition stage (plan 163, 3.5 and 3.6): the options of Docling built from ``Resolved``, the
page outcomes, the route of the vlm pipeline, and what never leaves the child.

``DocumentConverter`` is replaced by a fake that returns the documents of ``tests/support/native_docs.py``;
the declarative formats are also converted for real, with every socket forbidden.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import socket
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from docling.datamodel.base_models import ConversionStatus, InputFormat, VlmStopReason
from docling.datamodel.pipeline_options import PdfPipelineOptions, VlmPipelineOptions
from docling.document_converter import DocumentConverter as RealConverter
from docling.models.inference_engines.vlm.base import VlmEngineInput
from docling.models.stages.vlm_convert.vlm_convert_model import VlmConvertModel
from docling.pipeline.simple_pipeline import SimplePipeline
from docling.pipeline.standard_pdf_pipeline import StandardPdfPipeline
from docling.pipeline.vlm_pipeline import VlmPipeline
from PIL import Image

from kh_convert import child, control, frames, recognize
from kh_convert.stages import StageSettings
from tests.support import native_docs

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "profiles"
PDF = "application/pdf"
DOCX = recognize.DOCX
PPTX = recognize.PPTX
GATE = "https://gate.example.test/v1/chat/completions"
TOKEN = "gate-token-" + "x" * 32
CANARY = "CANARY-5d1c-from-the-document-or-the-model"
ORIGINAL = b"%PDF-1.7 not read: the converter is a fake"


# --- the fakes ----------------------------------------------------------------------------------------


class FakeConverter:
    """Stands in for ``DocumentConverter``: records its arguments and returns one prepared result."""

    built: list[FakeConverter] = []
    result: Any = None

    def __init__(self, allowed_formats: list[Any], format_options: dict[Any, Any]) -> None:
        self.allowed_formats = allowed_formats
        self.format_options = format_options
        self.calls: list[dict[str, Any]] = []
        type(self).built.append(self)

    def convert(self, source: Any, **kwargs: Any) -> Any:
        self.calls.append({"name": source.name, **kwargs})
        return type(self).result


def page(number: int, stop: VlmStopReason | None = None, broken: bool = False) -> Any:
    response = None if stop is None else SimpleNamespace(stop_reason=stop)
    return SimpleNamespace(
        page_no=number, predictions=SimpleNamespace(vlm_response=response), _broken_text_layer=broken
    )


def error(page_no: int | None = None, text: str = CANARY, category: str = "unknown") -> Any:
    return SimpleNamespace(error_message=text, category=category, page_no=page_no)


def conversion(document: Any, status: ConversionStatus = ConversionStatus.SUCCESS, **fields: Any) -> Any:
    return SimpleNamespace(
        status=status,
        document=document,
        pages=fields.get("pages", []),
        errors=fields.get("errors", []),
    )


@pytest.fixture(autouse=True)
def fake_converter(monkeypatch: pytest.MonkeyPatch) -> type[FakeConverter]:
    import docling.document_converter as module

    FakeConverter.built = []
    FakeConverter.result = None
    monkeypatch.setattr(module, "DocumentConverter", FakeConverter)
    monkeypatch.setattr(child, "_conn", None)  # declare_sends_pages has no pipe in a unit test
    return FakeConverter


@pytest.fixture
def no_socket(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every way to open a connection raises; the list names the attempts."""
    attempts: list[str] = []

    def refuse(name: str):
        def raiser(*_a: Any, **_k: Any) -> Any:
            attempts.append(name)
            raise AssertionError(f"a socket was used: {name}")

        return raiser

    monkeypatch.setattr(socket, "socket", refuse("socket"))
    monkeypatch.setattr(socket, "create_connection", refuse("create_connection"))
    monkeypatch.setattr(socket, "getaddrinfo", refuse("getaddrinfo"))
    return attempts


def write_policy(tmp_path: Path, **values: Any) -> str:
    path = tmp_path / "security.json"
    path.write_text(json.dumps(values), encoding="utf-8")
    return str(path)


@pytest.fixture
def artifacts(tmp_path: Path) -> Path:
    folder = tmp_path / "models"
    folder.mkdir()
    (folder / "models.json").write_bytes((ROOT / "convert" / "models.json").read_bytes())
    return folder


@pytest.fixture
def token_file(tmp_path: Path) -> str:
    path = tmp_path / "gate-token"
    path.write_text(TOKEN + "\n", encoding="utf-8")
    return str(path)


@pytest.fixture
def native_settings(tmp_path: Path, artifacts: Path) -> StageSettings:
    return StageSettings(artifacts_path=str(artifacts), security_file=write_policy(tmp_path))


@pytest.fixture
def vlm_settings(tmp_path: Path, artifacts: Path, token_file: str) -> StageSettings:
    policy = write_policy(tmp_path, vlm_available=True, gate_route=GATE)
    return StageSettings(artifacts_path=str(artifacts), security_file=policy, gate_token_file=token_file)


def manifest(profile: str, content_type: str = PDF, **more: Any) -> dict[str, Any]:
    return {"job_id": "job-1", "profile": profile, "content_type": content_type, **more}


def native_of(parts: list[frames.Part]) -> dict[str, Any]:
    assert [p.name for p in parts] == ["native"]
    return json.loads(gzip.decompress(parts[0].data))


def document_with_pages(*numbers: int) -> Any:
    """One document of the layout corpus; the pages that the fake result names are the same."""
    return native_docs.right(numbers[0])


# --- the option objects -------------------------------------------------------------------------------


def test_native_reference_builds_the_upstream_classes(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4))
    recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    (converter,) = fake_converter.built
    ((fmt, option),) = converter.format_options.items()
    assert fmt is InputFormat.PDF
    assert converter.allowed_formats == [InputFormat.PDF]
    assert option.pipeline_cls is StandardPdfPipeline
    assert type(option.pipeline_options) is PdfPipelineOptions
    assert option.pipeline_options.enable_remote_services is False
    assert option.pipeline_options.allow_external_plugins is False
    assert option.pipeline_options.artifacts_path == native_settings.artifacts_path
    assert option.backend_options.enable_remote_fetch is False
    assert option.backend_options.enable_local_fetch is False
    assert option.backend is not None and option.backend.__module__.startswith("docling.")
    assert converter.calls[0]["raises_on_error"] is False
    assert converter.calls[0]["max_num_pages"] == 5000


@pytest.mark.parametrize("profile", ["native-standard", "native-quality", "reference-kh16-native"])
def test_ocr_of_a_native_profile_reads_the_recognition_data_folder_of_the_settings(
    tmp_path: Path, artifacts: Path, fake_converter: type[FakeConverter], profile: str
) -> None:
    """Fix-5: the recognition fingerprint names the pinned system data (``profiles.ocr_data``), so Docling's
    OCR call gets that folder (``ocr_options.path`` becomes ``--tessdata-dir``), not Tesseract's own default
    data and not the tessdata_best folder, which only the evidence OCR reads."""
    folder = tmp_path / "system-tessdata"
    settings = StageSettings(
        artifacts_path=str(artifacts),
        security_file=write_policy(tmp_path),
        tessdata_path=str(tmp_path / "tessdata-best"),
        ocr_data_path=str(folder),
    )
    fake_converter.result = conversion(native_docs.right(4))
    recognize.run(manifest(profile), {"original": ORIGINAL}, settings)
    ocr = fake_converter.built[-1].format_options[InputFormat.PDF].pipeline_options.ocr_options
    assert ocr.kind == "tesseract"
    assert ocr.path == str(folder)
    assert ocr.lang == ["hun", "eng"]


def test_without_a_recognition_data_folder_the_ocr_keeps_the_default_data(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4))
    recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    assert fake_converter.built[-1].format_options[InputFormat.PDF].pipeline_options.ocr_options.path is None


def test_granite_reference_builds_the_vlm_pipeline_with_the_route_of_the_policy(
    vlm_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4), pages=[page(1, VlmStopReason.END_OF_SEQUENCE)])
    recognize.run(manifest("reference-kh16-granite"), {"original": ORIGINAL}, vlm_settings)
    (converter,) = fake_converter.built
    option = converter.format_options[InputFormat.PDF]
    assert option.pipeline_cls is VlmPipeline
    options = option.pipeline_options
    assert type(options) is VlmPipelineOptions
    assert options.enable_remote_services is True
    engine = options.vlm_options.engine_options
    assert str(engine.url) == GATE
    assert engine.headers == {"Authorization": f"Bearer {TOKEN}"}
    assert engine.timeout == 600.0  # set explicitly, not the 60 seconds of upstream
    assert "timeout" in engine.model_fields_set
    assert engine.concurrency == 1
    assert options.allow_external_plugins is False


ROUTE_MODEL = "route-model-ci"  # the route's name (converter.enhancement.model), not the preset's


def _route_engine(tmp_path: Path, artifacts: Path, token_file: str, converter: type[FakeConverter],
                  profile: str, **policy: Any) -> Any:
    settings = StageSettings(
        artifacts_path=str(artifacts), gate_token_file=token_file,
        security_file=write_policy(tmp_path, vlm_available=True, gate_route=GATE, **policy),
    )
    converter.result = conversion(native_docs.right(4), pages=[page(1, VlmStopReason.END_OF_SEQUENCE)])
    recognize.run(manifest(profile), {"original": ORIGINAL}, settings)
    return converter.built[-1].format_options[InputFormat.PDF].pipeline_options


@pytest.mark.parametrize("profile", ["granite-full", "reference-kh16-granite"])
def test_a_page_request_to_the_route_carries_the_routes_model_name(
    tmp_path: Path, artifacts: Path, token_file: str, fake_converter: type[FakeConverter],
    monkeypatch: pytest.MonkeyPatch, profile: str,
) -> None:
    """p32b: Docling's preset names its own repository; a page to the gate names the configured route's model,
    as the conformance probe does, so the gate's exact match decides both the same way."""
    from docling.datamodel.accelerator_options import AcceleratorOptions
    from docling.models.inference_engines.vlm import api_openai_compatible_engine as api
    from docling.models.inference_engines.vlm.base import VlmEngineInput
    from docling.models.inference_engines.vlm.factory import create_vlm_engine
    from PIL import Image

    options = _route_engine(tmp_path, artifacts, token_file, fake_converter, profile, gate_model=ROUTE_MODEL)
    preset = options.vlm_options.model_spec.default_repo_id
    assert preset != ROUTE_MODEL
    engine_options = options.vlm_options.engine_options
    assert engine_options.params["model"] == ROUTE_MODEL
    sent: list[dict[str, Any]] = []

    def request(**kwargs: Any) -> Any:  # what Docling's API engine would send to the gate
        sent.append(kwargs)
        return SimpleNamespace(text="<doclang></doclang>", num_tokens=1, error=None, usage=None,
                               logprobs=None, stop_reason=VlmStopReason.END_OF_SEQUENCE)

    monkeypatch.setattr(api, "api_image_request", request)
    engine = create_vlm_engine(options=engine_options, model_spec=options.vlm_options.model_spec,
                               enable_remote_services=True, artifacts_path=None,
                               accelerator_options=AcceleratorOptions())
    extra = {"api_params": {"skip_special_tokens": False}}
    engine.predict_batch([VlmEngineInput(image=Image.new("RGB", (8, 8)), prompt="<doclang>",
                                         extra_generation_config=extra)])
    (call,) = sent
    assert call["model"] == ROUTE_MODEL and call["url"] is not None
    assert call["skip_special_tokens"] is False  # the request-level parameters of the preset stay


def test_without_a_route_model_the_preset_name_is_left_as_docling_has_it(
    tmp_path: Path, artifacts: Path, token_file: str, fake_converter: type[FakeConverter]
) -> None:
    options = _route_engine(tmp_path, artifacts, token_file, fake_converter, "granite-full")
    # the gate refuses a name it does not have
    assert "model" not in options.vlm_options.engine_options.params


def test_the_route_model_reaches_only_the_gate_route_of_the_vlm_pipeline(
    tmp_path: Path, artifacts: Path, token_file: str, fake_converter: type[FakeConverter]
) -> None:
    settings = StageSettings(
        artifacts_path=str(artifacts), gate_token_file=token_file,
        security_file=write_policy(tmp_path, vlm_available=True, gate_route=GATE, gate_model=ROUTE_MODEL),
    )
    fake_converter.result = conversion(native_docs.right(4))
    recognize.run(manifest("native-standard"), {"original": ORIGINAL}, settings)
    options = fake_converter.built[-1].format_options[InputFormat.PDF].pipeline_options
    assert options.enable_remote_services is False  # a native profile sends nothing, so names no model
    assert ROUTE_MODEL not in json.dumps(options.model_dump(mode="json"), default=str)


def test_image_and_office_formats_get_their_own_format_options(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4))
    recognize.run(manifest("native-standard", DOCX), {"original": ORIGINAL}, native_settings)
    recognize.run(manifest("native-standard", "image/png"), {"original": ORIGINAL}, native_settings)
    docx, image = fake_converter.built
    assert list(docx.format_options) == [InputFormat.DOCX]
    assert docx.format_options[InputFormat.DOCX].pipeline_cls is SimplePipeline
    assert docx.format_options[InputFormat.DOCX].backend_options.enable_remote_fetch is False
    assert list(image.format_options) == [InputFormat.IMAGE]
    assert image.format_options[InputFormat.IMAGE].pipeline_cls is StandardPdfPipeline
    assert docx.calls[0]["name"] == "original.docx"
    assert image.calls[0]["name"] == "original.png"


# --- pages and partial results ------------------------------------------------------------------------


def test_pages_that_end_badly_are_listed_with_their_code_and_the_state_is_partial(
    vlm_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    document = native_docs.right(4)
    number = int(next(iter(document.pages)))
    pages = [page(number, VlmStopReason.END_OF_SEQUENCE)]
    pages += [
        page(number + 1, VlmStopReason.INFERENCE_ERROR),
        page(number + 2, VlmStopReason.LENGTH),
        page(number + 3, VlmStopReason.REPETITION),
    ]
    fake_converter.result = conversion(document, ConversionStatus.PARTIAL_SUCCESS, pages=pages)
    out, _ = recognize.run(manifest("reference-kh16-granite"), {"original": ORIGINAL}, vlm_settings)
    by_page = {p["page"]: (p["outcome"], p["code"]) for p in out["pages"]}
    assert out["state"] == "partial"
    assert by_page[number + 1] == ("model_error", "page_inference_error")
    assert by_page[number + 2] == ("limit", "page_truncated")
    assert by_page[number + 3] == ("repetition", "page_repetition")
    assert {"code": "page_truncated", "page": number + 2} in out["diagnostics"]


def test_a_page_without_an_answer_makes_the_request_counts_differ(
    vlm_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    document = native_docs.right(4)
    done = [page(1, VlmStopReason.END_OF_SEQUENCE), page(2, VlmStopReason.STOP_SEQUENCE)]
    fake_converter.result = conversion(document, pages=done)
    whole, _ = recognize.run(manifest("reference-kh16-granite"), {"original": ORIGINAL}, vlm_settings)
    assert (whole["model_requests_sent"], whole["model_requests_answered"]) == (2, 2)

    fake_converter.result = conversion(document, ConversionStatus.PARTIAL_SUCCESS, pages=[*done, page(3)])
    missing, _ = recognize.run(manifest("reference-kh16-granite"), {"original": ORIGINAL}, vlm_settings)
    assert (missing["model_requests_sent"], missing["model_requests_answered"]) == (3, 2)
    assert missing["model_requests_sent"] != missing["model_requests_answered"]

    fake_converter.result = conversion(
        document, ConversionStatus.PARTIAL_SUCCESS, pages=[*done, page(3, VlmStopReason.LENGTH)]
    )
    cut, _ = recognize.run(manifest("reference-kh16-granite"), {"original": ORIGINAL}, vlm_settings)
    assert (cut["model_requests_sent"], cut["model_requests_answered"]) == (3, 2)  # not answered in full


def test_a_native_job_sends_and_answers_nothing(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4))
    out, _ = recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    assert (out["model_requests_sent"], out["model_requests_answered"]) == (0, 0)
    assert out["state"] == "succeeded"
    assert out["failure_code"] is None


def test_a_vlm_job_where_every_page_failed_answers_with_the_page_code(
    vlm_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(
        native_docs.right(4), ConversionStatus.FAILURE, pages=[page(1, VlmStopReason.INFERENCE_ERROR)]
    )
    with pytest.raises(child.StageFailure) as caught:
        recognize.run(manifest("reference-kh16-granite"), {"original": ORIGINAL}, vlm_settings)
    assert caught.value.code == "page_inference_error"


def test_a_stage_that_sends_pages_declares_it_before_the_first_page(
    vlm_settings: StageSettings, fake_converter: type[FakeConverter], monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    monkeypatch.setattr(child, "declare_sends_pages", lambda: order.append("declared"))
    original_convert = FakeConverter.convert
    monkeypatch.setattr(
        FakeConverter,
        "convert",
        lambda self, *a, **k: (order.append("converted"), original_convert(self, *a, **k))[1],
    )
    fake_converter.result = conversion(native_docs.right(4), pages=[page(1, VlmStopReason.END_OF_SEQUENCE)])
    recognize.run(manifest("reference-kh16-granite"), {"original": ORIGINAL}, vlm_settings)
    assert order == ["declared", "converted"]


def test_a_native_job_does_not_declare_that_it_sends_pages(
    native_settings: StageSettings, fake_converter: type[FakeConverter], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(child, "declare_sends_pages", lambda: pytest.fail("declared"))
    fake_converter.result = conversion(native_docs.right(4))
    recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)


# --- OCR recovery: an unreadable earlier layer is no reference ----------------------------------------


def test_unknown_reference_ocr_recovery_figures_are_null_with_the_reason(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4), pages=[page(2, broken=True), page(1)])
    out, _ = recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    assert out["recoveries"] == [{"page": 2, "before": None, "after": None, "reason": "no_reference"}]


def test_unknown_reference_is_not_listed_for_a_healthy_page(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4), pages=[page(1), page(2)])
    out, _ = recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    assert out["recoveries"] == []


# --- the codes of a conversion that produced nothing --------------------------------------------------


@pytest.mark.parametrize(
    ("errors", "code"),
    [
        ([error(None, "File is password protected", "backend_failure")], "document_password"),
        ([error(None, "document is encrypted")], "document_password"),
        ([error(None, "stopped", "timeout")], "timeout"),
        ([error(None, "the document has more pages than max_num_pages")], "document_invalid"),
        ([error(None, "image of 300000000 pixels is too large")], "document_invalid"),
        ([error(None, "cannot be opened", "backend_failure")], "document_invalid"),
        ([error(None, "something else")], "recognition_failed"),
    ],
)
def test_a_failed_conversion_maps_to_a_fixed_code(
    native_settings: StageSettings, fake_converter: type[FakeConverter], errors: list[Any], code: str
) -> None:
    fake_converter.result = conversion(None, ConversionStatus.FAILURE, errors=errors)
    with pytest.raises(child.StageFailure) as caught:
        recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    assert caught.value.code == code
    assert str(caught.value) == code  # no upstream text in the exception either


def test_a_page_without_text_is_skipped_and_does_not_make_the_state_partial(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    document = native_docs.partial(4)  # page 4 is registered and holds nothing
    fake_converter.result = conversion(document)
    out, _ = recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    blank = next(p for p in out["pages"] if p["page"] == 4)
    assert (blank["outcome"], blank["code"]) == ("skipped", "page_without_text")
    assert out["state"] == "succeeded"


def test_an_error_on_a_page_of_a_native_document_is_a_failed_page(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    document = native_docs.right(4)
    fake_converter.result = conversion(document, ConversionStatus.PARTIAL_SUCCESS, errors=[error(4)])
    out, _ = recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    assert out["state"] == "partial"
    assert {p["page"]: p["outcome"] for p in out["pages"]}[4] == "failed"


def test_no_upstream_text_reaches_the_manifest(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(
        native_docs.right(4),
        ConversionStatus.PARTIAL_SUCCESS,
        errors=[error(4, CANARY), error(None, CANARY)],
        pages=[page(4, broken=True)],
    )
    out, parts = recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    assert CANARY not in json.dumps(out)
    assert CANARY not in parts[0].data.decode("latin-1") + gzip.decompress(parts[0].data).decode()


# --- refused routes, tokens and profiles --------------------------------------------------------------


@pytest.mark.parametrize(
    ("policy", "code"),
    [
        ({}, "profile_invalid"),  # no vlm pipeline: the profile does not resolve
        ({"vlm_available": True}, "profile_invalid"),  # an API engine needs an approved route
        ({"gate_route": GATE}, "profile_invalid"),
    ],
)
def test_a_refused_route_never_opens_a_socket(
    tmp_path: Path,
    artifacts: Path,
    token_file: str,
    fake_converter: type[FakeConverter],
    no_socket: list[str],
    policy: dict[str, Any],
    code: str,
) -> None:
    settings = StageSettings(str(artifacts), write_policy(tmp_path, **policy), token_file)
    fake_converter.result = conversion(native_docs.right(4))
    with pytest.raises(child.StageFailure) as caught:
        recognize.run(manifest("reference-kh16-granite"), {"original": ORIGINAL}, settings)
    assert caught.value.code == code
    assert fake_converter.built == []
    assert no_socket == []


@pytest.mark.parametrize("token", [None, "missing", "empty"])
def test_a_route_without_a_readable_token_is_refused_before_a_converter_is_built(
    tmp_path: Path,
    artifacts: Path,
    fake_converter: type[FakeConverter],
    no_socket: list[str],
    token: str | None,
) -> None:
    path = None
    if token == "empty":
        (tmp_path / "t").write_text("\n", encoding="utf-8")
        path = str(tmp_path / "t")
    elif token == "missing":
        path = str(tmp_path / "absent")
    policy = write_policy(tmp_path, vlm_available=True, gate_route=GATE)
    with pytest.raises(child.StageFailure) as caught:
        recognize.run(
            manifest("reference-kh16-granite"),
            {"original": ORIGINAL},
            StageSettings(str(artifacts), policy, path),
        )
    assert caught.value.code == "recognition_failed"
    assert fake_converter.built == [] and no_socket == []


def test_the_route_and_the_token_come_only_from_the_policy_and_the_token_file(
    vlm_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4), pages=[page(1, VlmStopReason.END_OF_SEQUENCE)])
    claimed = {"url": "https://elsewhere.example.test/", "token": "other", "gate_route": "https://x.test/"}
    recognize.run(manifest("reference-kh16-granite", **claimed), {"original": ORIGINAL}, vlm_settings)
    engine = (
        fake_converter.built[0].format_options[InputFormat.PDF].pipeline_options.vlm_options.engine_options
    )
    assert str(engine.url) == GATE
    assert engine.headers == {"Authorization": f"Bearer {TOKEN}"}


def test_the_route_does_not_show_its_token() -> None:
    assert TOKEN not in repr(recognize.Route(GATE, TOKEN))


def test_an_unknown_profile_and_an_unknown_content_type_fail_with_fixed_codes(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    for bad, code in (
        (manifest("no-such-profile"), "profile_invalid"),
        (manifest("reference-kh16-native", "application/zip"), "recognition_failed"),
    ):
        with pytest.raises(child.StageFailure) as caught:
            recognize.run(bad, {"original": ORIGINAL}, native_settings)
        assert caught.value.code == code
    assert fake_converter.built == []


def test_the_hash_of_the_original_is_verified(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4))
    good = hashlib.sha256(ORIGINAL).hexdigest()
    recognize.run(
        manifest("reference-kh16-native", original_sha256=good), {"original": ORIGINAL}, native_settings
    )
    with pytest.raises(child.StageFailure) as caught:
        recognize.run(
            manifest("reference-kh16-native", original_sha256="0" * 64),
            {"original": ORIGINAL},
            native_settings,
        )
    assert caught.value.code == "document_invalid"
    with pytest.raises(child.StageFailure):
        recognize.run(manifest("reference-kh16-native"), {}, native_settings)


# --- the request of the reference profiles ------------------------------------------------------------


def request_parameters(options: VlmPipelineOptions, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The keyword arguments of the one request that the real VLM stage and the real API engine make."""
    import docling.models.inference_engines.vlm.api_openai_compatible_engine as engine_module

    seen: list[dict[str, Any]] = []

    def fake_request(**kwargs: Any) -> Any:
        seen.append(kwargs)
        return SimpleNamespace(
            text="<doclang></doclang>",
            num_tokens=1,
            stop_reason=VlmStopReason.END_OF_SEQUENCE,
            usage=None,
            logprobs=None,
            error=None,
            tool_calls=(),
        )

    monkeypatch.setattr(engine_module, "api_image_request", fake_request)
    stage = VlmConvertModel(
        enabled=True,
        enable_remote_services=options.enable_remote_services,
        artifacts_path=None,
        options=options.vlm_options,
        accelerator_options=options.accelerator_options,
    )
    inputs = stage._build_engine_inputs([Image.new("RGB", (8, 8))], [options.vlm_options.model_spec.prompt])
    assert all(isinstance(i, VlmEngineInput) for i in inputs)
    stage.engine.predict_batch(inputs)
    (call,) = seen
    return call


def test_the_request_of_the_granite_reference_carries_the_parameters_of_its_fixture(
    vlm_settings: StageSettings, fake_converter: type[FakeConverter], monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = json.loads((FIXTURES / "reference-kh16-granite.json").read_text(encoding="utf-8"))
    request = fixture["request"]
    fake_converter.result = conversion(native_docs.right(4), pages=[page(1, VlmStopReason.END_OF_SEQUENCE)])
    recognize.run(manifest("reference-kh16-granite"), {"original": ORIGINAL}, vlm_settings)
    options = fake_converter.built[0].format_options[InputFormat.PDF].pipeline_options
    call = request_parameters(options, monkeypatch)
    assert call["max_tokens"] == request["max_tokens"]
    assert call["temperature"] == request["temperature"]
    assert call["skip_special_tokens"] is request["skip_special_tokens"]
    assert call["include_stop_str_in_output"] is request["include_stop_str_in_output"]
    assert call["stop"] == request["stop"]
    assert call["prompt"] == request["prompt"]
    assert call["timeout"] == request["timeout"]
    assert options.vlm_options.engine_options.concurrency == request["concurrency"]
    assert options.vlm_options.model_spec.response_format.value == request["response_format"]
    assert str(call["url"]) == GATE
    # the model name is the one of the fixture's model spec; nothing else rides along
    assert call["model"] == fixture["options"]["vlm_options"]["model_spec"]["default_repo_id"]
    assert set(call) == {
        "url",
        "image",
        "prompt",
        "headers",
        "timeout",
        "response_prefix",
        "max_tokens",
        "temperature",
        "skip_special_tokens",
        "include_stop_str_in_output",
        "stop",
        "model",
    }


def test_the_native_reference_has_no_model_request_in_its_fixture_and_in_its_options(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fixture = json.loads((FIXTURES / "reference-kh16-native.json").read_text(encoding="utf-8"))
    assert "request" not in fixture or not fixture["request"]
    fake_converter.result = conversion(native_docs.right(4))
    recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    options = fake_converter.built[0].format_options[InputFormat.PDF].pipeline_options
    assert not hasattr(options, "vlm_options")
    assert options.enable_remote_services is False


# --- no connection for a remote image, an external relation or a link ---------------------------------

REMOTE = "http://remote.invalid/picture.png"
LINK = "http://remote.invalid/page"


def docx_bytes() -> bytes:
    import docx

    document = docx.Document()
    document.add_paragraph("Text of the document.")
    part = document.part
    from docx.opc.constants import RELATIONSHIP_TYPE as RT

    part.relate_to(REMOTE, RT.IMAGE, is_external=True)
    link_id = part.relate_to(LINK, RT.HYPERLINK, is_external=True)
    from docx.oxml import parse_xml

    paragraph = document.add_paragraph()
    paragraph._p.append(
        parse_xml(
            '<w:hyperlink xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            f'r:id="{link_id}"><w:r><w:t>a link</w:t></w:r></w:hyperlink>'
        )
    )
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def pptx_bytes() -> bytes:
    import pptx
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT

    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "A title"
    slide.placeholders[1].text = "A line of text"
    slide.part.relate_to(REMOTE, RT.IMAGE, is_external=True)
    slide.part.relate_to("file:///etc/passwd", RT.IMAGE, is_external=True)
    run = slide.placeholders[1].text_frame.paragraphs[0].runs[0]
    run.hyperlink.address = LINK
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


HTML = (
    f'<html><body><h1>Title</h1><p>Text <a href="{LINK}">a link</a></p>'
    f'<img src="{REMOTE}" alt="remote"><img src="file:///etc/passwd" alt="local"></body></html>'
).encode()


@pytest.mark.parametrize(
    ("content_type", "data"),
    [(DOCX, docx_bytes), (PPTX, pptx_bytes), ("text/html", lambda: HTML)],
    ids=["docx", "pptx", "html"],
)
def test_a_declarative_format_with_remote_references_converts_without_a_socket(
    monkeypatch: pytest.MonkeyPatch,
    native_settings: StageSettings,
    no_socket: list[str],
    content_type: str,
    data: Any,
) -> None:
    import docling.document_converter as module

    monkeypatch.setattr(module, "DocumentConverter", RealConverter)
    out, parts = recognize.run(
        manifest("native-standard", content_type), {"original": data()}, native_settings
    )
    assert no_socket == []
    assert out["state"] in ("succeeded", "partial")
    text = json.dumps(native_of(parts))
    assert "Text" in text or "text" in text
    assert "data:" not in text or "remote.invalid" not in text


def test_a_pdf_that_names_a_link_converts_without_a_socket(
    native_settings: StageSettings, fake_converter: type[FakeConverter], no_socket: list[str]
) -> None:
    pdf = b"%PDF-1.7\n1 0 obj << /Subtype /Link /A << /S /URI /URI (" + LINK.encode() + b") >> >>\n"
    fake_converter.result = conversion(native_docs.right(4))
    recognize.run(manifest("reference-kh16-native"), {"original": pdf}, native_settings)
    option = fake_converter.built[0].format_options[InputFormat.PDF]
    assert option.backend_options.enable_remote_fetch is False
    assert option.pipeline_options.enable_remote_services is False
    assert no_socket == []


def test_html_backend_options_forbid_fetching_and_rendering(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4))
    recognize.run(manifest("native-standard", "text/html"), {"original": HTML}, native_settings)
    options = fake_converter.built[0].format_options[InputFormat.HTML].backend_options
    assert (options.enable_remote_fetch, options.enable_local_fetch) == (False, False)
    assert options.fetch_images is False
    assert options.render_page is False


# --- the answer ---------------------------------------------------------------------------------------


def test_the_native_part_is_the_canonical_json_with_a_zero_time_stamp_and_its_hash_is_in_the_manifest(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    document = native_docs.right(4)
    fake_converter.result = conversion(document)
    out, parts = recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    raw = gzip.decompress(parts[0].data)
    assert raw == native_docs.canonical_bytes(document)
    assert out["native_sha256"] == hashlib.sha256(raw).hexdigest()
    assert parts[0].data[4:8] == b"\x00\x00\x00\x00"  # the MTIME field of the gzip header


def test_the_same_input_gives_the_same_bytes(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    runs = []
    for _ in range(2):
        fake_converter.result = conversion(native_docs.right(4), pages=[page(4, broken=True)])
        out, parts = recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
        runs.append((frames.encode(out, parts), json.dumps(out, sort_keys=True)))
    assert runs[0] == runs[1]


def test_the_manifest_holds_versions_models_and_the_effective_configuration(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4))
    out, _ = recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    assert "docling-core" in out["versions"]
    assert "kh-convert" in out["versions"]
    assert out["models"] and all(set(m) == {"id", "revision"} for m in out["models"])
    assert out["effective"]["profile"] == "reference-kh16-native"
    assert out["effective"]["sends_pages"] is False
    assert "url" not in json.dumps(out["effective"]) or GATE not in json.dumps(out["effective"])


def test_the_manifest_is_a_valid_answer_of_the_hub(
    vlm_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    from knowledge_hub.processing.contract_v2 import RecognitionV2

    document = native_docs.right(4)
    fake_converter.result = conversion(
        document,
        ConversionStatus.PARTIAL_SUCCESS,
        pages=[page(1, VlmStopReason.END_OF_SEQUENCE, broken=True), page(2, VlmStopReason.LENGTH)],
    )
    out, _ = recognize.run(manifest("reference-kh16-granite"), {"original": ORIGINAL}, vlm_settings)
    answer = RecognitionV2.model_validate(out)
    assert answer.state == "partial"
    assert answer.recoveries[0].reason == "no_reference"


def test_the_answer_frames_with_the_one_part_the_route_allows(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    from kh_convert import stages

    fake_converter.result = conversion(native_docs.right(4))
    out, parts = recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    body = frames.encode(out, parts)
    route = stages.ROUTES["recognize"]
    _manifest, decoded = frames.decode(body, route.limits_out(), frozenset(route.parts_out))
    assert set(decoded) == {"native"}


def test_recognize_imports_no_repair_or_table_module() -> None:
    source = (ROOT / "src" / "kh_convert" / "recognize.py").read_text(encoding="utf-8")
    for module in ("tables", "table_chunks", "table_marks", "text_repair", "symbol_fonts", "pdf_backend"):
        assert f"kh_convert.{module}" not in source
        assert f"from . import {module}" not in source
        assert f"import {module}" not in source


def test_docling_converter_is_built_without_torch() -> None:
    import sys

    RealConverter(allowed_formats=[InputFormat.DOCX])
    assert "torch" not in sys.modules


# --- the configuration the hub resolved (IR05, F7) ------------------------------------------------------


def _fake_tesseract(tmp_path: Path, version: str) -> str:
    command = tmp_path / f"tesseract-{version}"
    command.write_text(f"#!/bin/sh\necho 'tesseract {version}'\n", encoding="utf-8")
    command.chmod(0o755)
    return str(command)


def test_recognize_resolves_with_the_ocr_version_as_v2_resolve_does(
    tmp_path: Path, artifacts: Path, fake_converter: type[FakeConverter]
) -> None:
    """F7: the recognition input of /v2/resolve (which the hub hashes) and of recognize are one input; before,
    recognize resolved without the OCR version, so the two differed for every profile with OCR."""
    settings = StageSettings(
        artifacts_path=str(artifacts),
        security_file=write_policy(tmp_path),
        tesseract_cmd=_fake_tesseract(tmp_path, "5.5.1"),
    )
    answer = control.resolve({"profile": "reference-kh16-native", "content_type": PDF}, settings)
    assert answer["recognition_input"]["ocr"]["version"] == "5.5.1"
    expected = recognize.recognition_input_sha256(answer["recognition_input"])
    fake_converter.result = conversion(native_docs.right(4))
    out, _ = recognize.run(
        manifest("reference-kh16-native", recognition_input_sha256=expected), {"original": ORIGINAL}, settings
    )
    assert out["state"] == "succeeded"


def test_an_ocr_engine_that_changed_since_the_resolve_is_refused_before_a_converter_is_built(
    tmp_path: Path, artifacts: Path, fake_converter: type[FakeConverter]
) -> None:
    before = StageSettings(
        str(artifacts), write_policy(tmp_path), tesseract_cmd=_fake_tesseract(tmp_path, "5.5.1")
    )
    resolved = control.resolve({"profile": "reference-kh16-native", "content_type": PDF}, before)
    expected = recognize.recognition_input_sha256(resolved["recognition_input"])
    after = StageSettings(
        str(artifacts), write_policy(tmp_path), tesseract_cmd=_fake_tesseract(tmp_path, "5.6.0")
    )
    asked = manifest("reference-kh16-native", recognition_input_sha256=expected)
    with pytest.raises(child.StageFailure) as caught:
        recognize.run(asked, {"original": ORIGINAL}, after)
    assert caught.value.code == "configuration_changed"
    assert fake_converter.built == []


def _vlm(tmp_path: Path, artifacts: Path, token_file: str, **policy: Any) -> StageSettings:
    security = tmp_path / f"security-{len(list(tmp_path.glob('security-*')))}.json"
    security.write_text(
        json.dumps({"vlm_available": True, "gate_route": GATE, **policy}), encoding="utf-8"
    )
    return StageSettings(str(artifacts), str(security), token_file)


def test_a_route_model_that_changed_since_the_resolve_sends_no_page(
    tmp_path: Path,
    artifacts: Path,
    token_file: str,
    fake_converter: type[FakeConverter],
    no_socket: list[str],
) -> None:
    """IR05: the model the route would name must be the one of the fingerprint; a change of the approved
    name, revision or runtime between the hub's resolve and the recognition sends nothing."""
    resolved = control.resolve(
        {"profile": "granite-full", "content_type": PDF},
        _vlm(tmp_path, artifacts, token_file, gate_model="model-a"),
    )
    expected = recognize.recognition_input_sha256(resolved["recognition_input"])
    for changed in (
        {"gate_model": "model-b"},
        {"gate_model": "model-a", "gate_model_revision": "1188de9c73d1944d15bbd03ea8691fffe9d1ac09"},
        {"gate_model": "model-a", "gate_model_runtime": "MLX-VLM 0.8.6"},
    ):
        with pytest.raises(child.StageFailure) as caught:
            recognize.run(
                manifest("granite-full", recognition_input_sha256=expected),
                {"original": ORIGINAL},
                _vlm(tmp_path, artifacts, token_file, **changed),
            )
        assert caught.value.code == "configuration_changed"
    assert fake_converter.built == [] and no_socket == []


def test_a_rotated_token_keeps_the_resolved_configuration(
    tmp_path: Path, artifacts: Path, token_file: str, fake_converter: type[FakeConverter]
) -> None:
    """A purely operational change (the gate token) is no change of the recognition input."""
    settings = _vlm(tmp_path, artifacts, token_file, gate_model="model-a")
    resolved = control.resolve({"profile": "granite-full", "content_type": PDF}, settings)
    expected = recognize.recognition_input_sha256(resolved["recognition_input"])
    Path(token_file).write_text("a-rotated-token\n", encoding="utf-8")
    fake_converter.result = conversion(native_docs.right(4), pages=[page(1, VlmStopReason.END_OF_SEQUENCE)])
    out, _ = recognize.run(
        manifest("granite-full", recognition_input_sha256=expected), {"original": ORIGINAL}, settings
    )
    assert out["route_model"] == resolved["recognition_input"]["route_model"]
    assert out["route_model"]["approved"]["name"] == "model-a"
    options = fake_converter.built[-1].format_options[InputFormat.PDF].pipeline_options
    engine = options.vlm_options.engine_options
    assert engine.params["model"] == out["route_model"]["approved"]["name"]


def test_a_native_answer_names_no_route_model(
    native_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    fake_converter.result = conversion(native_docs.right(4))
    out, _ = recognize.run(manifest("reference-kh16-native"), {"original": ORIGINAL}, native_settings)
    assert "route_model" not in out


@pytest.mark.parametrize("bad", ["", "0" * 63, "X" * 64, 7])
def test_a_malformed_configuration_hash_is_refused(
    native_settings: StageSettings, fake_converter: type[FakeConverter], bad: Any
) -> None:
    asked = manifest("reference-kh16-native", recognition_input_sha256=bad)
    with pytest.raises(child.StageFailure) as caught:
        recognize.run(asked, {"original": ORIGINAL}, native_settings)
    assert caught.value.code == "recognition_failed"
    assert fake_converter.built == []


def test_the_converter_hash_of_the_recognition_input_is_the_hubs() -> None:
    from knowledge_hub.processing import fingerprints

    value = {"b": [1, 2.5, None, True], "a": {"é": "ü"}, "c": "x"}
    assert recognize.recognition_input_sha256(value) == fingerprints.sha256_hex(fingerprints.canonical(value))


def test_every_page_names_the_approved_configuration_hash_the_hub_sent(
    vlm_settings: StageSettings, fake_converter: type[FakeConverter]
) -> None:
    """fix-9 G: the gate refuses a page whose named hash differs from its own configuration hash."""
    fake_converter.result = conversion(native_docs.right(4), pages=[page(1, VlmStopReason.END_OF_SEQUENCE)])
    approved = "a" * 64
    recognize.run(manifest("reference-kh16-granite", approved_configuration_hash=approved),
                  {"original": ORIGINAL}, vlm_settings)
    options = fake_converter.built[-1].format_options[InputFormat.PDF].pipeline_options
    engine = options.vlm_options.engine_options
    assert engine.headers == {"Authorization": f"Bearer {TOKEN}", recognize.CONFIGURATION_HEADER: approved}
    from knowledge_hub.docvlm_gate import upstream

    assert recognize.CONFIGURATION_HEADER == upstream.CONFIGURATION_HEADER
    with pytest.raises(child.StageFailure):
        recognize.run(manifest("reference-kh16-granite", approved_configuration_hash="not-a-hash"),
                      {"original": ORIGINAL}, vlm_settings)
