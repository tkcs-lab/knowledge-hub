"""kh reprocess and kh renditions: convert again after an upgrade, show the renditions (plan 111)."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from knowledge_hub.admin import reprocess_cmd
from knowledge_hub.cli import main
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.processing.config import ProcessingConfig
from knowledge_hub.settings import load_settings
from tests.integration.test_process_revision import (
    CFG,
    PDF,
    drain,
    lane,
    main_lane,
    renditions,
    submit_pdf,
)
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_process_revision import blobs as _blobs
from tests.integration.test_process_revision import fake as _fake
from tests.integration.test_rendition_definers import policies as _policies
from tests.support.fake_converter import FakeConverter
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG

pytestmark = pytest.mark.integration
admin = _admin
policies = _policies
blobs = _blobs
fake = _fake


@pytest.fixture(autouse=True)
def env(fresh_db, monkeypatch, tmp_path):
    config = tmp_path / "kh.yaml"
    config.write_text("admins: []\n")
    monkeypatch.setenv("KH_CONFIG_FILE", str(config))
    monkeypatch.setenv("KH_DB_HOST", str(fresh_db.sock))
    monkeypatch.setenv("KH_DB_PORT", "5432")
    monkeypatch.setenv("KH_DB_NAME", FRESH_DB)
    monkeypatch.setenv("KH_PROCESSING_MAX_PAGES", str(CFG.max_pages))
    monkeypatch.setenv("KH_PROCESSING_MAX_TOKENS", str(CFG.max_tokens))
    monkeypatch.setenv("KH_PROCESSING_DOCUMENT_TIMEOUT", str(CFG.document_timeout))
    monkeypatch.setenv("KH_PROCESSING_OCR_LANG", CFG.ocr_lang)


@pytest.fixture
def converter(monkeypatch, fake):
    monkeypatch.setattr(reprocess_cmd, "make_converter_client", lambda settings: fake.client())
    return fake


async def kh(*argv: str) -> int:
    return await asyncio.to_thread(main, list(argv))


def lane_for(indexer_pool, blobs, fake: FakeConverter) -> Worker:
    cfg = ProcessingConfig.from_settings(load_settings())
    return Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG, blobs, chunker_version=1,
                  kinds=("process_revision",), converter=fake.client(), processing_config=cfg)


def queued_jobs(admin) -> list[str]:
    return [r[0] for r in admin.execute(
        "SELECT payload ->> 'revision_id' FROM kh.index_jobs WHERE kind = 'process_revision'"
        " AND state = 'queued' ORDER BY id").fetchall()]


async def converted(admin, fresh_db, blobs, indexer_pool, fake, data=b"%PDF-1.7 rp", **kw) -> dict:
    got = submit_pdf(admin, fresh_db, data, **kw)
    await drain(lane(indexer_pool, blobs, fake))
    await drain(main_lane(indexer_pool, blobs))
    assert [s for s, _q, _j in renditions(admin, got["document_id"])] == ["passed"]
    return got


async def test_reprocess_with_a_new_configuration_activates_a_passed_rendition(
    admin, fresh_db, policies, blobs, converter, indexer_pool, monkeypatch, capsys
):
    got = await converted(admin, fresh_db, blobs, indexer_pool, converter)
    doc = got["document_id"]
    (old_id,) = [r[0] for r in admin.execute("SELECT id FROM kh.renditions WHERE document_id = %s",
                                             (doc,)).fetchall()]
    assert admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s",
                         (doc,)).fetchone() == (old_id,)
    capsys.readouterr()

    monkeypatch.setenv("KH_PROCESSING_MAX_TOKENS", "256")
    assert await kh("reprocess", "--doc", f"doc:{doc}", "--dry-run") == 0
    assert capsys.readouterr().out == "would queue 1\n"
    assert queued_jobs(admin) == []
    assert await kh("reprocess", "--doc", f"doc:{doc}") == 0
    assert capsys.readouterr().out == "queued 1\n"
    assert queued_jobs(admin) == [got["revision_id"]]

    assert await drain(lane_for(indexer_pool, blobs, converter)) == 1
    assert await drain(main_lane(indexer_pool, blobs)) == 1
    states = admin.execute("SELECT id, state FROM kh.renditions WHERE document_id = %s ORDER BY created_at",
                           (doc,)).fetchall()
    assert [s for _i, s in states] == ["superseded", "passed"]
    new_id = states[1][0]
    assert new_id != old_id
    # no new approval: the same revision stays published, now with the new rendition
    assert admin.execute("SELECT published_revision, active_rendition FROM kh.documents WHERE id = %s",
                         (doc,)).fetchone() == (uuid.UUID(got["revision_id"]), new_id)
    assert admin.execute("SELECT count(*) FROM kh.document_revisions WHERE document_id = %s",
                         (doc,)).fetchone() == (1,)
    assert {r[0] for r in admin.execute("SELECT rendition_id FROM kh.chunks WHERE document_id = %s",
                                        (doc,)).fetchall()} == {new_id}


async def test_reprocess_with_an_unchanged_configuration_queues_nothing(
    admin, fresh_db, policies, blobs, converter, indexer_pool, capsys
):
    await converted(admin, fresh_db, blobs, indexer_pool, converter)
    capsys.readouterr()
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 0\n"
    assert queued_jobs(admin) == []


async def test_reprocess_retry_failed_requeues(
    admin, fresh_db, policies, blobs, converter, indexer_pool, capsys
):
    converter.mode = "failure"
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 failing")
    await drain(lane(indexer_pool, blobs, converter))
    doc = got["document_id"]
    assert [s for s, _q, _j in renditions(admin, doc)] == ["failed"]
    capsys.readouterr()

    assert await kh("reprocess", "--all") == 0  # a failed rendition with the current configuration exists
    assert capsys.readouterr().out == "queued 0\n"
    assert await kh("reprocess", "--all", "--retry-failed", "--dry-run") == 0
    assert capsys.readouterr().out == "would queue 1\n"
    assert [s for s, _q, _j in renditions(admin, doc)] == ["failed"]  # a dry run deletes nothing
    assert await kh("reprocess", "--all", "--retry-failed") == 0
    assert capsys.readouterr().out == "queued 1\n"
    assert renditions(admin, doc) == []
    assert queued_jobs(admin) == [got["revision_id"]]

    converter.mode = "success"
    assert await drain(lane_for(indexer_pool, blobs, converter)) == 1
    assert [s for s, _q, _j in renditions(admin, doc)] == ["passed"]


async def test_reprocess_cancel_queued(admin, fresh_db, policies, blobs, converter, capsys):
    a = submit_pdf(admin, fresh_db, b"%PDF-1.7 a", ref="drive:specs/a")
    b = submit_pdf(admin, fresh_db, b"%PDF-1.7 b", ref="drive:specs/b")
    assert sorted(queued_jobs(admin)) == sorted([a["revision_id"], b["revision_id"]])
    admin.execute("INSERT INTO kh.index_jobs (kind, payload) VALUES ('index_document', '{}'::jsonb)")
    capsys.readouterr()
    assert await kh("reprocess", "--cancel-queued") == 0
    assert capsys.readouterr().out == "cancelled 2\n"
    assert queued_jobs(admin) == []
    other = admin.execute("SELECT count(*) FROM kh.index_jobs WHERE kind = 'index_document'").fetchone()
    assert other[0] >= 1  # other kinds stay


async def test_reprocess_limit_and_selection(
    admin, fresh_db, policies, blobs, converter, indexer_pool, capsys
):
    for n in range(3):
        data = f"%PDF-1.7 n{n}".encode()
        await converted(admin, fresh_db, blobs, indexer_pool, converter, data=data, ref=f"drive:specs/{n}")
    capsys.readouterr()
    converter.info = {**converter.info, "kh_convert": "9.9.9"}  # an upgraded converter
    assert await kh("reprocess", "--content-type", "text/markdown") == 0
    assert capsys.readouterr().out == "queued 0\n"
    assert await kh("reprocess", "--content-type", PDF, "--limit", "2") == 0
    assert capsys.readouterr().out == "queued 2\n"
    assert await kh("reprocess", "--all") == 0  # the two already queued are not queued twice
    assert capsys.readouterr().out == "queued 1\n"
    assert await kh("reprocess") == 2
    assert await kh("reprocess", "--all", "--doc", f"doc:{uuid.uuid4()}") == 2
    assert await kh("reprocess", "--doc", "nope") == 2


async def test_reprocess_needs_the_converter(admin, fresh_db, policies, capsys):
    assert await kh("reprocess", "--all") == 2
    assert "KH_CONVERTER_URL" in capsys.readouterr().out


async def test_renditions_list_prints_no_content(
    admin, fresh_db, policies, blobs, converter, indexer_pool, capsys
):
    got = await converted(admin, fresh_db, blobs, indexer_pool, converter)
    doc = got["document_id"]
    capsys.readouterr()
    assert await kh("renditions", "list", "--doc", f"doc:{doc}") == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["state"] == "passed" and row["document"] == f"doc:{doc}"
    assert set(row["artifacts"]) == {"markdown", "document", "chunks"}
    assert all(set(ref) == {"key", "sha256", "size"} for ref in row["artifacts"].values())
    assert "őrző" not in lines[0] and "leltárt" not in lines[0]  # nothing of the extracted text

    assert await kh("renditions", "list", "--state", "failed") == 0
    assert capsys.readouterr().out == ""
    assert await kh("renditions", "show", row["id"]) == 0
    assert json.loads(capsys.readouterr().out) == row
    assert await kh("renditions", "show", str(uuid.uuid4())) == 1
    assert await kh("renditions", "show", "nope") == 2
