"""The self-test of the stages (plan 163, p14): its comparison with the truth, its no-network run, its wiring.

The comparison code runs against the documents of ``tests/support/native_docs.py``, right and wrong. The
real models are not here: the image runs them (``--stages`` in CI), and this suite proves that the checking
code judges a recognition the way the plan says: a fact may be right or marked by a check, never wrong and
unmarked.
"""

from __future__ import annotations

import copy
import json
import socket
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml

from kh_convert import chunks as baked
from kh_convert import selftest, selftest_stages
from kh_convert.selftest_expected import TABLES
from kh_convert.selftest_stages import (
    Document,
    Finding,
    Report,
    Run,
    form_report,
    judge,
    layout_report,
    marks,
    read_form,
    read_layout,
    table_report,
)
from tests.support import form_truth, layout_truth, native_docs
from tests.unit.test_kh_convert_derive import TOKENIZER

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
LAYOUT = selftest_stages.LAYOUT_TRUTH
FORM = selftest_stages.FORM_TRUTH


def mark(check: str, page: int, status: str = "uncertain") -> dict[str, Any]:
    items = [{"reason": "doubt", "page": page, "box": None, "numbers": []}]
    return {"check": check, "version": 1, "status": status, "items": items}


# --- the truth is the corpus's ----------------------------------------------------------------------------


def test_the_embedded_truth_is_the_truth_of_the_corpus_scripts():
    wanted = {n: {k: v for k, v in page.items() if k != "layer"} for n, page in layout_truth.TRUTH.items()}
    assert LAYOUT == wanted
    form = {
        n: {
            "fields": [{k: f[k] for k in ("label", "value", "state", "visible")} for f in page["fields"]],
            "sentences": page["sentences"],
        }
        for n, page in form_truth.TRUTH.items()
    }
    assert FORM == form
    assert selftest_stages.HIDDEN_VALUES == form_truth.HIDDEN_VALUES


def test_the_reading_of_a_document_is_the_reading_of_the_corpus_tests():
    document = native_docs.corpus("layout")
    ours = read_layout(document)
    theirs = native_docs.read_layout(document)
    assert ours == {n: {k: v for k, v in page.items() if k != "layer"} for n, page in theirs.items()}
    assert read_form(native_docs.corpus("form")) == native_docs.read_form(native_docs.corpus("form"))


# --- a perfect reading is right, a faulty one is wrong ----------------------------------------------------


def test_a_perfect_layout_reading_has_no_wrong_and_no_absent_fact():
    report = layout_report(read_layout(native_docs.corpus("layout")), LAYOUT)
    assert report.wrong == [] and report.unresolved == []
    assert sum(report.facts.values()) > 300 and set(report.facts) == set(LAYOUT)


@pytest.mark.parametrize("d_class", sorted(native_docs.WRONG_PAGE))
def test_every_layout_fault_is_found_on_its_page(d_class):
    page = native_docs.WRONG_PAGE[d_class]
    report = layout_report(read_layout(native_docs.wrong(d_class)), {page: LAYOUT[page]})
    assert report.wrong or report.unresolved, d_class
    assert {f.page for f in report.wrong + report.unresolved} == {page}


def test_a_perfect_form_reading_is_right_and_the_faulty_ones_are_not():
    right = form_report(read_form(native_docs.corpus("form")), FORM, selftest_stages.HIDDEN_VALUES)
    assert right.wrong == [] and right.unresolved == []
    for d_class in ("D8", "D9"):
        document = native_docs.wrong(d_class, "form")
        found = form_report(read_form(document), {1: FORM[1]}, selftest_stages.HIDDEN_VALUES)
        assert found.wrong or found.unresolved, d_class


def test_a_hidden_value_that_the_document_shows_is_wrong():
    document = read_form(native_docs.corpus("form"))
    document[1]["text"].append(f"the form says {selftest_stages.HIDDEN_VALUES[0]}")
    report = form_report(document, FORM, selftest_stages.HIDDEN_VALUES)
    assert Finding(1, "hidden") in report.wrong


