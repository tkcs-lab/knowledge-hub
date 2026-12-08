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
