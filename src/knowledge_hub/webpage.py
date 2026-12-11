"""Page head, security headers and CSP of the single-page application (plan 115, 3.12).

Imports nothing from ``knowledge_hub.mcp`` or ``knowledge_hub.web``, so the panel may use it.
"""

from __future__ import annotations

import html
import os
from pathlib import Path

from starlette.responses import FileResponse, JSONResponse, Response

IMMUTABLE = "public, max-age=31536000, immutable"
TITLE_TAG = "<title>Knowledge Hub</title>"
FAVICON_TAG = '<link rel="icon" href="/favicon.ico">'
NONCE_TAG = '<meta name="kh-style-nonce" content="">'


def page_csp(nonce: str) -> str:
    return (
        "default-src 'none'; script-src 'self'; "
        f"style-src 'self' 'nonce-{nonce}'; "
        "img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; worker-src 'self' blob:; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
        "require-trusted-types-for 'script'; trusted-types pdfjs default"
    )


def page_headers(nonce: str) -> dict[str, str]:
    return {
        "Content-Security-Policy": page_csp(nonce),
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        "Cache-Control": "no-store",
    }


def _replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"page head changed: {old}")
    return text.replace(old, new)


def render_page(html_text: str, title: str, favicon_url: str | None, nonce: str) -> str:
    # check all three first so a missing string always raises
    for tag in (TITLE_TAG, FAVICON_TAG, NONCE_TAG):
        if html_text.count(tag) != 1:
            raise ValueError(f"page head changed: {tag}")
    out = _replace_once(html_text, TITLE_TAG, f"<title>{html.escape(title)}</title>")
    if favicon_url is not None:
        out = _replace_once(out, FAVICON_TAG, f'<link rel="icon" href="{html.escape(favicon_url)}">')
    return _replace_once(out, NONCE_TAG, f'<meta name="kh-style-nonce" content="{html.escape(nonce)}">')


def dist_file(directory: Path, rel: str) -> Path | None:
    """A regular file below ``directory`` (realpath guard), or None."""
    if "\x00" in rel:
        return None
    base = os.path.realpath(directory)
    full = os.path.realpath(os.path.join(base, rel))
    if os.path.commonpath([base, full]) != base or not os.path.isfile(full):
        return None
    return Path(full)


def asset_response(directory: Path, rel: str) -> Response:
    found = dist_file(directory / "assets", rel)
    if found is None:
        return JSONResponse({"error": "not_found", "detail": ""}, status_code=404)
    return FileResponse(found, headers={"Cache-Control": IMMUTABLE, "X-Content-Type-Options": "nosniff"})
