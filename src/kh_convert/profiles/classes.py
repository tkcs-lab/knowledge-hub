"""The class of every option a profile may write (plan 163, 3.6, "Which options are open").

The decision is made per field, at any depth, from the field's type:

- a number is open at once (the ceilings of the security policy bound those that cost memory or time);
- a switch, enumeration or fixed word is open once it is in ``REVIEWED_SWITCHES``;
- a text, list, map, tuple or ``Any`` field needs a recorded class in ``CLASSES``: ``open``, ``typed`` (a
  table of the keys a map may hold, with their types) or ``closed`` with its reason;
- a field whose type is an option model is descended into, so its own fields are classified.

Closed are, before any type rule, the exact field names of ``CLOSED_NAMES`` and every field of a kind in
``CLOSED_KINDS``. A field that none of this settles answers ``unclassified_option``: an upgrade of Docling
that brings a new text option or switch shows the work instead of hiding it. Names are matched exactly,
never by a part of a name, and a key names the class that declares the field, so a field that a subclass
declares again needs its own review.
"""

from __future__ import annotations

import enum
import inspect
import types
import typing
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Union, get_args, get_origin

from pydantic import BaseModel

from . import walk

Rule = Literal["number", "switch", "model", "open", "typed", "closed", "unclassified"]

# A typed key: the types or fixed words that its value may take (bool is never taken for int).
KeySpec = tuple[Any, ...]


@dataclass(frozen=True)
class Entry:
    """A recorded class of one text, list, map, tuple or ``Any`` field (or a closed field of any type)."""

    rule: Literal["open", "typed", "closed"]
    reason: str
    keys: Mapping[str, KeySpec] = field(default_factory=dict)


@dataclass(frozen=True)
class Classification:
    """What a profile may do with one field: the rule, why, and for ``typed`` the table of keys."""

    rule: Rule
    reason: str = ""
    keys: Mapping[str, KeySpec] = field(default_factory=dict)

    @property
    def writable(self) -> bool:
        return self.rule in ("number", "switch", "model", "open", "typed")


# ---------------------------------------------------------------------------------------------
# closed: the minimum of the closed table of 3.6, and what this review adds
# ---------------------------------------------------------------------------------------------

ADDRESSES = "addresses, headers and credentials are owned by the administrator's security policy"
PATHS = "commands, paths and file names are owned by the image and the security policy"
CODE = "loads or runs code"
FETCHING = "fetches from the network or the file system"
MODELS = "models come from the inventory through presets; a profile cannot name one"
MEDIA = "audio and video are not formats the hub accepts"
FORMATS = "a format the hub does not accept"

CLOSED_NAMES: Mapping[str, str] = {
    # addresses, headers, credentials
    "url": ADDRESSES,
    "headers": ADDRESSES,
    "headers_allowed_origins": ADDRESSES,
    "grpc_metadata": ADDRESSES,
    "grpc_channel_args": ADDRESSES,
    "grpc_use_tls": ADDRESSES,
    "params": ADDRESSES,
    "password": ADDRESSES,
    "source_uri": ADDRESSES,
    "request_parameters": ADDRESSES,
    # commands, paths and file names
    "tesseract_cmd": PATHS,
    "path": PATHS,
    "artifacts_path": PATHS,
    "model_storage_directory": PATHS,
    "model_filename": PATHS,
    "cls_model_path": PATHS,
    "det_model_path": PATHS,
    "rec_model_path": PATHS,
    "rec_keys_path": PATHS,
    "font_path": PATHS,
    "rec_font_path": PATHS,
    "layout_file": PATHS,
    "taxonomy": PATHS,
    # code loading
    "allow_external_plugins": CODE,
    "trust_remote_code": CODE,
    "model_impl": CODE,
    "recog_network": CODE,
    "custom_stopping_criteria": CODE,
    "extra_config": "free keyword arguments of an engine; " + CODE + " or names paths",
    "tikz_engine": CODE,
    "tikz_engine_trusted_input": CODE,
    "tikz_engine_timeout": CODE,
    "tikz_engine_allow_shell_escape": CODE,
    # fetching
    "enable_remote_services": FETCHING + "; the converter sets it for the approved route only",
    "enable_remote_fetch": FETCHING,
    "enable_local_fetch": FETCHING,
    "fetch_images": FETCHING,
    "render_page": FETCHING,
    "download_enabled": FETCHING,
    # models that are not provisioned
    "repo_id": MODELS,
    "default_repo_id": MODELS,
    "revision": MODELS,
    # media
    "do_media_conversion": MEDIA,
    "keep_media": MEDIA,
}

