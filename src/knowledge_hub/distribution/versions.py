"""One source for the version of every component the product pins (plan 112, 3.3)."""

from __future__ import annotations

import json
import re
from importlib import resources

from knowledge_hub import __version__

PRODUCT = __version__
HUB_IMAGE = f"ghcr.io/tkcs-lab/knowledge-hub:{__version__}"
POSTGRES_IMAGE = (
    "pgvector/pgvector:0.8.7-pg16@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f"
)
POSTGRES_MAJOR = 16
GARAGE_IMAGE = "dxflrs/garage:v2.6.0@sha256:4b5a318fc9fe2fbec5d3af590eeafe05d83492e6411266fa0b9e215c20264013"
OLLAMA_IMAGE = "ollama/ollama:0.40.16@sha256:910d0d8107b538fb0894e63163eb195de0cc7aefcbc666dc62d3b18f71124592"
EMBED_MODEL = "bge-m3:567m"
EMBED_DIM = 1024
BUCKET = "kh-blobs"
S3_REGION = "garage"

_COMPONENTS = json.loads(
    (resources.files("knowledge_hub.distribution") / "components.json").read_text(encoding="utf-8")
)
CONVERT_REPOSITORY: str = _COMPONENTS["converter"]["repository"]
CONVERT_PLATFORMS: list[str] = _COMPONENTS["converter"]["platforms"]
DOCLING_VERSION: str = _COMPONENTS["converter"]["docling"]

_RELEASE_KEYS = {"converter", "product", "schema", "source_commit"}
_CONVERTER_KEYS = {"digest", "docling", "fingerprint", "image", "platforms", "version"}


class ReleaseMetadataError(ValueError):
    """release.json is present but does not describe this build."""


def load_release(text: str | None) -> dict | None:
    if text is None:
        return None
    try:
        doc = json.loads(text)
    except ValueError:
        doc = None
    if not isinstance(doc, dict):
        raise ReleaseMetadataError("release.json: not a JSON object")
    if set(doc) != _RELEASE_KEYS:
        raise ReleaseMetadataError("release.json: keys must be converter, product, schema, source_commit")
    if doc["schema"] != 1 or isinstance(doc["schema"], bool):
        raise ReleaseMetadataError("release.json: schema must be 1")
    if doc["product"] != __version__:
        raise ReleaseMetadataError(
            f"release.json: product {doc['product']} differs from this build {__version__}"
        )
    commit = doc["source_commit"]
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ReleaseMetadataError("release.json: source_commit must be 40 lowercase hex characters")
    conv = doc["converter"]
    if conv is None:
        return doc
    if not isinstance(conv, dict) or set(conv) != _CONVERTER_KEYS:
        raise ReleaseMetadataError(
            "release.json: converter keys must be digest, docling, fingerprint, image, platforms, version"
        )
    digest = conv["digest"]
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ReleaseMetadataError("release.json: converter digest must be sha256:<64 hex>")
    if conv["image"] != f"{CONVERT_REPOSITORY}@{digest}":
        raise ReleaseMetadataError(f"release.json: converter image must be {CONVERT_REPOSITORY}@<digest>")
    fingerprint = conv["fingerprint"]
    if not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        raise ReleaseMetadataError("release.json: converter fingerprint must be 64 lowercase hex characters")
    if conv["docling"] != DOCLING_VERSION:
        raise ReleaseMetadataError(
            f"release.json: converter docling {conv['docling']} differs from "
            f"components.json {DOCLING_VERSION}"
        )
    if conv["platforms"] != CONVERT_PLATFORMS:
        raise ReleaseMetadataError("release.json: converter platforms differ from components.json")
    return doc


def _release_text() -> str | None:
    path = resources.files("knowledge_hub.distribution") / "release.json"
    return path.read_text(encoding="utf-8") if path.is_file() else None


RELEASE: dict | None = load_release(_release_text())
_CONVERTER: dict | None = RELEASE["converter"] if RELEASE else None
SOURCE_COMMIT: str | None = RELEASE["source_commit"] if RELEASE else None
CONVERT_IMAGE: str | None = _CONVERTER["image"] if _CONVERTER else None
CONVERT_DIGEST: str | None = _CONVERTER["digest"] if _CONVERTER else None
CONVERT_VERSION: str | None = _CONVERTER["version"] if _CONVERTER else None
CONVERT_FINGERPRINT: str | None = _CONVERTER["fingerprint"] if _CONVERTER else None


def as_dict() -> dict[str, object]:
    return {
        "product": PRODUCT,
        "hub_image": HUB_IMAGE,
        "postgres_image": POSTGRES_IMAGE,
        "postgres_major": POSTGRES_MAJOR,
        "garage_image": GARAGE_IMAGE,
        "ollama_image": OLLAMA_IMAGE,
        "embed_model": EMBED_MODEL,
        "embed_dim": EMBED_DIM,
        "bucket": BUCKET,
        "s3_region": S3_REGION,
        "converter_image": CONVERT_IMAGE,
        "converter_version": CONVERT_VERSION,
        "converter_digest": CONVERT_DIGEST,
        "converter_fingerprint": CONVERT_FINGERPRINT,
        "source_commit": SOURCE_COMMIT,
        "docling_version": DOCLING_VERSION,
    }
