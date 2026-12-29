"""Quality check of a converter answer (pure)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from knowledge_hub.processing.integrity import Integrity

PAGED_TYPES = ("application/pdf", "image/png", "image/jpeg", "image/tiff")
FAILURE_CATEGORIES = (
    "password_protected",
    "corrupt",
    "unsupported",
    "too_many_pages",
    "timeout_total",
)


class ConvertResult(Protocol):
    status: str
    errors: Any
    pages: Any
    stats: Any


@dataclass
class Quality:
    state: Literal["passed", "degraded", "failed"]
    reasons: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)


def _get(obj: Any, name: str, default: Any = 0) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _enrichment_metrics(enrichment: Any) -> dict[str, Any]:
    items = _get(enrichment, "items", []) or []
    return {
        "enrichment": {
            "status": _get(enrichment, "status", "none"),
            "described": _get(enrichment, "described"),
            "skipped": _get(enrichment, "skipped"),
            "failed": _get(enrichment, "failed"),
        },
        "described_images": sorted(
            {
                h
                for i in items
                if _get(i, "outcome", "") == "described" and (h := _get(i, "image_sha256", None))
            }
        ),
    }


def enrichment_incomplete(q: Quality, enrichment: Any, earlier_images: list[str]) -> Quality:
    """Hold a passed result whose failed enrichment lost pictures the active rendition had described.

    ``earlier_images`` are the ``described_images`` of the document's active rendition of the same
    original. A ``limited`` result is not held.
    """
    if q.state != "passed" or enrichment is None or _get(enrichment, "status", "") != "failed":
        return q
    now = q.metrics.get("described_images", [])
    if not any(h not in now for h in earlier_images):
        return q
    return Quality("degraded", [*q.reasons, "enrichment_incomplete"], q.metrics)


def _text_recovery(pages: Any, verdict: str) -> dict[str, Any] | None:
    """The record of the OCR recovery of broken pages (plan 142, 3.3); None when no page was replaced."""
    replaced = _get(pages, "ocr_replaced", []) or []
    if not replaced:
        return None
    # OCR drops the whole old layer, so what it misses leaves no unreadable character behind
    incomplete = [
        _get(r, "page")
        for r in replaced
        if _get(r, "chars_before") == 0  # the count before is lost or unknown: nothing shows it was recovered
        or _get(r, "chars_after") == 0
        or _get(r, "chars_after") * 10 < _get(r, "chars_before") * 7
    ]
    return {
        "method": "page_ocr",
        "pages": [_get(r, "page") for r in replaced[:20]],
        "page_count": len(replaced),
        "incomplete_pages": incomplete[:20],
        "outcome": "recovered" if not incomplete and verdict == "ok" else "not_recovered",
    }


def assess(resp: ConvertResult, content_type: str, *, integrity: Integrity) -> Quality:
    pages, stats = resp.pages, resp.stats
    count = _get(pages, "count")
    without = len(_get(pages, "without_text", []) or [])
    ocr = len(_get(pages, "ocr", []) or [])
    chars = _get(stats, "chars")
    metrics: dict[str, Any] = {
        "pages": count,
        "pages_without_text": without,
        "ocr_pages": ocr,
        "chars": chars,
        "tables": _get(stats, "tables"),
        "pictures": _get(stats, "pictures"),
        "seconds": _get(stats, "seconds"),
        "peak_rss_bytes": _get(stats, "peak_rss_bytes"),
        "text_integrity": integrity.metrics,
    }
    recovery = _text_recovery(pages, integrity.verdict)
    if recovery is not None:
        metrics["text_recovery"] = recovery
    replacement = _get(stats, "document_replacement_chars", None)
    private = _get(stats, "document_private_use_chars", None)
    if replacement is not None or private is not None:
        metrics["converter_document_chars"] = {
            "replacement_chars": replacement or 0,
            "private_use_chars": private or 0,
        }
    repair = getattr(resp, "text_repair", None)
    repaired = 0
    if repair is not None:
        repair_pages = _get(repair, "pages", []) or []
        repaired = _get(repair, "symbols") + _get(repair, "hyphens") + _get(repair, "soft_hyphens")
        metrics["text_repair"] = {
            "symbols": _get(repair, "symbols"),
            "hyphens": _get(repair, "hyphens"),
            "soft_hyphens": _get(repair, "soft_hyphens"),
            "skipped": _get(repair, "skipped"),
            "failures": _get(repair, "failures"),
            "pages": list(repair_pages[:20]),
            "page_count": len(repair_pages),
        }
    figures = getattr(resp, "tables", None)
    uncertain = _get(figures, "unclear") if figures is not None else 0
    if figures is not None:
        found = _get(figures, "unclear_pages", []) or []
        names = ("unclear", "marks", "unclear_marks", "skipped", "failures", "not_split")
        metrics["table_structure"] = {
            **{name: _get(figures, name) for name in names},
            "unclear_pages": list(found[:20]),
            "unclear_page_count": len(found),
        }
    enrichment = getattr(resp, "enrichment", None)
    if enrichment is not None:
        metrics.update(_enrichment_metrics(enrichment))
    described = _get(enrichment, "described") if enrichment is not None else 0
    paged = content_type in PAGED_TYPES
    categories = [_get(e, "category", "other") for e in (resp.errors or [])]

    if resp.status == "failure":
        reason = next((c for c in categories if c in FAILURE_CATEGORIES), "converter_error")
        return Quality("failed", [reason], metrics)
    if paged and count == 0:
        return Quality("failed", ["no_pages"], metrics)
    if integrity.verdict == "failed":
        return Quality("failed", ["unreadable_text"], metrics)
    held = integrity.verdict == "held"
    if chars == 0:
        if described > 0:
            ai_only = ["ai_only", *(["some_unreadable_text"] if held else []), "ai_descriptions"]
            return Quality("degraded", ai_only, metrics)
        return Quality("failed", ["empty_text"], metrics)

    reasons: list[str] = []
    if resp.status == "partial_success":
        reasons.append("partial")
        reasons.extend(c for c in dict.fromkeys(categories))
    if paged and count and without / count > 0.2:
        reasons.append("pages_without_text")
    if paged and count and chars / count < 50:
        reasons.append("little_text")
    if _get(stats, "table_errors") > 0:
        reasons.append("table_errors")
    if held:
        reasons.append("some_unreadable_text")
    if recovery is not None and recovery["incomplete_pages"]:
        reasons.append("recovery_incomplete")
    state: Literal["passed", "degraded"] = "degraded" if reasons else "passed"
    if recovery is not None and recovery["outcome"] == "recovered":
        reasons.append("text_recovered")  # a mark for the review page; it does not change the state
    if repaired > 0:
        reasons.append("text_repaired")  # a mark for the review page; it does not change the state
    if uncertain > 0:
        reasons.append("table_unclear")  # a mark, carried by the text too; the state stays
    if described > 0:
        reasons.append("ai_descriptions")  # a mark for the review page; it does not change the state
    return Quality(state, reasons, metrics)