# Whole kinds, matched against the Docling class and its bases by exact class name.
CLOSED_KINDS: Mapping[str, str] = {
    "KserveV2OptionsMixin": "KServe engines send pages to an address outside the approved route",
    "BaseAsrOptions": MEDIA,
    "InlineAsrOptions": MEDIA,
    "LatexBackendOptions": FORMATS + " (LaTeX)",
    "EbcdicBackendOptions": FORMATS + " (EBCDIC)",
    "XBRLBackendOptions": FORMATS + " (XBRL)",
    "MetsGbsBackendOptions": FORMATS + " (METS-GBS)",
}

# ---------------------------------------------------------------------------------------------
# typed maps
# ---------------------------------------------------------------------------------------------

NUMBER: KeySpec = (int, float)
GENERATION_KEYS: Mapping[str, KeySpec] = {
    "max_new_tokens": (int,),
    "min_new_tokens": (int,),
    "do_sample": (bool,),
    "temperature": NUMBER,
    "top_p": NUMBER,
    "top_k": (int,),
    "repetition_penalty": NUMBER,
    "length_penalty": NUMBER,
    "no_repeat_ngram_size": (int,),
    "num_beams": (int,),
    "num_logits_to_keep": (int,),
    "skip_special_tokens": (bool,),
    "include_stop_str_in_output": (bool,),
    "strip_stop_strings": (bool,),
}
PROCESSOR_KEYS: Mapping[str, KeySpec] = {
    "do_pad": (bool,),
    "add_special_tokens": (bool,),
    "format": (bool,),
    "do_image_splitting": (bool,),
    "fine_route": (bool, "auto"),
}
RAPIDOCR_KEYS: Mapping[str, KeySpec] = {
    "Global.text_score": NUMBER,
    "Global.use_det": (bool,),
    "Global.use_cls": (bool,),
    "Global.use_rec": (bool,),
    "Global.min_height": (int,),
    "Global.width_height_ratio": NUMBER,
    "Global.max_side_len": (int,),
    "Global.min_side_len": (int,),
    "Det.limit_side_len": (int,),
    "Det.limit_type": ("max", "min"),
    "Det.thresh": NUMBER,
    "Det.box_thresh": NUMBER,
    "Det.unclip_ratio": NUMBER,
    "Det.use_dilation": (bool,),
    "Det.score_mode": ("fast", "slow"),
    "Cls.cls_thresh": NUMBER,
    "Cls.cls_batch_num": (int,),
    "Rec.rec_batch_num": (int,),
}

GENERATION = "generation settings of a local model; the keys that stop on code or call an API are left out"
PROCESSOR = "processor settings of a local model"
WORDS = "words or fixed words that the stage only compares"
ONNX = "names of built-in ONNX providers"
RAPIDOCR = "RapidOCR settings without model or font paths"
PROMPT = "a prompt; the gate accepts only the prompt hashes on its list"
NAME = "a display name of a model specification; the model itself comes from repo_id and revision"

