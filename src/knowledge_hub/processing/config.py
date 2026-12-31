"""Processing configuration and the hash that identifies a rendition's configuration."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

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


@dataclass(frozen=True)
class EnhancementConfig:
    """The ``KH_`` settings of the enhancement lane (plan 163, 3.8, 3.14)."""

    url: str | None
    token_file: Path | None
    route_file: Path | None
    max_queued: int
    max_attempts: int

    @classmethod
    def from_settings(cls, settings: Any) -> EnhancementConfig:
        url, token_file = settings.converter_enhance_url, settings.converter_enhance_token_file
        if bool(url) != (token_file is not None):
            raise ValueError("KH_CONVERTER_ENHANCE_URL and KH_CONVERTER_ENHANCE_TOKEN_FILE are set together")
        return cls(
            url=url or None,
            token_file=token_file,
            route_file=settings.enhancement_route_file,
            max_queued=settings.enhancement_max_queued,
            max_attempts=settings.enhancement_max_attempts,
        )


@dataclass(frozen=True)
class RetentionConfig:
    keep_builds: int
    keep_days: int

    @classmethod
    def from_settings(cls, settings: Any) -> RetentionConfig:
        return cls(settings.processing_keep_builds, settings.processing_keep_days)


class RouteError(ValueError):
    """The route file is missing or wrong: every condition of the confidential boundary counts as unmet."""


class RouteConditions(BaseModel):
    """The conditions of plan 3.10 that reach the hub in ``KH_ENHANCEMENT_ROUTE_FILE``.

    Every key is required and none may be added; a missing file or key means refused.
    """

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    confidential: bool
    endpoint: str
    model: str
    confidential_endpoints: list[str]
    router: str
    router_local_only: bool
    upstream: str | None
    tls_pinned_ca: bool
    same_host: bool
    key: bool
    groups: list[str]

    @classmethod
    def load(cls, path: Path | str | None) -> RouteConditions:
        if path is None or str(path) == "":
            raise RouteError("route: KH_ENHANCEMENT_ROUTE_FILE is not set")
        try:
            data = json.loads(Path(path).read_text())
        except OSError as exc:
            raise RouteError(f"route: cannot read {path}: {exc.strerror}") from exc
        except ValueError as exc:
            raise RouteError(f"route: {path} is not valid JSON") from exc
        if not isinstance(data, dict):
            raise RouteError("route: the top level must be a mapping")
        try:
            route = cls.model_validate(data)
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first["loc"])
            raise RouteError(f"route: {where}: {first['msg']}") from exc
        if route.router not in ("none", "bifrost"):
            raise RouteError("route: router must be none or bifrost")
        return route

    @property
    def route_hash(self) -> str:
        """Hash of endpoint, model and router, stored with the conformance probe (3.10)."""
        raw = json.dumps([self.endpoint, self.model, self.router], separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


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
