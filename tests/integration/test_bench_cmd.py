"""kh bench-processing: the summary covers both types and nothing of a file leaks into the output."""

from __future__ import annotations

import argparse
import hashlib
import json
import re

import pytest

from knowledge_hub.admin import bench_cmd
from knowledge_hub.processing.config import ProcessingConfig
from tests.support.fake_converter import FakeConverter

pytestmark = pytest.mark.integration

CFG = ProcessingConfig(ocr_lang="eng+hun", max_pages=100, max_tokens=512, document_timeout=600)
SECRET_NAME = "Titkos-szerződés-2014"
SECRET_TEXT = "bizalmas szöveg kiskutya"


@pytest.fixture
def corpus(tmp_path):
    d = tmp_path / "corpus"
    (d / "sub").mkdir(parents=True)
    (d / "sub" / f"{SECRET_NAME}.pdf").write_bytes(b"%PDF-1.7 bench")
    (d / f"{SECRET_NAME}.md").write_text(f"# {SECRET_TEXT}\n\n{SECRET_TEXT} " * 40)
    (d / "ignored.bin").write_bytes(b"x")
    return d


async def test_summary_has_both_types_and_no_file_name(corpus):
    lines = await bench_cmd.bench(corpus, FakeConverter().client(), CFG)
    files, summary = lines[:-1], lines[-1]
    assert len(files) == 2 and summary["summary"] is True
    by_type = {f["type"]: f for f in files}
    pdf, md = by_type["application/pdf"], by_type["text/markdown"]
    assert pdf["state"] == "passed" and pdf["pages"] == 2 and pdf["chunks"] == 2 and pdf["tables"] == 1
    assert md["state"] == "native" and md["chunks"] >= 1 and md["chunk_chars_max"] >= md["chunk_chars_min"]
    assert summary["states"] == {"passed": 1, "degraded": 0, "failed": 0} and summary["native"] == 1
    # the fixture says 1.5 s for 2 pages, and the second page is OCR (half of the pages: not scanned)
    assert summary["seconds_per_page"]["application/pdf"] == {"p50": 0.75, "p95": 0.75, "n": 1}
    assert summary["peak_rss_bytes_max"] == 734003200
    assert summary["versions"]["docling"] == "2.156.0"
    out = "\n".join(json.dumps(line) for line in lines)
    for leaked in (SECRET_NAME, SECRET_TEXT, "sub/", ".pdf", ".md"):
        assert leaked not in out
    names = {f["file"] for f in files}
    assert len(names) == 2 and all(re.fullmatch(r"[0-9a-f]{12}", n) for n in names)
    # a guessed name cannot be confirmed: neither the unsalted sha256 nor the next run gives these names
    for relative in (f"sub/{SECRET_NAME}.pdf", f"{SECRET_NAME}.md"):
        assert hashlib.sha256(relative.encode()).hexdigest()[:12] not in names
    again = await bench_cmd.bench(corpus, FakeConverter().client(), CFG)
    assert names.isdisjoint(f["file"] for f in again[:-1])


async def test_a_failed_conversion_is_recorded_with_a_reason(corpus):
    lines = await bench_cmd.bench(corpus, FakeConverter("failure").client(), CFG)
    pdf = next(f for f in lines[:-1] if f["type"] == "application/pdf")
    assert pdf["state"] == "failed" and pdf["reasons"] == ["corrupt"]
    assert lines[-1]["states"]["failed"] == 1


async def test_an_unavailable_converter_counts_as_failed_not_a_crash(corpus):
    lines = await bench_cmd.bench(corpus, FakeConverter("convert503").client(), CFG)
    pdf = next(f for f in lines[:-1] if f["type"] == "application/pdf")
    assert pdf["reasons"] == ["converter_unavailable"]


def test_command_writes_the_file_and_prints_the_summary(corpus, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bench_cmd, "make_converter_client", lambda s: FakeConverter().client())
    out = tmp_path / "bench.jsonl"
    args = argparse.Namespace(dir=corpus, out=out)
    assert bench_cmd._bench(args) == 0
    written = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(written) == 3 and written[-1]["summary"] is True
    assert json.loads(capsys.readouterr().out) == written[-1]


def test_command_needs_the_converter(corpus, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bench_cmd, "make_converter_client", lambda s: None)
    assert bench_cmd._bench(argparse.Namespace(dir=corpus, out=tmp_path / "o")) == 2
    assert "KH_CONVERTER_URL" in capsys.readouterr().out


async def test_unreadable_text_is_a_failed_record_with_no_text(corpus):
    lines = await bench_cmd.bench(corpus, FakeConverter("unreadable").client(), CFG)
    pdf = next(f for f in lines[:-1] if f["type"] == "application/pdf")
    assert pdf["state"] == "failed" and pdf["reasons"] == ["unreadable_text"]
    assert lines[-1]["states"]["failed"] == 1
    out = "\n".join(json.dumps(line, ensure_ascii=False) for line in lines)
    assert "\ufffd" not in out and SECRET_NAME not in out


async def test_some_unreadable_text_is_a_degraded_record(corpus):
    lines = await bench_cmd.bench(corpus, FakeConverter("some_unreadable").client(), CFG)
    pdf = next(f for f in lines[:-1] if f["type"] == "application/pdf")
    assert pdf["state"] == "degraded" and "some_unreadable_text" in pdf["reasons"]