CLASSES: Mapping[str, Entry] = {
    "AcceleratorOptions.device": Entry("open", "a device name that AcceleratorOptions validates"),
    "ApiVlmOptions.stop_strings": Entry("open", WORDS),
    "BaseVlmOptions.prompt": Entry("open", PROMPT),
    "ChartExtractionModelOptions.model": Entry("closed", "a deprecated selector of a model; " + MODELS),
    "DocLangOptions.tasks": Entry("open", WORDS),
    "EasyOcrOptions.lang": Entry("open", WORDS),
    "EngineModelConfig.min_engine_version": Entry("open", "a version that the engine compares"),
    "EngineModelConfig.torch_dtype": Entry("open", "a tensor type name"),
    "HTMLBackendOptions.render_full_page": Entry("closed", "rendering needs render_page; " + FETCHING),
    "HTMLBackendOptions.render_print_media": Entry("closed", "rendering needs render_page; " + FETCHING),
    "HTMLBackendOptions.render_wait_until": Entry("closed", "rendering needs render_page; " + FETCHING),
    "HTMLBackendOptions.render_page_orientation": Entry("closed", "rendering needs render_page; " + FETCHING),
    "HeadingHierarchyOptions.numbering_keywords": Entry("open", WORDS),
    "HeadingHierarchyOptions.numbering_number_words": Entry("open", WORDS),
    "HeadingHierarchyOptions.numbering_schemes": Entry("open", WORDS),
    "ImageClassificationModelSpec.name": Entry("open", NAME),
    "InlineVlmOptions.extra_generation_config": Entry("typed", GENERATION, GENERATION_KEYS),
    "InlineVlmOptions.extra_processor_kwargs": Entry("typed", PROCESSOR, PROCESSOR_KEYS),
    "InlineVlmOptions.stop_strings": Entry("open", WORDS),
    "InlineVlmOptions.supported_devices": Entry("open", WORDS),
    "InlineVlmOptions.torch_dtype": Entry("open", "a tensor type name"),
    "LayoutModelConfig.name": Entry("open", NAME),
    "MsExcelBackendOptions.sheet_names": Entry("open", "names of sheets to read"),
    "NemotronOcrOptions.lang": Entry("open", WORDS),
    "ObjectDetectionModelSpec.name": Entry("open", NAME),
    "OcrAutoOptions.lang": Entry("open", WORDS),
    "OcrMacOptions.framework": Entry("open", WORDS),
    "OcrMacOptions.lang": Entry("open", WORDS),
    "OcrMacOptions.recognition": Entry("open", WORDS),
    "OcrOptions.lang": Entry("open", WORDS),
    "OnnxRuntimeImageClassificationEngineOptions.providers": Entry("open", ONNX),
    "OnnxRuntimeObjectDetectionEngineOptions.providers": Entry("open", ONNX),
    "PictureDescriptionApiOptions.prompt": Entry("open", PROMPT),
    "PictureDescriptionApiOptions.provenance": Entry("open", "a label written beside the description"),
    "PictureDescriptionApiOptions.usage_response_key": Entry("open", "a key read from the answer"),
    "PictureDescriptionBaseOptions.classification_allow": Entry("open", WORDS),
    "PictureDescriptionBaseOptions.classification_deny": Entry("open", WORDS),
    "PictureDescriptionVlmEngineOptions.generation_config": Entry("typed", GENERATION, GENERATION_KEYS),
    "PictureDescriptionVlmEngineOptions.prompt": Entry("open", PROMPT),
    "PictureDescriptionVlmOptions.generation_config": Entry("typed", GENERATION, GENERATION_KEYS),
    "PictureDescriptionVlmOptions.prompt": Entry("open", PROMPT),
    "RapidOcrOptions.lang": Entry("open", WORDS),
    "RapidOcrOptions.rapidocr_params": Entry("typed", RAPIDOCR, RAPIDOCR_KEYS),
    "TesseractCliOcrOptions.lang": Entry("open", WORDS),
    "TesseractOcrOptions.lang": Entry("open", WORDS),
    "TransformersImageClassificationEngineOptions.torch_dtype": Entry("open", "a tensor type name"),
    "TransformersObjectDetectionEngineOptions.torch_dtype": Entry("open", "a tensor type name"),
    "TransformersVlmEngineOptions.torch_dtype": Entry("open", "a tensor type name"),
    "VlmModelSpec.extra_generation_config": Entry("typed", GENERATION, GENERATION_KEYS),
    "VlmModelSpec.name": Entry("open", NAME),
    "VlmModelSpec.prompt": Entry("open", PROMPT),
    "VlmModelSpec.stop_strings": Entry("open", WORDS),
    "VlmModelSpec.supported_engines": Entry("open", WORDS + "; where an API engine may run is checked apart"),
}

