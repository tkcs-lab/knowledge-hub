"""The model inventory and the catalogue of options (plan 163, 3.6; phase p7b-profile-catalogue).

Scenarios "Catalogue" and "Model that is not provisioned" of the processing-profiles spec.
"""

from __future__ import annotations

import hashlib
import json
import socket
import urllib.request
from pathlib import Path

import numpy as np
import pytest

from kh_convert.profiles import catalog as catalog_module
from kh_convert.profiles import classes, inventory
from kh_convert.profiles.inventory import Inventory, load_inventory, load_manifest
from kh_convert.profiles.model import ProfileError
from kh_convert.profiles.security import DEFAULT_POLICY, SecurityPolicy

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "convert" / "models.json"
COMMIT = "a" * 40


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Image:
    """A small image of the models folders: one safetensors model, one tokenizer, one array file."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.models = base / "models"
        self.tessdata = base / "tessdata"
        self.manifest = base / "models.json"
        self.weights = b"weights" * 10
        self.tokenizer = b'{"vocab": {}}'
        self.arrays = base / "model.npz"
        np.savez(self.arrays, w=np.arange(4, dtype=np.float32))
        self.write()

    def write(self) -> None:
        target = self.models / "acme--layout"
        target.mkdir(parents=True, exist_ok=True)
        (target / "model.safetensors").write_bytes(self.weights)
        (target / "tokenizer.json").write_bytes(self.tokenizer)
        classifier = self.models / "acme--forms"
        classifier.mkdir(parents=True, exist_ok=True)
        (classifier / "model.npz").write_bytes(self.arrays.read_bytes())
        self.tessdata.mkdir(parents=True, exist_ok=True)
        (self.tessdata / "eng.traineddata").write_bytes(b"data")
        manifest = [
            {
                "repo_id": "acme/layout",
                "revision": COMMIT,
                "files": [
                    {"path": "model.safetensors", "sha256": sha(self.weights), "size": len(self.weights)},
                    {"path": "tokenizer.json", "sha256": sha(self.tokenizer), "size": len(self.tokenizer)},
                ],
                "use": "layout",
            },
            {
                "repo_id": "acme/forms",
                "revision": "b" * 40,
                "files": [self._file("model.npz", self.arrays.read_bytes())],
                "use": "forms",
            },
            {
                "repo_id": "github.com/tesseract-ocr/tessdata_best",
                "revision": "c" * 40,
                "files": [self._file("eng.traineddata", b"data")],
                "use": "ocr",
            },
            {"repo_id": "acme/external", "revision": "d" * 40, "files": [], "use": "external"},
        ]
        self.save(manifest)

    @staticmethod
    def _file(path: str, data: bytes) -> dict:
        return {"path": path, "sha256": sha(data), "size": len(data)}

    def save(self, manifest: list) -> None:
        text = json.dumps(manifest, indent=2)
        self.manifest.write_text(text, encoding="utf-8")
        (self.models / "inventory.json").write_text(
            json.dumps({"schema": 1, "manifest_sha256": sha(text.encode())}), encoding="utf-8"
        )

    def load(self, policy: SecurityPolicy | None = None) -> Inventory:
        return load_inventory(self.manifest, self.models, self.tessdata, policy)


@pytest.fixture
def image(tmp_path: Path) -> Image:
    return Image(tmp_path)


def codes(error: pytest.ExceptionInfo[ProfileError]) -> set[tuple[str, str]]:
    return {(p.path, p.code) for p in error.value.problems}


def refuse_network(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every way a model could be fetched fails the test; the list names what was called."""
    called: list[str] = []

    def spy(name: str):
        def fail(*args, **kwargs):
            called.append(name)
            raise AssertionError(f"{name} was called")

        return fail

    monkeypatch.setattr(urllib.request, "urlopen", spy("urlopen"))
    monkeypatch.setattr(socket, "create_connection", spy("create_connection"))
    import huggingface_hub

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", spy("hf_hub_download"))
    monkeypatch.setattr(huggingface_hub, "snapshot_download", spy("snapshot_download"))
    return called


# ---------------------------------------------------------------------------------------------
# the inventory
# ---------------------------------------------------------------------------------------------


def test_shipped_manifest_holds_only_accepted_files():
    entries = load_manifest(MANIFEST)
    assert {e.repo_id for e in entries} >= {"BAAI/bge-m3", "docling-project/docling-form-field-classifier"}
    for entry in entries:
        for item in entry.files:
            assert inventory.file_refusal(entry.repo_id, item.path) is None


