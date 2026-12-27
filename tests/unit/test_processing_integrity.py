"""The check for unreadable text (plan 142, 3.1): every limit at and just below its value."""

from __future__ import annotations

import time

import pytest

from knowledge_hub.processing.integrity import GATE, measure

pytestmark = pytest.mark.unit

BAD = "\ufffd"


def line(bad: int, good: int, mark: str = BAD) -> str:
    """One line of single-character words: ``good`` clean ones, then ``bad`` marks, each word apart so
    that none is inside a word and none is a bullet."""
    return " ".join(["a"] * good + [mark] * bad)


def chunk(text="", *, page=None, table=None, embed=None, headings=None, ai=False) -> dict:
    c = {
        "text": text,
        "embed_text": text if embed is None else embed,
        "headings": headings or [],
        "page_from": page,
        "page_to": page,
        "table": table,
        "boxes": [],
    }
    if ai:
        c["ai"] = True
    return c


CLEAN = line(0, 20000)  # a large clean text, so that a small damage does not count for the document


def verdict_md(bad: int, good: int) -> str:
    """The Markdown is a clean block and a damaged one, so that only the block and document scopes apply."""
    return measure(CLEAN + "\n\n" + line(bad, good), []).verdict


def verdict_doc(bad: int, good: int) -> str:
    return measure(line(bad, good), []).verdict


def pages(page: int, text: str, clean_pages: int = 40) -> list[dict]:
    """Chunks of ``clean_pages`` clean pages and one page with ``text``."""
    clean = line(0, 400)
    return [chunk(clean, page=n) for n in range(1, clean_pages + 1) if n != page] + [chunk(text, page=page)]


def test_gate_is_one():
    assert GATE == 1


def test_empty_text():
    got = measure("", [])
    assert got.verdict == "ok"
    assert got.metrics == {
        "gate": 1, "replacement_chars": 0, "private_use_chars": 0, "share": 0.0,
        "affected_chunks": 0, "affected_page_count": 0, "affected_pages": [],
        "by_text": {
            k: {"replacement_chars": 0, "private_use_chars": 0} for k in ("markdown", "chunks", "embedded")
        },
        "limits_reached": {"document": 0, "page": 0, "table": 0, "block": 0, "heading": 0},
        "unreadable_page_count": 0, "unreadable_pages": [],
    }
    assert measure("", [chunk("")]).verdict == "ok"


def test_mostly_unreadable_document_fails_with_its_share():
    text = line(0, 652) + " " + " ".join([BAD] * 1013)
    assert text.count(BAD) == 1013
    md = "\n\n".join([text] * 5)  # 5065 marks among 5 * 1665 characters
    chunks = [chunk(text, page=n) for n in range(1, 6)]
    # the share of 5065 among 8325 non-whitespace characters
    exact = ("\n\n".join(["\ufffd" * 1013 + "a" * 652] * 5), chunks)
    got = measure(*exact)
    assert got.verdict == "failed"
    assert got.metrics["replacement_chars"] == 5065
    assert got.metrics["share"] == 0.6084
    assert got.metrics["private_use_chars"] == 0
    assert got.metrics["affected_pages"] == [1, 2, 3, 4, 5]
    assert measure(md, []).verdict == "failed"


def test_clean_text_is_ok():
    got = measure(CLEAN, [chunk(line(0, 300), page=1)])
    assert got.verdict == "ok"
    assert got.metrics["share"] == 0.0


# --- document scope: the Markdown ---

def test_document_failed_at_20_and_5_percent():
    assert verdict_doc(20, 380) == "failed"  # 5.00%
    assert verdict_doc(20, 381) == "held"  # 4.99%
    assert verdict_doc(19, 361) == "held"  # 5.00% but 19 characters


def test_document_held_at_50():
    assert verdict_md(50, 99950) == "held"  # 0.05%: the count alone
    assert verdict_md(49, 99951) == "ok"


def test_document_held_at_5_and_1_percent():
    assert verdict_doc(5, 495) == "held"  # 1.00%
    assert verdict_doc(5, 496) == "ok"  # 0.998%
    assert verdict_doc(4, 396) == "ok"  # 1.00% but 4 characters