# Every switch, enumeration and fixed word of the accepted models, reviewed for Docling 2.159.2.
REVIEWED_SWITCHES: frozenset[str] = frozenset(
    {
        "AcceleratorOptions.cuda_use_flash_attention2",
        "ApiVlmEngineOptions.engine_type",
        "ApiVlmOptions.kind",
        "ApiVlmOptions.response_format",
        "ApiVlmOptions.track_input_prompt",
        "AutoInlineVlmEngineOptions.engine_type",
        "AutoInlineVlmEngineOptions.prefer_vllm",
        "BaseImageClassificationEngineOptions.engine_type",
        "BaseLayoutOptions.create_orphan_clusters",
        "BaseLayoutOptions.keep_empty_clusters",
        "BaseLayoutOptions.skip_cell_assignment",
        "BaseObjectDetectionEngineOptions.engine_type",
        "BaseVlmEngineOptions.engine_type",
        "ChartExtractionVlmEngineOptions.chart2code",
        "ChartExtractionVlmEngineOptions.chart2csv",
        "ChartExtractionVlmEngineOptions.chart2summary",
        "ChartExtractionVlmEngineOptions.output_format",
        "ChartExtractionVlmEngineOptions.use_natural_language_prompts",
        "CodeFormulaVlmOptions.extract_code",
        "CodeFormulaVlmOptions.extract_formulas",
        "CodeFormulaVlmOptions.stop_on_repetition",
        "ConvertPipelineOptions.do_chart_extraction",
        "ConvertPipelineOptions.do_picture_classification",
        "ConvertPipelineOptions.do_picture_description",
        "EasyOcrOptions.suppress_mps_warnings",
        "EasyOcrOptions.use_gpu",
        "HTMLBackendOptions.add_title",
        "HTMLBackendOptions.infer_furniture",
        "HTMLBackendOptions.kind",
        "HeadingHierarchyOptions.enabled",
        "HeadingHierarchyOptions.use_bookmarks",
        "HeadingHierarchyOptions.use_font_style",
        "HeadingHierarchyOptions.use_numbering",
        "HeadingHierarchyOptions.use_style",
        "InlineVlmOptions.inference_framework",
        "InlineVlmOptions.kind",
        "InlineVlmOptions.load_in_8bit",
        "InlineVlmOptions.quantized",
        "InlineVlmOptions.response_format",
        "InlineVlmOptions.track_generated_tokens",
        "InlineVlmOptions.track_input_prompt",
        "InlineVlmOptions.transformers_model_type",
        "InlineVlmOptions.transformers_prompt_style",
        "InlineVlmOptions.use_kv_cache",
        "MlxVlmEngineOptions.engine_type",
        "MsExcelBackendOptions.kind",
        "MsExcelBackendOptions.parse_charts",
        "MsExcelBackendOptions.render_chart_images",
        "MsExcelBackendOptions.treat_singleton_as_text",
        "MsPowerpointBackendOptions.kind",
        "MsPowerpointBackendOptions.render_chart_images",
        "MsWordBackendOptions.kind",
        "MsWordBackendOptions.render_chart_images",
        "MsWordBackendOptions.use_outline_level_for_headings",
        "NemotronOcrOptions.merge_level",
        "NemotronParseOptions.passes",
        "NemotronParseOptions.triple_regions",
        "OcrOptions.mode",
        "OcrOptions.replace_broken_text_layer",
        "OnnxRuntimeImageClassificationEngineOptions.engine_type",
        "OnnxRuntimeObjectDetectionEngineOptions.engine_type",
        "PaginatedPipelineOptions.generate_picture_images",
        "PdfBackendOptions.do_char_normalization",
        "PdfBackendOptions.enforce_same_font",
        "PdfBackendOptions.include_bitmap_images",
        "PdfBackendOptions.kind",
        "PdfPipelineOptions.do_code_enrichment",
        "PdfPipelineOptions.do_formula_enrichment",
        "PdfPipelineOptions.do_ocr",
        "PdfPipelineOptions.do_table_structure",
        "PdfPipelineOptions.extract_form_fields",
        "PdfPipelineOptions.force_backend_text",
        "PdfPipelineOptions.form_field_keying",
        "PdfPipelineOptions.generate_page_images",
        "PdfPipelineOptions.generate_parsed_pages",
        "PdfPipelineOptions.generate_picture_images",
        "PdfPipelineOptions.generate_table_images",
        "PdfPipelineOptions.use_embedded_picture_images",
        "PdfPipelineOptions.use_reading_order_separators",
        "PictureDescriptionVlmOptions.padding_side",
        "RapidOcrOptions.backend",
        "RapidOcrOptions.detect_orientation",
        "RapidOcrOptions.model_size",
        "RapidOcrOptions.print_verbose",
        "RapidOcrOptions.use_cls",
        "RapidOcrOptions.use_det",
        "RapidOcrOptions.use_rec",
        "ScriptPositionOptions.enabled",
        "TableStructureOptions.do_cell_matching",
        "TableStructureOptions.mode",
        "TableStructureV2Options.do_cell_matching",
        "TesseractCliOcrOptions.embed_render_dpi",
        "TransformersImageClassificationEngineOptions.compile_model",
        "TransformersImageClassificationEngineOptions.engine_type",
        "TransformersObjectDetectionEngineOptions.compile_model",
        "TransformersObjectDetectionEngineOptions.engine_type",
        "TransformersVlmEngineOptions.compile_model",
        "TransformersVlmEngineOptions.device",
        "TransformersVlmEngineOptions.engine_type",
        "TransformersVlmEngineOptions.load_in_8bit",
        "TransformersVlmEngineOptions.quantized",
        "TransformersVlmEngineOptions.use_kv_cache",
        "VllmVlmEngineOptions.cudagraph_mode",
        "VllmVlmEngineOptions.device",
        "VllmVlmEngineOptions.engine_type",
        "VlmConvertOptions.force_backend_text",
        "VlmModelSpec.response_format",
        "VlmPipelineOptions.force_backend_text",
        "VlmPipelineOptions.generate_page_images",
    }
)

