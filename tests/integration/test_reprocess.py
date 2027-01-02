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
    chunk_rows,
    digest,
    drain,
    lane,
    main_lane,
    renditions,
    review_conn,
    submit_pdf,
)
from tests.integration.test_process_revision import admin as _admin
from tests.integration.test_process_revision import blobs as _blobs
from tests.integration.test_process_revision import fake as _fake
from tests.integration.test_rendition_definers import policies as _policies
from tests.support.fake_converter import DESCRIPTION, FakeConverter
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
                  kinds=("process_revision",), converter=fake.client(), processing_config=cfg,
                  describe_groups=load_settings().converter_describe_groups_set)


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
    # the conversion builds the index and activates it (plan 163, 3.7): no second job
    assert await drain(main_lane(indexer_pool, blobs)) == 0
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


# --- picture descriptions: retry and rollback (plan 130, 3.6) ---


@pytest.fixture
def describing(monkeypatch):
    """A converter that offers descriptions, listed for the audience ``all``; its model is down at first."""
    fake = FakeConverter("enrichment_failed")
    monkeypatch.setattr(reprocess_cmd, "make_converter_client", lambda settings: fake.client())
    monkeypatch.setenv("KH_CONVERTER_DESCRIBE_GROUPS", "all")
    return fake


def states(admin, doc: str) -> list[tuple]:
    return admin.execute(
        "SELECT state, coalesce((config ->> 'attempt')::int, 0), quality #>> '{metrics,enrichment,status}'"
        " FROM kh.renditions WHERE document_id = %s ORDER BY created_at", (doc,)).fetchall()


def active(admin, doc: str):
    return admin.execute("SELECT r.state, (r.config ->> 'attempt')::int FROM kh.documents d"
                         " JOIN kh.renditions r ON r.id = d.active_rendition WHERE d.id = %s",
                         (doc,)).fetchone()


async def run(admin, blobs, indexer_pool, fake) -> None:
    await drain(lane_for(indexer_pool, blobs, fake))
    await drain(main_lane(indexer_pool, blobs))


async def outage(admin, fresh_db, blobs, indexer_pool, fake, data=b"%PDF-1.7 outage", **kw) -> dict:
    """A document converted while the model was down: native text, enrichment failed, published."""
    got = submit_pdf(admin, fresh_db, data, **kw)
    await run(admin, blobs, indexer_pool, fake)
    assert states(admin, got["document_id"]) == [("passed", 0, "failed")]
    assert active(admin, got["document_id"]) == ("passed", 0)
    return got


async def test_retry_after_an_outage_activates_the_described_rendition(
    admin, fresh_db, policies, blobs, describing, indexer_pool, capsys
):
    got = await outage(admin, fresh_db, blobs, indexer_pool, describing)
    doc = got["document_id"]
    capsys.readouterr()
    assert await kh("reprocess", "--all") == 0  # a rendition with the current hash exists
    assert capsys.readouterr().out == "queued 0\n"

    describing.mode = "described"  # the model is back
    assert await kh("reprocess", "--all", "--retry-incomplete", "--dry-run") == 0
    assert capsys.readouterr().out == "would queue 1\n"
    assert queued_jobs(admin) == []
    assert await kh("reprocess", "--all", "--retry-incomplete") == 0
    assert capsys.readouterr().out == "queued 1\n"
    payload = admin.execute("SELECT payload FROM kh.index_jobs WHERE kind = 'process_revision'"
                            " AND state = 'queued'").fetchone()[0]
    assert payload == {"revision_id": got["revision_id"], "attempt": 1, "reprocess": True}

    await run(admin, blobs, indexer_pool, describing)
    assert states(admin, doc) == [("superseded", 0, "failed"), ("passed", 1, "complete")]
    assert active(admin, doc) == ("passed", 1)
    assert [r[0] for r in chunk_rows(admin, doc) if r[4].get("ai")] == [DESCRIPTION]
    capsys.readouterr()
    assert await kh("reprocess", "--all", "--retry-incomplete") == 0  # nothing failed any more
    assert capsys.readouterr().out == "queued 0\n"


