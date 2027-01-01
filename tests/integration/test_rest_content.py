"""REST v1: content, original download, datasets (plan 115, 3.7, 3.11 and 3.19)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime

import httpx
import psycopg
import pytest

from knowledge_hub.api import models
from knowledge_hub.app import build_app
from knowledge_hub.metrics import METRICS
from tests.integration.conftest import PERSON, PUBLIC_URL, session_cookie, web_config
from tests.support.blobs import SEEDED_BODIES, MemoryBlobStore
from tests.support.datasets import make_dataset
from tests.support.pg import FRESH_DB
from tests.support.processed import add_processed_doc
from tests.support.seed import _insert, add_doc, add_policy

pytestmark = pytest.mark.integration

T0 = datetime.now(UTC)


class SlowBlobs(MemoryBlobStore):
    """A store whose reads wait for ``release`` (the concurrency test)."""

    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def get(self, key: str) -> bytes:
        self.started.set()
        await self.release.wait()
        return await super().get(key)


@pytest.fixture
def db(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for name in ("all", "mgmt", "hr", "finance"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        add_policy(conn, "wf-all", "all")
        conn.commit()
        yield conn
        conn.commit()


@pytest.fixture
async def client_for(web_settings, web_deps, db):
    """``client_for(groups, blobs=None, concurrency=None)``: a client of the app."""
    clients: list[httpx.AsyncClient] = []

    def make(groups, blobs=None, concurrency=None) -> httpx.AsyncClient:
        settings = web_settings
        if concurrency is not None:
            settings = settings.model_copy(update={"download_concurrency": concurrency})
        deps, _ = web_deps(web_config(groups, (), False))
        deps.settings = settings
        if blobs is not None:
            deps.blobs = blobs
        app = build_app(settings, deps)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=PUBLIC_URL, headers={"Cookie": session_cookie()}
        )
        clients.append(client)
        return client

    METRICS.reset()
    yield make
    for client in clients:
        await client.aclose()


def _decide(db, doc: str, number: int, state: str) -> None:
    db.execute("ALTER TABLE kh.document_revisions DISABLE TRIGGER document_revisions_immutable")
    db.execute(
        "UPDATE kh.document_revisions SET state = %s, decided_by = 'boss@example.test', decided_at = %s,"
        " submitted_by_type = 'claude_client' WHERE document_id = %s AND number = %s",
        (state, T0, doc, number),
    )
    db.execute("ALTER TABLE kh.document_revisions ENABLE TRIGGER document_revisions_immutable")


def _pdf(db, **fields) -> tuple[str, bytes]:
    """A processed PDF document whose original bytes the blob store serves; returns ``(id, bytes)``."""
    doc, _ = add_processed_doc(db, **fields)
    key, sha = db.execute(
        "SELECT blob_key, sha256 FROM kh.document_revisions WHERE document_id = %s", (doc,)
    ).fetchone()
    data = b"%PDF-1.7 original bytes " + doc.encode()
    assert hashlib.sha256(data).hexdigest() == sha
    SEEDED_BODIES[key] = data
    return doc, data


def _with_two_revisions(db) -> str:
    """Revision 1 (retired) and revision 2 (published) of a Markdown document."""
    doc = add_doc(db, title="Policy", body="Old text")
    _decide(db, doc, 1, "retired")
    new = b"New text"
    sha = hashlib.sha256(new).hexdigest()
    key = f"docs/{doc}/rev2/{sha}"
    SEEDED_BODIES[key] = new
    rev = _insert(
        db, "document_revisions",
        dict(
            document_id=doc, number=2, blob_key=key, sha256=sha, size=len(new), content_type="text/markdown",
            title="Policy", labels=[], supersedes=[], derived_from=[], authority="authoritative",
            policy="wf-all", digest=sha, state="published", published_authority="authoritative",
        ),
    )  # fmt: skip
    db.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (rev, doc))
    _decide(db, doc, 2, "published")
    db.commit()
    return doc


def _audit(db, action: str) -> list[tuple]:
    db.commit()
    return db.execute(
        "SELECT actor_sub, target, detail FROM kh.audit_events WHERE action = %s ORDER BY id", (action,)
    ).fetchall()


# --- download of an original ------------------------------------------------------------------------


async def test_download_of_a_pdf_original(client_for, db):
    doc, data = _pdf(db, title="Annual Report: 2026/Q4")
    db.commit()
    res = await client_for(["all"]).get(f"/api/v1/documents/{doc}/original")
    assert res.status_code == 200
    assert res.content == data
    assert res.headers["content-type"] == "application/pdf"
    assert res.headers["content-disposition"] == 'attachment; filename="Annual Report_ 2026_Q4.pdf"'
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["content-security-policy"] == "sandbox; default-src 'none'"
    assert res.headers["etag"] == f'"{hashlib.sha256(data).hexdigest()}"'
    assert res.headers["cache-control"] == "private, max-age=0, must-revalidate"
    [(actor, target, detail)] = _audit(db, "original_downloaded")
    assert actor == f"u:{PERSON}" and target == f"doc:{doc}" and detail == {"revision": 1}
    assert 'kh_downloads_total{result="ok"} 1' in METRICS.render()


async def test_download_revalidates_with_the_etag(client_for, db):
    doc, data = _pdf(db)
    db.commit()
    client = client_for(["all"])
    etag = (await client.get(f"/api/v1/documents/{doc}/original")).headers["etag"]
    again = await client.get(f"/api/v1/documents/{doc}/original", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    assert len(_audit(db, "original_downloaded")) == 1  # nothing was delivered the second time


async def test_other_types_download_as_octet_stream(client_for, db):
    doc = add_doc(db, title="Notes", body="# Notes")
    db.commit()
    res = await client_for(["all"]).get(f"/api/v1/documents/{doc}/original")
    assert res.status_code == 200 and res.content == b"# Notes"
    assert res.headers["content-type"] == "application/octet-stream"
    assert res.headers["content-disposition"] == 'attachment; filename="Notes.md"'


async def test_tampered_original_is_not_served(client_for, db):
    doc, _ = _pdf(db)
    db.commit()
    blobs = MemoryBlobStore()
    sql = "SELECT blob_key FROM kh.document_revisions WHERE document_id = %s"
    key = db.execute(sql, (doc,)).fetchone()[0]
    blobs.objects[key] = (b"%PDF- tampered", "application/pdf")
    res = await client_for(["all"], blobs=blobs).get(f"/api/v1/documents/{doc}/original")
    assert res.status_code == 500 and res.json()["error"] == "internal"
    assert _audit(db, "original_downloaded") == []


async def test_hidden_document_is_404(client_for, db):
    secret = add_doc(db, audience="finance", title="Budget")
    db.commit()
    client = client_for(["all"])
    for tail in ("content", "original"):
        missing = await client.get(f"/api/v1/documents/{uuid.uuid4()}/{tail}")
        hidden = await client.get(f"/api/v1/documents/{secret}/{tail}")
        assert hidden.status_code == 404 and hidden.json() == {"error": "not_found", "message": "not found"}
        assert hidden.json() == missing.json() and "Budget" not in hidden.text
    assert _audit(db, "original_downloaded") == []
    assert 'kh_downloads_total{result="not_found"} 2' in METRICS.render()


async def test_download_slots_are_limited(client_for, db):
    doc, _ = _pdf(db)
    db.commit()
    blobs = SlowBlobs()
    client = client_for(["all"], blobs=blobs, concurrency=1)
    first = asyncio.create_task(client.get(f"/api/v1/documents/{doc}/original"))
    await asyncio.wait_for(blobs.started.wait(), 10)
    second = await client.get(f"/api/v1/documents/{doc}/original")
    assert second.status_code == 429 and second.json()["error"] == "rate_limited"
    assert second.headers["retry-after"] == "1"
    blobs.release.set()
    assert (await first).status_code == 200
    assert (await client.get(f"/api/v1/documents/{doc}/original")).status_code == 200  # the slot is free
    rendered = METRICS.render()
    assert 'kh_downloads_total{result="limited"} 1' in rendered
    assert 'kh_downloads_total{result="ok"} 2' in rendered
    assert len(_audit(db, "original_downloaded")) == 2


# --- content ----------------------------------------------------------------------------------------


async def test_markdown_content(client_for, db):
    doc = add_doc(db, title="Guide", body="# Guide\n\nHello")
    plain = add_doc(db, title="Plain", body="just text")
    db.execute("ALTER TABLE kh.document_revisions DISABLE TRIGGER document_revisions_immutable")
    db.execute("UPDATE kh.document_revisions SET content_type = 'text/plain' WHERE document_id = %s", [plain])
    db.execute("ALTER TABLE kh.document_revisions ENABLE TRIGGER document_revisions_immutable")
    db.commit()
    client = client_for(["all"])
    res = await client.get(f"/api/v1/documents/{doc}/content")
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    models.ContentAnswer.model_validate(res.json())
    assert res.json() == {
        "format": "markdown", "body": "# Guide\n\nHello", "truncated": False, "extraction": None,
        "rendition": None,
    }  # fmt: skip
    text = (await client.get(f"/api/v1/documents/{plain}/content")).json()
    assert text["format"] == "text" and text["body"] == "just text"


async def test_content_is_cut_at_one_mebibyte(client_for, db):
    doc = add_doc(db, title="Big", body="a" * (1024 * 1024 + 10))
    db.commit()
    body = (await client_for(["all"]).get(f"/api/v1/documents/{doc}/content")).json()
    assert body["truncated"] is True and len(body["body"]) == 1024 * 1024


async def test_extracted_content_with_its_state(client_for, db):
    doc, rendition = add_processed_doc(db, markdown="# Scan\n\nExtracted", state="degraded")
    ok_doc, ok_rendition = add_processed_doc(db, markdown="Clean", state="passed")
    db.commit()
    client = client_for(["all"])
    degraded = (await client.get(f"/api/v1/documents/{doc}/content")).json()
    assert degraded == {
        "format": "markdown", "body": "# Scan\n\nExtracted", "truncated": False, "extraction": "degraded",
        "rendition": rendition,
    }  # fmt: skip
    clean = (await client.get(f"/api/v1/documents/{ok_doc}/content")).json()
    assert clean["extraction"] == "passed" and clean["rendition"] == ok_rendition and clean["body"] == "Clean"


async def test_processed_document_without_a_usable_rendition_is_404(client_for, db):
    doc, rendition = add_processed_doc(db)
    db.execute("UPDATE kh.renditions SET state = 'failed' WHERE id = %s", (rendition,))
    db.commit()
    res = await client_for(["all"]).get(f"/api/v1/documents/{doc}/content")
    assert res.status_code == 404


async def test_retired_revision_content(client_for, db):
    doc = _with_two_revisions(db)
    client = client_for(["all"])
    assert (await client.get(f"/api/v1/documents/{doc}/content")).json()["body"] == "New text"
    assert (await client.get(f"/api/v1/documents/{doc}/content?revision=2")).json()["body"] == "New text"
    old = await client.get(f"/api/v1/documents/{doc}/content?revision=1")
    assert old.status_code == 200 and old.json()["body"] == "Old text"
    original = await client.get(f"/api/v1/documents/{doc}/original?revision=1")
    assert original.content == b"Old text"
    assert _audit(db, "original_downloaded")[0][2] == {"revision": 1}
    assert (await client.get(f"/api/v1/documents/{doc}/content?revision=3")).status_code == 404


async def test_pending_revision_is_not_readable(client_for, db):
    doc = _with_two_revisions(db)
    pending = b"Pending text"
    sha = hashlib.sha256(pending).hexdigest()
    SEEDED_BODIES[f"docs/{doc}/rev3/{sha}"] = pending
    _insert(
        db, "document_revisions",
        dict(
            document_id=doc, number=3, blob_key=f"docs/{doc}/rev3/{sha}", sha256=sha, size=len(pending),
            content_type="text/markdown", title="Policy", labels=[], supersedes=[], derived_from=[],
            authority="authoritative", policy="wf-all", digest=sha, state="pending",
        ),
    )  # fmt: skip
    db.commit()
    client = client_for(["all"])
    assert (await client.get(f"/api/v1/documents/{doc}/content?revision=3")).status_code == 404
    assert (await client.get(f"/api/v1/documents/{doc}/original?revision=3")).status_code == 404


async def test_bad_parameters(client_for, db):
    doc = add_doc(db)
    db.commit()
    client = client_for(["all"])
    for query in ("revision=0", "revision=x", "other=1"):
        res = await client.get(f"/api/v1/documents/{doc}/content?{query}")
        assert res.status_code == 400 and res.json()["error"] == "bad_request", query
    res = await client.get("/api/v1/documents/nope/original")
    assert res.status_code == 400 and res.json()["message"] == "id: invalid"


async def test_content_requires_sign_in(web_client):
    client = web_client(["all"], signed_in=False)
    for path in (f"documents/{uuid.uuid4()}/content", f"documents/{uuid.uuid4()}/original", "datasets",
                 "datasets/deals/rows"):
        assert (await client.get(f"/api/v1/{path}")).status_code == 401, path


# --- datasets ---------------------------------------------------------------------------------------


@pytest.fixture
def deals(db, fresh_db):
    ds = make_dataset(fresh_db)
    rows = [
        ("all", "a1", "A1", "won", 10, "never shown"),
        ("all", "a2", "A2", "open", 5, "never shown"),
        ("mgmt", "m1", "M1", "open", 100, "never shown"),
    ]
    for aud, key, name, stage, amount, note in rows:
        db.execute(
            "INSERT INTO kh_data.deals"
            " (_audience, _key, _source_updated_at, name, stage, amount, secret_note)"
            " VALUES (%s, %s, now(), %s, %s, %s, %s)",
            (aud, key, name, stage, amount, note),
        )
    db.commit()
    return ds


async def test_datasets_list(client_for, deals):
    client = client_for(["all"])
    res = await client.get("/api/v1/datasets")
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    answer = models.DatasetsAnswer.model_validate(res.json())
    assert [d.name for d in answer.datasets] == ["accounts", "deals"]  # deals has a ref column to accounts


async def test_dataset_rows_with_a_filter(client_for, deals):
    client = client_for(["all"])
    res = await client.get("/api/v1/datasets/deals/rows")
    assert res.status_code == 200
    answer = res.json()
    models.DatasetRowsAnswer.model_validate(answer)
    assert answer["dataset"] == "deals" and answer["truncated"] is False
    assert "secret_note" not in answer["columns"] and "never shown" not in res.text
    assert {"name", "stage", "amount"} <= set(answer["columns"])
    assert len(answer["rows"]) == 2  # the mgmt row is not the caller's

    where = json.dumps([{"column": "stage", "op": "eq", "value": "open"}])
    filtered = (await client.get("/api/v1/datasets/deals/rows", params={"where": where})).json()
    name = filtered["columns"].index("name")
    assert [r[name] for r in filtered["rows"]] == ["A2"]

    ordered = (
        await client.get("/api/v1/datasets/deals/rows", params=[("order", "-amount"), ("limit", "1")])
    ).json()
    amount = ordered["columns"].index("amount")
    assert len(ordered["rows"]) == 1 and ordered["truncated"] is True
    assert ordered["rows"][0][amount] in (10, "10", 10.0)


async def test_dataset_rows_errors(client_for, deals):
    client = client_for(["all"])
    gone = await client.get("/api/v1/datasets/nope/rows")
    assert gone.status_code == 404 and gone.json()["error"] == "not_found"
    outsider = await client_for(["hr"]).get("/api/v1/datasets/deals/rows")
    assert outsider.status_code == 404 and outsider.json() == gone.json()
    bad = ({"limit": "101"}, {"limit": "0"}, {"where": "not json"}, {"as_of": "yesterday"}, {"x": "1"})
    for query in bad:
        res = await client.get("/api/v1/datasets/deals/rows", params=query)
        assert res.status_code == 400 and res.json()["error"] == "bad_request", query


async def test_pending_revision_retired_by_key_revoke_is_not_readable(client_for, db):
    """kh.retire_pending (key revoke) retires never-approved proposals; readers must not see them."""
    doc = _with_two_revisions(db)
    pending = b"Compromised key text"
    sha = hashlib.sha256(pending).hexdigest()
    SEEDED_BODIES[f"docs/{doc}/rev3/{sha}"] = pending
    _insert(
        db, "document_revisions",
        dict(
            document_id=doc, number=3, blob_key=f"docs/{doc}/rev3/{sha}", sha256=sha, size=len(pending),
            content_type="text/markdown", title="Policy", labels=[], supersedes=[], derived_from=[],
            authority="authoritative", policy="wf-all", digest=sha, state="pending",
            submitted_by_sub="k:revoked",
        ),
    )  # fmt: skip
    db.commit()
    assert db.execute("SELECT kh.retire_pending('k:revoked')").fetchone() == (1,)
    db.commit()
    client = client_for(["all"])
    assert (await client.get(f"/api/v1/documents/{doc}/content?revision=3")).status_code == 404
    assert (await client.get(f"/api/v1/documents/{doc}/original?revision=3")).status_code == 404


# --- retired processed revisions and the stage tables (plan 163, 3.3) -----------------------------------


def _publish_markdown_update(db, doc: str) -> None:
    """Retire revision 1 of ``doc`` and publish a Markdown revision 2 (the active rendition stays)."""
    _decide(db, doc, 1, "retired")
    new = b"Authored text"
    sha = hashlib.sha256(new).hexdigest()
    key = f"docs/{doc}/rev2/{sha}"
    SEEDED_BODIES[key] = new
    rev = _insert(
        db, "document_revisions",
        dict(
            document_id=doc, number=2, blob_key=key, sha256=sha, size=len(new), content_type="text/markdown",
            title="Scan", labels=[], supersedes=[], derived_from=[], authority="authoritative",
            policy="wf-all", digest=sha, state="published", published_authority="authoritative",
        ),
    )  # fmt: skip
    db.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (rev, doc))
    _decide(db, doc, 2, "published")


def _extra_rendition(
    db, doc: str, text: str, state: str, finished: str, recognition: str | None = None
) -> str:
    """A further rendition of revision 1's original with Markdown ``text``; never made active here."""
    original = db.execute(
        "SELECT sha256 FROM kh.document_revisions WHERE document_id = %s AND number = 1", (doc,)
    ).fetchone()[0]
    rid = str(uuid.uuid4())
    md = text.encode()
    key = f"derived/{doc}/{rid}/document.md"
    SEEDED_BODIES[key] = md
    cols = dict(
        id=rid, document_id=doc, sha256=original, config_hash=f"cfg-{rid}", processor="docling", state=state,
        artifacts=json.dumps({"markdown": {"key": key, "sha256": hashlib.sha256(md).hexdigest()}}),
        finished_at=finished,
    )
    if recognition is not None:
        cols["recognition_id"] = recognition
    db.execute(
        f"INSERT INTO kh.renditions ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
        list(cols.values()),
    )
    return rid