# ---------------------------------------------------------------------------------------------
# the accepted models
# ---------------------------------------------------------------------------------------------


def accepted_roots() -> tuple[type[BaseModel], ...]:
    """The option models of the formats the hub accepts: PDF and images, DOCX, PPTX, XLSX and HTML."""
    from docling.datamodel.backend_options import (
        HTMLBackendOptions,
        MsExcelBackendOptions,
        MsPowerpointBackendOptions,
        MsWordBackendOptions,
        PdfBackendOptions,
    )
    from docling.datamodel.pipeline_options import (
        ConvertPipelineOptions,
        PdfPipelineOptions,
        VlmPipelineOptions,
    )

    return (
        PdfPipelineOptions,
        VlmPipelineOptions,
        ConvertPipelineOptions,
        PdfBackendOptions,
        HTMLBackendOptions,
        MsWordBackendOptions,
        MsPowerpointBackendOptions,
        MsExcelBackendOptions,
    )


# ---------------------------------------------------------------------------------------------
# types
# ---------------------------------------------------------------------------------------------

Shape = Literal["number", "switch", "model", "text"]


def _strip(annotation: Any) -> Any:
    while get_origin(annotation) is typing.Annotated:
        annotation = get_args(annotation)[0]
    return annotation


def _is_model(tp: Any) -> bool:
    return isinstance(tp, type) and issubclass(tp, BaseModel)


def _is_word(tp: Any) -> bool:
    return isinstance(tp, type) and issubclass(tp, enum.Enum)


def shape(annotation: Any) -> Shape:
    """The shape of a field's type that the rule of 3.6 is chosen by."""
    annotation = _strip(annotation)
    origin = get_origin(annotation)
    if origin is Union or origin is types.UnionType:
        shapes = {shape(a) for a in get_args(annotation) if a is not type(None)}
        if shapes == {"model"}:
            return "model"
        for wider in ("text", "model", "switch"):  # a model mixed with anything else is not descended
            if wider in shapes:
                return "text" if wider == "model" else wider
        return "number"
    if origin is Literal:
        return "switch"
    if origin in (list, set, frozenset, typing.Sequence) or origin is dict or origin is Mapping:
        args = get_args(annotation)
        item = args[-1] if args else Any
        keys_ok = origin not in (dict, Mapping) or _strip(args[0]) is str or _is_word(_strip(args[0]))
        return "model" if keys_ok and args and shape(item) == "model" else "text"
    if annotation is bool:
        return "switch"
    if annotation in (int, float):
        return "number"
    if _is_word(annotation):
        return "switch"
    if _is_model(annotation):
        return "model"
    return "text"


