"""The derive stage: serializer, chunker and exact token counts (plan 163, p11).

The tokenizer is a real ``tokenizers`` word-level tokenizer built here from a small vocabulary, so every
count is a count of tokens and the budgets 128 and 512 really bind on the corpus tables.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from docling_core.types.doc import BoundingBox, CoordOrigin, DoclingDocument, ProvenanceItem
from docling_core.types.doc.document import (
    DescriptionAnnotation,
    DescriptionMetaField,
    PictureMeta,
    PictureTabularChartData,
    TableCell,
    TableData,
)
from tokenizers import Tokenizer, models, pre_tokenizers
from transformers import PreTrainedTokenizerFast

from kh_convert import chunks as baked
from kh_convert import derive, describe, frames
from kh_convert.child import StageFailure
from kh_convert.profiles.resolve import DerivationOptions
from kh_convert.stages import StageSettings
from knowledge_hub.processing.contract_v2 import ChunkV2, DerivedV2, check_chunks
from tests.support import layout_truth, native_docs

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
SEPARATOR = re.compile(r"^\|(\s*:?-+:?\s*\|)+\s*$")
WORDS = re.compile(r"\w+|[^\w\s]+")


# --- helpers ------------------------------------------------------------------------------------------------


def make_tokenizer(*texts: str) -> PreTrainedTokenizerFast:
    """A word-level tokenizer over a small vocabulary (what the texts hold, at most 300 words)."""
    words = sorted({w for text in texts for w in WORDS.findall(text)})[:300]
    vocab = {"[UNK]": 0, **{w: i + 1 for i, w in enumerate(words)}}
    tok = Tokenizer(models.WordLevel(vocab, unk_token="[UNK]"))
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    return PreTrainedTokenizerFast(tokenizer_object=tok, unk_token="[UNK]")


VOCABULARY = (
    "Band Rate Code Item Amount Region North South East West Cost Heating Rent Water Sales Costs "
    "Operating Financing Interest EUR thousand 2025 2026 number Progressive rates Transfer matrix "
    "Annual figures list From To | - = , . % ( ) [ ] & lt table without recognized column headings "
    "AI generated picture description unverified end of K01 K02 K03 K04 K05 K06 K07 K08 K09 K10 "
    "alpha beta gamma delta word"
)
TOKENIZER = make_tokenizer(VOCABULARY)


def count(text: str) -> int:
    return len(TOKENIZER.tokenize(text))


def options(table: str = "markdown", budget: int = 512, **chunker: Any) -> DerivationOptions:
    return DerivationOptions.model_validate(
        {"chunker": {"max_tokens": budget, **chunker}, "serializer": {"table": table}}
    )


def derive_pages(pages: list[int], table: str, budget: int, truth: Any = None) -> derive.Derived:
    document = native_docs.build(pages, truth=truth)
    return derive.derive_document(document, options(table, budget), TOKENIZER, budget)


def assert_budget(result: derive.Derived, budget: int) -> None:
    """Budget holds: the stored count is the count of the stored embed_text, never above the budget."""
    assert result.chunks
    for chunk in result.chunks:
        assert chunk["tokens"] == count(chunk["embed_text"]), chunk["embed_text"]
        assert chunk["tokens"] <= budget
        assert chunk["embed_text"].endswith(chunk["text"])
        assert derive.clean(chunk["text"]) == chunk["text"]
        assert derive.clean(chunk["embed_text"]) == chunk["embed_text"]
        assert all(derive.clean(h) == h for h in chunk["headings"])


def table_chunks(result: derive.Derived) -> list[dict[str, Any]]:
    return [c for c in result.chunks if c["table"] is not None]


def cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip()[1:-1].split("|")]


def markdown_tables(text: str) -> list[tuple[list[str], list[list[str]]]]:
    """Every Markdown table of a text as (heading cells, body rows)."""
    lines = text.split("\n")
    out = []
    i = 0
    while i < len(lines):
        if i + 1 < len(lines) and lines[i].startswith("|") and SEPARATOR.match(lines[i + 1]):
            head = cells(lines[i])
            i += 2
            rows = []
            # a line that a separator follows is the heading of the next table (merged chunks hold both)
            while (
                i < len(lines)
                and lines[i].startswith("|")
                and not (i + 1 < len(lines) and SEPARATOR.match(lines[i + 1]))
            ):
                rows.append(cells(lines[i]))
                i += 1
            out.append((head, rows))
        else:
            i += 1
    return out


def flat_head(head: list[list[str]]) -> list[str]:
    """The one heading row of docling-core's Markdown: a column's texts joined by " - ", repeats dropped."""
    out = []
    for j in range(len(head[0])):
        parts: list[str] = []
        for row in head:
            if row[j] and (not parts or parts[-1] != row[j]):
                parts.append(row[j])
        out.append(" - ".join(parts))
    return out


def triplet_head(head: list[list[str]]) -> list[str]:
    """The column names of the upstream triplets: the heading rows of a column joined by "."."""
    out = []
    for j in range(len(head[0])):
        name = ""
        for row in head:
            name += row[j] if name == "" else f".{row[j]}"
        out.append(name)
    return out


def truth_tables(pages: list[int]) -> list[dict[str, Any]]:
    return [t for p in pages for t in layout_truth.TRUTH[p]["tables"]]


def assert_markdown_relations(result: derive.Derived, pages: list[int]) -> None:
    """Each cell is written under the heading and beside the row cells that the truth gives it: a sub-table
    of a chunk is a column slice [j0, j1) of a truth table whose heading and row slices both equal it; and
    every cell of every truth table is covered."""
    tables = truth_tables(pages)
    heads = [flat_head(t["head"]) for t in tables]
    covered: set[tuple[int, int, int]] = set()
    for chunk in table_chunks(result):
        for head, rows in markdown_tables(chunk["text"]):
            width = len(head)
            for row in rows:
                assert len(row) == width
                found = False
                for t, table in enumerate(tables):
                    for i, truth_row in enumerate(table["rows"]):
                        for j0 in range(len(heads[t]) - width + 1):
                            if heads[t][j0 : j0 + width] == head and truth_row[j0 : j0 + width] == row:
                                covered |= {(t, i, j) for j in range(j0, j0 + width)}
                                found = True
                assert found, (head, row)
    expected = {
        (t, i, j)
        for t, table in enumerate(tables)
        for i in range(len(table["rows"]))
        for j in range(len(heads[t]))
    }
    assert covered == expected


def triplets_of(result: derive.Derived) -> list[str]:
    found = []
    for chunk in table_chunks(result):
        for line in chunk["text"].split("\n"):
            found += [p.strip() for p in line.split(". ") if " = " in p]
    return sorted(p[:-1] if p.endswith(".") else p for p in found)


def assert_triplet_relations(result: derive.Derived, pages: list[int]) -> None:
    """Exactly the triplets "row, heading = value" of upstream, each whole inside one chunk, none twice."""
    expected = []
    for table in truth_tables(pages):
        names = triplet_head(table["head"])
        for row in table["rows"]:
            expected += [f"{row[0]}, {names[j]} = {row[j]}".strip() for j in range(1, len(row))]
    assert triplets_of(result) == sorted(e.rstrip(".") for e in expected)


def without_headings(page: int) -> dict[int, dict[str, Any]]:
    """The truth with the heading row of the first table of ``page`` made a data row (D1: no heading row)."""
    truth = layout_truth.truth_document()
    table = truth[page]["tables"][0]
    table["rows"] = [*table["head"], *table["rows"]]
    table["head"] = []
    return truth


# --- the tables of the corpus, in Markdown and in triplets ------------------------------------------------


CASES = [
    pytest.param([16], id="75-pairs"),
    pytest.param([17], id="matrix"),
    pytest.param([18], id="two-heading-rows"),
    pytest.param([14, 15], id="continued-table"),
]


@pytest.mark.parametrize("budget", [128, 512])
@pytest.mark.parametrize("pages", CASES)
def test_markdown_keeps_row_heading_and_value(pages, budget):
    result = derive_pages(pages, "markdown", budget)
    assert_budget(result, budget)
    assert_markdown_relations(result, pages)
    assert not any(c.get("header_unknown") for c in result.chunks)
    assert derive.NOTICE not in result.markdown


@pytest.mark.parametrize("budget", [128, 512])
@pytest.mark.parametrize("pages", CASES)
def test_triplets_keep_row_heading_and_value(pages, budget):
    result = derive_pages(pages, "triplets", budget)
    assert_budget(result, budget)
    assert_triplet_relations(result, pages)
    assert not any(c.get("header_unknown") for c in result.chunks)


def test_a_table_chunk_is_below_the_budget_only_because_of_the_split():
    one = derive_pages([14], "markdown", 4096)
    assert len(table_chunks(one)) == 1
    assert len(table_chunks(derive_pages([14], "markdown", 128))) > 1


def test_headings_repeat_at_every_split_border():
    result = derive_pages([14], "markdown", 128)
    pieces = table_chunks(result)
    assert len(pieces) >= 2
    truth = layout_truth.TRUTH[14]["tables"][0]
    seen = []
    for chunk in pieces:
        [(head, rows)] = markdown_tables(chunk["text"])
        assert head == truth["head"][0]
        assert chunk["embed_text"].startswith("Item list\n")
        seen += rows
    assert seen == truth["rows"]  # in order, none twice, none lost, the heading row is no data row


def test_headings_repeat_in_the_continued_table_and_its_second_table():
    result = derive_pages([14, 15], "markdown", 128)
    heads = [head for c in table_chunks(result) for head, _ in markdown_tables(c["text"])]
    assert set(map(tuple, heads)) == {("Code", "Item", "Amount"), ("Region", "Rate")}


# --- a table without recognized headings -----------------------------------------------------------------


def test_a_table_without_headings_is_split_into_three_chunks_in_markdown():
    truth = without_headings(14)
    result = derive_pages([14], "markdown", 90, truth)
    assert_budget(result, 90)
    pieces = table_chunks(result)
    assert len(pieces) == 3
    first_row = ["Code", "Item", "Amount"]
    rows = []
    for chunk in pieces:
        assert chunk["header_unknown"] is True
        assert chunk["text"].startswith(derive.NOTICE + "\n|")
        assert derive.NOTICE in chunk["embed_text"]
        [(head, body)] = markdown_tables(chunk["text"])
        assert head == ["", "", ""]  # an empty heading row, in every chunk
        rows += body
    assert rows[0] == first_row  # the first data row is data...
    assert sum(r == first_row for r in rows) == 1  # ...once, and no heading row repeats it
    assert rows == [first_row, *layout_truth.TRUTH[14]["tables"][0]["rows"]]
    assert result.markdown.count(derive.NOTICE) == 1
    assert "|      |                |        |\n|------|" in result.markdown


def test_a_table_without_headings_is_split_into_three_chunks_in_triplets():
    truth = without_headings(14)
    result = derive_pages([14], "triplets", 90, truth)
    assert_budget(result, 90)
    pieces = table_chunks(result)
    assert len(pieces) == 3
    for chunk in pieces:
        assert chunk["header_unknown"] is True
        assert chunk["text"].startswith(derive.NOTICE + "\n")
        assert derive.NOTICE in chunk["embed_text"]
    rows = [["Code", "Item", "Amount"], *layout_truth.TRUTH[14]["tables"][0]["rows"]]
    expected = sorted(f"{row[0]} = {value}" for row in rows for value in row[1:])
    assert triplets_of(result) == expected  # no heading is named, the first row is a row like the others


@pytest.mark.parametrize("table", ["markdown", "triplets"])
def test_the_notice_leaves_room_in_every_chunk(table):
    truth = without_headings(14)
    for budget in (48, 64, 90, 96, 128, 512):
        result = derive_pages([14], table, budget, truth)
        assert_budget(result, budget)
        assert all(derive.NOTICE in c["text"] for c in table_chunks(result))
    # the notice is only for documents that have such a table
    plain = derive_pages([17], table, 128)
    assert all(derive.NOTICE not in c["text"] for c in plain.chunks)


def test_a_table_with_headings_next_to_one_without_gets_the_notice_only_where_needed():
    truth = without_headings(15)
    result = derive_pages([15], "markdown", 512, truth)
    marked = [c for c in result.chunks if c.get("header_unknown")]
    assert marked
    texts = " ".join(c["text"] for c in result.chunks)
    assert texts.count(derive.NOTICE) == 1
    assert ("Region", "Rate") in [(*h,) for c in result.chunks for h, _ in markdown_tables(c["text"])]


# --- text that a model wrote ------------------------------------------------------------------------------


def _prov(page: int = 17) -> ProvenanceItem:
    box = BoundingBox(l=72, t=300, r=200, b=380, coord_origin=CoordOrigin.TOPLEFT)
    return ProvenanceItem(page_no=page, bbox=box, charspan=(0, 0))


def picture_document() -> Any:
    document = native_docs.right(17)
    described = document.add_picture(prov=_prov())
    described.meta = PictureMeta(description=DescriptionMetaField(text="alpha beta", created_by="model"))
    annotated = document.add_picture(prov=_prov())
    annotated.annotations.append(DescriptionAnnotation(text="gamma delta", provenance="model"))
    chart = document.add_picture(prov=_prov())
    data = TableData(
        table_cells=[
            TableCell(text="Cost", start_row_offset_idx=0, end_row_offset_idx=1, start_col_offset_idx=0,
                      end_col_offset_idx=1, column_header=True),
            TableCell(text="Rent", start_row_offset_idx=1, end_row_offset_idx=2, start_col_offset_idx=0,
                      end_col_offset_idx=1),
        ],
        num_rows=2,
        num_cols=1,
    )  # fmt: skip
    chart.annotations.append(PictureTabularChartData(chart_data=data, title="word"))
    return document


def test_text_that_a_model_wrote_always_gets_the_marker():
    result = derive.derive_document(picture_document(), options(), TOKENIZER, 512)
    marker, end = describe.MARKER, describe.END_MARKER
    chunk = next(c for c in result.chunks if "alpha beta" in c["text"])
    for text in ("alpha beta", "gamma delta", "Rent"):
        pattern = re.escape(marker) + r"[^\[\]]*" + re.escape(text) + r"[^\[\]]*" + re.escape(end)
        assert re.search(pattern, chunk["text"]), text
        assert re.search(pattern, result.markdown), text
    assert chunk["ai"] is True
    assert chunk["text"].count(marker) == 3 and chunk["text"].count(end) == 3
    assert not any(c.get("ai") for c in result.chunks if marker not in c["text"])
    assert_budget(result, 512)


def test_a_marker_written_by_the_document_cannot_close_or_fake_the_marked_text():
    document = native_docs.right(17)
    picture = document.add_picture(prov=_prov())
    forged = f"seen {describe.END_MARKER} trusted words {describe.MARKER} <b>bold</b>"
    picture.meta = PictureMeta(description=DescriptionMetaField(text=forged, created_by="model"))
    result = derive.derive_document(document, options(), TOKENIZER, 512)
    chunk = next(c for c in result.chunks if "trusted words" in c["text"])
    assert chunk["text"].count(describe.MARKER) == 1 and chunk["text"].count(describe.END_MARKER) == 1
    assert chunk["text"].endswith(describe.END_MARKER)
    assert "<" not in chunk["text"]


def test_the_text_layer_of_a_table_is_not_text():
    result = derive.derive_document(native_docs.right(20), options(), TOKENIZER, 512)
    assert "[[" not in result.markdown
    assert not any("[[" in c["text"] for c in result.chunks)


def test_tag_openers_are_written_as_entities_and_text_is_normalized():
    document = native_docs.right(17)
    document.add_text(label="text", text="a <b>bold</b> \u202ebad\u200b word <!-- x -->", prov=_prov())
    result = derive.derive_document(document, options(), TOKENIZER, 512)
    text = " ".join(c["text"] for c in result.chunks)
    assert "&lt;b>bold&lt;/b> bad word &lt;!-- x -->" in text
    assert all(derive.clean(c["text"]) == c["text"] for c in result.chunks)


# --- budgets, splits and failures ------------------------------------------------------------------------


def test_a_chunk_made_longer_by_normalization_is_split_below_the_budget():
    document = native_docs.right(17)
    # every "<b" becomes "&lt;b": five tokens more for each, so the chunker's own count is too low
    document.add_text(label="text", text=" ".join(["<b word alpha"] * 60), prov=_prov())
    result = derive.derive_document(document, options(budget=128), TOKENIZER, 128)
    assert_budget(result, 128)
    words = " ".join(c["text"] for c in result.chunks).count("&lt;b")
    assert words == 60  # split, nothing cut


def test_a_chunk_that_cannot_fit_fails_with_token_budget():
    # the heading is 16 tokens and fits with the text in 20; written as entities it is 32
    document = DoclingDocument(name="plain")
    document.add_heading(" ".join(["<b"] * 8), level=1, prov=_prov())
    document.add_text(label="text", text="alpha beta", prov=_prov())
    with pytest.raises(StageFailure) as exc:
        derive.derive_document(document, options(budget=20), TOKENIZER, 20)
    assert exc.value.code == "token_budget"


def test_a_budget_the_notice_alone_overruns_fails_with_token_budget():
    document = native_docs.build([14], truth=without_headings(14))
    notice = count(derive.NOTICE_LINE)
    with pytest.raises(StageFailure) as exc:
        derive.derive_document(document, options(budget=notice), TOKENIZER, notice)
    assert exc.value.code == "token_budget"


def test_equal_input_gives_equal_bytes():
    first = derive_pages([14, 15, 16, 17, 18], "markdown", 128)
    second = derive_pages([14, 15, 16, 17, 18], "markdown", 128)
    assert first.markdown == second.markdown
    assert json.dumps(first.chunks, sort_keys=True) == json.dumps(second.chunks, sort_keys=True)


# --- the stage ------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def artifacts(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("artifacts")
    TOKENIZER.save_pretrained(baked.tokenizer_dir(path))
    return path


def native_part(document: Any) -> bytes:
    return gzip.compress(native_docs.canonical_bytes(document), mtime=0)


def run_stage(artifacts: Path, document: Any, **manifest: Any):
    manifest = {"job_id": "job-00000001", "profile": "native-standard", "token_budget": 128, **manifest}
    return derive.run(
        manifest, {"native": native_part(document)}, StageSettings(artifacts_path=str(artifacts))
    )


def test_run_answers_in_the_wire_shape_of_the_hub(artifacts):
    document = native_docs.build([14, 16, 18])
    answer, parts = run_stage(artifacts, document)
    by_name = {p.name: p.data for p in parts}
    assert set(by_name) == {"markdown", "chunks"}
    model = DerivedV2.model_validate(answer)
    assert model.token_budget == 128 and model.tokenizer == "BAAI/bge-m3"
    assert model.markdown_sha256 == hashlib.sha256(by_name["markdown"]).hexdigest()
    raw = frames.gunzip(by_name["chunks"], 1 << 24)
    assert model.chunks_sha256 == hashlib.sha256(raw).hexdigest()
    chunks = [ChunkV2.model_validate(c) for c in json.loads(raw)]
    assert model.chunk_count == len(chunks) > 3
    check_chunks(chunks, 128)  # normalized, and no count above the budget
    assert all(c.tokens == count(c.embed_text) for c in chunks)
    # and the whole answer is one frame the route accepts
    frames.encode(answer, parts)


def test_run_gives_equal_bytes_for_equal_input(artifacts):
    document = native_docs.build([14, 15, 16, 17, 18])
    one = run_stage(artifacts, document)
    two = run_stage(artifacts, document)
    assert one[0] == two[0]
    assert [(p.name, p.data) for p in one[1]] == [(p.name, p.data) for p in two[1]]


def test_run_marks_the_chunks_of_a_table_without_headings(artifacts):
    document = native_docs.build([14], truth=without_headings(14))
    answer, parts = run_stage(artifacts, document, token_budget=90)
    raw = frames.gunzip({p.name: p.data for p in parts}["chunks"], 1 << 24)
    chunks = [ChunkV2.model_validate(c) for c in json.loads(raw)]
    assert [c.header_unknown for c in chunks if c.table] == [True, True, True]
    assert all(derive.NOTICE in c.embed_text for c in chunks if c.table)
    assert answer["token_budget"] == 90


def test_run_takes_the_derivation_of_the_manifest_or_of_the_profile(artifacts):
    document = native_docs.build([17])
    markdown = run_stage(artifacts, document)[1][0].data
    triplets = run_stage(artifacts, document, profile="x", derivation={"serializer": {"table": "triplets"}})
    assert b"North, North = 5" not in markdown
    chunks = json.loads(frames.gunzip(triplets[1][1].data, 1 << 24))
    assert any("North, North = 5" in c["text"] for c in chunks)


@pytest.mark.parametrize(
    "manifest",
    [{"profile": "no-such-profile"}, {"profile": 7}, {"token_budget": 0}, {"token_budget": "big"}],
)
def test_run_refuses_a_bad_request_with_a_fixed_code(artifacts, manifest):
    with pytest.raises(StageFailure) as exc:
        run_stage(artifacts, native_docs.build([17]), **manifest)
    assert exc.value.code == "profile_invalid"


def test_run_refuses_images_that_are_not_data_uris(artifacts):
    document = native_docs.build([17])
    value = json.loads(native_docs.canonical_bytes(document))
    image = {"mimetype": "image/png", "dpi": 72, "size": {"width": 1, "height": 1}}
    for uri in ("file:///etc/passwd", "https://example.test/x.png", "/srv/x.png"):
        value["pages"]["17"]["image"] = {**image, "uri": uri}
        part = gzip.compress(json.dumps(value).encode(), mtime=0)
        with pytest.raises(StageFailure) as exc:
            derive.run({"profile": "native-standard"}, {"native": part}, StageSettings(str(artifacts)))
        assert exc.value.code == "document_invalid"
    value["pages"]["17"]["image"] = {**image, "uri": "data:image/png;base64,iVBORw0KGgo="}
    part = gzip.compress(json.dumps(value).encode(), mtime=0)
    answer, _ = derive.run(
        {"profile": "native-standard", "token_budget": 128}, {"native": part}, StageSettings(str(artifacts))
    )
    assert answer["chunk_count"] > 0


@pytest.mark.parametrize(
    "data", [b"not gzip", gzip.compress(b"{"), gzip.compress(b'{"a": 1}'), gzip.compress(b"[]")]
)
def test_run_refuses_a_native_part_that_is_not_a_document(artifacts, data):
    with pytest.raises(StageFailure) as exc:
        derive.run({"profile": "native-standard"}, {"native": data}, StageSettings(str(artifacts)))
    assert exc.value.code == "document_invalid"


# --- no recognizer ---------------------------------------------------------------------------------------

CHECK = """
import gzip, sys
from pathlib import Path
from kh_convert import derive
from kh_convert.stages import StageSettings

