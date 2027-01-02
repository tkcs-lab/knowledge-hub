"""The Tesseract data that recognition reads, and what its fingerprint says of it (plan 163, fix-5)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from kh_convert import server
from kh_convert.profiles import ocr_data
from kh_convert.profiles.inventory import Inventory, ModelFile, load_manifest
from kh_convert.profiles.model import ProfileError
from kh_convert.profiles.resolve import resolve
from kh_convert.settings import DEFAULT_OCR_DATA_PATH, Settings

ROOT = Path(__file__).resolve().parents[2]
PDF = "application/pdf"
INVENTORY = Inventory(load_manifest(ROOT / "convert" / "models.json"))
BEST = "github.com/tesseract-ocr/tessdata_best"
TOKEN = b"t" * 40


def pinned_folder(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder with small stand-ins for the pinned files, and ``FILES`` pinned to them."""
    (folder / "configs").mkdir(parents=True)
    files = {}
    for key in ocr_data.FILES:
        content = key.encode()
        (folder / key.removeprefix("tessdata/")).write_bytes(content)
        files[key] = ModelFile(key, hashlib.sha256(content).hexdigest(), len(content))
    monkeypatch.setattr(ocr_data, "FILES", files)
    return folder


@pytest.mark.parametrize("profile", ["native-standard", "native-quality", "reference-kh16-native"])
def test_the_fingerprint_names_the_pinned_system_data_and_not_the_best_data(profile: str) -> None:
    ocr = resolve(profile, PDF, inventory=INVENTORY).recognition_input["ocr"]
    assert ocr["source"] == ocr_data.SOURCE
    best = {f.sha256 for f in INVENTORY.find(BEST).files}
    assert set(ocr["data"]) == {"eng.traineddata", "hun.traineddata", ocr_data.CONFIG}
    assert all(ocr["data"][key] == ocr_data.FILES[key].sha256 for key in ocr["data"])
    assert not best & set(ocr["data"].values())
    assert BEST not in json.dumps(ocr)


def test_the_recognition_fingerprint_does_not_depend_on_the_best_data_of_the_inventory() -> None:
    """The best data is the evidence OCR's: an inventory without it resolves the same recognition input."""
    without = Inventory(tuple(e for e in INVENTORY.entries if e.repo_id != BEST))
    first = resolve("native-standard", PDF, inventory=INVENTORY).recognition_input
    assert resolve("native-standard", PDF, inventory=without).recognition_input == first


def test_a_language_without_pinned_data_is_named() -> None:
    data, missing = ocr_data.hashes(["eng", "fra"])
    assert missing == ["fra"]
    assert set(data) == {"eng.traineddata", ocr_data.CONFIG}


def test_verify_accepts_the_pinned_files_and_names_each_difference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = pinned_folder(tmp_path / "tessdata", monkeypatch)
    (folder / "osd.traineddata").write_bytes(b"the system's own")  # other files are not checked
    assert ocr_data.verify(folder) == []
    (folder / "eng.traineddata").write_bytes(b"eng.traineddatX")  # same size, other hash
    (folder / "configs" / "tsv").unlink()
    (folder / "hun.traineddata").write_bytes(b"longer than pinned")
    problems = ocr_data.verify(folder)
    assert {p.code for p in problems} == {"model_unavailable"}
    names = sorted(p.path.rsplit("/", 1)[-1] for p in problems)
    assert names == ["eng.traineddata", "hun.traineddata", "tsv"]
    assert [p.code for p in ocr_data.verify(tmp_path / "none")] == ["model_unavailable"]
    assert [p.code for p in ocr_data.verify(None)] == ["model_unavailable"]


def test_verify_refuses_a_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = pinned_folder(tmp_path / "tessdata", monkeypatch)
    target = tmp_path / "elsewhere"
    target.write_bytes((folder / "eng.traineddata").read_bytes())
    (folder / "eng.traineddata").unlink()
    (folder / "eng.traineddata").symlink_to(target)
    assert [p.message for p in ocr_data.verify(folder)] == ["the file is missing or is a link"]


def test_the_service_does_not_start_on_other_recognition_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With an image's manifest, the start check also verifies the data that recognition reads."""
    models = tmp_path / "models"
    models.mkdir()
    manifest = b"[]"
    (models / "models.json").write_bytes(manifest)
    recorded = {"manifest_sha256": hashlib.sha256(manifest).hexdigest()}
    (models / "inventory.json").write_text(json.dumps(recorded))
    folder = pinned_folder(tmp_path / "tessdata", monkeypatch)

    def settings(ocr: Path) -> Settings:
        return Settings(
            token=TOKEN, artifacts_path=models, max_bytes=1, memory_bytes=1, port=1,
            tessdata_path=tmp_path / "best", ocr_data_path=ocr,
        )

    server.verify_models(settings(folder))
    with pytest.raises(ProfileError) as exc:
        server.verify_models(settings(tmp_path / "missing"))
    assert {p.code for p in exc.value.problems} == {"model_unavailable"}


def test_the_default_folder_of_the_settings_is_the_pinned_one() -> None:
    assert DEFAULT_OCR_DATA_PATH == ocr_data.DEFAULT_PATH
    assert "tessdata-best" not in ocr_data.DEFAULT_PATH


def test_the_image_installs_the_pinned_package_versions() -> None:
    dockerfile = (ROOT / "Dockerfile.convert").read_text(encoding="utf-8")
    for package in ocr_data.SOURCE.removeprefix("debian:").split(","):
        if "=" in package:
            assert package in dockerfile
