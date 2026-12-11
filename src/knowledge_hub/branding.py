"""Branding answer and branding files (plan 115, 3.5)."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path
from typing import Any

from starlette.responses import Response

from knowledge_hub.config import BRANDING_FILE_RE, KhConfig

MAX_BRANDING_BYTES = 512 * 1024
_TYPES = {
    "svg": "image/svg+xml",
    "png": "image/png",
    "ico": "image/x-icon",
    "woff2": "font/woff2",
}
_MAGIC: dict[str, tuple[bytes, ...]] = {
    "svg": (b"<svg", b"<?xml"),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "ico": (b"\x00\x00\x01\x00",),
    "woff2": (b"wOF2",),
}
SVG_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'"


def _listed(cfg: KhConfig) -> set[str]:
    b = cfg.ui.branding
    return {n for n in (b.logo, b.icon, b.favicon, b.font_file) if n}


def _url(name: str) -> str | None:
    return f"/branding/{name}" if name else None


def ui_config_answer(cfg: KhConfig) -> dict[str, Any]:
    b = cfg.ui.branding
    return {
        "name": b.name,
        "short_name": b.effective_short_name,
        "primary_color": b.primary_color,
        "secondary_color": b.secondary_color,
        "default_theme": b.default_theme,
        "welcome_title": b.welcome_title,
        "welcome_text": b.welcome_text,
        "logo_url": _url(b.logo),
        "icon_url": _url(b.icon),
        "favicon_url": _url(b.favicon),
        "font_family": b.font_family or None,
        "font_url": _url(b.font_file) if b.font_family else None,
        "facets": [{"prefix": f.prefix, "title": f.title} for f in cfg.ui.facets],
    }


def _not_found() -> Response:
    return Response(status_code=404)


def _read(name: str, directory: Path) -> bytes | None:
    root = os.path.realpath(directory)
    path = os.path.realpath(os.path.join(root, name))
    if os.path.commonpath([root, path]) != root or path == root:
        return None
    try:
        # O_NOFOLLOW is moot after realpath; it only guards a swap between the two calls
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_BRANDING_BYTES:
            return None
        with os.fdopen(fd, "rb", closefd=False) as fh:
            data = fh.read(MAX_BRANDING_BYTES + 1)
    finally:
        os.close(fd)
    return None if len(data) > MAX_BRANDING_BYTES else data


async def branding_response(name: str, cfg: KhConfig, directory: Path) -> Response:
    if not BRANDING_FILE_RE.fullmatch(name) or name not in _listed(cfg):
        return _not_found()
    data = _read(name, directory)
    if data is None:
        return _not_found()
    ext = name.rsplit(".", 1)[1]
    head = data[:64].lstrip() if ext == "svg" else data
    if not any(head.startswith(m) for m in _MAGIC[ext]):
        return _not_found()
    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "public, max-age=300",
        "ETag": f'"{hashlib.sha256(data).hexdigest()}"',
    }
    if ext == "svg":
        headers["Content-Security-Policy"] = SVG_CSP
    return Response(data, media_type=_TYPES[ext], headers=headers)
