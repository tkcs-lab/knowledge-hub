"""The upgrade from release 0.13.1 and ``kh processing backfill`` (plan 163, 3.12).

A database migrated to 0031 only and an object store written with the statements of that release
(``tests/support/seed_0131.py``) are migrated to the head. Scenarios: "Dry run" and "Registration and way
back" of the requirement "Old results can be registered". Every document is synthetic.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest
from starlette.responses import JSONResponse

from knowledge_hub import cli
from knowledge_hub.admin import processing_cmd
from knowledge_hub.db.migrate import migrate
from knowledge_hub.db.pool import make_indexer_pool
from knowledge_hub.embed.base import FakeEmbedder
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.processing import backfill, fingerprints
from knowledge_hub.processing import stages as staged
from knowledge_hub.revisions import object_queue
from knowledge_hub.search.sql import SearchFilters, build_search_query
from tests.integration.test_process_revision import drain
from tests.support import seed_0131
from tests.support.blobs import MemoryBlobStore
from tests.support.fake_converter import FakeConverter
from tests.support.fake_stages import FakeStages
from tests.support.pg import FRESH_DB
from tests.support.principals import KH_CONFIG

pytestmark = pytest.mark.integration

NEW_KEYS = {"assessment", "index_ready", "hold_reason", "candidate"}  # what 0035 adds to a citation
QUERIES = ("zebra", "lantern", "ledger", "payroll", "sundial", "harbour", "budget", "ligature", "chart")
# (audiences, zone) of the callers whose results are compared
CALLERS = {
    "all": ("all", "public"),
    "all and hr, local": ("all,hr", "local"),
    "hr, public": ("hr", "public"),
    "nobody": ("", "public"),
}
TABLES = ("documents", "document_revisions", "chunks", "renditions", "index_jobs", "object_deletions")
# what the registration must leave alone: every table but renditions.recognition_id and recognitions
UNTOUCHED = ("documents", "document_revisions", "chunks", "index_jobs", "object_deletions", "audit_events")


# --- connections and snapshots ---------------------------------------------------------------------------


def admin(cluster) -> psycopg.Connection:
    return psycopg.connect(cluster.admin_dsn(FRESH_DB), autocommit=True)


def as_role(
    cluster,
    role: str,
    audiences: str = "all",
    zone: str = "public",
    sub: str = "u:alice@example.test",
    ptype: str = "claude_client",
) -> psycopg.Connection:
    conn = psycopg.connect(cluster.dsn(role, FRESH_DB), autocommit=True)
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false), set_config('kh.principal_type', %s, false),"
        " set_config('kh.sub', %s, false), set_config('kh.policy', '', false),"
        " set_config('kh.zone', %s, false)",
        (audiences, ptype, sub, zone),
    )
    return conn


def search(conn: psycopg.Connection, query: str, vector: bool) -> list[tuple]:
    authorities = [a for (a,) in conn.execute("SELECT name FROM kh.authority ORDER BY name")]
    filters = SearchFilters(
        query=query,
        query_vector=FakeEmbedder()._one(query) if vector else None,
        embedding_model=FakeEmbedder.model,
        authorities=authorities,
    )
    sql, params = build_search_query(filters)
    cur = conn.execute(sql, params)
    cols = [c.name for c in cur.description]
    rows = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    return [
        (str(r["document_id"]), str(r["rendition_id"]), r["text"], str(r["heading_path"]), r["page_from"])
        for r in rows
        if r["id"] is not None
    ]


def snapshot(cluster) -> dict[str, Any]:
    """What readers get: searches (keyword and vector), chunk and document reads, citations, and the
    rights and zone answers, for each caller of ``CALLERS``."""
    out: dict[str, Any] = {}
    for label, (audiences, zone) in CALLERS.items():
        with as_role(cluster, "kh_app", audiences, zone) as conn:
            docs = conn.execute(
                "SELECT id, title, state, published_revision, active_rendition, audience, authority"
                " FROM kh.documents ORDER BY id"
            ).fetchall()
            out[label] = {
                "searches": {f"{q}/{v}": search(conn, q, v) for q in QUERIES for v in (False, True)},
                "chunks": conn.execute(
                    "SELECT document_id, revision_id, ordinal, heading_path, text, page_from, page_to,"
                    " rendition_id, audience, authority, embedding::text FROM kh.chunks"
                    " ORDER BY document_id, ordinal"
                ).fetchall(),
                "documents": docs,
                "citations": {
                    str(d[0]): {
                        k: v
                        for k, v in conn.execute("SELECT kh.published_revision(%s)", (d[0],))
                        .fetchone()[0]
                        .items()
                        if k not in NEW_KEYS
                    }
                    for d in docs
                    if d[2] == "published"
                },
                "zone": [
                    conn.execute("SELECT kh.zone_allows(%s), kh.can_read(%s)", (g, g)).fetchone()
                    for g in ("all", "hr", "mgmt")
                ],
            }
    return out


def digest(conn: psycopg.Connection, table: str, exclude: str = "") -> str:
    """A hash of every row of ``kh.<table>``, optionally without the named columns."""
    cols = "t" if not exclude else f"(to_jsonb(t) - '{exclude}')"
    return conn.execute(
        f"SELECT md5(coalesce(string_agg({cols}::text, '|' ORDER BY {cols}::text), '')) FROM kh.{table} t"
    ).fetchone()[0]


def digests(conn: psycopg.Connection, *tables: str) -> dict[str, str]:
    return {t: digest(conn, t) for t in tables}


def object_hashes(blobs: MemoryBlobStore) -> dict[str, str]:
    return {k: hashlib.sha256(v[0]).hexdigest() for k, v in blobs.objects.items()}


# --- fixtures -------------------------------------------------------------------------------------------


@dataclass
class Old:
    cluster: Any
    dsn: str
    blobs: MemoryBlobStore
    seeded: seed_0131.Seeded
    before: dict[str, Any]
    hashes: dict[str, str]


@pytest.fixture
def old(fresh_db) -> Old:
    """A 0.13.1 database and object store, with what readers saw before the upgrade."""
    dsn = seed_0131.blank_0131(fresh_db)
    blobs = MemoryBlobStore()
    with admin(fresh_db) as conn:
        seeded = seed_0131.seed(conn, blobs)
    return Old(fresh_db, dsn, blobs, seeded, snapshot(fresh_db), object_hashes(blobs))


@pytest.fixture
def upgraded(old: Old) -> Old:
    migrate(old.dsn)
    return old


@pytest.fixture
async def pool(upgraded, db_settings):
    pool = make_indexer_pool(db_settings)
    await pool.open(wait=True)
    try:
        yield pool
    finally:
        await pool.close()


def ids(old: Old, *names: str) -> list[str]:
    return [old.seeded.renditions[n] for n in names]


REGISTERED = ("accepted", "held", "held_update", "pending", "repaired", "pictures", "local", "indexjob")
NOT_REGISTERED = {"failed": "no_native", "withdrawn": "withdrawn"}


def recognitions(conn: psycopg.Connection) -> list[tuple]:
    return conn.execute(
        "SELECT r.id::text, r.document_id::text, r.kind, r.profile, r.state, r.attempt, r.fingerprint,"
        " r.native_sha256, r.result_id, r.artifacts, r.diagnostics, n.id::text"
        " FROM kh.recognitions r LEFT JOIN kh.renditions n ON n.recognition_id = r.id ORDER BY n.id"
    ).fetchall()


# --- the stored documents are readable ---------------------------------------------------------------------


def test_the_stored_native_documents_load_in_docling_core(old: Old):
    """Stop condition of the phase: a native document of 0.13.1 must be readable by docling-core 2.110.0."""
    from docling_core.types.doc import DoclingDocument

    seen = 0
    with admin(old.cluster) as conn:
        for (artifacts,) in conn.execute("SELECT artifacts FROM kh.renditions WHERE artifacts ? 'document'"):
            raw = gzip.decompress(old.blobs.objects[artifacts["document"]["key"]][0])
            assert DoclingDocument.model_validate_json(raw).texts
            seen += 1
    assert seen == len(REGISTERED) + 1  # the withdrawn one has its file too


# --- the upgrade changes nothing a reader sees --------------------------------------------------------------


def test_the_migrations_change_no_search_read_citation_right_or_zone_result(upgraded: Old):
    assert upgraded.before["all"]["searches"]["zebra/False"]  # the comparison is not empty
    assert upgraded.before["all and hr, local"]["searches"]["payroll/True"]
    assert snapshot(upgraded.cluster) == upgraded.before


def test_the_migrations_keep_every_original_and_artifact(upgraded: Old):
    assert object_hashes(upgraded.blobs) == upgraded.hashes
    for name, data in upgraded.seeded.originals.items():
        key = f"docs/{upgraded.seeded.documents[name]}/rev1/{hashlib.sha256(data).hexdigest()}"
        assert key in upgraded.blobs.objects or name == "held_update"


async def test_nothing_is_queued_except_the_builds_of_pending_revisions(upgraded: Old, pool, tmp_path):
    with admin(upgraded.cluster) as conn:
        assert conn.execute("SELECT kind, state FROM kh.index_jobs").fetchall() == [
            ("index_document", "queued")
        ]
    worker = Worker(pool, None, FakeEmbedder(1024), KH_CONFIG, upgraded.blobs, embed_provider="fake")
    assert await worker.queue_pending_builds() == 2
    with admin(upgraded.cluster) as conn:
        jobs = conn.execute(
            "SELECT kind, payload ->> 'rendition_id' FROM kh.index_jobs ORDER BY id"
        ).fetchall()
    # the job 0.13.1 left, then the pending revision and the held update (also a pending revision)
    assert jobs[0] == ("index_document", None)
    assert {j[1] for j in jobs[1:]} == set(ids(upgraded, "pending", "held_update"))
    assert {j[0] for j in jobs[1:]} == {"build_index"}


def test_the_upgrade_marks_no_queued_job_as_an_ingestion_and_requests_nothing(old: Old):
    """Review finding F26: a ``process_revision`` job that 0.13.1 queued (its payload as that release wrote
    it, ``{"revision_id": ...}``) for a pending revision without a text is never read as the ingestion of a
    new revision. The migration adds the mark without a value, queues nothing and requests nothing."""
    rev = old.seeded.revisions["failed"]
    with admin(old.cluster) as conn:
        (job,) = conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload) VALUES ('process_revision', %s::jsonb) RETURNING id",
            (json.dumps({"revision_id": rev}),),
        ).fetchone()
        before = conn.execute("SELECT id, kind, payload, state FROM kh.index_jobs ORDER BY id").fetchall()
    migrate(old.dsn)
    with admin(old.cluster) as conn:
        after = conn.execute("SELECT id, kind, payload, state FROM kh.index_jobs ORDER BY id").fetchall()
        assert after == before
        assert conn.execute("SELECT count(*) FROM kh.index_jobs WHERE ingest_revision_id IS NOT NULL"
                            ).fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM kh.enhancements").fetchone()[0] == 0
    assert job in {j[0] for j in before}


def test_a_retry_of_a_revision_that_failed_under_0131_carries_no_ingestion_mark(upgraded: Old):
    """fix-9 E: the revision is pending, processed and without a text, as a post-0046 failed ingestion is;
    it has no marked job, so kh.queue_ingestion_retry never marks its retry as the ingestion."""
    rev = upgraded.seeded.revisions["failed"]
    with admin(upgraded.cluster) as conn:
        (state,) = conn.execute("SELECT state FROM kh.document_revisions WHERE id = %s", (rev,)).fetchone()
        assert state == "pending"
        (answer,) = conn.execute("SELECT kh.queue_ingestion_retry(%s, '{}'::jsonb)", (rev,)).fetchone()
        assert answer["ingestion"] is False
        mark, payload = conn.execute(
            "SELECT ingest_revision_id, payload FROM kh.index_jobs WHERE id = %s", (answer["job"],)
        ).fetchone()
        assert mark is None and payload["reprocess"] is True


async def test_a_job_queued_by_0131_may_not_request_an_enhancement(upgraded: Old, pool):
    from knowledge_hub.indexer import process_revision as pr

    rev = upgraded.seeded.revisions["failed"]
    with admin(upgraded.cluster) as conn:
        # the same row as 0.13.1 wrote it; a retry keeps the row, so it stays without a mark
        (job,) = conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload) VALUES ('process_revision', %s::jsonb) RETURNING id",
            (json.dumps({"revision_id": rev}),),
        ).fetchone()
    assert await pr._may_request(pool, job, rev, {"revision_id": rev}) is False
    assert await pr._may_request(pool, None, rev, {"revision_id": rev}) is False


async def test_approving_the_pending_revision_works_after_the_upgrade(upgraded: Old, pool):
    s = upgraded.seeded
    worker = Worker(pool, None, FakeEmbedder(1024), KH_CONFIG, upgraded.blobs, embed_provider="fake")
    await worker.queue_pending_builds()
    await drain(worker)
    with admin(upgraded.cluster) as conn:
        digest_of = conn.execute(
            "SELECT digest FROM kh.document_revisions WHERE id = %s", (s.revisions["pending"],)
        ).fetchone()[0]
        assert (
            conn.execute(
                "SELECT state FROM kh.documents WHERE id = %s", (s.documents["pending"],)
            ).fetchone()[0]
            == "draft"
        )
    with as_role(upgraded.cluster, "kh_review", "all", sub=f"u:{seed_0131.BOSS}", ptype="reviewer") as review:
        review.execute(
            "SELECT kh.publish_revision(%s, %s, '', %s, false)",
            (s.revisions["pending"], digest_of, s.renditions["pending"]),
        )
    with as_role(upgraded.cluster, "kh_app", "all") as reader:
        assert reader.execute(
            "SELECT state, published_revision::text, active_rendition::text FROM kh.documents WHERE id = %s",
            (s.documents["pending"],),
        ).fetchone() == ("published", s.revisions["pending"], s.renditions["pending"])
        (hit,) = search(reader, "budget", False)  # one hit per document; both chunks hold the word
        assert hit[:2] == (s.documents["pending"], s.renditions["pending"])
        assert hit[2] in ("pending budget line", "pending budget total")
        assert [
            r[0]
            for r in reader.execute(
                "SELECT text FROM kh.chunks WHERE document_id = %s ORDER BY ordinal",
                (s.documents["pending"],),
            )
        ] == ["pending budget line", "pending budget total"]


async def test_an_index_job_of_0131_builds_the_new_text_and_calls_no_converter(upgraded: Old, pool, tmp_path):
    s = upgraded.seeded
    converter, stages = FakeConverter(), FakeStages()
    with as_role(upgraded.cluster, "kh_app", "all") as reader:
        assert [h[2] for h in search(reader, "lantern", False)] == [seed_0131.OLD_TEXT]
    worker = Worker(
        pool,
        None,
        FakeEmbedder(1024),
        KH_CONFIG,
        upgraded.blobs,
        embed_provider="fake",
        converter=converter.client(),
        stage_client=stages.client(tmp_path),
    )
    await drain(worker)
    with admin(upgraded.cluster) as conn:
        assert (
            conn.execute("SELECT state FROM kh.index_jobs WHERE id = %s", (s.jobs["indexjob"],)).fetchone()[0]
            == "done"
        )
        assert conn.execute(
            "SELECT state, rendition_id::text FROM kh.index_builds WHERE document_id = %s",
            (s.documents["indexjob"],),
        ).fetchall() == [("active", s.renditions["indexjob"])]
    with as_role(upgraded.cluster, "kh_app", "all") as reader:
        assert [h[2] for h in search(reader, "lantern", False)] == [seed_0131.NEW_TEXT]
    assert converter.calls == [] and sum(stages.counts.values()) == 0


def test_a_held_native_result_is_invisible_to_readers_and_visible_to_its_approver(old: Old):
    held = old.seeded.renditions["held_update"]
    with as_role(
        old.cluster, "kh_app", "all"
    ) as reader:  # release 0.13.1: every rendition of a readable document
        assert held in {str(r[0]) for r in reader.execute("SELECT id FROM kh.renditions")}
    migrate(old.dsn)
    with as_role(old.cluster, "kh_app", "all") as reader:
        seen = {str(r[0]) for r in reader.execute("SELECT id FROM kh.renditions")}
    assert held not in seen
    assert seen == set(ids(old, "accepted", "held", "repaired", "pictures", "indexjob"))  # the active ones
    with as_role(old.cluster, "kh_review", "all", sub=f"u:{seed_0131.BOSS}", ptype="reviewer") as review:
        view = review.execute(
            "SELECT kh.revision_view(%s)", (old.seeded.revisions["held_update"],)
        ).fetchone()[0]
        outsider = review.execute(
            "SELECT kh.revision_view(%s)", (old.seeded.revisions["pending"],)
        ).fetchone()[0]
    assert view["processing"]["rendition"] == held and view["processing"]["state"] == "degraded"
    assert outsider is not None  # the same approver, another revision: the view is the approver's own


# --- the command ------------------------------------------------------------------------------------------


@pytest.fixture
def kh_env(upgraded: Old, monkeypatch, tmp_path):
    config = tmp_path / "kh.yaml"
    config.write_text("admins: []\n")
    monkeypatch.setenv("KH_CONFIG_FILE", str(config))
    monkeypatch.setenv("KH_DB_HOST", str(upgraded.cluster.sock))
    monkeypatch.setenv("KH_DB_PORT", "5432")
    monkeypatch.setenv("KH_DB_NAME", FRESH_DB)
    monkeypatch.setattr(processing_cmd, "make_blob_store", lambda settings: upgraded.blobs)
    return upgraded


def kh(capsys, *argv: str) -> tuple[int, str]:
    capsys.readouterr()
    code = cli.main(["processing", "backfill", *argv])
    return code, capsys.readouterr().out


def test_a_dry_run_prints_the_numbers_and_changes_nothing(kh_env: Old, capsys):
    with admin(kh_env.cluster) as conn:
        before = digests(conn, *TABLES, "recognitions", "audit_events")
    code, out = kh(capsys, "--dry-run")
    assert code == 0
    assert "old results 10, to register 8, registered 0, skipped 2 (no_native 1, withdrawn 1)" in out
    assert out.rstrip().endswith("would register 8")
    with admin(kh_env.cluster) as conn:
        assert digests(conn, *TABLES, "recognitions", "audit_events") == before
    assert object_hashes(kh_env.blobs) == kh_env.hashes
    code, out = kh(capsys, "--dry-run", "--json")
    assert code == 0 and json.loads(out)["would_register"] == 8


def test_the_output_holds_numbers_only(kh_env: Old, capsys):
    titles = ("Local", "payroll", "Pictures", "harbour", "Accepted", "derived/", "docs/")
    for mode in ("--dry-run", "--apply", "--revert"):
        _, out = kh(capsys, mode)
        assert not [t for t in titles if t in out], out


def test_the_options_are_checked(kh_env: Old, capsys):
    assert kh(capsys, "--dry-run", "--limit", "3") == (2, "processing: --limit goes with --apply\n")
    assert kh(capsys, "--apply", "--limit", "0") == (2, "processing: --limit must be at least 1\n")
    with pytest.raises(SystemExit):
        cli.main(["processing", "backfill"])  # one of the three modes is required
    with pytest.raises(SystemExit):
        cli.main(["processing", "backfill", "--apply", "--revert"])


def test_apply_registers_the_old_results_and_nothing_else(kh_env: Old, capsys):
    s = kh_env.seeded
    with admin(kh_env.cluster) as conn:
        before = digests(conn, *UNTOUCHED[:-1])
        first_active = conn.execute(
            "SELECT id::text, first_active_at FROM kh.renditions ORDER BY id"
        ).fetchall()
        assert conn.execute("SELECT count(*) FROM kh.recognitions").fetchone() == (0,)
    code, out = kh(capsys, "--apply")
    assert code == 0 and "registered 8" in out and out.rstrip().endswith("registered 8")
    with admin(kh_env.cluster) as conn:
        rows = recognitions(conn)
        assert {r[11] for r in rows} == set(ids(kh_env, *REGISTERED))
        for (
            _rid,
            _doc,
            kind,
            profile,
            state,
            attempt,
            fingerprint,
            native,
            result,
            artifacts,
            diag,
            rendition,
        ) in rows:
            assert (kind, profile, state, attempt) == ("legacy", "legacy-v1", "succeeded", 0)
            assert fingerprint == backfill.legacy_fingerprint("application/pdf")
            assert diag["backfill"] == backfill.MARKER
            # one object: the recognition names the very file of its rendition
            assert (
                artifacts["document"]
                == conn.execute(
                    "SELECT artifacts -> 'document' FROM kh.renditions WHERE id = %s", (rendition,)
                ).fetchone()[0]
            )
            stored = gzip.decompress(kh_env.blobs.objects[artifacts["document"]["key"]][0])
            assert native == fingerprints.sha256_hex(stored)
            assert result == fingerprints.result_id(
                original_sha256=conn.execute(
                    "SELECT sha256 FROM kh.renditions WHERE id = %s", (rendition,)
                ).fetchone()[0],
                recognition_fingerprint=fingerprint,
                state="succeeded",
                pages=[],
                native_sha256=native,
            )
        # the failed and the withdrawn conversion have no recognition
        assert conn.execute("SELECT count(*) FROM kh.renditions WHERE recognition_id IS NULL").fetchone() == (
            2,
        )
        assert {
            str(r[0]) for r in conn.execute("SELECT id FROM kh.renditions WHERE recognition_id IS NULL")
        } == {s.renditions["failed"], s.renditions["withdrawn"]}
        # converts nothing, activates nothing, assesses nothing, builds nothing, queues nothing
        assert digests(conn, *UNTOUCHED[:-1]) == before
        assert (
            conn.execute("SELECT id::text, first_active_at FROM kh.renditions ORDER BY id").fetchall()
            == first_active
        )
        assert conn.execute(
            "SELECT (SELECT count(*) FROM kh.assessments), (SELECT count(*) FROM kh.index_builds),"
            " (SELECT count(*) FROM kh.staged_chunks)"
        ).fetchone() == (0, 0, 0)
        assert conn.execute(
            "SELECT count(*) FROM kh.renditions WHERE derivation_id IS NOT NULL"
            " OR derived_fingerprint IS NOT NULL"
        ).fetchone() == (0,)
    assert object_hashes(kh_env.blobs) == kh_env.hashes
    assert snapshot(kh_env.cluster) == kh_env.before
    # a second run has nothing left to register
    code, out = kh(capsys, "--apply")
    assert code == 0 and "to register 0, registered 8" in out and out.rstrip().endswith("registered 0")


def test_apply_with_a_limit_registers_about_that_many_and_a_repeat_goes_on(kh_env: Old, capsys, monkeypatch):
    monkeypatch.setattr(backfill, "BATCH", 3)
    code, out = kh(capsys, "--apply", "--limit", "3")
    first = int(out.rstrip().rsplit(" ", 1)[1])
    assert code == 0 and 3 <= first < 8  # whole batches: a little more than the limit may be registered
    code, out = kh(capsys, "--apply")
    assert code == 0 and f"registered {first}" in out and out.rstrip().endswith(f"registered {8 - first}")


def test_revert_removes_what_apply_wrote_and_the_way_back_is_complete(kh_env: Old, capsys):
    with admin(kh_env.cluster) as conn:
        before = {t: digest(conn, t) for t in TABLES}
    kh(capsys, "--apply")
    code, out = kh(capsys, "--revert")
    assert code == 0 and out.rstrip().endswith("removed 8")
    with admin(kh_env.cluster) as conn:
        assert conn.execute("SELECT count(*) FROM kh.recognitions").fetchone() == (0,)
        assert {
            t: digest(conn, t) for t in TABLES
        } == before  # renditions included: recognition_id is null again
    assert object_hashes(kh_env.blobs) == kh_env.hashes
    assert snapshot(kh_env.cluster) == kh_env.before
    code, out = kh(capsys, "--revert")
    assert code == 0 and out.rstrip().endswith("removed 0")


# --- interruption, dependants, shared objects ---------------------------------------------------------


class Interrupted(RuntimeError):
    pass


class Flaky(MemoryBlobStore):
    """A store that fails on the n-th read of a native document, as a lost connection would."""

    def __init__(self, inner: MemoryBlobStore, fail_at: int) -> None:
        super().__init__()
        self.objects = inner.objects
        self.fail_at, self.reads = fail_at, 0

    async def get(self, key: str) -> bytes:
        if key.endswith("document.json.gz"):
            self.reads += 1
            if self.reads == self.fail_at:
                raise Interrupted(key)
        return await super().get(key)


async def test_registered_interrupted_registered_again_and_reverted(upgraded: Old, pool):
    with admin(upgraded.cluster) as conn:
        baseline = digests(conn, *UNTOUCHED[:-1])
    flaky = Flaky(upgraded.blobs, fail_at=5)
    with pytest.raises(Interrupted):
        await backfill.apply(pool, flaky, batch=3)
    with admin(upgraded.cluster) as conn:
        done = conn.execute("SELECT count(*) FROM kh.recognitions").fetchone()[0]
    assert 0 < done < 8  # the batches that committed are kept; the interrupted one changed nothing
    again = await backfill.apply(pool, upgraded.blobs, batch=3)
    assert again.registered == 8 - done and again.skipped == {"no_native": 1, "withdrawn": 1}
    with admin(upgraded.cluster) as conn:
        rows = recognitions(conn)
        assert len(rows) == 8 and {r[11] for r in rows} == set(ids(upgraded, *REGISTERED))
        assert {r[5] for r in rows} == {0}
    assert (await backfill.apply(pool, upgraded.blobs)).registered == 0
    assert snapshot(upgraded.cluster) == upgraded.before
    gone = await backfill.revert(pool, batch=3)
    assert (gone.removed, gone.kept) == (8, 0)
    with admin(upgraded.cluster) as conn:
        assert conn.execute("SELECT count(*) FROM kh.recognitions").fetchone() == (0,)
        assert conn.execute(
            "SELECT count(*) FROM kh.renditions WHERE recognition_id IS NOT NULL"
        ).fetchone() == (0,)
        assert digests(conn, *UNTOUCHED[:-1]) == baseline
    assert snapshot(upgraded.cluster) == upgraded.before
    assert object_hashes(upgraded.blobs) == upgraded.hashes


async def test_an_unreadable_native_document_is_skipped_and_nothing_is_stored_for_it(upgraded: Old, pool):
    key = json.loads(json.dumps(_native_ref(upgraded, "repaired")))["key"]
    upgraded.blobs.tamper(key, b"not the stored bytes")
    done = await backfill.apply(pool, upgraded.blobs)
    assert done.registered == 7 and done.skipped["unreadable"] == 1
    with admin(upgraded.cluster) as conn:
        assert conn.execute(
            "SELECT recognition_id FROM kh.renditions WHERE id = %s",
            (upgraded.seeded.renditions["repaired"],),
        ).fetchone() == (None,)


def _native_ref(old: Old, name: str) -> dict:
    with admin(old.cluster) as conn:
        return conn.execute(
            "SELECT artifacts -> 'document' FROM kh.renditions WHERE id = %s", (old.seeded.renditions[name],)
        ).fetchone()[0]


class LegacyStages(FakeStages):
    """A converter whose resolver gives ``legacy-v1`` exactly the recognition input of the real one."""

    async def _resolve(self, request, outcome):  # noqa: ANN001
        answer = await super()._resolve(request, outcome)
        body = json.loads(answer.body)
        if body.get("ok") and body["effective"].get("profile") == backfill.LEGACY_PROFILE:
            body["recognition_input"] = {
                "contract": 2,
                "content_type": body["effective"]["content_type"],
                "pipeline": "legacy",
            }
        return JSONResponse(body)


async def rechunk(upgraded: Old, pool, stages: LegacyStages, tmp_path, name: str):
    s = upgraded.seeded
    client = stages.client(tmp_path)
    resolution = await staged.resolve(client, backfill.LEGACY_PROFILE, "application/pdf", None)
    assert resolution.recognition_fingerprint == backfill.legacy_fingerprint("application/pdf")
    data = upgraded.seeded.originals[name]
    ctx = staged.StageCtx(
        document_id=s.documents[name],
        sha256=hashlib.sha256(data).hexdigest(),
        blob_key=f"docs/{s.documents[name]}/rev1/{hashlib.sha256(data).hexdigest()}",
        content_type="application/pdf",
        resolution=resolution,
    )
    deps = staged.StageDeps(pool=pool, blobs=upgraded.blobs, stages=client)
    return deps, ctx


async def test_a_rechunk_of_a_registered_document_calls_no_recognizer(upgraded: Old, pool, tmp_path):
    s = upgraded.seeded
    stages = LegacyStages()
    await backfill.apply(pool, upgraded.blobs)
    deps, ctx = await rechunk(upgraded, pool, stages, tmp_path, "repaired")
    stages.derived_input["serializer"] = "triplets"  # a new derivation of the same reading
    rec = await staged.existing_recognition(deps, ctx)
    assert (
        rec is not None
        and rec.state == "succeeded"
        and rec.artifacts["document"] == _native_ref(upgraded, "repaired")
    )
    rendition = await staged.ensure_rendition(deps, ctx, rec)
    assert rendition is not None and rendition.state == "passed"
    assert stages.counts["recognize"] == 0 and stages.counts["derive"] == 1
    with admin(upgraded.cluster) as conn:
        new = conn.execute(
            "SELECT recognition_id::text, derived_fingerprint IS NOT NULL, origin"
            " FROM kh.renditions WHERE id = %s",
            (rendition.id,),
        ).fetchone()
        assert new == (rec.id, True, "native")
        # the old rendition keeps its text and stays the document's active one
        assert conn.execute(
            "SELECT active_rendition::text FROM kh.documents WHERE id = %s", (s.documents["repaired"],)
        ).fetchone() == (s.renditions["repaired"],)
        assert conn.execute(
            "SELECT count(*) FROM kh.recognitions WHERE document_id = %s", (s.documents["repaired"],)
        ).fetchone() == (1,)


async def test_revert_keeps_a_registered_row_while_a_rechunk_depends_on_it(upgraded: Old, pool, tmp_path):
    s = upgraded.seeded
    stages = LegacyStages()
    await backfill.apply(pool, upgraded.blobs)
    deps, ctx = await rechunk(upgraded, pool, stages, tmp_path, "repaired")
    rendition = await staged.ensure_rendition(deps, ctx, await staged.existing_recognition(deps, ctx))
    kept = await backfill.revert(pool)
    assert (kept.removed, kept.kept) == (7, 1)
    with admin(upgraded.cluster) as conn:
        assert {r[1] for r in recognitions(conn)} == {s.documents["repaired"]}
        assert conn.execute(
            "SELECT recognition_id IS NOT NULL FROM kh.renditions WHERE id = %s", (s.renditions["repaired"],)
        ).fetchone() == (True,)
        conn.execute("DELETE FROM kh.renditions WHERE id = %s", (rendition.id,))
    last = await backfill.revert(pool)
    assert (last.removed, last.kept) == (1, 0)
    with admin(upgraded.cluster) as conn:
        assert conn.execute("SELECT count(*) FROM kh.recognitions").fetchone() == (0,)


async def test_a_registered_recognition_and_its_old_rendition_share_one_object_until_both_are_gone(
    upgraded: Old, pool
):
    s = upgraded.seeded
    await backfill.apply(pool, upgraded.blobs)
    ref = _native_ref(upgraded, "pending")
    key, doc = ref["key"], s.documents["pending"]
    queue = "INSERT INTO kh.object_deletions (kind, value, document_id) VALUES ('key', %s, %s)"
    with admin(upgraded.cluster) as conn:
        conn.execute(queue, (key, doc))
    await object_queue.drain(pool, upgraded.blobs)  # both name it
    assert key in upgraded.blobs.objects
    with admin(upgraded.cluster) as conn:
        conn.execute("DELETE FROM kh.renditions WHERE id = %s", (s.renditions["pending"],))
        conn.execute(queue, (key, doc))
    await object_queue.drain(pool, upgraded.blobs)  # the recognition still names it
    assert key in upgraded.blobs.objects
    with admin(upgraded.cluster) as conn:
        conn.execute("DELETE FROM kh.recognitions WHERE document_id = %s", (doc,))
        conn.execute(queue, (key, doc))
    await object_queue.drain(pool, upgraded.blobs)  # neither does
    assert key not in upgraded.blobs.objects