async def test_an_answer_with_invalid_text_is_recorded_as_invalid_encoding(corpus):
    import httpx

    from knowledge_hub.processing.client import ConverterClient
    from tests.support.fake_converter import INFO

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/info":
            return httpx.Response(200, json=INFO)
        return httpx.Response(200, content=b'{"markdown": "bizalmas \xff"}')

    client = ConverterClient("http://c.test", "t" * 40, transport=httpx.MockTransport(handler))
    lines = await bench_cmd.bench(corpus, client, CFG)
    pdf = next(f for f in lines[:-1] if f["type"] == "application/pdf")
    assert pdf["state"] == "failed" and pdf["reasons"] == ["invalid_encoding"]


async def test_the_record_carries_the_table_figures(corpus):
    lines = await bench_cmd.bench(corpus, FakeConverter("tables").client(), CFG)
    pdf = next(f for f in lines[:-1] if f["type"] == "application/pdf")
    assert pdf["state"] == "passed" and pdf["reasons"] == ["table_unclear"]
    assert pdf["table_structure"]["unclear"] == 1 and pdf["table_structure"]["unclear_pages"] == [3]


async def test_the_record_has_the_figures_and_no_text(corpus):
    lines = await bench_cmd.bench(corpus, FakeConverter("repaired").client(), CFG)
    pdf = next(f for f in lines[:-1] if f["type"] == "application/pdf")
    assert pdf["state"] == "passed" and pdf["reasons"] == ["text_repaired"]
    assert pdf["text_repair"] == {
        "symbols": 3, "hyphens": 0, "soft_hyphens": 0, "skipped": 0, "failures": 0,
        "pages": [1], "page_count": 1,
    }
    assert pdf["text_integrity"]["gate"] == 1 and pdf["text_integrity"]["unreadable_pages"] == []
    assert "converter_document_chars" not in pdf
    md = next(f for f in lines[:-1] if f["type"] == "text/markdown")
    assert "text_integrity" not in md
    out = "\n".join(json.dumps(line, ensure_ascii=False) for line in lines)
    assert SECRET_NAME not in out and SECRET_TEXT not in out


# --- --profile: the stages of contract v2, timed one by one (plan 163, 3.7) ------------------------


async def test_profile_records_seconds_per_stage_and_counts_no_content(corpus, tmp_path):
    from tests.support.fake_stages import FakeStages

    stages = FakeStages()
    lines = await bench_cmd.bench_staged(corpus, stages.client(tmp_path), "native-quality")
    files, summary = lines[:-1], lines[-1]
    pdf = next(f for f in files if f["type"] == "application/pdf")
    md = next(f for f in files if f["type"] == "text/markdown")
    assert pdf["state"] == "passed" and pdf["pages"] == 2 and pdf["chunks"] >= 1 and pdf["chars"] > 0
    assert set(pdf["seconds"]) == {"recognize", "derive", "evidence"}
    assert all(isinstance(v, float) and v >= 0 for v in pdf["seconds"].values())
    assert md["state"] == "native"
    assert (stages.counts["recognize"], stages.counts["derive"], stages.counts["evidence"]) == (1, 1, 1)
    assert summary["profile"] == "native-quality"
    assert summary["states"] == {"passed": 1, "degraded": 0, "failed": 0}
    assert summary["pages"] == 2 and summary["native"] == 1
    assert summary["chunks"] == pdf["chunks"] + md["chunks"]
    assert set(summary["seconds_per_stage"]) == {"recognize", "derive", "evidence"}
    assert summary["seconds_per_stage"]["derive"]["n"] == 1 and summary["versions"]["docling"] == "2.159.2"
    out = "\n".join(json.dumps(line, ensure_ascii=False) for line in lines)
    for leaked in (SECRET_NAME, SECRET_TEXT, "sub/", ".pdf", "Report"):
        assert leaked not in out


async def test_profile_records_a_failed_stage_with_its_code(corpus, tmp_path):
    from tests.support.fake_stages import FakeStages

    stages = FakeStages()
    stages.script("derive", "wrong_hash")
    lines = await bench_cmd.bench_staged(corpus, stages.client(tmp_path), "native-quality")
    pdf = next(f for f in lines[:-1] if f["type"] == "application/pdf")
    assert pdf["state"] == "failed" and pdf["reasons"] == ["hash_mismatch"]
    assert "recognize" in pdf["seconds"]
    assert lines[-1]["states"]["failed"] == 1


def test_profile_command_writes_the_file(corpus, tmp_path, monkeypatch, capsys):
    from tests.support.fake_stages import FakeStages

    config = tmp_path / "kh.yaml"
    config.write_text("admins: []\n")
    monkeypatch.setattr(bench_cmd, "make_stage_client", lambda s: FakeStages().client(tmp_path))
    out = tmp_path / "bench.jsonl"
    args = argparse.Namespace(dir=corpus, out=out, profile="native-standard", config=config)
    assert bench_cmd._bench(args) == 0
    written = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(written) == 3 and written[-1]["profile"] == "native-standard"
    assert json.loads(capsys.readouterr().out) == written[-1]
    bad = argparse.Namespace(dir=corpus, out=out, profile="nope", config=config)
    assert bench_cmd._bench(bad) == 2 and "unknown profile" in capsys.readouterr().out
    monkeypatch.setattr(bench_cmd, "make_stage_client", lambda s: None)
    assert bench_cmd._bench(args) == 2 and "KH_CONVERTER_URL" in capsys.readouterr().out