def test_unaltered_models_are_accepted_and_pinned(image: Image):
    models = image.load()
    assert models.pin("acme/layout", "main") == COMMIT
    assert models.pin("acme/layout", None) == COMMIT
    assert models.pin("acme/layout", COMMIT) == COMMIT
    assert models.status("acme/external") == "external"
    assert models.status("acme/layout", "main") == "provisioned"
    assert inventory.read_npz(image.models / "acme--forms" / "model.npz")["w"].tolist() == [0, 1, 2, 3]


def test_altered_weight_stops_the_start(image: Image):
    (image.models / "acme--layout" / "model.safetensors").write_bytes(b"weighTs" * 10)
    with pytest.raises(ProfileError) as error:
        image.load()
    assert codes(error) == {("acme/layout/model.safetensors", "model_unavailable")}


def test_changed_size_and_missing_file_stop_the_start(image: Image):
    (image.models / "acme--layout" / "model.safetensors").write_bytes(b"short")
    (image.models / "acme--layout" / "tokenizer.json").unlink()
    with pytest.raises(ProfileError) as error:
        image.load()
    assert {c for _, c in codes(error)} == {"model_unavailable"}
    assert len(error.value.problems) == 2


@pytest.mark.parametrize("name", ["extra.py", "weights.bin", "model.pt", "model.pkl", "notes.txt"])
def test_extra_file_next_to_the_weights_stops_the_start(image: Image, name: str):
    (image.models / "acme--layout" / name).write_bytes(b"x")
    with pytest.raises(ProfileError) as error:
        image.load()
    assert [(p.path, p.code) for p in error.value.problems] == [(f"acme--layout/{name}", "model_unavailable")]


def test_extra_file_in_the_ocr_data_stops_the_start(image: Image):
    (image.tessdata / "evil.py").write_bytes(b"x")
    with pytest.raises(ProfileError):
        image.load()


def test_link_instead_of_a_file_stops_the_start(image: Image, tmp_path: Path):
    outside = tmp_path / "elsewhere.safetensors"
    outside.write_bytes(image.weights)
    target = image.models / "acme--layout" / "model.safetensors"
    target.unlink()
    target.symlink_to(outside)
    with pytest.raises(ProfileError):
        image.load()


@pytest.mark.parametrize("path", ["model.py", "model.bin", "model.pth", "model.pkl"])
def test_manifest_naming_a_code_or_pickle_file_is_refused(image: Image, path: str):
    manifest = json.loads(image.manifest.read_text())
    manifest[0]["files"].append({"path": path, "sha256": sha(b"x"), "size": 1})
    image.save(manifest)
    with pytest.raises(ProfileError) as error:
        image.load()
    assert codes(error) == {(f"{image.manifest}[acme/layout]/{path}", "model_unavailable")}


def test_changed_manifest_stops_the_start(image: Image):
    manifest = json.loads(image.manifest.read_text())
    image.save(manifest)
    manifest[0]["use"] = "something else"  # a change after the build wrote its inventory
    image.manifest.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ProfileError) as error:
        image.load()
    assert any("changed since" in p.message for p in error.value.problems)


def test_changed_hash_in_the_manifest_stops_the_start(image: Image):
    manifest = json.loads(image.manifest.read_text())
    manifest[0]["files"][0]["sha256"] = "0" * 64
    image.save(manifest)
    with pytest.raises(ProfileError) as error:
        image.load()
    assert codes(error) == {("acme/layout/model.safetensors", "model_unavailable")}


@pytest.mark.parametrize("revision", ["main", "v1", "abc", COMMIT.upper()])
def test_manifest_revision_must_be_a_commit(image: Image, revision: str):
    manifest = json.loads(image.manifest.read_text())
    manifest[0]["revision"] = revision
    image.save(manifest)
    with pytest.raises(ProfileError):
        image.load()


def test_array_of_objects_needs_pickle_and_is_refused(image: Image):
    target = image.models / "acme--forms" / "model.npz"
    np.savez(image.base / "objects.npz", w=np.array([{"a": 1}], dtype=object))
    data = (image.base / "objects.npz").read_bytes()
    target.write_bytes(data)
    manifest = json.loads(image.manifest.read_text())
    manifest[1]["files"] = [image._file("model.npz", data)]
    image.save(manifest)
    with pytest.raises(ProfileError) as error:
        image.load()
    assert "pickle" in error.value.problems[0].message