def _markdown(rows: list[list[str]], headings: list[str]) -> str:
    lines = ["| " + " | ".join(headings) + " |", "|" + "---|" * len(headings)]
    return "\n".join([*lines, *("| " + " | ".join(r) + " |" for r in rows)]) + "\n\n"


def _tables_markdown(change: tuple[int, int, str] | None = None) -> str:
    out = []
    for number, (_page, headings, rows, _uncertain) in enumerate(TABLES):
        plain = [[c[0] if isinstance(c, tuple) else c for c in r] for r in rows]
        plain = [[c if isinstance(c, str) else "x" for c in r] for r in plain]
        head = [h[0] if isinstance(h, tuple) else h for h in headings]
        head = [h if isinstance(h, str) else "xx" for h in head]
        if change and change[0] == number:
            plain[change[1]][0] = change[2]
        out.append(_markdown(plain, head))
    return "".join(out)


def test_the_tables_of_the_text_file_are_compared_cell_by_cell():
    right = table_report(_tables_markdown(), TABLES)
    # a pattern of the truth stands for what OCR may read; the first table is plain, so it is exact here
    assert Finding(TABLES[0][0], "cell") not in right.wrong and right.unresolved == []
    changed = table_report(_tables_markdown((0, 0, "Tampered")), TABLES)
    assert Finding(TABLES[0][0], "cell") in changed.wrong
    assert len(changed.wrong) == len(right.wrong) + 1


def test_a_picture_of_text_needs_its_words():
    class Item:
        def __init__(self, text: str) -> None:
            self.text = text

    class Doc:
        def __init__(self, *texts: str) -> None:
            self.texts = texts

        def iterate_items(self):
            return [(Item(t), 0) for t in self.texts]

    assert words_report(Doc("Invoice 4711")).wrong == []
    assert words_report(Doc("Invoice 4717")).wrong == [Finding(1, "sentence")]


def words_report(document: Any) -> Report:
    return selftest_stages.words_report(document, selftest_stages.PNG_WORDS)


# --- right or marked, never wrong and unmarked -----------------------------------------------------------


def test_marks_are_the_pages_of_the_checks_that_found_doubt():
    found = marks(
        [
            mark("table_header", 3),
            mark("control_state", 2, "fail"),
            {**mark("heading_scope", 9), "status": "pass"},
            {**mark("text_agreement", 4), "status": "not_applicable"},
            {"check": "derived_doubt", "version": 1, "status": "uncertain", "items": [{"page": None}]},
        ]
    )
    assert found == {"table_header": Counter({3: 1}), "control_state": Counter({2: 1})}


def _wrong_cell_report(page: int = 1) -> Report:
    return Report(facts=Counter({page: 10}), wrong=[Finding(page, "cell")])


def test_a_wrong_unmarked_cell_fails_and_a_marked_one_passes():
    unmarked = judge("doc.pdf", _wrong_cell_report(), {}, {})
    assert unmarked.problems == ["doc.pdf page 1: 1 wrong cell without a mark"]
    assert unmarked.pages[0].wrong_unmarked == 1 and unmarked.pages[0].wrong_marked == 0
    marked = judge("doc.pdf", _wrong_cell_report(), marks([mark("table_header", 1)]), {})
    assert marked.problems == [] and marked.pages[0].wrong_marked == 1
    # doubt on another page, or from a check that does not watch cells, marks nothing
    assert judge("doc.pdf", _wrong_cell_report(), marks([mark("table_header", 2)]), {}).problems
    assert judge("doc.pdf", _wrong_cell_report(), marks([mark("control_state", 1)]), {}).problems


