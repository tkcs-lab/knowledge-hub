"""Processing configuration and the hash that identifies a rendition's configuration."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

from knowledge_hub.processing.formats import PPTX
from knowledge_hub.processing.integrity import GATE


@dataclass(frozen=True)
class ProcessingConfig:
    ocr_lang: str
    max_pages: int
    max_tokens: int
    document_timeout: int

    @classmethod
    def from_settings(cls, settings: Any) -> ProcessingConfig:
        return cls(
            ocr_lang=settings.processing_ocr_lang,
            max_pages=settings.processing_max_pages,
            max_tokens=settings.processing_max_tokens,
            document_timeout=settings.processing_document_timeout,
        )


# Content types the converter describes pictures of (plan 3.3).
DESCRIBED_TYPES = frozenset(
    {"application/pdf", PPTX, "image/png", "image/jpeg", "image/tiff"}
)


def effective_info(
    info: dict, *, audience: str, content_type: str, groups: frozenset[str], local_only: bool = False
) -> tuple[dict, bool]:
    """The converter info that identifies this document's rendition, and whether to send ``describe=1``.

    ``picture_description`` stays only when the document's audience is listed and its type is described, so
    every other document keeps the hash it had before the feature. When the audience and type ask for
    descriptions but the converter does not offer them, the document is converted without. A local-only
    audience (``local_only``: marked in ``kh.yaml`` or in the database) is never described, listed or not:
    the model endpoint is not proven local (plan 128, fail closed).
    """
    wanted = not local_only and audience in groups and content_type in DESCRIBED_TYPES
    if not wanted:
        if "picture_description" not in info:
            return info, False
        return {k: v for k, v in info.items() if k != "picture_description"}, False
    return info, info.get("picture_description") is not None


def config_hash(cfg: ProcessingConfig, info: dict) -> str:
    payload = {"config": asdict(cfg), "converter": info, "quality_gate": GATE}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
