import pytest

from knowledge_hub.webpage import page_csp, page_headers, render_page

pytestmark = pytest.mark.unit

HEAD = (
    '<!doctype html><html><head><title>Knowledge Hub</title><link rel="icon" href="/favicon.ico">'
    '<meta name="kh-style-nonce" content=""></head><body></body></html>'
)


def test_title_escaped_and_nonce_set():
    out = render_page(HEAD, "<b>A&B</b>", "/branding/f.ico", "N0nce")
    assert "<title>&lt;b&gt;A&amp;B&lt;/b&gt;</title>" in out
    assert '<meta name="kh-style-nonce" content="N0nce">' in out
    assert '<link rel="icon" href="/branding/f.ico">' in out


def test_favicon_unchanged_when_none():
    assert '<link rel="icon" href="/favicon.ico">' in render_page(HEAD, "T", None, "n")


@pytest.mark.parametrize(
    "missing",
    [
        "<title>Knowledge Hub</title>",
        '<link rel="icon" href="/favicon.ico">',
        '<meta name="kh-style-nonce" content="">',
    ],
)
def test_missing_or_doubled_head_string_raises(missing):
    with pytest.raises(ValueError, match="page head changed"):
        render_page(HEAD.replace(missing, ""), "T", None, "n")
    with pytest.raises(ValueError, match="page head changed"):
        render_page(HEAD + missing, "T", None, "n")


def test_csp_has_nonce_and_no_unsafe():
    csp = page_csp("abc")
    assert "style-src 'self' 'nonce-abc'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert "trusted-types pdfjs default" in csp


def test_headers():
    h = page_headers("abc")
    assert h["Content-Security-Policy"] == page_csp("abc")
    assert h["X-Frame-Options"] == "DENY" and h["Cache-Control"] == "no-store"
    assert h["Referrer-Policy"] == "no-referrer" and h["X-Content-Type-Options"] == "nosniff"
