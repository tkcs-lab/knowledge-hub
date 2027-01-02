import gzip
import hashlib
import json
import tracemalloc
import zlib
from pathlib import Path

import pytest

from kh_convert import frames
from kh_convert.frames import FrameError, FrameLimits, Part, decode, encode, gunzip

pytestmark = pytest.mark.unit

LIM = FrameLimits(manifest_bytes=1024, parts=5, part_bytes=1000, body_bytes=10_000)
NAMES = frozenset({"a", "b"})


def raw_frame(manifest: dict, blobs: bytes, mlen: int | None = None) -> bytes:
    raw = json.dumps(manifest).encode()
    return (len(raw) if mlen is None else mlen).to_bytes(8, "big") + raw + blobs


def entry(name: str, data: bytes) -> dict:
    return {"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def code_of(body: bytes, limits: FrameLimits = LIM) -> str:
    with pytest.raises(FrameError) as info:
        decode(body, limits, NAMES)
    return info.value.code


def test_round_trip() -> None:
    body = encode({"k": 1}, [Part("a", b"xx"), Part("b", b"")])
    manifest, parts = decode(body, LIM, NAMES)
    assert manifest == {"k": 1}
    assert parts == {"a": b"xx", "b": b""}


def test_length_2_63() -> None:
    assert code_of((2**63).to_bytes(8, "big") + b"{}") == "frame_length"
    assert code_of(b"abc") == "frame_length"


def test_duplicate_part() -> None:
    body = raw_frame({"parts": [entry("a", b"x"), entry("a", b"x")]}, b"xx")
    assert code_of(body) == "frame_parts"


def test_unknown_part_name() -> None:
    assert code_of(raw_frame({"parts": [entry("z", b"x")]}, b"x")) == "frame_parts"


def test_size_above_cap_before_slice() -> None:
    body = raw_frame({"parts": [{"name": "a", "size": 2**63, "sha256": "0" * 64}]}, b"")
    assert code_of(body) == "frame_size"


def test_short_body() -> None:
    assert code_of(raw_frame({"parts": [entry("a", b"xxxx")]}, b"xx")) == "frame_size"


def test_trailing_bytes() -> None:
    assert code_of(raw_frame({"parts": [entry("a", b"xx")]}, b"xxZ")) == "frame_trailing"


def test_wrong_hash() -> None:
    assert code_of(raw_frame({"parts": [entry("a", b"xx")]}, b"xy")) == "frame_hash"


def test_deep_json() -> None:
    raw = b"[" * 1000 + b"]" * 1000
    wide = FrameLimits(manifest_bytes=4096, parts=5, part_bytes=1000, body_bytes=10_000)
    assert code_of(len(raw).to_bytes(8, "big") + raw, wide) == "frame_manifest"


def test_duplicate_key_and_nan() -> None:
    for raw in (b'{"parts":[],"k":1,"k":2}', b'{"parts":[],"k":NaN}', b"[]", b"\xff"):
        assert code_of(len(raw).to_bytes(8, "big") + raw) == "frame_manifest"


@pytest.mark.parametrize("number", [b"1e999", b"-1e999", b"1.5e400"])
def test_a_number_that_parses_to_a_non_finite_float_is_refused(number: bytes) -> None:
    raw = b'{"parts":[],"k":' + number + b"}"
    assert code_of(len(raw).to_bytes(8, "big") + raw) == "frame_manifest"
    nested = b'{"parts":[],"k":{"m":[' + number + b"]}}"
    assert code_of(len(nested).to_bytes(8, "big") + nested) == "frame_manifest"


def test_a_large_finite_number_is_kept() -> None:
    raw = b'{"parts":[],"k":1e308}'
    manifest, _ = decode(len(raw).to_bytes(8, "big") + raw, LIM, NAMES)
    assert manifest == {"k": 1e308}


def test_manifest_limit_and_body_limit() -> None:
    assert code_of(raw_frame({"parts": [], "pad": "x" * 2000}, b"")) == "frame_length"
    assert code_of(b"\0" * 10_001) == "frame_size"


def test_gunzip_ok_and_errors() -> None:
    assert gunzip(gzip.compress(b"hello"), 10) == b"hello"
    good = gzip.compress(b"hello" * 100)
    with pytest.raises(FrameError) as info:
        gunzip(good, 10)
    assert info.value.code == "gzip_too_large"
    for bad in (good[:-6], good + b"x", b"not gzip", gzip.compress(b"a") * 2):
        with pytest.raises(FrameError) as info:
            gunzip(bad, 1000)
        assert info.value.code == "gzip_invalid"


def test_gzip_bomb_stays_small() -> None:
    comp = zlib.compressobj(1, zlib.DEFLATED, 31)
    zeros = bytes(1 << 20)
    bomb = b"".join(comp.compress(zeros) for _ in range(1024)) + comp.flush()
    tracemalloc.start()
    try:
        with pytest.raises(FrameError) as info:
            gunzip(bomb, 64 << 20)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert info.value.code == "gzip_too_large"
    assert peak < 200 << 20


def test_copies_are_equal() -> None:
    root = Path(frames.__file__).resolve().parents[1]
    pairs = [
        ("kh_convert/frames.py", "knowledge_hub/processing/frames.py"),
        ("knowledge_hub/processing/normalize.py", "kh_convert/normalize.py"),
    ]
    for a, b in pairs:
        assert (root / a).read_bytes() == (root / b).read_bytes()
