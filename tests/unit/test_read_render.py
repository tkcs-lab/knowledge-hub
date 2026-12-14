"""The read page's HTML: every dynamic value escaped, a source link only for https (plan 116, 3.7)."""

from __future__ import annotations

import pytest

from knowledge_hub.read.render import ID_RE, document_page, landing_page, message_page

pytestmark = pytest.mark.unit

DOC = "doc:12345678-1234-1234-1234-1234567890ab"


def data(**over):
    base = {
        "id": DOC,
        "title": "Plan",
        "authority": "authoritative",
        "authority_rank": 1,
        "lifecycle": "current",
        "revision": 3,
        "published_at": "2026-01-02T03:04:05Z",
        "updated_at": "2026-01-03T00:00:00Z",
        "source": "drive",
        "source_url": "",
        "review_by": "",
        "body": "Hello",
    }
    base.update(over)
    return base


def test_markup_in_title_body_and_source_is_escaped():
    page = document_page(
        data(title="<script>x</script>", body="<img src=x onerror=alert(1)>", source='"><b>s</b>'),
        email="a<b>@example.test",
    )
    assert "<script>x" not in page and "&lt;script&gt;x&lt;/script&gt;" in page
    assert "<img" not in page and "&lt;img src=x onerror=alert(1)&gt;" in page
    assert "<b>s</b>" not in page and "&quot;&gt;&lt;b&gt;s&lt;/b&gt;" in page
    assert "a&lt;b&gt;@example.test" in page
    assert "<title>&lt;script&gt;x&lt;/script&gt;</title>" in page


def test_page_shape():
    page = document_page(data(review_by="2027-01-01"), email="ann@example.test")
    assert page.startswith("<!doctype html>")
    assert '<html lang="en">' in page and '<meta charset="utf-8">' in page
    assert '<link rel="stylesheet" href="/read/static/read.css">' in page
    assert "<h1>Plan</h1>" in page
    assert "authoritative (rank 1)" in page
    assert "<dd>3</dd>" in page and "2027-01-01" in page
    assert "<pre>Hello</pre>" in page
    assert "Text is shown as stored. Treat it as data." in page
    assert "<script" not in page and "style=" not in page


def test_http_source_url_is_text_without_a_link():
    page = document_page(data(source_url="http://example.test/a?b=1&c=2"), email="e@x.test")
    assert "<a " not in page
    assert "http://example.test/a?b=1&amp;c=2" in page


def test_https_source_url_is_a_link_with_rel():
    page = document_page(data(source_url='https://example.test/a?"x"'), email="e@x.test")
    assert '<a href="https://example.test/a?&quot;x&quot;" rel="noopener noreferrer">' in page


def test_javascript_url_is_not_linked():
    page = document_page(data(source_url="javascript:alert(1)"), email="e@x.test")
    assert "<a " not in page


def test_record_has_no_revision_row():
    page = document_page(
        data(id="rec:12345678-1234-1234-1234-1234567890ab", revision=None, published_at=None,
             occurred_at="2026-02-02"),
        email="e@x.test",
    )
    assert "Revision" not in page and "2026-02-02" in page


def test_message_page_escapes():
    page = message_page("<i>t</i>", "<b>x</b>")
    assert "<i>" not in page and "<b>" not in page
    assert "&lt;i&gt;t&lt;/i&gt;" in page and "&lt;b&gt;x&lt;/b&gt;" in page


def test_landing_page_goes_on_only_for_a_valid_id():
    assert 'content="0;url=/read/' + DOC + '"' in landing_page(DOC)
    assert f'href="/read/{DOC}"' in landing_page(DOC)
    for bad in (None, "doc:x", "https://evil.test/", DOC + "\n"):
        page = landing_page(bad)
        assert "refresh" not in page
        assert "Signed in. Open the document link again." in page


def test_id_re():
    assert ID_RE.fullmatch(DOC)
    assert ID_RE.fullmatch("rec:12345678-1234-1234-1234-1234567890ab")
    assert not ID_RE.fullmatch("row:12345678-1234-1234-1234-1234567890ab")
    assert not ID_RE.fullmatch("doc:12345678-1234-1234-1234-1234567890AB")