async def test_a_metadata_only_revision_resolves_to_the_active_attempt(
    admin, fresh_db, policies, blobs, describing, indexer_pool, capsys
):
    data = b"%PDF-1.7 meta"
    got = await outage(admin, fresh_db, blobs, indexer_pool, describing, data=data)
    doc = got["document_id"]
    describing.mode = "described"
    assert await kh("reprocess", "--all", "--retry-incomplete") == 0
    await run(admin, blobs, indexer_pool, describing)
    assert active(admin, doc) == ("passed", 1)
    calls = len(describing.calls)

    again = submit_pdf(admin, fresh_db, data, title="A new title")  # same bytes, new metadata
    assert again["document_id"] == doc and again["revision_id"] != got["revision_id"]
    await run(admin, blobs, indexer_pool, describing)
    # the job found the active attempt: no conversion, no new rendition, the revision published with it
    assert len(describing.calls) == calls
    assert states(admin, doc) == [("superseded", 0, "failed"), ("passed", 1, "complete")]
    assert admin.execute("SELECT published_revision FROM kh.documents WHERE id = %s",
                         (doc,)).fetchone() == (uuid.UUID(again["revision_id"]),)
    assert active(admin, doc) == ("passed", 1)
    assert [r[0] for r in chunk_rows(admin, doc) if r[4].get("ai")] == [DESCRIPTION]


async def test_a_failed_retry_is_deleted_and_can_be_retried(
    admin, fresh_db, policies, blobs, describing, indexer_pool, capsys
):
    got = await outage(admin, fresh_db, blobs, indexer_pool, describing)
    doc = got["document_id"]
    describing.mode = "failure"  # the retry's conversion fails
    assert await kh("reprocess", "--all", "--retry-incomplete") == 0
    await run(admin, blobs, indexer_pool, describing)
    # the failed attempt hides nothing: it is gone, the published rendition stays
    assert states(admin, doc) == [("passed", 0, "failed")]
    assert active(admin, doc) == ("passed", 0)

    describing.mode = "described"
    capsys.readouterr()
    assert await kh("reprocess", "--all", "--retry-incomplete") == 0
    assert capsys.readouterr().out == "queued 1\n"
    await run(admin, blobs, indexer_pool, describing)
    assert states(admin, doc) == [("superseded", 0, "failed"), ("passed", 1, "complete")]


async def test_an_accepted_degraded_document_stays_as_it_is(
    admin, fresh_db, policies, blobs, describing, indexer_pool, capsys
):
    describing.mode = "ai_only"  # no text of its own: held for review
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 ai only")
    doc, rev = got["document_id"], got["revision_id"]
    await run(admin, blobs, indexer_pool, describing)
    assert states(admin, doc) == [("degraded", 0, "complete")]
    with review_conn(fresh_db) as review:
        review.execute("SELECT kh.publish_revision(%s, %s, '', %s, true)",
                       (rev, digest(admin, rev), admin.execute(
                           "SELECT id FROM kh.renditions WHERE document_id = %s", (doc,)).fetchone()[0]))
    await drain(main_lane(indexer_pool, blobs))
    assert active(admin, doc) == ("degraded", 0)
    capsys.readouterr()
    for extra in ([], ["--retry-incomplete"], ["--retry-failed"]):
        assert await kh("reprocess", "--all", *extra) == 0
        assert capsys.readouterr().out == "queued 0\n", extra
    assert queued_jobs(admin) == []
    assert [r[0] for r in chunk_rows(admin, doc)] == [DESCRIPTION]


async def test_turning_the_feature_off_and_reprocessing_restores_the_native_rendition(
    admin, fresh_db, policies, blobs, describing, indexer_pool, monkeypatch, capsys
):
    describing.mode = "described"
    monkeypatch.setenv("KH_CONVERTER_DESCRIBE_GROUPS", "")  # off: a native conversion
    got = await converted(admin, fresh_db, blobs, indexer_pool, describing)
    doc = got["document_id"]
    native = admin.execute("SELECT id, config_hash FROM kh.renditions WHERE document_id = %s",
                           (doc,)).fetchone()
    assert not any(r[4].get("ai") for r in chunk_rows(admin, doc))

    monkeypatch.setenv("KH_CONVERTER_DESCRIBE_GROUPS", "all")  # on
    capsys.readouterr()
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 1\n"
    await run(admin, blobs, indexer_pool, describing)
    assert states(admin, doc) == [("superseded", 0, None), ("passed", 0, "complete")]
    assert any(r[4].get("ai") for r in chunk_rows(admin, doc))
    calls = len(describing.calls)

    monkeypatch.setenv("KH_CONVERTER_DESCRIBE_GROUPS", "")  # off again
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 1\n"  # the native rendition is superseded: not current
    await run(admin, blobs, indexer_pool, describing)
    assert len(describing.calls) == calls  # restored, not converted again
    assert states(admin, doc) == [("passed", 0, None), ("superseded", 0, "complete")]
    assert admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s",
                         (doc,)).fetchone() == (native[0],)
    assert {r[5] for r in chunk_rows(admin, doc)} == {native[0]}
    assert not any(r[4].get("ai") for r in chunk_rows(admin, doc))
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 0\n"


