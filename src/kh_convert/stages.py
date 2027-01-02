"""The routes of the stage contract v2 (plan 163, 3.5 and 3.14).

Each framed route names the parts it takes, with a cap for each, the parts its answer may hold, its slot
and the module of its stage. A stage is ``kh_convert.<module>:run(manifest, parts, settings) ->
(manifest, parts)`` and is imported only inside the watched child; a module that is not installed answers
501 ``stage_unavailable``, decided without a child. The JSON routes of ``UNWIRED`` answer 501 too,
until the phase that owns them wires them.

Wire shapes, fixed by the hub's ``processing/stage_client.py``: the manifest of every framed request holds
``job_id``, which the header ``X-KH-Job`` repeats; ``recognize`` takes ``original`` and answers with
``native`` (gzip) unless it failed; ``derive`` takes ``native`` (gzip) and answers with ``markdown`` and
``chunks`` (gzip); ``evidence`` takes ``original``, ``markdown``, ``chunks`` (gzip), ``native0`` and
optionally ``native1`` (gzip) and answers with a manifest only. Standard library only.
"""

from __future__ import annotations

import importlib
import importlib.util
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from kh_convert.frames import FrameLimits

MiB = 1024 * 1024
MANIFEST_BYTES = 1 * MiB
JSON_BYTES = 1 * MiB
ORIGINAL_BYTES = 256 * MiB
NATIVE_GZ_BYTES = 128 * MiB
MARKDOWN_BYTES = 16 * MiB
CHUNKS_GZ_BYTES = 32 * MiB
_HEADER = 8

RECOGNIZE_SLOT = "recognize"
LIGHT_SLOT = "light"
SLOTS: Mapping[str, int] = {RECOGNIZE_SLOT: 1, LIGHT_SLOT: 2}

Run = Callable[..., tuple[dict[str, Any], Any]]


@dataclass(frozen=True)
class StageSettings:
    """What a stage child gets: plain values only, no token. It reads the policy file itself."""

    artifacts_path: str
    security_file: str | None = None
    gate_token_file: str | None = None
    # the OCR command and languages of evidence/text.py (KHC_TESSERACT_CMD, KHC_OCR_LANG)
    tesseract_cmd: str = "tesseract"
    ocr_lang: str = "eng+hun"
    # the folder of the Tesseract best data (KHC_TESSDATA_PATH): the evidence OCR reads it
    tessdata_path: str | None = None
    # the folder of the system data (KHC_OCR_DATA_PATH) that the recognition fingerprint names
    # (kh_convert.profiles.ocr_data): recognition reads it through ``ocr_options.path``; None leaves
    # Tesseract's own default data
    ocr_data_path: str | None = None


@dataclass(frozen=True)
class StageRoute:
    """One framed route: its stage module, its parts in and out with their caps, and its slot."""

    name: str
    module: str
    parts_in: Mapping[str, int]
    required: frozenset[str]
    parts_out: Mapping[str, int]
    slot: str

    @property
    def path(self) -> str:
        return f"/v2/{self.name}"

    @property
    def target(self) -> str:
        return f"kh_convert.{self.module}:run"

    def limits_in(self) -> FrameLimits:
        return FrameLimits(MANIFEST_BYTES, len(self.parts_in), dict(self.parts_in), self.body_cap())

    def limits_out(self) -> FrameLimits:
        body = _HEADER + MANIFEST_BYTES + sum(self.parts_out.values())
        return FrameLimits(MANIFEST_BYTES, len(self.parts_out), dict(self.parts_out), body)

    def body_cap(self) -> int:
        return _HEADER + MANIFEST_BYTES + sum(self.parts_in.values())


ROUTES: Mapping[str, StageRoute] = {
    "recognize": StageRoute(
        name="recognize",
        module="recognize",
        parts_in={"original": ORIGINAL_BYTES},
        required=frozenset({"original"}),
        parts_out={"native": NATIVE_GZ_BYTES},
        slot=RECOGNIZE_SLOT,
    ),
    "derive": StageRoute(
        name="derive",
        module="derive",
        parts_in={"native": NATIVE_GZ_BYTES},
        required=frozenset({"native"}),
        parts_out={"markdown": MARKDOWN_BYTES, "chunks": CHUNKS_GZ_BYTES},
        slot=LIGHT_SLOT,
    ),
    "evidence": StageRoute(
        name="evidence",
        module="evidence",
        parts_in={
            "original": ORIGINAL_BYTES,
            "markdown": MARKDOWN_BYTES,
            "chunks": CHUNKS_GZ_BYTES,
            "native0": NATIVE_GZ_BYTES,
            "native1": NATIVE_GZ_BYTES,
        },
        required=frozenset({"original", "markdown", "chunks", "native0"}),
        parts_out={},
        slot=LIGHT_SLOT,
    ),
}

# The JSON routes that read the installed Docling, the model inventory and the profiles (3.5): (method, path,
# operation). They run ``kh_convert.control`` in the same watched child as a stage, so the service process
# imports no model code; the child answers with one part, ``json``, which the service sends as it is.
CONTROL = StageRoute(
    name="control",
    module="control",
    parts_in={},
    required=frozenset(),
    parts_out={"json": JSON_BYTES},
    slot=LIGHT_SLOT,
)
CONTROL_ROUTES: tuple[tuple[str, str, str], ...] = (
    ("GET", "/v2/info", "info"),
    ("GET", "/v2/catalog", "catalog"),
    ("POST", "/v2/resolve", "resolve"),
)

# the JSON routes of 3.5 that no phase has wired yet: (method, path), each answers 501 stage_unavailable
UNWIRED: tuple[tuple[str, str], ...] = (("POST", "/v2/probe"),)


def _split(target: str) -> tuple[str, str]:
    module, _, name = target.partition(":")
    return module, name or "run"


def available(target: str) -> bool:
    """Whether the module of ``target`` is installed; its own code is not run (only its package's)."""
    module, _ = _split(target)
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def load(target: str) -> Run | None:
    """The stage function of ``target``; None when its module is not installed. Called in the child only."""
    module_name, name = _split(target)
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        missing = exc.name or ""
        if missing and (module_name == missing or module_name.startswith(missing + ".")):
            return None
        raise
    return getattr(module, name)