def _candidates(db, doc: str) -> tuple[str, str]:
    """An unused enhanced rendition and a held native one of revision 1's original, both newer than all."""
    original = db.execute(
        "SELECT sha256 FROM kh.document_revisions WHERE document_id = %s AND number = 1", (doc,)
    ).fetchone()[0]
    rec = str(uuid.uuid4())
    db.execute(
        "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile)"
        " VALUES (%s, %s, %s, 'fp-vlm', 0, 'enhanced', 'granite-full')",
        (rec, doc, original),
    )
    enhanced = _extra_rendition(db, doc, "Enhanced candidate", "passed", "2099-01-01", recognition=rec)
    held = _extra_rendition(db, doc, "Held native text", "passed", "2099-01-02")
    return enhanced, held


async def test_retired_revision_with_its_rendition_still_active(client_for, db):
    doc, rendition = add_processed_doc(db, markdown="First reading")
    _publish_markdown_update(db, doc)
    enhanced, held = _candidates(db, doc)
    db.commit()
    client = client_for(["all"])
    old = (await client.get(f"/api/v1/documents/{doc}/content?revision=1")).json()
    assert old["body"] == "First reading" and old["rendition"] == rendition
    assert (await client.get(f"/api/v1/documents/{doc}/content")).json()["body"] == "Authored text"


