"""The self-test of the stages (plan 163, p14): its comparison with the truth, its no-network run, its wiring.

The comparison code runs against the documents of ``tests/support/native_docs.py``, right and wrong. The
real models are not here: the image runs them (``--stages`` in CI), and this suite proves that the checking
code judges a recognition the way the plan says: a fact may be right or marked by a check, never wrong and
unmarked.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import socket
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from kh_convert import chunks as baked
from kh_convert import evidence, selftest, selftest_stages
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
from tests.support import form_truth, layout_truth, markup_docs, native_docs, raster_docs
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
    monkeypatch.setattr(selftest_stages, "format_documents", lambda: [])  # the formats have their own tests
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


def test_the_self_test_checks_that_ocr_reads_the_pinned_recognition_data(
    artifacts: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Fix-5: recognition reads the folder of the pinned system data (its files match ``profiles.ocr_data``)
    as ``ocr_options.path``, the fingerprint names that data, and the best data folder of the evidence OCR
    holds every language (the image's own run of this check is CI only)."""
    from kh_convert.profiles import ocr_data
    from kh_convert.profiles.inventory import ModelFile
    from kh_convert.stages import StageSettings

    best, system = tmp_path / "tessdata-best", tmp_path / "system"
    best.mkdir()
    (system / "configs").mkdir(parents=True)
    pinned = {}
    for key, content in (("eng.traineddata", b"eng"), ("hun.traineddata", b"hun"), (ocr_data.CONFIG, b"tsv")):
        (system / key.removeprefix("tessdata/")).write_bytes(content)
        pinned[key] = ModelFile(key, hashlib.sha256(content).hexdigest(), len(content))
    monkeypatch.setattr(ocr_data, "FILES", pinned)
    settings = StageSettings(
        artifacts_path=str(artifacts), tessdata_path=str(best), ocr_data_path=str(system)
    )
    assert ".traineddata" in (selftest_stages.tessdata_problem(settings) or "")  # the best data lacks them
    for language in ("eng", "hun"):
        (best / f"{language}.traineddata").write_bytes(b"x")
    assert selftest_stages.tessdata_problem(settings) is None
    (system / "hun.traineddata").write_bytes(b"other")
    assert "recognition OCR data" in (selftest_stages.tessdata_problem(settings) or "")
    missing = StageSettings(artifacts_path=str(artifacts), tessdata_path=str(tmp_path / "none"))
    assert "not in the image" in (selftest_stages.tessdata_problem(missing) or "")
    assert selftest_stages.stage_settings(artifacts).ocr_data_path == ocr_data.DEFAULT_PATH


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


# --- the format checkpoint (plan 163, p22f): applicability, facts and the fixtures' truth ---------------

CHECKS_OF_THE_STAGE = {c for checks in evidence.MODULES.values() for c in checks}


