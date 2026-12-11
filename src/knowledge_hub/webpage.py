"""Page head, security headers and CSP of the single-page application (plan 115, 3.12).

Imports nothing from ``knowledge_hub.mcp`` or ``knowledge_hub.web``, so the panel may use it.
"""

from __future__ import annotations

import html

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