def test_a_known_miss_is_marked_by_the_check_that_is_listed_not_by_another():
    listed = {("doc.pdf", 1): frozenset({"table_alignment"})}
    assert judge("doc.pdf", _wrong_cell_report(), marks([mark("table_alignment", 1)]), listed).problems == []
    other = judge("doc.pdf", _wrong_cell_report(), marks([mark("table_header", 1)]), listed)
    assert other.problems == ["doc.pdf page 1: 1 wrong cell without a mark"]
    unused = judge("doc.pdf", Report(facts=Counter({1: 5})), {}, listed)
    assert unused.problems == [] and unused.expected_unused == [("doc.pdf", 1)]


def test_the_listed_misses_are_never_counted_as_right_cells():
    verdict = judge("doc.pdf", _wrong_cell_report(), marks([mark("table_alignment", 1)]), {})
    line = verdict.pages[0].line("doc.pdf", "native-standard")
    assert (line["wrong"], line["wrong_marked"], line["wrong_unmarked"]) == (1, 1, 0)
    assert "text" not in json.dumps(line)


def _fake_run(document: Any, measurements: list[dict[str, Any]], markdown: str = "") -> Run:
    return Run(
        {"state": "succeeded", "pages": [{"page": 1, "outcome": "ok"}]},
        document,
        b"",
        markdown,
        1,
        measurements,
        0.1,
    )


def _patched(monkeypatch, document: Any, measurements: list[dict[str, Any]], truth: str = "layout") -> None:
    monkeypatch.setattr(
        selftest_stages,
        "run_stages",
        lambda doc, profile, settings, other=None: _fake_run(document, measurements),
    )
    monkeypatch.setattr(
        selftest_stages,
        "documents",
        lambda folder=None: [Document("fake.pdf", "application/pdf", b"", truth, ("native-standard",))],
    )
    monkeypatch.setattr(selftest_stages, "remote_documents", lambda: [])
    monkeypatch.setattr(selftest_stages, "inventory_problem", lambda *a: None)
    monkeypatch.setattr(selftest_stages, "engines_problem", lambda *a: None)


def _wrong_page_document() -> tuple[Any, int]:
    """A faulty document of one cell (D4) and its page, with the truth cut to that page."""
    page = native_docs.WRONG_PAGE["D4"]
    return native_docs.wrong("D4"), page


def test_the_self_test_fails_on_a_wrong_unmarked_cell(monkeypatch, tmp_path, capsys):
    document, page = _wrong_page_document()
    monkeypatch.setattr(selftest_stages, "LAYOUT_TRUTH", {page: LAYOUT[page]})
    _patched(monkeypatch, document, [])
    lines: list[dict[str, Any]] = []
    assert selftest_stages.run(tmp_path, say=lines.append) == 1
    err = capsys.readouterr().err
    assert f"page {page}: 1 wrong cell without a mark" in err and "selftest-stages: FAILED" in err
    pages = [line for line in lines if line.get("stage") == "page"]
    assert pages[0]["wrong_unmarked"] == 1


def test_the_self_test_passes_when_the_wrong_cell_is_marked(monkeypatch, tmp_path, capsys):
    document, page = _wrong_page_document()
    monkeypatch.setattr(selftest_stages, "LAYOUT_TRUTH", {page: LAYOUT[page]})
    _patched(monkeypatch, document, [mark("table_text_coverage", page)])
    lines: list[dict[str, Any]] = []
    assert selftest_stages.run(tmp_path, say=lines.append) == 0
    assert capsys.readouterr().out.strip() == "selftest-stages: ok"
    assert [line for line in lines if line.get("stage") == "page"][0]["wrong_marked"] == 1


def test_the_self_test_passes_a_perfect_reading_without_any_mark(monkeypatch, tmp_path):
    _patched(monkeypatch, native_docs.corpus("layout"), [])
    assert selftest_stages.run(tmp_path, say=lambda line: None) == 0


