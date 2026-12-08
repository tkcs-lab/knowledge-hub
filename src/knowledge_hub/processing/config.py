"""Processing configuration and the hash that identifies a rendition's configuration."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any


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


def config_hash(cfg: ProcessingConfig, info: dict) -> str:
    payload = {"config": asdict(cfg), "converter": info}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
