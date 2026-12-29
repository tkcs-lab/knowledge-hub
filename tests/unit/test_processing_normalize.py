import pytest

from knowledge_hub.processing.normalize import normalize_extracted as n

pytestmark = pytest.mark.unit


def test_control_characters_removed_but_tab_newline_kept():
    assert n("a\x00b\x07c\td\ne\x1f") == "abc\td\ne"


def test_bidi_controls_removed():
    assert n("a‪b‮c⁦d⁩e") == "abcde"


def test_image_marker_and_comments():
    assert n("x <!-- image --> y") == "x [image] y"
    assert n("a<!-- hidden\nnote -->b") == "ab"
    assert n("<!-- image --><!-- other -->") == "[image]"


def test_plain_text_unchanged():
    assert n("Árvíztűrő — tükörfúrógép") == "Árvíztűrő — tükörfúrógép"


def test_zero_width_characters_removed():
    assert n("pass​word ‌x‍y‎‏z") == "password xyz"


def test_html_tags_removed():
    from knowledge_hub.revisions.text import check_text

    assert n('a<script src="x">alert(1)</script>b') == "aalert(1)b"
    assert n("<b>bold</b> <img src=x onerror=y> and <a href") == "bold  and a href"
    assert n("1 < 2 and 3 <= 4, a<>b") == "1 < 2 and 3 <= 4, a<>b"  # not tags: kept
    assert check_text(n("x <div>y</div> <!-- image --> <p"))


def test_normalize_response_normalizes_markdown_and_every_chunk_text():
    from types import SimpleNamespace as NS

    from knowledge_hub.processing.normalize import normalize_response

    chunk = NS(text="a\x00b <b>c</b>", embed_text="H\n<!-- image -->", headings=["x\u200by"],
               page_from=1, page_to=2, table="#/tables/0", boxes=[(1, 2.0, 3.0, 4.0, 5.0)], ai=False,
               table_uncertain=None)
    ai = NS(text="t", embed_text="e", headings=[], page_from=None, page_to=None, table=None, boxes=[],
            ai=True, table_uncertain=None)
    resp = NS(markdown="# T\x07itle <i>x</i>\n", chunks=[chunk, ai])
    markdown, chunks = normalize_response(resp)
    assert markdown == "# Title x\n"
    assert chunks[0] == {
        "text": "ab c", "embed_text": "H\n[image]", "headings": ["xy"], "page_from": 1, "page_to": 2,
        "table": "#/tables/0", "boxes": [[1, 2.0, 3.0, 4.0, 5.0]],
    }
    assert chunks[1]["ai"] is True and "ai" not in chunks[0]


def test_normalize_keeps_replacement_characters():
    assert n("a\ufffdb\ue000") == "a\ufffdb\ue000"