def test_a_stage_that_fails_fails_the_self_test_with_its_code_only(monkeypatch, tmp_path, capsys):
    _patched(monkeypatch, None, [])

    def boom(*args: Any, **kwargs: Any):
        raise RuntimeError("CANARY-document-text")

    monkeypatch.setattr(selftest_stages, "run_stages", boom)
    assert selftest_stages.run(tmp_path, say=lambda line: None) == 1
    assert "CANARY" not in capsys.readouterr().err


def test_the_self_test_prints_numbers_and_no_text(monkeypatch, tmp_path):
    _patched(monkeypatch, native_docs.corpus("layout"), [mark("table_header", 1)])
    lines: list[dict[str, Any]] = []
    selftest_stages.run(tmp_path, say=lines.append)
    printed = json.dumps(lines)
    for page in LAYOUT.values():
        for heading in page["headings"]:
            assert heading not in printed
    assert {"document", "page"} <= {line["stage"] for line in lines}


# --- no network -------------------------------------------------------------------------------------------


@pytest.fixture
def artifacts(tmp_path: Path) -> Path:
    folder = tmp_path / "models"
    folder.mkdir()
    (folder / "models.json").write_bytes((ROOT / "convert" / "models.json").read_bytes())
    TOKENIZER.save_pretrained(baked.tokenizer_dir(folder))
    return folder


def test_the_remote_files_name_a_remote_image_or_an_external_relation():
    import io
    import zipfile

    import pypdfium2

    docs = {d.name: d for d in selftest_stages.remote_documents()}
    assert set(docs) == {"remote.docx", "remote.pptx", "remote.html", "remote.pdf"}
    assert b"203.0.113.7" in docs["remote.html"].data and b"203.0.113.7" in docs["remote.pdf"].data
    for name in ("remote.docx", "remote.pptx"):
        archive = zipfile.ZipFile(io.BytesIO(docs[name].data))
        rels = b"".join(archive.read(n) for n in archive.namelist() if n.endswith(".rels"))
        assert b'TargetMode="External"' in rels and b"203.0.113.7/remote.png" in rels
    assert len(pypdfium2.PdfDocument(docs["remote.pdf"].data)) == 1


def test_the_real_recognition_of_the_remote_files_leaves_the_record_empty(artifacts: Path):
    lines: list[dict[str, Any]] = []
    settings = selftest_stages.stage_settings(artifacts)
    # DOCX, PPTX and HTML run through the real recognize; the PDF needs the layout model of the image
    docs = [d for d in selftest_stages.remote_documents() if d.name != "remote.pdf"]
    assert selftest_stages.no_network_problems(docs, settings, lines.append) == []
    assert [(line["document"], line["attempts"], line["state"]) for line in lines] == [
        ("remote.docx", 0, "succeeded"),
        ("remote.pptx", 0, "succeeded"),
        ("remote.html", 0, "succeeded"),
    ]


@pytest.mark.parametrize("how", ["connect", "getaddrinfo"])
def test_an_attempt_to_leave_the_process_is_recorded_and_fails_the_self_test(how):
    def reaches_out(manifest: dict, parts: dict, settings: Any):
        try:
            if how == "connect":
                socket.socket().connect(("203.0.113.7", 80))
            else:
                socket.getaddrinfo("example.invalid", 80)
        except OSError:
            pass  # a stage that swallows the error is still caught: the record is the evidence
        return {"state": "succeeded"}, []

    doc = Document("remote.html", "text/html", b"<html/>")
    problems = selftest_stages.no_network_problems([doc], None, lambda line: None, recognize=reaches_out)
    assert problems == [f"remote.html: 1 network attempts ({how})"]


def test_a_remote_file_that_does_not_convert_fails_the_self_test():
    def refuses(manifest: dict, parts: dict, settings: Any):
        raise RuntimeError("x")

    doc = Document("remote.html", "text/html", b"<html/>")
    problems = selftest_stages.no_network_problems([doc], None, lambda line: None, recognize=refuses)
    assert problems == ["remote.html: recognition failed with RuntimeError"]


