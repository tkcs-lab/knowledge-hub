"""The hub against the converter's real app, in process (plan 163, p14 part B).

The hub's ``StageClient`` talks to ``kh_convert.server.create_app`` through an ASGI transport. ``/v2/info``,
``/v2/catalog``, ``/v2/resolve`` and ``derive`` are the converter's own code, run in the watched child; only
the recognizer is replaced: the child imports ``stage_recognize_fake`` from this module, which puts a fake
``DocumentConverter`` in place of Docling's and then calls the real ``kh_convert.recognize.run``. A profile
that exists only in ``kh.yaml`` must resolve, recognize and derive.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from docling.datamodel.base_models import ConversionStatus

from kh_convert import chunks as baked
from kh_convert import server, stages
from kh_convert.frames import Part
from kh_convert.settings import Settings
from knowledge_hub.processing import stages as staged
from knowledge_hub.processing.profiles import ProfilesConfig
from knowledge_hub.processing.stage_client import StageClient, StageRejected
from tests.support import native_docs
from tests.unit.test_kh_convert_derive import TOKENIZER

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PDF = "application/pdf"
TOKEN = b"t" * 40
ORIGINAL = b"%PDF-1.7 not read: the converter is a fake"

CUSTOM = "kh-yaml-profile"
PROFILES = {
    CUSTOM: {
        "extends": "native-standard",
        "recognition": {PDF: {"options": {"images_scale": 1.5}}},
        "derivation": {"chunker": {"max_tokens": 256}, "serializer": {"table": "triplets"}},
    },
    "kh-yaml-broken": {
        "extends": "native-standard",
        "recognition": {PDF: {"options": {"no_such_option": 1}}},
    },
}


class _FakeConverter:
    """Docling's ``DocumentConverter`` for the child of ``stage_recognize_fake``: one prepared document."""

    def __init__(self, allowed_formats: list[Any], format_options: dict[Any, Any]) -> None:
        self.format_options = format_options

    def convert(self, source: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(
            status=ConversionStatus.SUCCESS, document=native_docs.right(1), pages=[], errors=[]
        )


def stage_recognize_fake(
    manifest: dict, parts: dict, settings: stages.StageSettings
) -> tuple[dict, list[Part]]:
    import docling.document_converter as module

    from kh_convert import recognize

    module.DocumentConverter = _FakeConverter
    return recognize.run(manifest, parts, settings)


@pytest.fixture
def hub(tmp_path: Path) -> StageClient:
    artifacts = tmp_path / "models"
    artifacts.mkdir()
    (artifacts / "models.json").write_bytes((ROOT / "convert" / "models.json").read_bytes())
    TOKENIZER.save_pretrained(baked.tokenizer_dir(artifacts))
    token_file = tmp_path / "token"
    token_file.write_bytes(TOKEN)
    cfg = Settings(token=TOKEN, artifacts_path=artifacts, max_bytes=1024, memory_bytes=6 * 1024**3, port=8090)
    app = server.create_app(
        cfg, poll_seconds=0.05, stage_targets={"recognize": f"{__name__}:stage_recognize_fake"}
    )
    return StageClient("http://kh-convert", token_file, transport=httpx.ASGITransport(app=app))


async def test_the_converter_serves_info_and_the_catalogue_the_hub_reads(hub: StageClient):
    info = await hub.info()
    assert info.contract == 2 and {"recognize", "derive"} <= set(info.stages) and PDF in info.formats
    assert "BAAI/bge-m3" in {
        m.id for m in info.models
    }  # the inventory of the image's manifest, with revisions
    assert info.versions["docling"] and info.versions["kh-convert"] and info.limits["pages"] > 0
    await staged.check_v2(hub)
    catalog = await hub.catalog()
    assert PDF in catalog["content_types"] and catalog["models"]


async def test_a_profile_of_kh_yaml_resolves_recognizes_and_derives(hub: StageClient):
    config = ProfilesConfig(profiles=PROFILES)
    resolution = await staged.resolve(hub, CUSTOM, PDF, config)
    assert resolution.token_budget == 256  # the derivation of the administrator's profile
    assert resolution.profiles == PROFILES  # the map goes with every request of a profile defined there
    assert resolution.effective["recognition"]["options"]["images_scale"] == 1.5
    assert (
        resolution.recognition_fingerprint
        != (await staged.resolve(hub, "native-standard", PDF, config)).recognition_fingerprint
    )

    got = await hub.recognize(ORIGINAL, PDF, CUSTOM, job_id="job-recognize-1", profiles=resolution.profiles)
    assert got.answer.state == "succeeded" and got.native is not None
    assert got.answer.effective["recognition"]["options"]["images_scale"] == 1.5

    custom = await hub.derive(
        got.native, CUSTOM, resolution.token_budget, job_id="job-derive-0001", profiles=resolution.profiles
    )
    preset = await hub.derive(got.native, "native-standard", 256, job_id="job-derive-0002")
    assert custom.answer.token_budget == 256 and custom.chunks and all(c.tokens <= 256 for c in custom.chunks)
    # the serializer of the profile reached the converter: its tables are triplets, the preset's are Markdown
    assert "|" in preset.markdown and "|" not in "".join(c.text for c in custom.chunks if c.table)


async def test_the_hub_sends_a_built_in_profile_without_the_map(hub: StageClient):
    resolution = await staged.resolve(hub, "native-standard", PDF, ProfilesConfig(profiles=PROFILES))
    assert resolution.profiles is None


async def test_without_the_map_the_converter_does_not_know_the_profile(hub: StageClient):
    with pytest.raises(StageRejected) as exc:
        await hub.recognize(ORIGINAL, PDF, CUSTOM, job_id="job-recognize-2")
    assert exc.value.code == "profile_invalid"  # the profile's code, as /v2/resolve and derive answer it
    got = await hub.recognize(ORIGINAL, PDF, CUSTOM, job_id="job-recognize-3", profiles=PROFILES)
    with pytest.raises(StageRejected) as exc:
        await hub.derive(got.native, CUSTOM, 256, job_id="job-derive-0003")
    assert exc.value.code == "profile_invalid"


async def test_a_profile_that_does_not_resolve_is_a_profile_problem_with_its_paths(hub: StageClient):
    with pytest.raises(staged.ProfileProblem) as exc:
        await staged.resolve(hub, "kh-yaml-broken", PDF, ProfilesConfig(profiles=PROFILES))
    assert {p["code"] for p in exc.value.problems} == {"unknown_option"}
    assert "no_such_option" in exc.value.problems[0]["path"]
    with pytest.raises(staged.ProfileProblem) as unknown:
        await staged.resolve(hub, "no-such-profile", PDF, ProfilesConfig(profiles=PROFILES))
    assert unknown.value.problems[0]["code"] == "unknown_profile"


async def test_resolve_refuses_a_body_that_is_not_a_json_object(hub: StageClient, tmp_path: Path):
    for body in (b"[]", b"not json", b'{"profile": 1, "content_type": "application/pdf"}'):
        with pytest.raises(StageRejected) as exc:
            await hub._call("POST", "/v2/resolve", content=body, cap=1 << 20)  # noqa: SLF001
        assert exc.value.code in ("bad_request", "profile_invalid")


# --- settings and the verified inventory ------------------------------------------------------------------


def test_ocr_settings_come_from_the_khc_variables(tmp_path: Path):
    from kh_convert import settings

    token = tmp_path / "t"
    token.write_bytes(TOKEN)
    base = {"KHC_TOKEN_FILE": str(token)}
    default = settings.load(base)
    assert (default.tesseract_cmd, default.ocr_lang) == ("tesseract", "eng+hun")
    cfg = settings.load({**base, "KHC_TESSERACT_CMD": "/usr/local/bin/tesseract", "KHC_OCR_LANG": "eng"})
    assert (cfg.tesseract_cmd, cfg.ocr_lang) == ("/usr/local/bin/tesseract", "eng")
    for bad in (
        {"KHC_OCR_LANG": "english"},
        {"KHC_OCR_LANG": "eng;hun"},
        {"KHC_TESSERACT_CMD": " tesseract"},
    ):
        with pytest.raises(settings.SettingsError):
            settings.load({**base, **bad})
    app_settings = stages.StageSettings(
        artifacts_path="x", tesseract_cmd=cfg.tesseract_cmd, ocr_lang=cfg.ocr_lang
    )
    assert app_settings.ocr_lang == "eng"


def stage_seen(manifest: dict, parts: dict, settings: stages.StageSettings) -> tuple[dict, list[Part]]:
    return {"cmd": settings.tesseract_cmd, "lang": settings.ocr_lang}, []


async def test_the_stages_get_the_ocr_settings_of_the_service(tmp_path: Path):
    token_file = tmp_path / "token"
    token_file.write_bytes(TOKEN)
    cfg = Settings(
        token=TOKEN,
        artifacts_path=tmp_path,
        max_bytes=1,
        memory_bytes=6 * 1024**3,
        port=1,
        tesseract_cmd="/opt/ocr/tesseract",
        ocr_lang="hun",
    )
    app = server.create_app(cfg, poll_seconds=0.05, stage_targets={"evidence": f"{__name__}:stage_seen"})
    from kh_convert.frames import encode

    body = encode(
        {"job_id": "job-0001"}, [Part(n, b"x") for n in ("original", "markdown", "chunks", "native0")]
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://kh-convert"
    ) as client:
        r = await client.post(
            "/v2/evidence",
            content=body,
            headers={"Authorization": f"Bearer {TOKEN.decode()}", "X-KH-Job": "job-0001"},
        )
    seen = json.loads(r.content[8 : 8 + int.from_bytes(r.content[:8], "big")])
    assert (seen["cmd"], seen["lang"]) == ("/opt/ocr/tesseract", "hun")


def test_the_models_are_verified_against_the_manifest_at_start(tmp_path: Path):
    from kh_convert.profiles.model import ProfileError

    bare = Settings(token=TOKEN, artifacts_path=tmp_path, max_bytes=1, memory_bytes=1, port=1)
    server.verify_models(bare)  # no manifest in the folder: nothing to verify (a test, a development run)
    (tmp_path / "models.json").write_bytes((ROOT / "convert" / "models.json").read_bytes())
    with pytest.raises(ProfileError) as exc:  # the manifest is there, its files and inventory.json are not
        server.verify_models(bare)
    assert {p.code for p in exc.value.problems} == {"model_unavailable"}