def test_extra_models_need_the_hash_of_the_policy(image: Image, tmp_path: Path):
    folder = tmp_path / "extra"
    (folder / "acme--more").mkdir(parents=True)
    (folder / "acme--more" / "model.onnx").write_bytes(b"onnx")
    manifest = json.dumps(
        [
            {
                "repo_id": "acme/more",
                "revision": "e" * 40,
                "use": "more",
                "files": [Image._file("model.onnx", b"onnx")],
            }
        ]
    )
    (folder / "models.json").write_text(manifest, encoding="utf-8")
    good = SecurityPolicy(model_paths=(str(folder),), extra_manifest_sha256=sha(manifest.encode()))
    assert image.load(good).pin("acme/more", "main") == "e" * 40
    for policy in (
        SecurityPolicy(model_paths=(str(folder),), extra_manifest_sha256="0" * 64),
        SecurityPolicy(model_paths=(str(folder),)),
    ):
        with pytest.raises(ProfileError) as error:
            image.load(policy)
        assert "security policy" in error.value.problems[0].message
    (folder / "acme--more" / "model.onnx").write_bytes(b"ONNX")  # altered after the policy named the manifest
    with pytest.raises(ProfileError):
        image.load(good)


def test_extra_models_cannot_replace_a_pinned_model(image: Image, tmp_path: Path):
    folder = tmp_path / "extra"
    (folder / "acme--layout").mkdir(parents=True)
    (folder / "acme--layout" / "model.onnx").write_bytes(b"onnx")
    manifest = json.dumps(
        [
            {
                "repo_id": "acme/layout",
                "revision": "e" * 40,
                "use": "x",
                "files": [Image._file("model.onnx", b"onnx")],
            }
        ]
    )
    (folder / "models.json").write_text(manifest, encoding="utf-8")
    policy = SecurityPolicy(model_paths=(str(folder),), extra_manifest_sha256=sha(manifest.encode()))
    with pytest.raises(ProfileError) as error:
        image.load(policy)
    assert "already in the inventory" in error.value.problems[0].message


def test_model_outside_the_inventory_is_a_problem_and_nothing_is_downloaded(image: Image, monkeypatch):
    called = refuse_network(monkeypatch)
    models = image.load()
    assert [(p.path, p.code) for p in models.check("other/model", "main", "layout_options.model_spec")] == [
        ("layout_options.model_spec", "model_unavailable")
    ]
    assert models.check("acme/layout", "f" * 40, "layout_options.model_spec")[0].code == "model_unavailable"
    assert models.check("acme/layout", "main", "x") == []
    with pytest.raises(ProfileError):
        models.pin("other/model", None)
    assert models.status("other/model") == "not_provisioned"
    assert called == []


def test_catalogue_marks_presets_of_models_outside_the_inventory_and_downloads_nothing(monkeypatch):
    called = refuse_network(monkeypatch)
    document = catalog_module.catalog(DEFAULT_POLICY, Inventory(load_manifest(MANIFEST)))
    layout = {p["id"]: p for p in document["classes"]["LayoutObjectDetectionOptions"]["presets"]}
    assert layout["layout_egret_large"]["available"] is True
    assert layout["layout_egret_large"]["model"]["revision"] != "main"  # the pinned commit
    assert layout["layout_egret_medium"]["available"] is False
    assert layout["layout_egret_medium"]["problem"] == "model_unavailable"
    vlm = {p["id"]: p for p in document["classes"]["VlmConvertOptions"]["presets"]}
    assert vlm["granite_docling_v2_2b"]["model"]["status"] == "external"
    assert vlm["smoldocling"]["available"] is False
    assert called == []


# ---------------------------------------------------------------------------------------------
# the catalogue
# ---------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def document() -> dict:
    return catalog_module.catalog(DEFAULT_POLICY, Inventory(load_manifest(MANIFEST)))


def test_every_field_of_the_accepted_models_appears_once_with_its_class(document):
    seen: dict[str, str] = {}
    for name, model in document["classes"].items():
        for field, data in model["fields"].items():
            key = f"{name}.{field}"
            assert key not in seen
            seen[key] = data["rule"]
    expected = {f"{m.__name__}.{n}": c.rule for m, n, c in classes.fields()}
    assert seen == expected
    assert set(seen.values()) <= {"number", "switch", "model", "open", "typed", "closed"}
    assert classes.unclassified() == []