def _answer(skipped: dict[str, str] | None = None, leave: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """A measurement for each known check: a pass, or the wire form of a check that did not run."""
    skipped = skipped or {}
    out = []
    for check in selftest_stages.KNOWN_CHECKS:
        if check in leave:
            continue
        if check in skipped:
            item = {"reason": skipped[check], "page": None, "box": None, "numbers": []}
            out.append({"check": check, "version": 1, "status": "not_applicable", "items": [item]})
        else:
            out.append({"check": check, "version": 1, "status": "pass", "items": []})
    return out


def test_the_known_checks_are_those_of_the_evidence_stage():
    assert set(selftest_stages.KNOWN_CHECKS) == CHECKS_OF_THE_STAGE
    assert len(set(selftest_stages.KNOWN_CHECKS)) == len(selftest_stages.KNOWN_CHECKS)


@pytest.mark.parametrize("key", sorted(selftest_stages.APPLICABLE_V2))
def test_every_known_check_is_applicable_or_not_applicable_with_a_reason_for_every_row(key):
    row = selftest_stages.APPLICABLE_V2[key]
    known = set(selftest_stages.KNOWN_CHECKS)
    assert row.applicable | set(row.not_applicable) == known
    assert not row.applicable & set(row.not_applicable)
    for check, reason in row.not_applicable.items():
        assert re.fullmatch(r"[a-z][a-z0-9_]*", reason), (check, reason)


def test_the_rows_are_the_table_of_3_18():
    table = selftest_stages.APPLICABLE_V2
    assert set(table) == {
        ("application/pdf", "standard"),
        ("application/pdf", "vlm"),
        ("image/*", "standard"),
        ("image/*", "vlm"),
        ("markup/*", "simple"),
    }
    never = {"cross_recognition": "no_second_reading"}
    assert table[("application/pdf", "standard")].not_applicable == never
    assert table[("image/*", "standard")].not_applicable == never
    assert table[("application/pdf", "vlm")].not_applicable == {}
    assert table[("image/*", "vlm")].not_applicable == {}
    assert table[("markup/*", "simple")].not_applicable == {
        "table_alignment": "grid_from_source",
        **never,
    }


def test_only_the_tesseract_witness_of_a_picture_is_expected_not_to_run():
    assert dict(selftest_stages.EXPECTED_NOT_RUN) == {
        ("image/*", "standard", "text_agreement"): "ocr_not_independent"
    }
    for family, pipeline, check in selftest_stages.EXPECTED_NOT_RUN:
        assert check in selftest_stages.APPLICABLE_V2[(family, pipeline)].applicable


PNG = "image/png"
DOCX = selftest_stages.MK_CONTENT_TYPES["docx"]


def test_a_picture_whose_applicable_checks_ran_passes_with_the_expected_exception():
    measurements = _answer(
        {"text_agreement": "ocr_not_independent", "cross_recognition": "no_second_reading"}
    )
    assert selftest_stages.applicability_problems("p.png", PNG, "standard", measurements) == []


def test_an_applicable_check_that_did_not_run_and_is_not_expected_fails():
    measurements = _answer(
        {
            "text_agreement": "ocr_not_independent",
            "cross_recognition": "no_second_reading",
            "control_state": "check_error",
        }
    )
    problems = selftest_stages.applicability_problems("p.png", PNG, "standard", measurements)
    assert problems == ["p.png: applicable check control_state did not run (check_error)"]


def test_the_expected_exception_holds_only_for_its_reason_and_its_format():
    other = _answer({"text_agreement": "ocr_unavailable", "cross_recognition": "no_second_reading"})
    assert selftest_stages.applicability_problems("p.png", PNG, "standard", other) == [
        "p.png: applicable check text_agreement did not run (ocr_unavailable)"
    ]
    # the same not run text_agreement is no exception for a Word file
    word = _answer(
        {"text_agreement": "ocr_not_independent", "table_alignment": "grid_from_source"}
        | {"cross_recognition": "no_second_reading"}
    )
    assert selftest_stages.applicability_problems("a.docx", DOCX, "simple", word) == [
        "a.docx: applicable check text_agreement did not run (ocr_not_independent)"
    ]


def test_a_check_that_is_missing_or_unknown_fails_and_a_check_that_ran_early_is_noticed():
    answer = _answer({"cross_recognition": "no_second_reading"}, leave=("heading_scope", "text_agreement"))
    answer.append({"check": "invented", "version": 1, "status": "pass", "items": []})
    problems = selftest_stages.applicability_problems("p.png", PNG, "standard", answer)
    assert "p.png: applicable check heading_scope is missing from the answer" in problems
    assert "p.png: applicable check text_agreement is missing from the answer" in problems
    assert "p.png: invented is not a known check" in problems
    ran = _answer({"cross_recognition": "no_second_reading"})
    assert selftest_stages.applicability_problems("p.png", PNG, "standard", ran) == [
        "p.png: text_agreement ran although ocr_not_independent is expected"
    ]


def test_a_check_that_does_not_apply_may_run_or_not_and_an_unknown_row_fails():
    word = _answer({"cross_recognition": "no_second_reading"})  # table_alignment ran: kept, as in 3.18
    assert selftest_stages.applicability_problems("a.docx", DOCX, "simple", word) == []
    assert selftest_stages.applicability_problems("a.docx", DOCX, "standard", word) == [
        "a.docx: no applicability row for markup/* with the pipeline standard"
    ]


def test_not_run_checks_are_told_by_their_reasons():
    answer = _answer({"text_agreement": "ocr_not_independent", "cross_recognition": "no_second_reading"})
    assert selftest_stages.not_run_reasons(answer) == {
        "text_agreement": "ocr_not_independent",
        "cross_recognition": "no_second_reading",
    }


def test_the_reading_is_the_pipeline_and_the_ocr_engine_of_the_effective_configuration():
    standard = {
        "effective": {
            "pipeline": "standard",
            "recognition": {"options": {"ocr_options": {"kind": "tesseract"}}},
        }
    }
    assert selftest_stages.reading_of(standard) == {"pipeline": "standard", "ocr_engine": "tesseract"}
    simple = {
        "effective": {"pipeline": "simple", "recognition": {"options": {"do_picture_description": False}}}
    }
    assert selftest_stages.reading_of(simple) == {"pipeline": "simple", "ocr_engine": None}
    assert selftest_stages.reading_of({}) == {"pipeline": None, "ocr_engine": None}


def _fact(name: str, state: str, reason: str | None) -> dict[str, Any]:
    return {"fact": name, "version": 1, "state": state, "reason": reason, "pages": [], "numbers": []}


def test_the_facts_of_a_fixture_must_have_the_states_of_3_17():
    right = [
        _fact("source_text_layer", "disproven", "raster_source"),
        _fact("no_form_controls", "disproven", "drawn_box"),
    ]
    assert selftest_stages.facts_problems("picture_png", right) == []
    wrong = [
        _fact("source_text_layer", "confirmed", None),
        _fact("no_form_controls", "unknown", "raster_source"),
    ]
    assert selftest_stages.facts_problems("picture_png", wrong) == [
        "picture_png: source_text_layer is confirmed (None), expected disproven",
        "picture_png: no_form_controls is unknown (raster_source), expected disproven",
    ]
    assert selftest_stages.facts_problems("picture_png", right[:1]) == [
        "picture_png: the fact no_form_controls is missing"
    ]
    assert selftest_stages.facts_problems("selftest.pdf", []) == []  # a PDF is only reported


def test_every_format_fixture_has_expected_facts():
    names = {d.name for d in selftest_stages.format_documents()}
    assert names == set(selftest_stages.EXPECTED_FACTS)
    assert {d.content_type for d in selftest_stages.format_documents()} == {
        *selftest_stages.MK_CONTENT_TYPES.values(),
        "image/png",
        "image/jpeg",
        "image/tiff",
    }


def test_the_facts_line_names_the_pages_that_are_not_confirmed_by_state_and_reason():
    fact = {
        **_fact("source_text_layer", "unknown", "text_layer_doubted"),
        "pages": [
            {"page": 1, "state": "confirmed", "reason": None},
            {"page": 2, "state": "unknown", "reason": "text_layer_doubted"},
            {"page": 5, "state": "unknown", "reason": "text_layer_doubted"},
        ],
        "numbers": [3.0, 5.0],
    }
    assert selftest_stages.facts_line([fact]) == {
        "source_text_layer": {
            "state": "unknown",
            "reason": "text_layer_doubted",
            "pages_not_confirmed": {"unknown:text_layer_doubted": [2, 5]},
            "numbers": [3.0, 5.0],
        }
    }


# the truth of the fixtures is the truth of the perfect reading


@pytest.mark.parametrize("name", raster_docs.NAMES)
def test_a_perfect_reading_of_a_picture_has_no_wrong_fact(name: str):
    doc = Document(f"picture_{name}", "image/png", b"", f"picture:{name}")
    report = selftest_stages.format_report(doc, SimpleNamespace(document=raster_docs.right(name)))
    assert report is not None and report.wrong == [] and report.unresolved == []
    assert set(report.facts) == set(range(1, raster_docs.pages(name) + 1))


@pytest.mark.parametrize("fault", raster_docs.FAULTS)
def test_each_fault_of_a_picture_reading_is_a_wrong_or_an_absent_fact(fault: str):
    doc = Document("picture_png", "image/png", b"", "picture:png")
    report = selftest_stages.format_report(doc, SimpleNamespace(document=raster_docs.wrong("png", fault)))
    assert report is not None and (report.wrong or report.unresolved), fault


def test_a_changed_digit_of_a_picture_is_a_wrong_sentence():
    doc = Document("picture_png", "image/png", b"", "picture:png")
    report = selftest_stages.format_report(
        doc, SimpleNamespace(document=raster_docs.wrong("png", "digit_changed"))
    )
    assert report is not None and [f.kind for f in report.wrong] == ["sentence"]


@pytest.mark.parametrize("name", markup_docs.NAMES)
def test_the_real_reading_of_a_markup_fixture_has_no_wrong_fact(name: str):
    doc = Document(name, markup_docs.content_type(name), b"", f"markup:{name}")
    report = selftest_stages.format_report(doc, SimpleNamespace(document=markup_docs.right(name)))
    assert report is not None and report.wrong == [], report.wrong


@pytest.mark.parametrize(
    ("name", "fault"),
    [
        ("docx_table", "cell_lost"),
        ("docx_table", "digit_changed"),
        ("docx_table", "header_lost"),
        ("pptx_table", "cell_lost"),
        ("xlsx_table", "digit_changed"),
        ("html_table", "text_as_heading"),
    ],
)
def test_a_fault_in_a_markup_reading_is_found_in_the_comparison(name: str, fault: str):
    doc = Document(name, markup_docs.content_type(name), b"", f"markup:{name}")
    report = selftest_stages.format_report(doc, SimpleNamespace(document=markup_docs.wrong(name, fault)))
    assert report is not None and (report.wrong or report.unresolved), (name, fault)


def test_the_marks_of_a_file_without_pages_count_for_its_only_page():
    found = selftest_stages.collapsed_marks(
        [
            {"check": "table_header", "status": "uncertain", "items": [{"page": None}, {"page": 3}]},
            {"check": "control_state", "status": "pass", "items": []},
            {"check": "text_agreement", "status": "not_applicable", "items": [{"page": None}]},
        ]
    )
    assert found == {"table_header": Counter({1: 2})}


def test_the_markup_fixtures_run_through_the_real_stages_without_a_problem(artifacts: Path):
    docs = [d for d in selftest_stages.format_documents() if d.truth and d.truth.startswith("markup:")]
    lines: list[dict[str, Any]] = []
    problems = selftest_stages.formats_problems(docs, selftest_stages.stage_settings(artifacts), lines.append)
    assert problems == []
    formats = {line["format"]: line for line in lines if line["stage"] == "format"}
    assert set(formats) == {"docx", "xlsx", "pptx", "html"}
    for line in lines:
        if line["stage"] == "format":
            assert line["pipeline"] == "simple" and line["ocr_engine"] is None
            assert set(line["not_run"]) <= {"table_alignment", "cross_recognition"}
            assert set(line["facts"]) == {"source_text_layer", "no_form_controls"}
    assert {line["document"] for line in lines if line["stage"] == "document"} == {d.name for d in docs}


def test_a_wrong_state_of_a_fact_fails_the_format_run(artifacts: Path, monkeypatch: pytest.MonkeyPatch):
    docs = [d for d in selftest_stages.format_documents() if d.name == "docx_table"]
    expected = dict(selftest_stages.EXPECTED_FACTS)
    expected["docx_table"] = {"no_form_controls": ("disproven", frozenset({"form_field"}))}
    monkeypatch.setattr(selftest_stages, "EXPECTED_FACTS", expected)
    problems = selftest_stages.formats_problems(
        docs, selftest_stages.stage_settings(artifacts), lambda _l: None
    )
    assert problems == ["docx_table: no_form_controls is confirmed (None), expected disproven"]


def test_the_builders_of_the_support_modules_are_those_of_the_image():
    for name in raster_docs.NAMES:
        assert raster_docs.picture(name) == selftest_stages.pic_original(name)
    for name in markup_docs.NAMES:
        assert markup_docs.original(name) == selftest_stages.mk_original(name)
        assert markup_docs.truth(name) == selftest_stages.mk_truth(name)


def test_the_numbers_line_names_the_format_and_the_facts():
    run = _fake_run(None, [])
    run.facts = [_fact("no_form_controls", "confirmed", None)]
    line = selftest_stages.numbers_line(Document("a.docx", DOCX, b""), "native-standard", run)
    assert line["format"] == "docx" and line["facts"]["no_form_controls"]["state"] == "confirmed"
    assert "facts" not in selftest_stages.numbers_line(
        Document("a.pdf", "application/pdf", b""), "native-standard", _fake_run(None, [])
    )


def test_the_self_test_runs_the_format_fixtures_and_fails_with_their_problems(monkeypatch, tmp_path, capsys):
    _patched(monkeypatch, native_docs.corpus("layout"), [])
    seen: list[int] = []

    def formats(docs: list[Document], settings: Any, say: Any) -> list[str]:
        seen.append(len(docs))
        return ["picture_png: applicable check table_header did not run (check_error)"]

    monkeypatch.setattr(selftest_stages, "format_documents", lambda: [Document("x", "image/png", b"")])
    monkeypatch.setattr(selftest_stages, "formats_problems", formats)
    assert selftest_stages.run(tmp_path, say=lambda line: None) == 1
    assert seen == [1]
    assert "picture_png: applicable check table_header did not run" in capsys.readouterr().err


def test_the_doubt_of_a_run_is_told_by_check_and_reason_code():
    found = selftest_stages.doubt_reasons(
        [
            {
                "check": "table_header",
                "status": "uncertain",
                "items": [{"reason": "unit_line_outside_table"}, {"reason": "unit_line_outside_table"}],
            },
            {"check": "control_state", "status": "fail", "items": [{"reason": "control_unreadable"}]},
            {
                "check": "text_agreement",
                "status": "not_applicable",
                "items": [{"reason": "ocr_not_independent"}],
            },
            {"check": "table_groups", "status": "pass", "items": []},
        ]
    )
    assert found == {
        "control_state": {"control_unreadable": 1},
        "table_header": {"unit_line_outside_table": 2},
    }


def test_the_markup_format_lines_name_the_reasons_of_their_doubt(artifacts: Path):
    docs = [d for d in selftest_stages.format_documents() if d.name in ("docx_table", "html_form")]
    lines: list[dict[str, Any]] = []
    assert (
        selftest_stages.formats_problems(docs, selftest_stages.stage_settings(artifacts), lines.append) == []
    )
    doubt = {line["document"]: line["doubt_reasons"] for line in lines if line["stage"] == "format"}
    assert doubt["docx_table"] == {"table_header": {"unit_line_outside_table": 1}}
    assert set(doubt["html_form"]) == {"control_state"}