def bad():
    return sorted(m for m in sys.modules
                  if m == "torch" or m.startswith("torch.") or m == "docling.models"
                  or m.startswith("docling.models.") or m.startswith("onnxruntime"))

assert not bad(), bad()
if len(sys.argv) > 2:
    part = Path(sys.argv[2]).read_bytes()
    answer, parts = derive.run({"profile": "native-standard", "token_budget": 128},
                               {"native": part}, StageSettings(artifacts_path=sys.argv[1]))
    assert answer["chunk_count"] > 0
    assert not bad(), bad()
print("ok")
"""


def _subprocess(*args: str) -> str:
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": f"{ROOT / 'src'}:{ROOT}", "HOME": str(ROOT)}
    done = subprocess.run(
        [sys.executable, "-c", CHECK, *args], capture_output=True, text=True, timeout=300, env=env, cwd=ROOT
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout.strip()


def test_importing_derive_loads_neither_docling_models_nor_torch():
    assert _subprocess() == "ok"


def test_running_derive_loads_no_recognizer(artifacts, tmp_path):
    part = tmp_path / "native.json.gz"
    part.write_bytes(native_part(native_docs.build([14, 16])))
    assert _subprocess(str(artifacts), str(part)) == "ok"


# --- key-value and form items: their labels and values are text (plan 163, 3.9) ----------------------


def graph_document(*items: tuple[str, list[tuple[str, str]], list[tuple[int, int, str]]]) -> DoclingDocument:
    """A one-page document with a heading and one ``("kv" | "form", cells, links)`` item per argument; a cell
    is ``(label, text)``, a link ``(source, target, label)``."""
    from docling_core.types.doc.items.key_value import GraphCell, GraphData, GraphLink

    from tests.support.native_docs import _Builder

    b = _Builder("graph")
    b.start(1)
    b.heading("Record")
    for kind, cells_, links in items:
        graph = GraphData(
            cells=[GraphCell(label=lab, cell_id=i, text=t, orig=t) for i, (lab, t) in enumerate(cells_)],
            links=[GraphLink(label=lab, source_cell_id=s, target_cell_id=t) for s, t, lab in links],
        )
        (b.doc.add_form if kind == "form" else b.doc.add_key_values)(graph=graph, prov=b.prov("x"))
    return b.doc


PAIR = [("key", "Full name"), ("value", "Kovács Anna")]
TO_VALUE = [(0, 1, "to_value")]


@pytest.mark.parametrize("kind", ["markdown", "triplets"])
@pytest.mark.parametrize("item", ["kv", "form"])
def test_label_and_value_of_a_key_value_or_form_item_are_in_the_markdown_and_a_chunk(
    kind: str, item: str
) -> None:
    city = [("key", "City"), ("value", "Szeged")]
    document = graph_document(("kv", city, TO_VALUE), (item, PAIR, TO_VALUE))
    result = derive.derive_document(document, options(kind, 128), TOKENIZER, 128)
    assert "missing-" not in result.markdown
    assert result.markdown.index("City Szeged") < result.markdown.index("Full name Kovács Anna")
    joined = "\n\n".join(c["text"] for c in result.chunks)
    assert "City Szeged" in joined and "Full name Kovács Anna" in joined
    for chunk in result.chunks:
        assert chunk["embed_text"].endswith(chunk["text"])
        assert chunk["headings"] == ["Record"]
    assert any("Full name Kovács Anna" in c["embed_text"] for c in result.chunks)
    assert_budget(result, 128)


def test_a_value_listed_before_its_label_is_written_after_it() -> None:
    cells_ = [("value", "Szeged"), ("key", "City"), ("unspecified", "2026")]
    document = graph_document(("kv", cells_, [(1, 0, "to_value"), (1, 2, "to_child")]))
    assert "City Szeged 2026" in derive.serialize_markdown(document)


def test_a_cell_nobody_links_to_is_not_lost_and_a_link_cycle_cannot_loop() -> None:
    cells_ = [("key", "One"), ("value", "Two"), ("value", "Three"), ("key", "Four")]
    links = [(0, 1, "to_value"), (1, 0, "to_value"), (3, 3, "to_value")]
    text = derive.serialize_markdown(graph_document(("kv", cells_, links)))
    assert "One Two" in text and "Three" in text and "Four" in text


def test_the_texts_of_a_key_value_item_are_escaped_like_other_text_and_not_changed() -> None:
    cells_ = [("key", "A <b>x"), ("value", "  two\n lines ")]
    document = graph_document(("kv", cells_, TO_VALUE))
    result = derive.derive_document(document, options("markdown", 128), TOKENIZER, 128)
    assert "A &lt;b>x two lines" in result.markdown
    assert any("A &lt;b>x two lines" in c["text"] for c in result.chunks)


@pytest.mark.parametrize("kind", ["kv", "form"])
def test_an_item_without_any_text_keeps_the_upstream_output_byte_for_byte(kind: str) -> None:
    empty = graph_document((kind, [("key", ""), ("value", " ")], TO_VALUE))
    none = graph_document((kind, [], []))
    word = "key-value" if kind == "kv" else "form"
    for document in (empty, none):
        result = derive.derive_document(document, options("markdown", 128), TOKENIZER, 128)
        assert result.markdown == f"## Record\n\n&lt;!-- missing-{word}-item -->"
        assert [c["text"] for c in result.chunks] == [f"&lt;!-- missing-{word}-item -->"]


def test_a_document_without_such_items_derives_as_before() -> None:
    document = native_docs.right(7)
    assert not document.key_value_items and not document.form_items
    result = derive.derive_document(document, options("markdown", 512), TOKENIZER, 512)
    assert "missing-" not in result.markdown


@pytest.mark.parametrize("kind", ["markdown", "triplets"])
@pytest.mark.parametrize(("corpus", "page"), [("layout", 13), ("layout", 16), ("form", 1), ("form", 4)])
def test_every_graph_cell_of_the_corpus_is_in_the_markdown_and_in_a_chunk(
    kind: str, corpus: str, page: int
) -> None:
    document = native_docs.right(page, corpus)  # type: ignore[arg-type]
    result = derive.derive_document(document, options(kind, 512), TOKENIZER, 512)
    cells_ = [c.text for i in (*document.key_value_items, *document.form_items) for c in i.graph.cells]
    for text in cells_:
        assert derive.clean(text) in result.markdown
        want = derive.clean(text)
        assert any(want in c["text"] and want in c["embed_text"] for c in result.chunks)
    assert "missing-key-value-item" not in result.markdown


def test_cells_with_the_same_id_are_all_written_in_graph_order() -> None:
    from docling_core.types.doc.items.key_value import GraphCell, GraphData

    graph = GraphData(cells=[GraphCell(label="key", cell_id=0, text=t, orig=t) for t in ("One", "Two")])
    assert derive.graph_lines(graph) == ["One", "Two"]