async def test_retired_revision_shows_its_superseded_rendition_and_not_the_candidates(client_for, db):
    doc, first = add_processed_doc(db, markdown="First reading")
    db.execute("""UPDATE kh.renditions SET quality = '{"state": "passed"}' WHERE id = %s""", (first,))
    # revision 2 with another original publishes its own rendition; the first one is superseded
    _decide(db, doc, 1, "retired")
    pdf = b"%PDF-1.7 second original " + doc.encode()
    sha = hashlib.sha256(pdf).hexdigest()
    rev = _insert(
        db, "document_revisions",
        dict(
            document_id=doc, number=2, blob_key=f"docs/{doc}/rev2/{sha}", sha256=sha, size=len(pdf),
            content_type="application/pdf", title="Scan", labels=[], supersedes=[], derived_from=[],
            authority="authoritative", policy="wf-all", digest=sha, state="published",
            published_authority="authoritative",
        ),
    )  # fmt: skip
    md = b"Second reading"
    key = f"derived/{doc}/{sha}/cfg/document.md"
    SEEDED_BODIES[key] = md
    second = str(uuid.uuid4())
    db.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, artifacts)"
        " VALUES (%s, %s, %s, 'cfg', 'docling', 'passed', %s::jsonb)",
        (second, doc, sha, json.dumps({"markdown": {"key": key, "sha256": hashlib.sha256(md).hexdigest()}})),
    )
    db.execute("UPDATE kh.renditions SET state = 'superseded' WHERE id = %s", (first,))
    db.execute(
        "UPDATE kh.documents SET published_revision = %s, active_rendition = %s WHERE id = %s",
        (rev, second, doc),
    )
    _decide(db, doc, 2, "published")
    enhanced, held = _candidates(db, doc)
    db.commit()
    client = client_for(["all"])
    old = (await client.get(f"/api/v1/documents/{doc}/content?revision=1")).json()
    assert old == {
        "format": "markdown", "body": "First reading", "truncated": False, "extraction": "passed",
        "rendition": first,
    }  # fmt: skip
    new = (await client.get(f"/api/v1/documents/{doc}/content")).json()
    assert new["body"] == "Second reading" and new["rendition"] == second