# --- the stages of the image, on the made files (no model needed) -----------------------------------------


def test_the_real_stages_read_back_the_made_word_and_slide_files_as_right(artifacts: Path):
    docs = [d for d in selftest_stages.documents() if d.name in ("made.docx", "made.pptx")]
    assert [d.truth for d in docs] == ["made", "made"]
    lines: list[dict[str, Any]] = []
    settings = selftest_stages.stage_settings(artifacts)
    assert selftest_stages.stages_problems(docs, settings, lines.append) == []
    pages = [line for line in lines if line["stage"] == "page"]
    assert pages and all(p["wrong"] == 0 and p["unresolved"] == 0 for p in pages)
    # two profiles per file; the second is run with the first reading as the other native document
    assert Counter(line["profile"] for line in lines if line["stage"] == "document") == {
        "native-standard": 2,
        "native-quality": 2,
    }


def test_a_made_file_that_is_changed_is_found_wrong(artifacts: Path, monkeypatch):
    changed = copy.deepcopy(selftest_stages.MADE_TRUTH)
    changed[1]["tables"][0]["rows"][0][1] = "9999"
    monkeypatch.setattr(selftest_stages, "MADE_TRUTH", changed)
    docs = [d for d in selftest_stages.documents() if d.name == "made.docx"]
    problems = selftest_stages.stages_problems(
        docs, selftest_stages.stage_settings(artifacts), lambda line: None
    )
    assert any("1 wrong cell without a mark" in p for p in problems)


# --- the legacy-v1 comparison and the command line -------------------------------------------------------


def test_the_v1_result_is_printed_next_to_the_expected_numbers():
    uncertain = sorted({page for page, _h, _r, flag in TABLES if flag})
    markdown = "".join(_markdown([["a"]], ["h"]) for _ in TABLES)
    result = {
        "markdown": markdown,
        "tables": {"unclear_pages": uncertain},
        "chunks": [{"table": "t1"}, {"table": None}],
    }
    line = selftest_stages.legacy_comparison(result)
    assert line["tables"] == {"found": len(TABLES), "expected": len(TABLES), "match": True}
    assert line["unclear_pages"] == {"found": uncertain, "expected": uncertain, "match": True}
    assert (line["chunks"], line["chunks_with_table"]) == (2, 1)
    off = selftest_stages.legacy_comparison({"markdown": "", "tables": {}, "chunks": []})
    assert off["tables"]["match"] is False and off["unclear_pages"]["match"] is False


def test_stages_run_after_the_v1_self_test_and_only_when_it_passed(monkeypatch, tmp_path):
    calls: list[str] = []
    monkeypatch.setattr(selftest, "run", lambda: calls.append("v1") or 0)
    monkeypatch.setattr(
        selftest_stages, "run", lambda artifacts, legacy=None, **k: calls.append(f"stages {legacy}") or 0
    )
    monkeypatch.setitem(selftest.V1_RESULTS, "text", {"markdown": "v1"})
    assert selftest.main([]) == 0 and calls == ["v1"]
    calls.clear()
    assert selftest.main(["--stages"]) == 0
    assert calls == ["v1", "stages {'markdown': 'v1'}"]
    calls.clear()
    monkeypatch.setattr(selftest, "run", lambda: calls.append("v1") or 1)
    assert selftest.main(["--stages"]) == 1 and calls == ["v1"]
    assert selftest.main(["--nonsense"]) == 1


# --- the wiring: CI and the image -----------------------------------------------------------------------


def _ci_job() -> dict[str, Any]:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    return workflow["jobs"]["convert-image"]