def models_of(annotation: Any) -> tuple[type[BaseModel], ...]:
    """The option models that a field of model shape declares (inside unions, lists and maps)."""
    annotation = _strip(annotation)
    if _is_model(annotation):
        return (annotation,)
    out: list[type[BaseModel]] = []
    args = get_args(annotation)
    origin = get_origin(annotation)
    if origin is dict or origin is Mapping:
        args = args[1:]
    for arg in args:
        for model in models_of(arg):
            if model not in out:
                out.append(model)
    return tuple(out)


def owner(model: type[BaseModel], name: str) -> type:
    """The class that declares the field ``name`` of ``model`` (the nearest in the method order)."""
    for cls in model.__mro__:
        if name in inspect.get_annotations(cls):
            return cls
    return model


def _upstream(cls: type) -> bool:
    return cls.__module__.split(".")[0] == "docling"


def key(model: type[BaseModel], name: str) -> str | None:
    """``Class.field`` of the declaring class, or None when an upstream class does not declare it."""
    declaring = owner(model, name)
    return f"{declaring.__name__}.{name}" if _upstream(declaring) else None


def closed_kind(model: type) -> str | None:
    """The reason when ``model`` or a base of it is a kind that is closed as a whole."""
    for cls in model.__mro__:
        if _upstream(cls) and cls.__name__ in CLOSED_KINDS:
            return CLOSED_KINDS[cls.__name__]
    return None


# ---------------------------------------------------------------------------------------------
# classify
# ---------------------------------------------------------------------------------------------


def classify(model: type[BaseModel], name: str) -> Classification:
    """The class of the field ``name`` of ``model``; ``unclassified`` when nothing recorded settles it."""
    if name not in model.model_fields:
        raise KeyError(f"{model.__name__} has no field {name!r}")
    if name in CLOSED_NAMES:
        return Classification("closed", CLOSED_NAMES[name])
    reason = closed_kind(model)
    if reason is not None:
        return Classification("closed", reason)
    found = key(model, name)
    entry = CLASSES.get(found) if found else None
    if entry is not None and entry.rule == "closed":
        return Classification("closed", entry.reason)
    form = shape(model.model_fields[name].annotation)
    if form == "number":
        return Classification("number", "a number; the ceilings bound those that cost memory or time")
    if form == "model":
        return Classification("model", "an option model; each of its fields is classified")
    if form == "switch":
        if found in REVIEWED_SWITCHES:
            return Classification("switch", "a reviewed switch or fixed word")
        return Classification("unclassified", "a switch or fixed word that is not in REVIEWED_SWITCHES")
    if entry is not None:
        return Classification(entry.rule, entry.reason, entry.keys)
    return Classification("unclassified", "a text, list, map, tuple or Any field without a recorded class")


def reachable(roots: tuple[type[BaseModel], ...] | None = None) -> list[type[BaseModel]]:
    """Every option model a profile can reach from ``roots``: declared types and their kinds, at any depth."""
    walk._load_option_modules()
    stack = list(roots if roots is not None else accepted_roots())
    seen: list[type[BaseModel]] = []
    while stack:
        model = stack.pop()
        if model in seen:
            continue
        seen.append(model)
        for info in model.model_fields.values():
            if shape(info.annotation) != "model":
                continue
            for declared in models_of(info.annotation):
                stack.append(declared)
                kinds = walk._kinds_of(declared)
                stack.extend(kinds.by_kind.values())
                stack.extend(kinds.by_engine.values())
    return seen


Roots = tuple[type[BaseModel], ...]


def fields(roots: Roots | None = None) -> Iterator[tuple[type[BaseModel], str, Classification]]:
    """Each field of each reachable model with its class."""
    for model in reachable(roots):
        for name in model.model_fields:
            yield model, name, classify(model, name)


def unclassified(roots: tuple[type[BaseModel], ...] | None = None) -> list[str]:
    """``Model.field`` of every reachable field that answers ``unclassified_option``; empty when reviewed."""
    return sorted({f"{m.__name__}.{n}" for m, n, c in fields(roots) if c.rule == "unclassified"})


def fits(value: Any, spec: KeySpec) -> bool:
    """Whether a value of a typed map fits the types or fixed words of its key."""
    for allowed in spec:
        if isinstance(allowed, type):
            if allowed is bool and isinstance(value, bool):
                return True
            if allowed is not bool and isinstance(value, allowed) and not isinstance(value, bool):
                return True
        elif value == allowed and not isinstance(value, bool):
            return True
    return False