@pytest.mark.parametrize("kind", ["enhanced", "held_native"])
async def test_history_of_a_retired_revision_shows_no_candidate(client_for, db, kind):
    """Plan 163, p35: revision 1 was retired for a Markdown revision 2. Its text, its history row and its
    original are the active text's; a candidate of its original (an enhanced one, or a held native
    replacement, each newer than everything) is in none of them."""
    doc, first = add_processed_doc(db, markdown="First reading")
    sha = db.execute("SELECT sha256 FROM kh.renditions WHERE id = %s", (first,)).fetchone()[0]
    SEEDED_BODIES[f"docs/{doc}/rev1/{sha}"] = b"%PDF-1.7 original bytes " + doc.encode()
    _publish_markdown_update(db, doc)
    enhanced, held = _candidates(db, doc)
    db.execute("DELETE FROM kh.renditions WHERE id = %s", (held if kind == "enhanced" else enhanced,))
    candidate = enhanced if kind == "enhanced" else held
    db.commit()
    client = client_for(["all"])
    old = await client.get(f"/api/v1/documents/{doc}/content?revision=1")
    assert old.json() == {
        "format": "markdown", "body": "First reading", "truncated": False, "extraction": "passed",
        "rendition": first,
    }  # fmt: skip
    history = await client.get(f"/api/v1/documents/{doc}/revisions")
    download = await client.get(f"/api/v1/documents/{doc}/original?revision=1")
    assert download.status_code == 200 and download.headers["etag"] == f'"{sha}"'
    for res in (old, history, download):
        for mark in (candidate, "Enhanced candidate", "Held native text"):
            assert mark not in res.text and mark not in str(dict(res.headers))
    assert [r["number"] for r in history.json()["items"]] == [2, 1]
    assert (await client.get(f"/api/v1/documents/{doc}/content")).json()["body"] == "Authored text"