def test_every_closed_field_says_why(document):
    closed = document["closed"]
    assert closed
    assert all(isinstance(reason, str) and reason for reason in closed.values())
    for key in ("PdfPipelineOptions.enable_remote_services", "PdfPipelineOptions.allow_external_plugins"):
        assert key in closed
    assert any(k.endswith(".tesseract_cmd") for k in closed)
    assert any(k.endswith(".revision") for k in closed)
    assert document["closed_kinds"]["KserveV2OptionsMixin"]
    closed_fields = {k for k, v in classes_rules(document).items() if v == "closed"}
    assert closed_fields == set(closed)


def classes_rules(document: dict) -> dict[str, str]:
    return {f"{n}.{f}": d["rule"] for n, m in document["classes"].items() for f, d in m["fields"].items()}


def test_typed_fields_list_their_keys(document):
    typed = document["classes"]["InlineVlmOptions"]["fields"]["extra_generation_config"]
    assert typed["rule"] == "typed"
    assert typed["keys"]["temperature"] == ["int", "float"]


def test_kinds_are_listed_for_option_models_with_several(document):
    field = document["classes"]["PdfPipelineOptions"]["fields"]["ocr_options"]
    assert field["rule"] == "model"
    assert {"tesseract", "easyocr", "rapidocr", "auto"} <= set(field["kinds"]["OcrOptions"])


def test_discriminator_is_added_to_the_schema(document):
    schema = document["classes"]["TesseractCliOcrOptions"]["schema"]
    assert schema["properties"]["kind"]["const"] == "tesseract"
    assert schema["x-discriminator"] == {"field": "kind", "value": "tesseract"}
    layout = document["classes"]["LayoutObjectDetectionOptions"]
    assert layout["schema"]["x-discriminator"]["value"] == "layout_object_detection"
    from docling.datamodel.pipeline_options import TesseractCliOcrOptions

    assert "kind" not in TesseractCliOcrOptions.model_json_schema()["properties"]  # why it is added


def test_defaults_are_the_installed_defaults(document):
    defaults = document["classes"]["PdfPipelineOptions"]["defaults"]
    assert defaults["images_scale"] == 1.0
    assert defaults["enable_remote_services"] is False


def test_every_content_type_lists_its_pipelines_and_stage(document):
    types = document["content_types"]
    assert set(types) >= {"application/pdf", "image/png", "text/html", catalog_module.DOCX}
    assert set(types["application/pdf"]["pipelines"]) == {"standard", "vlm"}
    assert set(types[catalog_module.XLSX]["pipelines"]) == {"simple"}
    standard = types["application/pdf"]["pipelines"]["standard"]["stages"]["recognition"]
    assert standard["options"] == "PdfPipelineOptions"
    assert standard["backend"] == "PdfBackendOptions"
    assert "TesseractCliOcrOptions" in standard["classes"]
    assert (
        types[catalog_module.DOCX]["pipelines"]["simple"]["stages"]["recognition"]["backend"]
        == "MsWordBackendOptions"
    )


def test_vlm_pipeline_follows_the_security_policy():
    models = Inventory(load_manifest(MANIFEST))
    off = catalog_module.catalog(DEFAULT_POLICY, models)["content_types"]["application/pdf"]["pipelines"][
        "vlm"
    ]
    on = catalog_module.catalog(SecurityPolicy(vlm_available=True, gate_route="docvlm"), models)
    assert off["available"] is False and off["problem"] == "forbidden_by_policy"
    assert on["content_types"]["application/pdf"]["pipelines"]["vlm"]["available"] is True
    assert on["policy"]["sends_pages_allowed"] is True


def test_catalogue_is_plain_json_and_its_hash_is_stable(document):
    again = catalog_module.catalog(DEFAULT_POLICY, Inventory(load_manifest(MANIFEST)))
    assert json.loads(json.dumps(document)) == document
    assert catalog_module.catalog_hash(document) == catalog_module.catalog_hash(again)
    other = {**document, "policy": {**document["policy"], "vlm_available": True}}
    assert catalog_module.catalog_hash(other) != catalog_module.catalog_hash(document)


def test_unclassified_field_stops_the_catalogue(monkeypatch):
    from docling.datamodel.pipeline_options import PdfPipelineOptions

    original = classes.classify

    def classify(model, name):
        if model is PdfPipelineOptions and name == "images_scale":
            return classes.Classification("unclassified", "new in an upgrade")
        return original(model, name)

    monkeypatch.setattr(classes, "classify", classify)
    with pytest.raises(ValueError, match=r"PdfPipelineOptions\.images_scale"):
        catalog_module.catalog(DEFAULT_POLICY, Inventory(load_manifest(MANIFEST)))
