import asyncio
import hashlib

import pytest

from knowledge_hub.branding import branding_response
from knowledge_hub.config import parse_config

pytestmark = pytest.mark.unit

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'


def _cfg(**branding):
    return parse_config({"ui": {"branding": branding}})


def get(name, cfg, directory):
    return asyncio.run(branding_response(name, cfg, directory))


def test_listed_png_is_served(tmp_path):
    (tmp_path / "i.png").write_bytes(PNG)
    r = get("i.png", _cfg(icon="i.png"), tmp_path)
    assert r.status_code == 200 and r.body == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "public, max-age=300"
    assert hashlib.sha256(PNG).hexdigest() in r.headers["etag"]
    assert "content-security-policy" not in r.headers


def test_unlisted_branding_file(tmp_path):
    (tmp_path / "secret.png").write_bytes(PNG)
    (tmp_path / "i.png").write_bytes(PNG)
    cfg = _cfg(icon="i.png")
    for name in ("secret.png", "../i.png", "i.png/", "I.PNG", ""):
        r = get(name, cfg, tmp_path)
        assert r.status_code == 404 and r.body == b""


def test_listed_but_missing(tmp_path):
    assert get("i.png", _cfg(icon="i.png"), tmp_path).status_code == 404
    assert get("i.png", _cfg(icon="i.png"), tmp_path / "nodir").status_code == 404


def test_symlink_outside_directory(tmp_path):
    outside = tmp_path / "outside.png"
    outside.write_bytes(PNG)
    d = tmp_path / "b"
    d.mkdir()
    (d / "i.png").symlink_to(outside)
    r = get("i.png", _cfg(icon="i.png"), d)
    assert r.status_code == 404 and r.body == b""


def test_symlink_inside_directory_ok(tmp_path):
    (tmp_path / "real.png").write_bytes(PNG)
    (tmp_path / "i.png").symlink_to(tmp_path / "real.png")
    assert get("i.png", _cfg(icon="i.png"), tmp_path).status_code == 200


def test_directory_is_not_a_file(tmp_path):
    (tmp_path / "i.png").mkdir()
    assert get("i.png", _cfg(icon="i.png"), tmp_path).status_code == 404


def test_size_limit(tmp_path):
    (tmp_path / "ok.png").write_bytes(PNG + b"0" * (512 * 1024 - len(PNG)))
    (tmp_path / "big.png").write_bytes(PNG + b"0" * (512 * 1024 - len(PNG) + 1))
    assert get("ok.png", _cfg(icon="ok.png"), tmp_path).status_code == 200
    assert get("big.png", _cfg(icon="big.png"), tmp_path).status_code == 404


@pytest.mark.parametrize(
    ("name", "content"),
    [("a.png", b"<svg"), ("a.svg", PNG), ("a.ico", PNG), ("a.woff2", b"wOFF1234"), ("a.png", b"")],
)
def test_wrong_magic_bytes(tmp_path, name, content):
    (tmp_path / name).write_bytes(content)
    assert get(name, _cfg(logo=name), tmp_path).status_code == 404


@pytest.mark.parametrize(
    ("name", "content", "ctype"),
    [
        ("a.ico", b"\x00\x00\x01\x00rest", "image/x-icon"),
        ("a.woff2", b"wOF2rest", "font/woff2"),
        ("a.svg", b'<?xml version="1.0"?><svg/>', "image/svg+xml"),
    ],
)
def test_other_types(tmp_path, name, content, ctype):
    (tmp_path / name).write_bytes(content)
    r = get(name, _cfg(logo=name), tmp_path)
    assert r.status_code == 200 and r.headers["content-type"] == ctype


def test_svg_headers(tmp_path):
    (tmp_path / "l.svg").write_bytes(SVG)
    r = get("l.svg", _cfg(logo="l.svg"), tmp_path)
    assert r.headers["content-security-policy"] == "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    assert r.headers["x-content-type-options"] == "nosniff"


def test_etag_changes_with_content(tmp_path):
    f = tmp_path / "i.png"
    cfg = _cfg(icon="i.png")
    f.write_bytes(PNG)
    first = get("i.png", cfg, tmp_path).headers["etag"]
    f.write_bytes(PNG + b"1")
    assert get("i.png", cfg, tmp_path).headers["etag"] != first
