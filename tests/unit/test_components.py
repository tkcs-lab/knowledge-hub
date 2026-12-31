from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from knowledge_hub import __version__
from knowledge_hub.distribution import versions
from knowledge_hub.distribution.versions import ReleaseMetadataError, load_release

REPO = Path(__file__).resolve().parents[2]
DIGEST = "sha256:" + "a" * 64
REPOSITORY = "ghcr.io/tkcs-lab/knowledge-hub-convert"

pytestmark = pytest.mark.unit


def _converter(**over: object) -> dict:
    conv = {
        "digest": DIGEST,
        "docling": versions.DOCLING_VERSION,
        "fingerprint": "f" * 64,
        "image": f"{REPOSITORY}@{DIGEST}",
        "platforms": ["linux/amd64", "linux/arm64"],
        "version": "0.1.0",
    }
    conv.update(over)
    return conv


def _doc(**over: object) -> dict:
    doc = {"converter": _converter(), "product": __version__, "schema": 1, "source_commit": "c" * 40}
    doc.update(over)
    return doc


def test_components_file():
    comp = json.loads((REPO / "src/knowledge_hub/distribution/components.json").read_text())
    assert set(comp) == {"schema", "converter"} and comp["schema"] == 1
    conv = comp["converter"]
    assert set(conv) == {"repository", "dockerfile", "docling", "platforms", "build_epoch", "inputs"}
    assert conv["repository"] == REPOSITORY
    assert conv["platforms"] == ["linux/amd64", "linux/arm64"]
    assert versions.CONVERT_REPOSITORY == REPOSITORY
    assert versions.CONVERT_PLATFORMS == conv["platforms"]


def test_converter_inputs_name_the_model_manifest_and_its_fetcher():
    conv = json.loads((REPO / "src/knowledge_hub/distribution/components.json").read_text())["converter"]
    assert {"convert/models.json", "convert/fetch_models.py"} <= set(conv["inputs"])
    assert conv["docling"] == "2.159.2"
    assert conv["build_epoch"] == 2


def test_docling_equals_the_requirements_pin():
    pin = re.search(r"^docling-slim==(\S+)", (REPO / "convert/requirements.txt").read_text(), re.M)
    assert pin is not None
    assert versions.DOCLING_VERSION == pin.group(1)


def test_source_tree_carries_no_release_metadata():
    assert not (REPO / "src/knowledge_hub/distribution/release.json").exists()
    assert versions.RELEASE is None
    names = ("CONVERT_IMAGE", "CONVERT_DIGEST", "CONVERT_VERSION", "CONVERT_FINGERPRINT", "SOURCE_COMMIT")
    for name in names:
        assert getattr(versions, name) is None, name
    listing = versions.as_dict()
    keys = (
        "converter_image",
        "converter_version",
        "converter_digest",
        "converter_fingerprint",
        "source_commit",
    )
    for key in keys:
        assert listing[key] is None, key
    assert listing["docling_version"] == versions.DOCLING_VERSION


def test_load_release_none():
    assert load_release(None) is None


def test_load_release_valid():
    doc = _doc()
    assert load_release(json.dumps(doc)) == doc
    no_converter = _doc(converter=None)
    assert load_release(json.dumps(no_converter)) == no_converter


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not json", "release.json: not a JSON object"),
        ("[]", "release.json: not a JSON object"),
        (json.dumps({"schema": 1}), "release.json: keys must be converter, product, schema, source_commit"),
        (json.dumps(_doc(schema=2)), "release.json: schema must be 1"),
        (
            json.dumps(_doc(product="0.0.0")),
            f"release.json: product 0.0.0 differs from this build {__version__}",
        ),
        (
            json.dumps(_doc(source_commit="ABC")),
            "release.json: source_commit must be 40 lowercase hex characters",
        ),
        (
            json.dumps(_doc(converter={"digest": DIGEST})),
            "release.json: converter keys must be digest, docling, fingerprint, image, platforms, version",
        ),
        (
            json.dumps(_doc(converter=_converter(digest="sha256:abc"))),
            "release.json: converter digest must be sha256:<64 hex>",
        ),
        (
            json.dumps(_doc(converter=_converter(image="other@" + DIGEST))),
            f"release.json: converter image must be {REPOSITORY}@<digest>",
        ),
        (
            json.dumps(_doc(converter=_converter(fingerprint="F" * 64))),
            "release.json: converter fingerprint must be 64 lowercase hex characters",
        ),
        (
            json.dumps(_doc(converter=_converter(docling="0.0.1"))),
            f"release.json: converter docling 0.0.1 differs from components.json {versions.DOCLING_VERSION}",
        ),
        (
            json.dumps(_doc(converter=_converter(platforms=["linux/amd64"]))),
            "release.json: converter platforms differ from components.json",
        ),
    ],
)
def test_load_release_refuses(text, message):
    with pytest.raises(ReleaseMetadataError) as exc:
        load_release(text)
    assert str(exc.value) == message