def test_ci_runs_the_stages_selftest_without_a_network_on_both_platforms():
    job = _ci_job()
    runs = [s["run"] for s in job["steps"] if "kh_convert.selftest --stages" in s.get("run", "")]
    assert len(runs) == 1 and "--network none" in runs[0] and "docker run" in runs[0]
    assert {m["arch"] for m in job["strategy"]["matrix"]["include"]} == {"amd64", "arm64"}
    assert job["timeout-minutes"] == 90
    # the v1 self-test is the first half of that run: no second plain run is left
    plain = [s["run"] for s in job["steps"] if s.get("run", "").rstrip().endswith("-m kh_convert.selftest")]
    assert plain == []


def test_the_image_keeps_the_model_list_where_the_converter_reads_it():
    text = (ROOT / "Dockerfile.convert").read_text(encoding="utf-8")
    assert "cp /tmp/convert/models.json /opt/kh-convert/models/models.json" in text
    assert text.index("cp /tmp/convert/models.json") < text.index("rm -rf /tmp/convert")
    assert text.index("cp /tmp/convert/models.json") < text.index("chmod -R a-w /opt/kh-convert")
    assert "COPY src/kh_convert /app/kh_convert" in text  # the whole package, the stages and the self-test
    assert "kh_convert.selftest --stages" in text


def test_the_package_that_the_image_copies_holds_what_the_self_test_reads():
    folder = ROOT / "src" / "kh_convert"
    for name, _truth, _profiles in selftest_stages.PDF_FILES:
        assert (folder / name).is_file(), name
    assert (folder / "control.py").is_file() and (folder / "evidence" / "__init__.py").is_file()
    assert not any(
        "tests" in line
        for line in (ROOT / "src" / "kh_convert" / "selftest_stages.py")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.startswith(("import ", "from "))
    )


def test_engines_are_registered_in_the_image(artifacts: Path):
    pytest.importorskip("torch")  # the layout and table engines of Docling import it; the image has it
    problem = selftest_stages.engines_problem(selftest_stages.stage_settings(artifacts))
    assert "not registered" not in (problem or "")


def test_extra_plain_text_is_no_claim_but_an_extra_heading_is_wrong():
    from kh_convert.selftest_stages import layout_report

    truth = {1: {"headings": ["Title"], "not_headings": [], "tables": [], "controls": [], "pairs": []}}
    extra_text = {1: {"headings": ["Title"], "not_headings": ["Background"], "tables": []}}
    extra_heading = {1: {"headings": ["Title", "Item Price"], "not_headings": [], "tables": []}}
    assert layout_report(extra_text, truth).wrong == []
    assert layout_report(extra_heading, truth).wrong == [Finding(1, "heading")]
    lines = {1: {"headings": ["Title"], "not_headings": ["Code"], "tables": []}}
    truth_line = {1: {"headings": ["Title"], "not_headings": ["Code"], "tables": []}}
    assert layout_report({1: {"headings": ["Title", "Code"], "not_headings": []}}, truth_line).wrong == [
        Finding(1, "heading")
    ]
    assert layout_report(lines, truth_line).wrong == []


def test_the_numbers_line_carries_seconds_and_peak_memory_of_each_stage():
    run = _fake_run(None, [])
    run.stage_seconds = {"recognize": 1.0, "derive": 0.5, "evidence": 0.2}
    run.stage_peak_rss_bytes = {"recognize": 30, "derive": 20, "evidence": 10}
    run.peak_rss_bytes, run.peak_reset = 30, True
    doc = Document("fake.pdf", "application/pdf", b"")
    line = selftest_stages.numbers_line(doc, "native-standard", run)
    assert line["stage_seconds"] == run.stage_seconds
    assert line["stage_peak_rss_bytes"] == run.stage_peak_rss_bytes
    assert (line["peak_rss_bytes"], line["peak_reset"]) == (30, True)


def test_the_peak_memory_is_read_and_set_back_in_this_process():
    before = selftest_stages.peak_rss_bytes()
    assert before > 0
    if selftest_stages.reset_peak():  # Linux: the peak starts again from the memory in use now
        assert 0 < selftest_stages.peak_rss_bytes() <= before
