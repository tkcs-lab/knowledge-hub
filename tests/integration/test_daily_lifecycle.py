"""The whole ``kh daily`` command over a database that holds every kind of processing result
(plan 163, p37; 3.12 and 3.4). Scenario "Daily cleanup".

The database holds: a document without a review date, an upload, native and enhanced results, a promotion
and a rollback, a held native replacement, a partial, an abandoned and a failed attempt, objects without a
row, objects that two rows name, an expired grant, a result of an original nobody uses and a withdrawn
document. The command runs three times with a clock that moves (1, 31 and 62 days after the start). After
each run the exact set of rows and objects is compared with the set the rules of 3.12 name, search and reads
still work, and a rollback to the kept result works. A failing object deletion is tried again by the next
run and stops no other step. Everything is synthetic.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from knowledge_hub import cli
from knowledge_hub.jobs import daily
from knowledge_hub.revisions import object_queue
from tests.integration import test_candidate_promotion as promotion
from tests.integration.test_atomic_activation import search_hits
from tests.integration.test_candidate_promotion import (
    add_text,
    promote,
    rollback,
    state,
    tagged,
    texts,
    world,
)
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB
from tests.support.processed import make_upload

pytestmark = pytest.mark.integration

db = promotion.db  # the fixture of the promotion tests: groups, policies and the index identity

DAY = timedelta(days=1)


class FlakyStore(MemoryBlobStore):
    """A store whose deletes of the named keys fail."""

    def __init__(self) -> None:
        super().__init__()
        self.fail: set[str] = set()

    async def delete(self, key: str) -> None:
        if key in self.fail:
            raise OSError("down")
        await super().delete(key)


def uid() -> str:
    return str(uuid.uuid4())


class Lab:
    """The rows and objects of the scenario, by the names the expectations use."""

    def __init__(self, db, cluster, blobs: FlakyStore, start: datetime) -> None:
        self.db, self.cluster, self.blobs, self.start = db, cluster, blobs, start
        self.rows: dict[str, str] = {}  # id -> name, for renditions, builds, recognitions
        self.keys: dict[str, str] = {}  # object key -> name

    # -- objects ----------------------------------------------------------------------------------------

    async def put(self, key: str, name: str, *, changed: datetime | None = None) -> str:
        await self.blobs.put(key, name.encode(), "application/octet-stream")
        self.blobs.set_time(key, changed or self.start - 3 * DAY)
        self.keys[key] = name
        return key

    # -- rows -------------------------------------------------------------------------------------------

    def name(self, id_: str, name: str) -> str:
        self.rows[id_] = name
        return id_

    def artifacts_of_recognition(self, rec_id: str, artifacts: dict) -> None:
        """A finished recognition is frozen by a trigger; the fixture writes what the worker wrote before
        it finished the row."""
        self.db.execute("ALTER TABLE kh.recognitions DISABLE TRIGGER recognitions_frozen")
        try:
            self.db.execute(
                "UPDATE kh.recognitions SET artifacts = %s::jsonb WHERE id = %s",
                (json.dumps(artifacts), rec_id),
            )
        finally:
            self.db.execute("ALTER TABLE kh.recognitions ENABLE TRIGGER recognitions_frozen")

    async def files(self, doc: str, label: str, text: dict, native_key: str | None) -> None:
        """Store the files of a rendition: its Markdown and chunk file, and the native document of its
        recognition, which it shares with that recognition."""
        rid = text["rendition"]
        md = await self.put(f"derived/{doc}/renditions/{rid}/aaaa-content.md", f"{label}.md")
        ch = await self.put(f"derived/{doc}/renditions/{rid}/bbbb-chunks.json.gz", f"{label}.chunks")
        old = self.db.execute("SELECT artifacts FROM kh.renditions WHERE id = %s", (rid,)).fetchone()[0]
        artifacts = {
            "markdown": {**old["markdown"], "key": md},
            "chunks": {**old["chunks"], "key": ch},
        }
        if native_key:
            artifacts["document"] = {"key": native_key, "sha256": "nat", "size": 1}
        self.db.execute(
            "UPDATE kh.renditions SET artifacts = %s::jsonb WHERE id = %s", (json.dumps(artifacts), rid)
        )
        self.name(rid, label)
        self.name(text["build"], f"b:{label}")

    async def recognition(
        self,
        doc: str,
        original: str,
        label: str,
        *,
        state: str,
        kind: str = "native",
        fingerprint: str = "fp-native",
        with_object: bool = True,
        result: str | None = None,
        artifacts: dict | None = None,
    ) -> dict:
        """An attempt that named its file before it finished (a partial one keeps it)."""
        rid = uid()
        attempt = self.db.execute(
            "SELECT coalesce(max(attempt) + 1, 0) FROM kh.recognitions WHERE document_id = %s"
            " AND sha256 = %s AND fingerprint = %s",
            (doc, original, fingerprint),
        ).fetchone()[0]
        key = None
        if artifacts is None:
            artifacts = {}
            if with_object:
                key = await self.put(f"derived/{doc}/recognitions/{rid}/native.json.gz", f"{label}.native")
                artifacts = {"document": {"key": key, "sha256": "nat", "size": 1}}
        self.db.execute(
            "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile,"
            " effective, artifacts) VALUES (%s, %s, %s, %s, %s, %s, 'p', %s::jsonb, %s::jsonb)",
            (
                rid,
                doc,
                original,
                fingerprint,
                attempt,
                kind,
                json.dumps({"pipeline": "vlm" if kind == "enhanced" else "standard"}),
                json.dumps(artifacts),
            ),
        )
        result = result or f"res-{rid}"
        self.db.execute(
            "UPDATE kh.recognitions SET state = %s, result_id = %s, native_sha256 = 'nat',"
            ' pages = \'[{"page": 1, "outcome": "ok"}]\'::jsonb, finished_at = now() WHERE id = %s',
            (state, result, rid),
        )
        self.name(rid, f"r:{label}")
        return {
            "id": rid,
            "result": result,
            "fingerprint": fingerprint,
            "pipeline": "vlm" if kind == "enhanced" else "standard",
            "key": key,
            "artifacts": artifacts,
        }

    # -- what is there ----------------------------------------------------------------------------------

    def present(self) -> dict[str, set[str]]:
        db = self.db
        names = self.rows

        def of(sql: str) -> set[str]:
            return {names.get(r[0], f"?{r[0]}") for r in db.execute(sql).fetchall()}

        return {
            "renditions": of("SELECT id::text FROM kh.renditions"),
            "builds": of("SELECT id::text FROM kh.index_builds"),
            "recognitions": of("SELECT id::text FROM kh.recognitions"),
            "assessments": of("SELECT rendition_id::text FROM kh.assessments"),
            "grants": {r[0] for r in db.execute("SELECT email FROM kh.candidate_grants").fetchall()},
            "objects": {self.keys.get(k, f"?{k}") for k in self.blobs.objects if k.startswith("derived/")},
        }


def expect(**sets: set[str]) -> dict[str, set[str]]:
    return {k: set(v) for k, v in sets.items()}


def agree(lab: Lab, want: dict[str, set[str]]) -> None:
    got = lab.present()
    for table in want:
        assert got[table] == want[table], (table, sorted(got[table] ^ want[table]))


async def run_daily(deps, capsys, monkeypatch, now: datetime) -> list[str]:
    monkeypatch.setattr(daily, "clock", lambda: now)
    capsys.readouterr()
    assert await cli._daily(deps) == 0
    return capsys.readouterr().out.strip().splitlines()


def hits(cluster, doc: str) -> set[str]:
    with psycopg.connect(cluster.dsn("kh_app", FRESH_DB), autocommit=True) as conn:
        conn.execute(
            "SELECT set_config('kh.audiences', 'all', false),"
            " set_config('kh.sub', 'u:a@example.test', false),"
            " set_config('kh.principal_type', 'claude_client', false), set_config('kh.policy', '', false)"
        )
        return {h[2] for h in search_hits(conn, "alpha") if h[0] == doc}


@pytest.fixture
def blobs():
    return FlakyStore()


async def build_lab(db, fresh_db, blobs) -> tuple[Lab, dict]:
    """The installation: four documents, an upload and stray objects."""
    start = datetime.now(UTC)
    lab = Lab(db, fresh_db, blobs, start)
    out: dict = {}

    # D1: a published PDF with native and enhanced results, a promotion, a second one and a rollback, a held
    # native replacement, attempts and stray objects
    w = world(db, fresh_db)
    doc, original = w["doc"], w["original"]
    out["w"] = w
    n0 = w["native"]
    # the world's own native recognition gets its file too: the rendition shares it
    n0_key = await lab.put(f"derived/{doc}/recognitions/{w['native_rec']['id']}/native.json.gz", "n0.native")
    lab.artifacts_of_recognition(
        w["native_rec"]["id"], {"document": {"key": n0_key, "sha256": "nat", "size": 1}}
    )
    lab.name(w["native_rec"]["id"], "r:n0")
    await lab.files(doc, "N0", n0, n0_key)

    e0_rec = await lab.recognition(
        doc, original, "e0", state="succeeded", kind="enhanced", fingerprint="fp-vlm0"
    )
    e0 = add_text(db, w, "e0", rec=e0_rec)
    await lab.files(doc, "E0", e0, e0_rec["key"])
    e1_rec = await lab.recognition(
        doc, original, "e1", state="succeeded", kind="enhanced", fingerprint="fp-vlm"
    )
    e1 = add_text(db, w, "e1", rec=e1_rec)
    await lab.files(doc, "E1", e1, e1_rec["key"])
    e2_rec = await lab.recognition(
        doc, original, "e2", state="succeeded", kind="enhanced", fingerprint="fp-vlm2"
    )
    e2 = add_text(db, w, "e2", rec=e2_rec)
    await lab.files(doc, "E2", e2, e2_rec["key"])
    promote(fresh_db, w, e0)
    promote(fresh_db, w, e1)
    promote(fresh_db, w, e2)
    rollback(fresh_db, w, e1)
    out["e0"], out["e1"], out["e2"], out["n0"] = e0, e1, e2, n0

    # the held native replacement: a later native result of the same original, its build granted to a person
    n1_rec = await lab.recognition(doc, original, "n1", state="succeeded", fingerprint="fp-native-1")
    n1 = add_text(db, w, "n1", rec=n1_rec, compared=None)
    await lab.files(doc, "N1", n1, n1_rec["key"])
    out["n1"] = n1
    for email, until in (("pat@example.test", start + 2 * DAY), ("kim@example.test", start + 200 * DAY)):
        db.execute(
            "INSERT INTO kh.candidate_grants (build_id, email, granted_by, expires_at)"
            " VALUES (%s, %s, 'admin', %s)",
            (n1["build"], email, until),
        )

    # a partial attempt whose file only it names, a partial one that names the file of the held result (an
    # equal result), an abandoned one whose file nobody queued, and a failed one
    await lab.recognition(doc, original, "partial", state="partial", fingerprint="fp-partial")
    await lab.recognition(
        doc,
        original,
        "twin",
        state="partial",
        fingerprint="fp-native-1",
        artifacts=n1_rec["artifacts"],
        result=n1_rec["result"],
    )
    abandoned = await lab.recognition(
        doc, original, "abandoned", state="abandoned", fingerprint="fp-ab", with_object=False
    )
    await lab.put(f"derived/{doc}/recognitions/{abandoned['id']}/native.json.gz", "abandoned.native")
    await lab.recognition(doc, original, "failed", state="failed", fingerprint="fp-failed", with_object=False)
    # objects that no row names: one old, one changed a little before the first run
    await lab.put(f"derived/{doc}/renditions/{uid()}/cccc-content.md", "orphan-old")
    await lab.put(
        f"derived/{doc}/renditions/{uid()}/dddd-content.md",
        "orphan-young",
        changed=start + DAY - timedelta(hours=1),
    )

    # D2: no review date; a failed rendition of the live original (review shows it), and a result of an
    # original nobody uses any more
    w2 = world(db, fresh_db)
    out["w2"] = w2
    db.execute("UPDATE kh.documents SET review_by = NULL, stale = false WHERE id = %s", (w2["doc"],))
    await lab.files(w2["doc"], "N2", w2["native"], None)
    lab.name(w2["native_rec"]["id"], "r:n2")
    failed_rec = await lab.recognition(
        w2["doc"], w2["original"], "f2", state="failed", fingerprint="fp-f2", with_object=False
    )
    failed = add_text(db, w2, "f2", rec=failed_rec, state="failed", figures=False, assess=False)
    await lab.files(w2["doc"], "F2", failed, None)
    old = {**w2, "original": hashlib.sha256(b"an old original").hexdigest()}
    old_rec = await lab.recognition(w2["doc"], old["original"], "x", state="succeeded", fingerprint="fp-x")
    x = add_text(db, old, "x", rec=old_rec, compared=None)
    await lab.files(w2["doc"], "X", x, old_rec["key"])

    # D3: withdrawn, its rows and files wait for the retention purge
    w3 = world(db, fresh_db)
    out["w3"] = w3
    await lab.files(w3["doc"], "N3", w3["native"], None)
    lab.name(w3["native_rec"]["id"], "r:n3")
    db.execute(
        "UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now() WHERE id = %s", (w3["doc"],)
    )

    # the world's rows are named; the database never queued a job the scenario leaves waiting
    db.execute("UPDATE kh.index_jobs SET state = 'done' WHERE state IN ('queued', 'running')")

    # an expired upload and one that still counts
    for label, expires in (("expired", -timedelta(hours=1)), ("live", timedelta(hours=20))):
        make_upload(
            db,
            key_sub="key:u",
            policy="enh-all",
            audience="all",
            content_type="application/pdf",
            data=label.encode(),
            expires_in=expires,
        )
    out["uploads"] = {}
    for key, expired in db.execute("SELECT blob_key, expires_at < now() FROM kh.uploads").fetchall():
        await blobs.put(key, b"x", "application/pdf")
        out["uploads"]["expired" if expired else "live"] = key
    return lab, out


def kept_after_first_run() -> dict[str, set[str]]:
    return expect(
        renditions={"N0", "E0", "E1", "E2", "N1", "N2", "F2", "X", "N3"},
        builds={"b:N0", "b:E0", "b:E1", "b:E2", "b:N1", "b:N2", "b:F2", "b:X", "b:N3"},
        recognitions={
            "r:n0",
            "r:e0",
            "r:e1",
            "r:e2",
            "r:n1",
            "r:partial",
            "r:twin",
            "r:abandoned",
            "r:failed",
            "r:f2",
            "r:x",
            "r:n2",
            "r:n3",
        },
    )


async def test_daily_cleanup_removes_exactly_what_has_expired(db, fresh_db, deps, blobs, capsys, monkeypatch):
    deps.blobs = blobs
    lab, built = await build_lab(db, fresh_db, blobs)
    w, e1, e2, n1 = built["w"], built["e1"], built["e2"], built["n1"]
    start = lab.start
    objects = {
        "N0.md",
        "N0.chunks",
        "n0.native",
        "E0.md",
        "E0.chunks",
        "e0.native",
        "E1.md",
        "E1.chunks",
        "e1.native",
        "E2.md",
        "E2.chunks",
        "e2.native",
        "N1.md",
        "N1.chunks",
        "n1.native",
        "N2.md",
        "N2.chunks",
        "F2.md",
        "F2.chunks",
        "X.md",
        "X.chunks",
        "x.native",
        "N3.md",
        "N3.chunks",
        "partial.native",
        "abandoned.native",
        "orphan-old",
        "orphan-young",
    }
    # the starting point is what the test thinks it is
    agree(
        lab,
        expect(
            renditions={"N0", "E0", "E1", "E2", "N1", "N2", "F2", "X", "N3"},
            builds={"b:N0", "b:E0", "b:E1", "b:E2", "b:N1", "b:N2", "b:F2", "b:X", "b:N3"},
            recognitions={
                "r:n0",
                "r:e0",
                "r:e1",
                "r:e2",
                "r:n1",
                "r:partial",
                "r:twin",
                "r:abandoned",
                "r:failed",
                "r:f2",
                "r:x",
                "r:n2",
                "r:n3",
            },
            objects=objects,
            grants={"pat@example.test", "kim@example.test"},
            assessments={"E0", "E1", "E2", "N1", "X"},
        ),
    )
    assert state(db, w)["active"] == e1["rendition"] and texts(db, w) == tagged("e1")
    assert (
        db.execute("SELECT count(*) FROM kh.index_jobs WHERE state IN ('queued', 'running')").fetchone()[0]
        == 0
    )
    before = {"w": state(db, w), "hits": hits(fresh_db, w["doc"])}
    assert before["hits"] <= tagged("e1") and before["hits"]

    # --- run 1, a day in: only what is old enough by the day rule goes ------------------------------------
    lines = await run_daily(deps, capsys, monkeypatch, start + DAY)
    assert any(
        line.startswith(
            "processing cleanup: builds 0; renditions 0; recognitions 0; attempts 0; objects without a row 2;"
        )
        for line in lines
    ), lines
    agree(
        lab,
        expect(
            **kept_after_first_run(),
            assessments={"E0", "E1", "E2", "N1", "X"},
            grants={"pat@example.test", "kim@example.test"},
            objects=objects - {"abandoned.native", "orphan-old"},
        ),
    )
    assert db.execute("SELECT count(*) FROM kh.uploads").fetchone()[0] == 1
    assert built["uploads"]["expired"] not in blobs.objects and built["uploads"]["live"] in blobs.objects
    assert {"w": state(db, w), "hits": hits(fresh_db, w["doc"])} == before

    # --- run 2, a month on, with a store that refuses one delete -------------------------------------------
    partial_key = next(k for k, n in lab.keys.items() if n == "partial.native")
    blobs.fail.add(partial_key)
    lines = await run_daily(deps, capsys, monkeypatch, start + 31 * DAY)
    summary = next(line for line in lines if line.startswith("processing cleanup:"))
    assert (
        "objects without a row 1;" in summary
    )  # the young stray one; what the run queued itself is not counted
    assert "builds 3;" in summary and "renditions 2;" in summary, summary  # N0 and X with their builds, E0's
    assert "recognitions 1;" in summary and "attempts 4;" in summary, (
        summary
    )  # r:x; partial, twin, abandoned, failed
    # kh_indexer may not delete a grant (0033): it is counted as left, and it is inert
    assert "expired grants 0 (left in place: 1)" in summary, summary
    assert "object deletions failed: 1" in summary, summary
    agree(
        lab,
        expect(
            # E0 was promoted once and is not the newest retired text: it stays, its retired index goes
            renditions={"E0", "E1", "E2", "N1", "N2", "F2", "N3"},
            builds={"b:E1", "b:E2", "b:N1", "b:N2", "b:F2", "b:N3"},
            # r:n0 stays: the assessments of E1 and E2 compared it; r:failed goes (no rendition)
            recognitions={"r:n0", "r:e0", "r:e1", "r:e2", "r:n1", "r:f2", "r:n2", "r:n3"},
            assessments={"E0", "E1", "E2", "N1"},
            grants={"pat@example.test", "kim@example.test"},
            # the file of a partial attempt stays: the store refused it; what the twin shared with the held
            # result stays because a row names it; the file of N0's recognition stays for the same reason
            objects={
                "n0.native",
                "E0.md",
                "E0.chunks",
                "e0.native",
                "E1.md",
                "E1.chunks",
                "e1.native",
                "E2.md",
                "E2.chunks",
                "e2.native",
                "N1.md",
                "N1.chunks",
                "n1.native",
                "N2.md",
                "N2.chunks",
                "F2.md",
                "F2.chunks",
                "N3.md",
                "N3.chunks",
                "partial.native",
            },
        ),
    )
    queued = [r[0] for r in db.execute("SELECT value FROM kh.object_deletions").fetchall()]
    assert queued == [partial_key]  # waits for the next run, nothing else waits
    assert {"w": state(db, w), "hits": hits(fresh_db, w["doc"])} == before

    # a rollback to the kept result (the newest retired one, E2) works
    answer = rollback(fresh_db, w, e2)
    assert answer["action"] == "rolled_back" and answer["previous"] == e1["rendition"]
    assert state(db, w)["active"] == e2["rendition"] and texts(db, w) == tagged("e2")
    assert hits(fresh_db, w["doc"]) <= tagged("e2") and hits(fresh_db, w["doc"])
    assert {h for h in hits(fresh_db, built["w2"]["doc"])} <= tagged("native")

    # --- run 3, two months on: the retention purge takes the withdrawn document, the store answers again --
    blobs.fail.clear()
    db.execute(
        "UPDATE kh.documents SET withdrawn_at = withdrawn_at - interval '100 days' WHERE id = %s",
        (built["w3"]["doc"],),
    )
    lines = await run_daily(deps, capsys, monkeypatch, start + 62 * DAY)
    assert "documents purged: 1" in lines, lines
    summary = next(line for line in lines if line.startswith("processing cleanup:"))
    assert "renditions 0;" in summary and "object deletions failed" not in summary, summary
    agree(
        lab,
        expect(
            renditions={"E0", "E1", "E2", "N1", "N2", "F2"},
            builds={"b:E1", "b:E2", "b:N1", "b:N2", "b:F2"},
            recognitions={"r:n0", "r:e0", "r:e1", "r:e2", "r:n1", "r:f2", "r:n2"},
            assessments={"E0", "E1", "E2", "N1"},
            grants={"pat@example.test", "kim@example.test"},
            objects={
                "n0.native",
                "E0.md",
                "E0.chunks",
                "e0.native",
                "E1.md",
                "E1.chunks",
                "e1.native",
                "E2.md",
                "E2.chunks",
                "e2.native",
                "N1.md",
                "N1.chunks",
                "n1.native",
                "N2.md",
                "N2.chunks",
                "F2.md",
                "F2.chunks",
            },
        ),
    )
    assert await object_queue.pending(deps.indexer_pool) == 0
    assert state(db, w)["active"] == e2["rendition"] and hits(fresh_db, w["doc"]) <= tagged("e2")
    # the held replacement and its index are still there, and so is the rollback target of the next step
    assert (
        db.execute("SELECT state FROM kh.index_builds WHERE id = %s", (n1["build"],)).fetchone()[0] == "ready"
    )
    assert rollback(fresh_db, w, e1)["action"] == "rolled_back"
    assert texts(db, w) == tagged("e1")
    # and nothing more to do
    lines = await run_daily(deps, capsys, monkeypatch, start + 63 * DAY)
    assert any("renditions 0; recognitions 0; attempts 0; objects without a row 0;" in line for line in lines)