async def test_the_hash_is_per_audience_in_one_run(
    admin, fresh_db, policies, blobs, describing, indexer_pool, monkeypatch, capsys
):
    describing.mode = "described"
    monkeypatch.setenv("KH_CONVERTER_DESCRIBE_GROUPS", "")
    a = await converted(admin, fresh_db, blobs, indexer_pool, describing, data=b"%PDF-1.7 a",
                        ref="drive:specs/a")
    b = await converted(admin, fresh_db, blobs, indexer_pool, describing, data=b"%PDF-1.7 b",
                        ref="drive:specs/b")
    admin.execute("INSERT INTO kh.groups (name) VALUES ('hr') ON CONFLICT DO NOTHING")
    admin.execute("UPDATE kh.documents SET audience = 'hr' WHERE id = %s", (b["document_id"],))
    monkeypatch.setenv("KH_CONVERTER_DESCRIBE_GROUPS", "all")
    capsys.readouterr()
    # only the listed audience changed its hash; the other keeps its rendition
    assert await kh("reprocess", "--all", "--dry-run") == 0
    assert capsys.readouterr().out == "would queue 1\n"
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 1\n"
    assert queued_jobs(admin) == [a["revision_id"]]
    # listing both audiences queues the other one too
    monkeypatch.setenv("KH_CONVERTER_DESCRIBE_GROUPS", "all,hr")
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 1\n"
    assert sorted(queued_jobs(admin)) == sorted([a["revision_id"], b["revision_id"]])


async def test_marking_a_described_group_local_only_reprocesses_it_without_descriptions(
    admin, fresh_db, policies, blobs, describing, indexer_pool, monkeypatch, tmp_path, capsys
):
    """plan 128 with plan 130 (merge-main-2): a mark, applied or only in kh.yaml, ends the descriptions."""
    describing.mode = "described"
    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 to be marked")
    doc = got["document_id"]
    await run(admin, blobs, indexer_pool, describing)
    assert states(admin, doc) == [("passed", 0, "complete")]

    marked = tmp_path / "marked.yaml"
    marked.write_text("people: {a: a@example.com}\n"
                      "groups: {all: {members: [a], approvers: [a], local_only: true}}\n")
    monkeypatch.setenv("KH_CONFIG_FILE", str(marked))  # marked in kh.yaml, setup not run yet
    capsys.readouterr()
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 1\n"
    groups = {**KH_CONFIG.groups, "all": KH_CONFIG.groups["all"].model_copy(update={"local_only": True})}
    cfg = ProcessingConfig.from_settings(load_settings())
    worker = Worker(indexer_pool, None, FakeEmbedder(1024), KH_CONFIG.model_copy(update={"groups": groups}),
                    blobs, chunker_version=1, kinds=("process_revision",), converter=describing.client(),
                    processing_config=cfg, describe_groups=load_settings().converter_describe_groups_set)
    await drain(worker)
    await drain(main_lane(indexer_pool, blobs))
    assert describing.calls[-1]["params"].get("describe") is None
    assert states(admin, doc) == [("superseded", 0, "complete"), ("passed", 0, None)]
    assert not any(r[4].get("ai") for r in chunk_rows(admin, doc))
    for extra in ([], ["--retry-incomplete"]):
        assert await kh("reprocess", "--all", *extra) == 0
        assert capsys.readouterr().out == "queued 0\n", extra

    # applied in the database while kh.yaml no longer marks it (declassify not run): still no descriptions
    admin.execute("UPDATE kh.groups SET local_only = true WHERE name = 'all'")
    monkeypatch.setenv("KH_CONFIG_FILE", str(tmp_path / "kh.yaml"))
    for extra in ([], ["--retry-incomplete"]):
        assert await kh("reprocess", "--all", *extra) == 0
        assert capsys.readouterr().out == "queued 0\n", extra


