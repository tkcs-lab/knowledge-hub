"""``kh bench-processing DIR --out FILE``: convert a folder once, record timings and never content (plan 111).

Every file under ``DIR`` with a processed extension goes through the converter once; ``.md`` and ``.txt``
files only through ``chunk_markdown``, for comparison. The output is JSON lines plus a last summary line.
It holds numbers, states and reason codes only: a file is named by the first 12 hex characters of an
HMAC-SHA256 of its relative path under a random key of the run that is never written, so a guessed name
cannot be confirmed, and no text, title, path or converter message is written.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import math
import secrets
from pathlib import Path
from typing import Any

from knowledge_hub.deps import make_converter_client
from knowledge_hub.indexer.chunker import chunk_markdown
from knowledge_hub.processing.client import (
    ConverterBadEncoding,
    ConverterClient,
    ConverterRejected,
    ConverterTimeout,
    ConverterUnavailable,
)
from knowledge_hub.processing.config import ProcessingConfig
from knowledge_hub.processing.integrity import measure
from knowledge_hub.processing.normalize import normalize_response
from knowledge_hub.processing.quality import PAGED_TYPES, assess
from knowledge_hub.settings import Settings, load_settings

PROCESSED_EXTENSIONS = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".html": "text/html",
    ".htm": "text/html",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}
NATIVE_EXTENSIONS = {".md": "text/markdown", ".txt": "text/plain"}
CHUNKER_VERSION = "bench"
SCANNED = ":scanned"
STATES = ("passed", "degraded", "failed")


def file_id(relative: str, key: bytes) -> str:
    """The name a file goes by in the output: 12 hex characters of the HMAC-SHA256 of its relative path
    under the run's ``key``, which is never written out (an unsalted hash of a guessable name such as
    ``manual.pdf`` could be confirmed by a dictionary)."""
    return hmac.new(key, relative.encode(), hashlib.sha256).hexdigest()[:12]


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile of a non-empty list."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def _files(directory: Path) -> list[Path]:
    known = PROCESSED_EXTENSIONS | NATIVE_EXTENSIONS
    found = [
        p for p in directory.rglob("*") if p.is_file() and not p.is_symlink() and p.suffix.lower() in known
    ]
    return sorted(found, key=lambda p: p.relative_to(directory).as_posix())


def _native(data: bytes) -> dict[str, Any]:
    chunks = chunk_markdown(data.decode("utf-8", errors="replace"), CHUNKER_VERSION)
    sizes = [len(c.text) for c in chunks]
    return {
        "chars": sum(sizes),
        "chunks": len(chunks),
        "chunk_chars_min": min(sizes, default=0),
        "chunk_chars_max": max(sizes, default=0),
        "chunk_chars_mean": round(sum(sizes) / len(sizes)) if sizes else 0,
        "state": "native",
        "reasons": [],
    }


async def _processed(
    client: ConverterClient, cfg: ProcessingConfig, data: bytes, content_type: str
) -> dict[str, Any]:
    try:
        resp = await client.convert(data, content_type, cfg)
    except ConverterTimeout:
        return {"state": "failed", "reasons": ["timeout_total"]}
    except ConverterBadEncoding:
        return {"state": "failed", "reasons": ["invalid_encoding"]}
    except ConverterRejected:
        return {"state": "failed", "reasons": ["converter_rejected"]}
    except ConverterUnavailable:
        return {"state": "failed", "reasons": ["converter_unavailable"]}
    markdown, chunks = normalize_response(resp)
    quality = assess(resp, content_type, integrity=measure(markdown, chunks))
    m = quality.metrics
    ocr = len(resp.pages.ocr)
    keys = ("text_integrity", "text_repair", "table_structure", "converter_document_chars")
    figures = {k: m[k] for k in keys if k in m}
    return {
        "pages": m["pages"],
        "chars": m["chars"],
        "tables": m["tables"],
        "chunks": len(resp.chunks),
        "ocr_pages": ocr,
        "scanned": content_type in PAGED_TYPES and m["pages"] > 0 and ocr / m["pages"] > 0.5,
        "seconds": m["seconds"],
        "peak_rss_bytes": m["peak_rss_bytes"],
        "state": quality.state,
        "reasons": quality.reasons,
        **figures,
    }


def summarize(records: list[dict[str, Any]], versions: dict[str, Any]) -> dict[str, Any]:
    per_page: dict[str, list[float]] = {}
    states = {s: 0 for s in STATES}
    native = 0
    for r in records:
        if r["state"] == "native":
            native += 1
            continue
        states[r["state"]] += 1
        if r.get("pages"):
            key = r["type"] + (SCANNED if r.get("scanned") else "")
            per_page.setdefault(key, []).append(r["seconds"] / r["pages"])
    return {
        "summary": True,
        "files": len(records),
        "native": native,
        "states": states,
        "seconds_per_page": {
            t: {"p50": round(percentile(v, 50), 3), "p95": round(percentile(v, 95), 3), "n": len(v)}
            for t, v in sorted(per_page.items())
        },
        "peak_rss_bytes_max": max((r.get("peak_rss_bytes", 0) for r in records), default=0),
        "versions": versions,
    }


async def bench(
    directory: Path, client: ConverterClient, cfg: ProcessingConfig
) -> list[dict[str, Any]]:
    """The per-file records followed by the summary line."""
    versions = (await client.info()).model_dump()
    key = secrets.token_bytes(32)
    records: list[dict[str, Any]] = []
    for path in _files(directory):
        ext = path.suffix.lower()
        content_type = PROCESSED_EXTENSIONS.get(ext) or NATIVE_EXTENSIONS[ext]
        name = file_id(path.relative_to(directory).as_posix(), key)
        head: dict[str, Any] = {"file": name, "type": content_type}
        try:
            data = path.read_bytes()
        except OSError:
            records.append({**head, "size": 0, "state": "failed", "reasons": ["unreadable"]})
            continue
        head["size"] = len(data)
        if ext in NATIVE_EXTENSIONS:
            body = _native(data)
        else:
            body = await _processed(client, cfg, data, content_type)
        records.append({**head, **body, "versions": versions})
    return [*records, summarize(records, versions)]


async def _run(args: argparse.Namespace) -> int:
    try:
        settings: Settings = load_settings()
        client = make_converter_client(settings)
    except ValueError as exc:
        print(f"bench-processing: {exc}")
        return 2
    if client is None:
        print("bench-processing: KH_CONVERTER_URL is not set")
        return 2
    if not args.dir.is_dir():
        print("bench-processing: DIR is not a directory")
        return 2
    try:
        lines = await bench(args.dir, client, ProcessingConfig.from_settings(settings))
        args.out.write_text("".join(json.dumps(line, sort_keys=True) + "\n" for line in lines))
    except (ConverterUnavailable, ConverterRejected, ConverterTimeout) as exc:
        print(f"bench-processing: converter: {' '.join(str(exc).split())}")
        return 2
    except OSError as exc:
        print(f"bench-processing: {exc.strerror}")
        return 2
    print(json.dumps(lines[-1], sort_keys=True))
    return 0


def _bench(args: argparse.Namespace) -> int:
    return asyncio.run(_run(args))


def register(sub: Any) -> None:
    parser = sub.add_parser("bench-processing", help="convert a folder once and write timings and states")
    parser.add_argument("dir", type=Path, help="folder with the documents (read only)")
    parser.add_argument("--out", type=Path, required=True, help="JSON lines file to write")
    parser.set_defaults(func=_bench)
