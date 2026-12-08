"""The review page's HTML builder: escaping, shown control characters, diff truncation (plan 109, 3.9)."""

from __future__ import annotations

import pytest

from knowledge_hub.review import render

pytestmark = pytest.mark.unit

REV = {
    "id": "0b7c1f7e-3b1a-4f4e-9c55-6d1f3f0e2a11",
    "number": 2,
    "state": "pending",
    "title": "Spec",
    "authority": "reference",
    "digest": "d" * 64,
    "labels": ["a"],
}


def test_esc_escapes_markup_and_quotes():
    got = render.esc('<script>alert("x")</script> & \'q\'')
    assert got == "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; &#x27;q&#x27;"


@pytest.mark.parametrize(
    ("char", "shown"),
    [
        ("‮", "⟨U+202E⟩"),  # right-to-left override
        ("⁦", "⟨U+2066⟩"),  # left-to-right isolate
        ("​", "⟨U+200B⟩"),  # zero-width space
        ("‍", "⟨U+200D⟩"),  # zero-width joiner
        ("﻿", "⟨U+FEFF⟩"),  # byte order mark
        ("\x00", "⟨U+0000⟩"),
        ("\x1b", "⟨U+001B⟩"),
        ("\r", "⟨U+000D⟩"),
        ("\x85", "⟨U+0085⟩"),
        (" ", "⟨U+2028⟩"),
        ("", "⟨U+E000⟩"),  # private use
    ],
)
def test_control_and_format_characters_are_shown(char, shown):
    assert render.esc(f"a{char}b") == f"a{shown}b"


def test_tab_newline_and_ordinary_text_stay():
    assert render.esc("a\tb\nc é 字") == "a\tb\nc é 字"


def test_diff_marks_added_removed_and_context():
    lines, cut = render.diff_lines("one\ntwo\nthree", "one\n2\nthree")
    assert not cut
    kinds = [k for k, _ in lines]
    assert kinds[0] == "hunk"
    assert ("del", "two") in lines and ("add", "2") in lines and ("ctx", "one") in lines


def test_new_document_is_all_added():
    lines, cut = render.diff_lines("", "a\nb")
    assert [(k, t) for k, t in lines if k != "hunk"] == [("add", "a"), ("add", "b")]
    assert not cut


def test_lines_split_on_newline_only():
    lines, _ = render.diff_lines("", "a b\x0bc")
    assert ("add", "a b\x0bc") in lines
    html = render.diff_html("", "a b")
    assert "a⟨U+2028⟩b" in html


def test_diff_is_truncated_after_the_limit():
    new = "\n".join(f"line {i}" for i in range(5000))
    lines, cut = render.diff_lines("", new)
    assert cut and len(lines) == render.MAX_DIFF_LINES
    html = render.diff_html("", new)
    assert html.count('<span class="add">') == render.MAX_DIFF_LINES - 1  # one line is the hunk header
    assert render.TRUNCATED in html
    small = render.diff_html("", "a\nb")
    assert render.TRUNCATED not in small


def test_diff_html_escapes_body():
    html = render.diff_html("", '<img src=x onerror="alert(1)">\n<!-- c -->‮evil')
    assert "<img" not in html and "<!--" not in html
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in html
    assert "⟨U+202E⟩evil" in html


def test_unchanged_text():
    assert "unchanged" in render.diff_html("same", "same")


def test_detail_page_escapes_everything_and_has_no_script():
    rev = {
        **REV,
        "title": "<b>T</b>",
        "summary": '"><script>x()</script>',
        "source": "drive",
        "source_ref": "a<b",
        "submitted_by_sub": "n8n-token:feed",
    }
    page = render.detail_page(
        "ann@example.test", rev, None, "", "<h1>hi</h1>", authorities=["reference", "unverified"], csrf="c&s"
    )
    assert "<script" not in page.lower()
    assert "<b>T</b>" not in page and "&lt;b&gt;T&lt;/b&gt;" in page
    assert "<h1>hi</h1>" not in page
    assert 'name="csrf" value="c&amp;s"' in page
    assert f'name="digest" value="{"d" * 64}"' in page
    assert f'action="/review/{REV["id"]}/decision"' in page
    assert '<option value="reference" selected>' in page
    assert 'href="/review/static/review.css"' in page


def test_detail_page_without_pending_state_has_no_form():
    page = render.detail_page(
        "ann@example.test", {**REV, "state": "published"}, None, "", "x", authorities=[], csrf="c"
    )
    assert "<form" not in page


def test_metadata_diff_marks_changed_fields():
    base = {"title": "Old", "published_authority": "reference", "labels": ["a"]}
    page = render.detail_page("a@example.test", REV, base, "x", "x", authorities=[], csrf="c")
    assert '<tr class="changed"><th>Title</th><td>Old</td><td>Spec</td></tr>' in page
    assert "<tr><th>Authority</th><td>reference</td><td>reference</td></tr>" in page


def test_list_page_escapes_titles_and_links():
    items = [{**REV, "title": "<i>x</i>", "approver_group": "sales"}]
    page = render.list_page("ann@example.test", ["sales"], items)
    assert "<i>x</i>" not in page and "&lt;i&gt;x&lt;/i&gt;" in page
    assert f'href="/review/{REV["id"]}"' in page
    assert "You approve no group" in render.list_page("a@example.test", [], [])


def test_extracted_markdown_is_escaped():
    rev = {**REV, "content_type": "application/pdf"}
    processing = {"rendition": "r-1", "state": "degraded", "reasons": ["<b>little_text</b>"]}
    page = render.detail_page(
        "ann@example.test", rev, None, "", "# T\n<img src=x onerror=alert(1)>‮", authorities=["reference"],
        csrf="c" * 64, processing=processing,
    )
    assert "<img" not in page and "<b>little" not in page
    assert "&lt;img src=x onerror=alert(1)&gt;⟨U+202E⟩" in page
    assert "&lt;b&gt;little_text&lt;/b&gt;" in page
    assert 'name="rendition" value="r-1"' in page and "Accept degraded extraction" in page
    assert 'value="approve"' not in page