# --- pending updates and the text check (plan 142, 3.2) ---


async def lanes(admin, blobs, indexer_pool, fake) -> None:
    await drain(lane_for(indexer_pool, blobs, fake))
    await drain(main_lane(indexer_pool, blobs))


async def with_update(admin, fresh_db, blobs, indexer_pool, fake, *datas: bytes, **kw) -> dict:
    """A published document and one pending update per content in ``datas``, all converted.

    The updates convert to a degraded rendition, which the policy holds for an approver.
    """
    got = await converted(admin, fresh_db, blobs, indexer_pool, fake)
    updates = [submit_pdf(admin, fresh_db, d, **kw) for d in datas]
    assert {u["document_id"] for u in updates} == {got["document_id"]}
    fake.mode = "partial"
    await lanes(admin, blobs, indexer_pool, fake)
    fake.mode = "success"
    assert {s for (s,) in admin.execute("SELECT state FROM kh.document_revisions WHERE id = ANY(%s::uuid[])",
                                        ([u["revision_id"] for u in updates],)).fetchall()} == {"pending"}
    return {**got, "updates": [u["revision_id"] for u in updates]}


async def test_reprocess_covers_a_pending_update_of_other_content(
    admin, fresh_db, policies, blobs, converter, indexer_pool, capsys
):
    got = await with_update(admin, fresh_db, blobs, indexer_pool, converter, b"%PDF-1.7 update")
    capsys.readouterr()
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 0\n"  # both have a rendition with the current hash
    converter.info = {**converter.info, "kh_convert": "9.9.9"}
    assert await kh("reprocess", "--all", "--dry-run") == 0
    assert capsys.readouterr().out == "would queue 2\n"
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 2\n"
    assert queued_jobs(admin) == [got["revision_id"], got["updates"][0]]  # by creation time
    assert await kh("reprocess", "--all") == 0  # queued jobs are not queued twice
    assert capsys.readouterr().out == "queued 0\n"


async def test_reprocess_queues_one_conversion_when_only_the_title_differs(
    admin, fresh_db, policies, blobs, converter, indexer_pool, capsys
):
    got = await converted(admin, fresh_db, blobs, indexer_pool, converter)
    again = submit_pdf(admin, fresh_db, b"%PDF-1.7 rp", title="Another title")  # not converted: pending
    assert again["document_id"] == got["document_id"] and again["revision_id"] != got["revision_id"]
    capsys.readouterr()
    converter.info = {**converter.info, "kh_convert": "9.9.9"}
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 1\n"
    # the title revision's own job was queued by its submission; reprocess added only the published one
    assert queued_jobs(admin) == [again["revision_id"], got["revision_id"]]


async def test_reprocess_queues_one_conversion_per_content_of_the_pending_updates(
    admin, fresh_db, policies, blobs, converter, indexer_pool, capsys
):
    got = await with_update(admin, fresh_db, blobs, indexer_pool, converter,
                            b"%PDF-1.7 update one", b"%PDF-1.7 update two", b"%PDF-1.7 update two")
    capsys.readouterr()
    converter.info = {**converter.info, "kh_convert": "9.9.9"}
    assert await kh("reprocess", "--all", "--dry-run") == 0
    assert capsys.readouterr().out == "would queue 3\n"  # the published content, and two other contents
    assert await kh("reprocess", "--all", "--limit", "1") == 0
    assert capsys.readouterr().out == "queued 1\n"
    assert queued_jobs(admin) == [got["revision_id"]]
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 2\n"
    assert len(queued_jobs(admin)) == 3


