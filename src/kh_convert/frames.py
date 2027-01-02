"""Framed bodies for the stage contract v2, and one bounded gunzip.

A frame is an 8-byte big-endian manifest length, a JSON manifest and the binary
parts in manifest order. The manifest holds the caller's keys plus ``parts``, a
list of ``{name, size, sha256}``. Standard library only: the hub carries a copy
of this file (``knowledge_hub/processing/frames.py``) and a test compares them.
"""

from __future__ import annotations

import hashlib
import json
import math
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MAX_DEPTH = 32
MAX_PARTS = 5
_STEP = 1 << 20
_HEADER = 8


class FrameError(Exception):
    """A malformed frame or stream; ``code`` is one of the closed codes."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


@dataclass(frozen=True)
class Part:
    name: str
    data: bytes


@dataclass(frozen=True)
class FrameLimits:
    manifest_bytes: int
    parts: int
    part_bytes: int | Mapping[str, int]
    body_bytes: int

    def cap(self, name: str) -> int:
        if isinstance(self.part_bytes, Mapping):
            return self.part_bytes.get(name, 0)
        return self.part_bytes


def _depth_ok(raw: bytes) -> bool:
    """Nesting depth of JSON text without recursion; strings are skipped."""
    depth = 0
    in_str = False
    esc = False
    for b in raw:
        if in_str:
            if esc:
                esc = False
            elif b == 0x5C:
                esc = True
            elif b == 0x22:
                in_str = False
        elif b == 0x22:
            in_str = True
        elif b in (0x5B, 0x7B):
            depth += 1
            if depth > MAX_DEPTH:
                return False
        elif b in (0x5D, 0x7D):
            depth -= 1
    return True


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in items:
        if key in out:
            raise FrameError("frame_manifest", "duplicate key")
        out[key] = value
    return out


def _constant(name: str) -> Any:
    raise FrameError("frame_manifest", f"{name} is not allowed")


def _float(text: str) -> float:
    """A JSON number as a float; a literal that overflows to infinity (``1e999``) is refused."""
    value = float(text)
    if not math.isfinite(value):
        raise FrameError("frame_manifest", "number not finite")
    return value


def encode(manifest: dict, parts: list[Part]) -> bytes:
    if "parts" in manifest:
        raise FrameError("frame_manifest", "the key 'parts' is reserved")
    names = [p.name for p in parts]
    if len(set(names)) != len(names) or len(parts) > MAX_PARTS:
        raise FrameError("frame_parts", "repeated name or too many parts")
    described = [
        {"name": p.name, "size": len(p.data), "sha256": hashlib.sha256(p.data).hexdigest()}
        for p in parts
    ]
    try:
        raw = json.dumps(
            {**manifest, "parts": described},
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise FrameError("frame_manifest", str(exc)) from exc
    return b"".join([len(raw).to_bytes(_HEADER, "big"), raw, *(p.data for p in parts)])


def decode(
    body: bytes, limits: FrameLimits, names: frozenset[str]
) -> tuple[dict, dict[str, bytes]]:
    if len(body) > limits.body_bytes:
        raise FrameError("frame_size", "body above the limit")
    if len(body) < _HEADER:
        raise FrameError("frame_length", "no length")
    mlen = int.from_bytes(body[:_HEADER], "big")
    if mlen > limits.manifest_bytes or mlen > len(body) - _HEADER:
        raise FrameError("frame_length", "manifest length")
    raw = bytes(body[_HEADER : _HEADER + mlen])
    if not _depth_ok(raw):
        raise FrameError("frame_manifest", "too deep")
    try:
        manifest = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant, parse_float=_float
        )
    except FrameError:
        raise
    except (ValueError, RecursionError) as exc:  # includes UnicodeDecodeError
        raise FrameError("frame_manifest", "not JSON") from exc
    if not isinstance(manifest, dict):
        raise FrameError("frame_manifest", "not an object")
    described = manifest.pop("parts", None)
    if not isinstance(described, list):
        raise FrameError("frame_parts", "no parts list")
    if len(described) > min(limits.parts, MAX_PARTS):
        raise FrameError("frame_parts", "too many parts")
    seen: set[str] = set()
    entries: list[tuple[str, int, str]] = []
    for item in described:
        if (
            not isinstance(item, dict)
            or set(item) != {"name", "size", "sha256"}
            or not isinstance(item["name"], str)
            or not isinstance(item["sha256"], str)
        ):
            raise FrameError("frame_parts", "bad part entry")
        name = item["name"]
        if name not in names or name in seen:
            raise FrameError("frame_parts", "unknown or repeated part name")
        seen.add(name)
        size = item["size"]
        if isinstance(size, bool) or not isinstance(size, int) or size < 0 or size > limits.cap(name):
            raise FrameError("frame_size", "part size")
        entries.append((name, size, item["sha256"]))
    total = _HEADER + mlen + sum(size for _, size, _ in entries)
    if total > len(body):
        raise FrameError("frame_size", "body shorter than the parts")
    if total < len(body):
        raise FrameError("frame_trailing", "data after the last part")
    view = memoryview(body)
    pos = _HEADER + mlen
    out: dict[str, bytes] = {}
    for name, size, digest in entries:
        data = bytes(view[pos : pos + size])
        pos += size
        if hashlib.sha256(data).hexdigest() != digest.lower():
            raise FrameError("frame_hash", name)
        out[name] = data
    return manifest, out


def gunzip(data: bytes, cap: int) -> bytes:
    """Decompress one gzip member, never producing more than ``cap`` bytes."""
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = bytearray()
    pending = bytes(data)
    try:
        while True:
            chunk = dec.decompress(pending, _STEP)
            out += chunk
            if len(out) > cap:
                raise FrameError("gzip_too_large", "output above the cap")
            pending = dec.unconsumed_tail
            if dec.eof or (not pending and not chunk):
                break
    except zlib.error as exc:
        raise FrameError("gzip_invalid", str(exc)) from exc
    if not dec.eof:
        raise FrameError("gzip_invalid", "truncated stream")
    if dec.unused_data:
        raise FrameError("gzip_invalid", "trailing data")
    return bytes(out)