def test_document_held_at_10_inside_words():
    word = "ab" + BAD + "cd"
    ok = " ".join([word] * 9 + ["a"] * 5000)
    held = " ".join([word] * 10 + ["a"] * 5000)
    assert measure(ok, []).verdict == "ok"
    assert measure(held, []).verdict == "held"


def test_45_replacement_characters_inside_words_of_5000_are_held():
    words = [f"ab{BAD}cd"] * 45 + ["aaaaa"] * ((5000 - 45 * 5) // 5)
    text = " ".join(words)
    assert sum(map(len, text.split())) == 5000
    got = measure(text, [])
    assert got.verdict == "held"
    assert got.metrics["share"] == 0.009


# --- page scope ---

def test_page_failed_at_20_and_10_percent():
    assert measure("", pages(7, line(20, 180))).verdict == "failed"
    assert measure("", pages(7, line(20, 181))).verdict == "held"  # 9.95%
    assert measure("", pages(7, line(19, 171))).verdict == "held"  # 10% of 190


def test_page_held_at_5_and_1_percent_and_10_inside():
    assert measure("", pages(3, line(5, 495))).verdict == "held"
    assert measure("", pages(3, line(5, 496))).verdict == "ok"
    word = "ab" + BAD + "cd"
    assert measure("", pages(3, " ".join([word] * 10 + ["a"] * 5000))).verdict == "held"
    assert measure("", pages(3, " ".join([word] * 9 + ["a"] * 5000))).verdict == "ok"


def test_damage_on_one_page_fails_and_names_the_page():
    got = measure("", pages(7, line(300, 100)))
    assert got.verdict == "failed"
    assert got.metrics["affected_pages"] == [7]
    assert got.metrics["affected_page_count"] == 1
    assert got.metrics["affected_chunks"] == 1


def test_chunk_over_several_pages_is_no_page_scope():
    spanning = chunk(line(20, 180), page=1)
    spanning["page_to"] = 2
    big = [chunk(line(0, 400), page=n) for n in range(3, 43)]
    got = measure("", [spanning, *big])
    # a block of 10%: held; no page holds it alone, and the document is far below its limits
    assert got.verdict == "held"
    assert got.metrics["affected_pages"] == [1, 2]


def test_affected_pages_keep_the_first_20():
    chunks = [chunk(line(300, 100), page=n) for n in range(1, 31)]
    got = measure("", chunks)
    assert got.metrics["affected_page_count"] == 30
    assert got.metrics["affected_pages"] == list(range(1, 21))


# --- table scope ---

def table_chunks(text: str) -> list[dict]:
    return [*[chunk(line(0, 400), page=n) for n in range(1, 41)], chunk(text, page=50, table="#/tables/0")]


def test_table_failed_at_10_and_10_percent():
    assert measure("", table_chunks(line(10, 90))).verdict == "failed"
    assert measure("", table_chunks(line(10, 91))).verdict == "held"  # 9.9%
    assert measure("", table_chunks(line(9, 81))).verdict == "held"  # 10% of 90


def test_table_held_at_3():
    assert measure("", table_chunks(line(3, 2997))).verdict == "held"
    assert measure("", table_chunks(line(2, 2998))).verdict == "ok"


def test_the_same_damage_outside_a_table_is_not_held_at_3():
    text = line(3, 2997)
    assert measure("", [*table_chunks("a")[:-1], chunk(text, page=50)]).verdict == "ok"


# --- block scope ---

def test_block_failed_at_50_and_20_percent():
    assert verdict_md(50, 200) == "failed"  # 20.0%
    assert verdict_md(50, 201) == "held"  # 19.9%
    assert verdict_md(49, 196) == "held"  # 20% of 245


def test_block_held_at_5_and_1_percent():
    assert verdict_md(5, 495) == "held"
    assert verdict_md(5, 496) == "ok"
    assert verdict_md(4, 396) == "ok"


def test_a_chunk_text_is_a_block():
    clean = [chunk(line(0, 400), page=n) for n in range(1, 41)]
    assert measure("", [*clean, chunk(line(50, 200))]).verdict == "failed"
    assert measure("", [*clean, chunk(line(50, 201))]).verdict == "held"


# --- the damage in only one of the texts ---

LARGE_CLEAN = [chunk(line(0, 400), page=n) for n in range(1, 41)]


def test_damage_only_in_the_markdown_fails():
    got = measure(line(300, 100), LARGE_CLEAN)
    assert got.verdict == "failed"
    assert got.metrics["replacement_chars"] == 300


def test_damage_only_in_the_chunk_text_fails():
    assert measure(CLEAN, [*LARGE_CLEAN, chunk(line(300, 100), page=41)]).verdict == "failed"


def test_damage_only_in_embed_text_fails():
    got = measure(CLEAN, [*LARGE_CLEAN, chunk("a b c", embed=line(300, 100), page=41)])
    assert got.verdict == "failed"
    assert got.metrics["affected_chunks"] == 1


def test_damage_only_in_a_table_chunk_fails():
    got = measure(CLEAN, [*LARGE_CLEAN, chunk(line(100, 800), page=41, table="#/tables/0")])
    assert got.verdict == "failed"


def test_damage_only_in_headings_is_held_never_failed():
    clean = [*LARGE_CLEAN, chunk("a b c", page=41, headings=[line(3, 5)])]
    assert measure(CLEAN, clean).verdict == "held"
    two = [*LARGE_CLEAN, chunk("a b c", page=41, headings=[line(2, 5)])]
    assert measure(CLEAN, two).verdict == "ok"
    heavy = [*LARGE_CLEAN, chunk("a b c", page=41, headings=[line(500, 1)])]
    assert measure(CLEAN, heavy).verdict == "held"


# --- what does not count, and what does ---

def test_formula_block_of_seven_private_use_characters_is_held_not_failed():
    formula = "f(x) = " + " ".join(chr(0xE000 + i) for i in range(7))
    got = measure(CLEAN + "\n\n" + formula, [])
    assert got.verdict == "held"
    assert got.metrics["private_use_chars"] == 7
    assert got.metrics["replacement_chars"] == 0


def test_damaged_ai_chunk_holds_and_never_fails():
    ai = chunk(line(300, 10), page=1, ai=True)
    got = measure(CLEAN, [ai, *LARGE_CLEAN[1:]])
    assert got.verdict == "held"
    # it counts in no other scope: the native counts stay zero
    assert got.metrics["replacement_chars"] == 0
    assert got.metrics["share"] == 0.0


def test_clean_ai_chunk_is_ok():
    assert measure(CLEAN, [chunk(line(0, 50), ai=True)]).verdict == "ok"


def test_two_replacement_characters_in_hungarian_text_pass():
    text = "Árvíztűrő tükörfúrógép " * 50 + "ár" + BAD + "víz tü" + BAD + "kör"
    got = measure(text, [chunk(text, page=1)])
    assert got.verdict == "ok"
    assert got.metrics["replacement_chars"] == 2


def test_private_use_bullets_at_line_starts_pass():
    lines = ["\uf0b7 item " + str(i) for i in range(60)]
    lines += ["  \uf0a7 sub item", "- \uf0b7 dash", "| \ue000 | cell |", "\uf0b7", "# \uf0b7 title"]
    text = "\n".join(lines)
    got = measure(text, [chunk(text, page=1)])
    assert got.verdict == "ok"
    assert got.metrics["private_use_chars"] == 0


def test_a_bullet_glued_to_text_counts():
    text = "\n".join(["\uf0b7item"] * 60)
    assert measure(text, []).metrics["private_use_chars"] == 60


def test_lone_private_use_characters_in_the_middle_of_a_line_count():
    text = "\n".join(["one \ue000 two"] * 60)
    got = measure(text, [])
    assert got.metrics["private_use_chars"] == 60
    assert got.verdict == "failed"


def test_supplementary_private_use_planes_count():
    text = " ".join(["a"] * 10 + ["\U000f0001", "\U0010fffd", "\U000ffffd", "\U00100000"] * 5)
    assert measure(text, []).metrics["private_use_chars"] == 20


def test_the_metrics_hold_no_text():
    got = measure("secret " + BAD * 50, [chunk("secret " + BAD * 50, page=1)])
    assert "secret" not in repr(got.metrics)
    assert set(got.metrics) == {
        "gate", "replacement_chars", "private_use_chars", "share",
        "affected_chunks", "affected_page_count", "affected_pages",
        "by_text", "limits_reached", "unreadable_page_count", "unreadable_pages",
    }


def _bullets(prefix: int, *, later_line: bool) -> int:
    """Private-use characters counted in 60 lines whose bullet sits ``prefix`` blanks into its line."""
    row = " " * prefix + "\uf0b7 item"
    head = "intro line\n" if later_line else ""
    return measure(head + "\n".join([row] * 60), []).metrics["private_use_chars"]


@pytest.mark.parametrize("later_line", [False, True])
def test_bullet_prefix_limit_at_and_beyond_200(later_line):
    assert _bullets(199, later_line=later_line) == 0
    assert _bullets(200, later_line=later_line) == 0
    assert _bullets(201, later_line=later_line) == 60
    assert _bullets(1000, later_line=later_line) == 60


def test_a_bullet_on_the_first_line_stays_a_bullet():
    got = measure("\uf0b7 first", [])
    assert got.metrics["private_use_chars"] == 0


def _cpu_seconds_for_one_long_line(words: int, *, repeats: int) -> float:
    """The least CPU time of ``repeats`` checks of one line of ``words`` unreadable signs."""
    text = "\ufffd " * words
    chunks = [chunk(text, page=1)]
    spent = []
    for _ in range(repeats):
        began = time.thread_time()
        got = measure(text, chunks)
        spent.append(time.thread_time() - began)
        assert got.verdict == "failed"
    return min(spent)


def test_one_very_long_line_is_measured_in_linear_time():
    # A time limit in seconds fails on a slow or loaded runner, so compare two sizes on the same
    # machine: 16 times the text costs about 16 times as much when linear. This catches only a gross
    # quadratic cost; a weak quadratic term can stay under the limit of 48 times.
    small = _cpu_seconds_for_one_long_line(10_000, repeats=3)
    # once: against a quadratic check every repeat of the large size costs many seconds
    large = _cpu_seconds_for_one_long_line(160_000, repeats=1)
    assert large < 48 * small, f"{large:.3f} s for 16 times the text of {small:.3f} s"


class _RecordedText(str):
    """A text that notes how many characters each line-start search and each slice spans."""

    def __init__(self, value: str) -> None:
        self.searched: list[int] = []
        self.sliced: list[int] = []

    def rfind(self, sub, start=None, end=None):
        self.searched.append(len(range(*slice(start, end).indices(len(self)))))
        return super().rfind(sub, start, end)

    def __getitem__(self, key):
        got = super().__getitem__(key)
        if isinstance(key, slice):
            self.sliced.append(len(got))
        return got


def test_the_bullet_look_back_is_bounded_on_one_long_line():
    # Counted, not timed: an unbounded line-start search or slice fails here on any machine.
    text = _RecordedText("\ufffd " * 1_000)
    assert measure(text, []).verdict == "failed"
    # both were seen: a look-back that uses other calls needs this test changed, not skipped
    assert text.searched and text.sliced
    assert max(text.searched) <= 201  # a bullet's prefix of 200 and the newline before it
    assert max(text.sliced) <= 201


def test_affected_page_count_is_exact_for_overlapping_spans_and_the_list_is_capped():
    spans = []
    for start in range(1, 3001, 500):
        c = chunk(line(300, 100), page=start)
        c["page_to"] = start + 999  # the longest span that is credible; spans overlap
        spans.append(c)
    got = measure("", spans)
    assert got.metrics["affected_page_count"] == 3500
    assert got.metrics["affected_pages"] == list(range(1, 21))


def test_the_last_two_code_points_of_a_plane_are_not_unreadable_signs():
    # U+10FFFE and U+10FFFF are noncharacters, outside the private-use range of the design (ends at U+10FFFD)
    assert measure("a\U0010fffe\U0010ffffb " * 100, []).metrics["private_use_chars"] == 0
    assert measure("a\U0010fffdb " * 100, []).metrics["private_use_chars"] > 0


# --- the figures of plan 144, 3.7 ---


def test_by_text_differs_between_markdown_and_chunks():
    got = measure("a " + BAD * 2, [chunk("b " + BAD * 5, page=1)]).metrics["by_text"]
    assert got["markdown"] == {"replacement_chars": 2, "private_use_chars": 0}
    assert got["chunks"] == {"replacement_chars": 5, "private_use_chars": 0}
    assert got["embedded"] == {"replacement_chars": 5, "private_use_chars": 0}


def test_a_repeated_table_header_counts_in_chunks_only():
    header = "| a" + BAD + "b |"
    md = header + "\n| 1 |\n| 2 |\n"
    chunks = [chunk(header + f"\n| {n} |", page=1, table="#/tables/0") for n in range(3)]
    by_text = measure(md, chunks).metrics["by_text"]
    assert by_text["markdown"]["replacement_chars"] == 1
    assert by_text["chunks"]["replacement_chars"] == 3


def test_embedded_counts_the_embed_text_of_native_chunks_only():
    chunks = [chunk("a", page=1, embed="a " + BAD * 4), chunk("b", ai=True, embed="b " + BAD * 9)]
    assert measure("a", chunks).metrics["by_text"]["embedded"]["replacement_chars"] == 4


def test_unreadable_pages_of_a_passed_document_with_two_replacement_characters():
    chunks = [chunk(line(0, 50), page=1), chunk("x " + BAD + " y " + BAD, page=2), chunk(line(0, 50), page=3)]
    got = measure("fine", chunks)
    assert got.verdict == "ok"
    assert got.metrics["unreadable_page_count"] == 1 and got.metrics["unreadable_pages"] == [2]
    assert got.metrics["affected_pages"] == []


def test_unreadable_pages_cover_embed_text_and_headings_but_not_ai_chunks():
    chunks = [
        chunk("a", page=1, embed="a " + BAD),
        chunk("a", page=2, headings=["h " + BAD]),
        chunk("a " + BAD, page=3, ai=True),
    ]
    got = measure("fine", chunks).metrics
    assert got["unreadable_pages"] == [1, 2] and got["unreadable_page_count"] == 2


def test_the_unreadable_page_list_is_cut_at_the_limit():
    chunks = [chunk("a " + BAD, page=n) for n in range(1, 31)]
    got = measure("fine", chunks).metrics
    assert got["unreadable_page_count"] == 30 and got["unreadable_pages"] == list(range(1, 21))


def test_limits_reached_per_scope():
    clean = chunk(line(0, 200), page=1)
    page = chunk(line(5, 200), page=2)  # page and block limit
    table = chunk(line(3, 2000), page=3, table="#/tables/0")  # table limit only
    heading = chunk("a", page=4, headings=["h", BAD + " " + BAD + " " + BAD])
    ai = chunk(line(60, 100), ai=True)  # block limit of an AI chunk
    got = measure(CLEAN + "\n\n" + line(60, 100), [clean, page, table, heading, ai]).metrics["limits_reached"]
    assert got == {"document": 1, "page": 1, "table": 1, "block": 3, "heading": 1}


def test_a_clean_scope_reaches_no_limit():
    got = measure(CLEAN, [chunk(line(1, 2000), page=1)]).metrics["limits_reached"]
    assert got == {"document": 0, "page": 0, "table": 0, "block": 0, "heading": 0}


def test_many_private_use_characters_are_still_held():
    text = line(60, 20000, mark="\ue001")
    got = measure(text, [])
    assert got.verdict == "held" and got.metrics["private_use_chars"] == 60
    assert got.metrics["by_text"]["markdown"] == {"replacement_chars": 0, "private_use_chars": 60}
    assert got.metrics["limits_reached"]["document"] == 1