@pytest.mark.parametrize("update_first", [False, True])
async def test_a_failing_pending_update_leaves_the_new_rendition_of_the_published_content_active(
    admin, fresh_db, policies, blobs, converter, indexer_pool, capsys, update_first
):
    got = await converted(admin, fresh_db, blobs, indexer_pool, converter)
    doc, rev = got["document_id"], got["revision_id"]
    converter.mode = "failure"
    update = submit_pdf(admin, fresh_db, b"%PDF-1.7 broken update", policy="auto")  # would publish by itself
    assert update["document_id"] == doc
    await lanes(admin, blobs, indexer_pool, converter)
    converter.mode = "success"
    converter.info = {**converter.info, "kh_convert": "9.9.9"}
    capsys.readouterr()
    assert await kh("reprocess", "--all", "--retry-failed") == 0
    assert capsys.readouterr().out == "queued 2\n"
    order = [update["revision_id"], rev] if update_first else [rev, update["revision_id"]]
    admin.execute("DELETE FROM kh.index_jobs WHERE kind = 'process_revision' AND state = 'queued'")
    for r in order:
        admin.execute("INSERT INTO kh.index_jobs (kind, payload) VALUES ('process_revision', %s::jsonb)",
                      (json.dumps({"revision_id": r}),))
    runner = lane_for(indexer_pool, blobs, converter)
    for r in order:
        converter.mode = "failure" if r == update["revision_id"] else "success"
        assert await runner.run_once()
    await drain(main_lane(indexer_pool, blobs))
    assert admin.execute("SELECT published_revision FROM kh.documents WHERE id = %s",
                         (doc,)).fetchone() == (uuid.UUID(rev),)
    newest = admin.execute("SELECT id FROM kh.renditions WHERE document_id = %s AND state = 'passed'"
                           " ORDER BY created_at DESC", (doc,)).fetchall()
    assert len(newest) == 1
    assert admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s",
                         (doc,)).fetchone() == newest[0]
    assert {r[5] for r in chunk_rows(admin, doc)} == {newest[0][0]}
    assert admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s",
                         (update["revision_id"],)).fetchone() == ("pending",)


async def test_a_reprocess_that_ends_unreadable_keeps_the_active_rendition_and_the_chunks(
    admin, fresh_db, policies, blobs, converter, indexer_pool, capsys
):
    got = await converted(admin, fresh_db, blobs, indexer_pool, converter)
    doc = got["document_id"]
    active_before = admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s",
                                  (doc,)).fetchone()
    chunks_before = chunk_rows(admin, doc)
    converter.mode = "unreadable"
    converter.info = {**converter.info, "kh_convert": "9.9.9"}
    capsys.readouterr()
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 1\n"
    await lanes(admin, blobs, indexer_pool, converter)
    assert [s for s, _q, _j in renditions(admin, doc)] == ["passed", "failed"]
    assert admin.execute("SELECT active_rendition FROM kh.documents WHERE id = %s",
                         (doc,)).fetchone() == active_before
    assert chunk_rows(admin, doc) == chunks_before


async def test_a_pending_document_with_an_old_passed_extraction_cannot_be_approved_after_an_unreadable_one(
    admin, fresh_db, policies, blobs, converter, indexer_pool, capsys
):
    from tests.integration.test_publish_definers import UNUSABLE, error_of, publish5

    got = submit_pdf(admin, fresh_db, b"%PDF-1.7 pending only", policy="manual")
    doc, rev = got["document_id"], got["revision_id"]
    await lanes(admin, blobs, indexer_pool, converter)
    (old,) = [r[0] for r in admin.execute("SELECT id FROM kh.renditions WHERE document_id = %s",
                                          (doc,)).fetchall()]
    # an extraction made before the check: passed, without its figures
    admin.execute("UPDATE kh.renditions SET quality = quality #- '{metrics,text_integrity}' WHERE id = %s",
                  (old,))
    converter.mode = "unreadable"
    converter.info = {**converter.info, "kh_convert": "9.9.9"}
    capsys.readouterr()
    assert await kh("reprocess", "--all") == 0
    assert capsys.readouterr().out == "queued 1\n"
    await lanes(admin, blobs, indexer_pool, converter)
    states = admin.execute("SELECT id, state FROM kh.renditions WHERE document_id = %s ORDER BY created_at",
                           (doc,)).fetchall()
    assert [s for _i, s in states][-1] == "failed"
    new = states[-1][0]
    assert admin.execute("SELECT state FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone() == (
        "pending",)
    with review_conn(fresh_db) as review:
        for rendition in (str(new), str(old)):
            assert error_of(lambda r=rendition: publish5(review, rev, digest(admin, rev), r)) == UNUSABLE
            assert error_of(lambda r=rendition: publish5(review, rev, digest(admin, rev), r, accept=True)
                            ) == UNUSABLE
    assert admin.execute("SELECT published_revision FROM kh.documents WHERE id = %s", (doc,)).fetchone() == (
        None,)
