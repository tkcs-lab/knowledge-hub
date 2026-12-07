"""revisions.text: the rules document content must meet (plan 3.5)."""

from __future__ import annotations

import pytest

from knowledge_hub.propose_render import check_text as reexported
from knowledge_hub.revisions.text import check_text, decode_text

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("text", ["plain", "tab\tand\nnewline", "Ünïcödé — 日本語", "a < b and c > d", ""])
def test_accepts(text):
    assert check_text(text)


@pytest.mark.parametrize(
    "text",
    [
        "nul\x00",
        "bell\x07",
        "carriage\rreturn",
        "left\u202eright",
        "iso\u2066late",
        "end\u2069",
        "\u202a\u202b\u202c\u202d",
        "<!-- hidden -->",
        "<script>x</script>",
        "close</div>",
    ],
)
def test_rejects(text):
    assert not check_text(text)


def test_bidi_boundaries():
    assert check_text("\u2029\u202f\u2065\u206a")  # just outside both ranges
    assert not check_text("\u2066") and not check_text("\u2069")


def test_decode_text_is_utf8_only():
    assert decode_text("héllo".encode()) == "héllo"
    assert decode_text(b"\xff\xfe") is None
    assert decode_text("héllo".encode("latin-1")) is None
    assert decode_text(b"a\x00b") is None


def test_propose_render_keeps_the_name():
    assert reexported is check_text