# The rule of the retired revision's text before migration 0032 (web/content.py until then).
_RULE_BEFORE_0032 = (
    "SELECT r.id FROM kh.renditions r JOIN kh.documents d ON d.id = r.document_id"
    " WHERE r.document_id = %s AND r.sha256 = %s AND r.state IN ('passed', 'degraded')"
    " AND r.artifacts -> 'markdown' ->> 'key' IS NOT NULL"
    " ORDER BY (r.id = d.active_rendition) DESC, r.finished_at DESC NULLS LAST LIMIT 1"
)


@pytest.fixture
def before_0032(fresh_db):
    """``kh_fresh`` rebuilt at migration 0031, before the app and the ``db`` connection open."""
    from knowledge_hub.db.migrate import migrate

    with psycopg.connect(fresh_db.admin_dsn(), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {FRESH_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {FRESH_DB} OWNER kh_migrator")
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute("CREATE EXTENSION vector")
    dsn = fresh_db.dsn("kh_migrator", FRESH_DB)
    migrate(dsn, stop_after="0031_admin_purge.sql")
    return lambda: migrate(dsn, stop_after="0032_processing_stages.sql")


async def test_the_same_revision_shows_the_same_text_before_and_after_the_migration(
    before_0032, client_for, db, fresh_db
):
    # still active after a Markdown update
    active_doc, active = add_processed_doc(db, markdown="Kept reading")
    _publish_markdown_update(db, active_doc)
    # neither active nor superseded: the newest usable rendition of the original was shown
    loose_doc, loose_first = add_processed_doc(db, markdown="Older reading")
    _publish_markdown_update(db, loose_doc)
    db.execute("UPDATE kh.renditions SET finished_at = '2026-01-01' WHERE id = %s", (loose_first,))
    loose_newest = _extra_rendition(db, loose_doc, "Newest reading", "degraded", "2026-02-01")
    db.execute("UPDATE kh.documents SET active_rendition = NULL WHERE id = %s", (loose_doc,))
    # a published processed revision
    published_doc, _ = add_processed_doc(db, markdown="Published reading")
    db.commit()
    expected = {}
    with psycopg.connect(fresh_db.dsn("kh_app", FRESH_DB)) as conn:
        conn.execute("SELECT set_config('kh.audiences', 'all', false)")
        for doc in (active_doc, loose_doc):
            original = db.execute(
                "SELECT sha256 FROM kh.document_revisions WHERE document_id = %s AND number = 1", (doc,)
            ).fetchone()[0]
            expected[doc] = str(conn.execute(_RULE_BEFORE_0032, (doc, original)).fetchone()[0])
    assert expected == {active_doc: active, loose_doc: loose_newest}
    client = client_for(["all"])
    published_before = (await client.get(f"/api/v1/documents/{published_doc}/content")).json()

    assert before_0032() == ["0032_processing_stages.sql"]
    for doc in (active_doc, loose_doc):
        _candidates(db, doc)
    db.commit()
    for doc, rendition in expected.items():
        got = (await client.get(f"/api/v1/documents/{doc}/content?revision=1")).json()
        assert got["rendition"] == rendition, doc
        assert got["body"] == {active: "Kept reading", loose_newest: "Newest reading"}[rendition]
    assert (await client.get(f"/api/v1/documents/{published_doc}/content")).json() == published_before
