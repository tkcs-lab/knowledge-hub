"""The renditions, keys, audit and usage reads against a real database (plan 115, 3.14)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.panel.app import build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.settings import PanelSettings
from knowledge_hub.settings import Settings
from tests.support.pg import FRESH_DB
from tests.support.seed import add_doc, add_usage

pytestmark = pytest.mark.integration

SECRET_TEXT = "EXTRACTED-TEXT-MUST-NOT-LEAK"
QUERY_TEXT = "confidential search words"
T0 = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


def _config() -> KhConfig:
    return KhConfig(
        people={"alice": "alice@example.test"},
        groups={"all": GroupConfig(members=["alice"], approvers=["alice"])},
    )


def _rendition(conn, doc, sha, state, created, reasons=(), accepted_by=None):
    rid = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, versions,"
        " quality, diagnostics, artifacts, created_at, finished_at, accepted_by)"
        " VALUES (%s, %s, %s, %s, 'docling', %s, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s, %s, %s)",
        (
            rid, doc, sha, f"h-{rid}", state, json.dumps({"docling": "2.1"}),
            json.dumps({"reasons": list(reasons), "metrics": {"chunks": 3}}),
            json.dumps({"errors": [{"category": "ocr", "message": "ocr failed"}], "seconds": 1.5}),
            json.dumps({"markdown": {"key": SECRET_TEXT, "sha256": "x", "size": 1}}),
            created, created + timedelta(seconds=5), accepted_by,
        ),
    )
    return rid


@pytest.fixture
def seeded(fresh_db):
    ids: dict = {}
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        conn.execute("INSERT INTO kh.groups (name) VALUES ('all')")
        ids["doc"] = add_doc(conn, title="Annual report", body="the body")
        sha = conn.execute(
            "SELECT sha256 FROM kh.document_revisions WHERE document_id = %s", (ids["doc"],)
        ).fetchone()[0]
        ids["failed1"] = _rendition(conn, ids["doc"], sha, "failed", T0, ["timeout_total"])
        later = T0 + timedelta(minutes=1)
        ids["failed2"] = _rendition(conn, ids["doc"], sha, "failed", later, ["converter_error"])
        ids["passed"] = _rendition(conn, ids["doc"], sha, "passed", T0 + timedelta(minutes=2))
        # usage: two people, one search with a query text, opens of the document
        add_usage(conn, who="a" * 32, query=QUERY_TEXT, at=datetime.now(UTC))
        add_usage(conn, who="b" * 32, query="other words", at=datetime.now(UTC))
        for who in ("a" * 32, "a" * 32, "b" * 32):
            add_usage(conn, kind="open", who=who, query=None, min_authority=None,
                      owner_keys=[f"doc:{ids['doc']}"], at=datetime.now(UTC))
        add_usage(conn, who="c" * 32, query="ancient", at=datetime.now(UTC) - timedelta(days=100))
        # audit events
        for action, target, days in (("signed_in", "u:a@example.test", 0), ("admin_op", "label.add", 0),
                                     ("admin_op", "label.remove", 5), ("published", "doc:x", 40)):
            conn.execute(
                "INSERT INTO kh.audit_events (at, actor_sub, actor_type, action, target, policy, detail)"
                " VALUES (now() - make_interval(days => %s), 'u:a@example.test', 'admin', %s, %s, '',"
                " %s::jsonb)", (days, action, target, json.dumps({"args": ["name"]})),
            )
        # keys
        conn.execute(
            "INSERT INTO kh.api_keys (id, secret_sha256, name, audience, tools, created_by)"
            " VALUES ('abcdefghij', decode(repeat('ab', 32), 'hex'), 'n8n feed', 'all',"
            " ARRAY['search'], 'admin@example.test')"
        )
        conn.commit()
    return ids


def _client(ctx):
    transport = httpx.ASGITransport(app=build_panel_app(ctx))
    return httpx.AsyncClient(transport=transport, base_url="http://panel.test")


def _ctx(indexer_pool, tmp_path, hub_settings=None):
    cfg_file = tmp_path / "kh.yaml"
    cfg_file.write_text("")
    return PanelContext(
        settings=PanelSettings(env="dev", config_file=cfg_file, dev_admin="admin@example.test"),
        signer=None, upstream=None, load_config=_config, pool=indexer_pool, hub_settings=hub_settings,
    )


@pytest.fixture
async def client(indexer_pool, tmp_path):
    async with _client(_ctx(indexer_pool, tmp_path)) as c:
        yield c


@pytest.fixture
async def keys_client(indexer_pool, tmp_path, fresh_db):
    pw = tmp_path / "migrator.pw"
    pw.write_text("unused-with-trust\n")
    hub = Settings(db_host=str(fresh_db.sock), db_port=5432, db_name=FRESH_DB, db_migrator_password_file=pw)
    async with _client(_ctx(indexer_pool, tmp_path, hub)) as c:
        yield c


# ---- renditions ----


async def test_failed_renditions_listed(seeded, client):
    r = await client.get("/api/renditions?state=failed")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body = r.json()
    assert [i["id"] for i in body["items"]] == [seeded["failed2"], seeded["failed1"]]
    item = body["items"][0]
    assert item["reasons"] == ["converter_error"]
    assert item["metrics"] == {"chunks": 3}
    assert item["diagnostics_errors"] == [{"category": "ocr", "message": "ocr failed"}]
    assert item["versions"] == {"docling": "2.1"}
    assert item["document"] == f"doc:{seeded['doc']}"
    assert (item["title"], item["group"]) == ("Annual report", "all")
    assert item["content_type"] == "text/markdown" and item["state"] == "failed"
    assert item["accepted_by"] is None and item["created_at"] and item["finished_at"]
    assert body["next"] is None
    assert SECRET_TEXT not in r.text and "artifacts" not in item


async def test_renditions_filter_by_document_and_state(seeded, client):
    everything = (await client.get(f"/api/renditions?doc=doc:{seeded['doc']}")).json()["items"]
    assert len(everything) == 3
    unknown = "doc:00000000-0000-0000-0000-000000000000"
    assert (await client.get(f"/api/renditions?doc={unknown}")).json()["items"] == []
    passed = (await client.get("/api/renditions?state=passed")).json()["items"]
    assert [i["state"] for i in passed] == ["passed"]


async def test_renditions_paginate_with_next_and_before(seeded, client):
    first = (await client.get("/api/renditions?limit=2")).json()
    assert [i["id"] for i in first["items"]] == [seeded["passed"], seeded["failed2"]]
    assert first["next"]
    second = (await client.get(f"/api/renditions?limit=2&before={first['next']}")).json()
    assert [i["id"] for i in second["items"]] == [seeded["failed1"]]
    assert second["next"] is None


@pytest.mark.parametrize(
    "query",
    ["before=%%%", "before=Zm9v", "limit=0", "limit=201", "limit=x", "state=nope", "doc=doc:nope"],
)
async def test_renditions_refuse_bad_parameters(seeded, client, query):
    assert (await client.get(f"/api/renditions?{query}")).status_code == 400


async def test_one_rendition(seeded, client):
    r = await client.get(f"/api/renditions/{seeded['failed1']}")
    assert r.status_code == 200 and r.json()["reasons"] == ["timeout_total"]
    assert SECRET_TEXT not in r.text
    assert (await client.get(f"/api/renditions/{uuid.uuid4()}")).status_code == 404
    assert (await client.get("/api/renditions/not-a-uuid")).status_code == 404


# ---- keys ----


async def test_keys_without_secret_hash(seeded, keys_client):
    r = await keys_client.get("/api/keys")
    assert r.status_code == 200
    [item] = r.json()["items"]
    assert set(item) == {
        "id", "name", "group", "tools", "policy", "created_by", "created_at", "expires_at",
        "last_used_at", "revoked_at",
    }
    assert (item["id"], item["name"]) == ("abcdefghij", "n8n feed")
    assert (item["group"], item["tools"]) == ("all", ["search"])
    assert "secret" not in r.text and "abababab" not in r.text


async def test_keys_unavailable_without_a_migrator_password_file(seeded, client):
    r = await client.get("/api/keys")
    assert r.status_code == 503 and r.json() == {"error": "unavailable"}


# ---- audit ----


async def test_audit_filters_and_keyset(seeded, client):
    everything = (await client.get("/api/audit")).json()["items"]
    assert [i["action"] for i in everything].count("admin_op") == 2
    ops = (await client.get("/api/audit?action=admin_op")).json()["items"]
    assert {i["target"] for i in ops} == {"label.add", "label.remove"}
    assert ops[0]["actor_type"] == "admin" and ops[0]["detail"] == {"args": ["name"]}
    one = (await client.get("/api/audit?action=admin_op&target=label.add")).json()["items"]
    assert [i["target"] for i in one] == ["label.add"]
    since = (datetime.now(UTC) - timedelta(days=10)).date().isoformat()
    recent = (await client.get(f"/api/audit?since={since}")).json()["items"]
    assert "published" not in {i["action"] for i in recent}
    page = (await client.get("/api/audit?action=admin_op&limit=1")).json()
    assert len(page["items"]) == 1 and page["next"] == str(page["items"][0]["id"])
    older = (await client.get(f"/api/audit?action=admin_op&limit=1&before={page['next']}")).json()
    assert [i["target"] for i in older["items"]] == ["label.add"] and older["next"] is None


@pytest.mark.parametrize("query", ["since=yesterday", "before=-1", "before=x", "limit=0", "limit=201"])
async def test_audit_refuses_bad_parameters(seeded, client, query):
    assert (await client.get(f"/api/audit?{query}")).status_code == 400


# ---- usage ----


async def test_usage_without_query_text(seeded, client):
    r = await client.get("/api/usage")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"days", "top_documents"}
    today = body["days"][0]
    assert today == {"day": datetime.now(UTC).date().isoformat(), "searches": 2, "opens": 3, "people": 2}
    assert body["top_documents"] == [{"id": f"doc:{seeded['doc']}", "title": "Annual report", "opens": 3}]
    for forbidden in (QUERY_TEXT, "other words", "a" * 32, "b" * 32, "query", "who"):
        assert forbidden not in r.text


async def test_usage_window(seeded, client):
    assert len((await client.get("/api/usage?days=1")).json()["days"]) == 1
    wide = (await client.get("/api/usage?days=180")).json()["days"]
    assert len(wide) == 2  # the 100 day old search is inside the widest window
    assert (await client.get("/api/usage?days=0")).status_code == 400
    assert (await client.get("/api/usage?days=181")).status_code == 400


# ---- local-only masking (plan 128, 3.3) ----

CANARY = "CANARY-LOCAL-7f3a"


@pytest.fixture
def local_seeded(seeded, fresh_db):
    """A group marked in kh.yaml, one marked only in the database, and rows of both carrying a canary."""
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        conn.execute("INSERT INTO kh.groups (name, local_only) VALUES ('secret', true), ('dbonly', true)")
        sha = None
        for group in ("secret", "dbonly"):
            doc = add_doc(conn, title=f"{CANARY} title {group}", audience=group, body=f"{CANARY} body")
            sha = conn.execute(
                "SELECT sha256 FROM kh.document_revisions WHERE document_id = %s", (doc,)
            ).fetchone()[0]
            rid = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, versions,"
                " quality, diagnostics, artifacts, created_at, finished_at)"
                " VALUES (%s, %s, %s, %s, 'docling', 'failed', '{}'::jsonb, %s::jsonb, %s::jsonb,"
                " '{}'::jsonb, %s, %s)",
                (rid, doc, sha, f"h-{rid}", json.dumps(ENRICHED),
                 json.dumps({"errors": [{"category": "ocr", "message": f"{CANARY} diagnostic"}]}), T0, T0),
            )
            for who in ("a" * 32, "b" * 32):
                add_usage(conn, kind="open", who=who, query=None, min_authority=None,
                          owner_keys=[f"doc:{doc}"], at=datetime.now(UTC))
            conn.execute(
                "SELECT kh.audit_put('withdrawn', %s, 'p', %s::jsonb)",
                (f"doc:{doc}", json.dumps({"source": "drive", "source_ref": f"{CANARY}/{group}.md"})),
            )
            conn.execute(
                "INSERT INTO kh.datasets (name, title, description, audiences)"
                " VALUES (%s, %s, %s, %s)",
                (f"ds_{group}", f"{CANARY} dataset", f"{CANARY} description", [group]),
            )
            conn.execute(
                "INSERT INTO kh.columns (dataset, name, ordinal, type, label, choices, source_name)"
                " VALUES (%s, 'stage', 1, 'choice', %s, %s, %s)",
                (f"ds_{group}", f"{CANARY} label", [f"{CANARY} choice"], f"{CANARY} source"),
            )
        conn.execute("INSERT INTO kh.datasets (name, title, description, audiences)"
                     " VALUES ('open_ds', 'Open dataset', 'visible', '{all}')")
        open_doc = conn.execute("SELECT id FROM kh.documents WHERE audience = 'all' LIMIT 1").fetchone()[0]
        conn.execute(
            "SELECT kh.audit_put('withdrawn', %s, 'p', %s::jsonb)",
            (f"doc:{open_doc}", json.dumps({"source": "drive", "source_ref": "open/path.md"})),
        )
        conn.execute(
            "INSERT INTO kh.index_jobs (kind, state, attempts, last_error, payload)"
            " VALUES ('index_document', 'failed', 1, %s, '{}'::jsonb)", (f"{CANARY} error",),
        )
        conn.commit()
    return seeded


def _local_config() -> KhConfig:
    return KhConfig(
        people={"alice": "alice@example.test"},
        groups={
            "all": GroupConfig(members=["alice"], approvers=["alice"]),
            "secret": GroupConfig(members=["alice"], approvers=["alice"], local_only=True),
        },
    )


ENRICHED = {"metrics": {"enrichment": {"status": "complete", "described": 1, "skipped": 0, "failed": 0},
                        "described_images": ["c" * 64]}}


async def test_panel_masks_local_only_content(local_seeded, indexer_pool, tmp_path):
    ctx = _ctx(indexer_pool, tmp_path)
    ctx.load_config = _local_config
    async with _client(ctx) as c:
        for path in ("/api/renditions", "/api/usage", "/api/datasets", "/api/pipeline", "/api/groups",
                     "/api/audit"):
            r = await c.get(path)
            assert r.status_code == 200, path
            assert CANARY not in r.text, path
        renditions = (await c.get("/api/renditions")).json()["items"]
        masked = [i for i in renditions if i["group"] in ("secret", "dbonly")]
        assert len(masked) == 2
        for item in masked:
            assert item["title"] == "(local only)"
            assert item["diagnostics_errors"] == [{"category": "ocr", "message": "(local only)"}]
            # picture fingerprints are content facts (merge-main-2); the counts stay
            assert "described_images" not in item["metrics"] and "c" * 64 not in json.dumps(item)
            assert item["metrics"]["enrichment"]["described"] == 1
            one = (await c.get(f"/api/renditions/{item['id']}")).json()
            assert CANARY not in json.dumps(one) and one["title"] == "(local only)"
        answer = (await c.get("/api/datasets")).json()
        # a group marked in kh.yaml or in the database is not offered as an audience
        assert answer["audience_options"] == ["all"]
        datasets = {d["name"]: d for d in answer["datasets"]}
        for name in ("ds_secret", "ds_dbonly"):
            d = datasets[name]
            assert (d["title"], d["description"]) == ("(local only)", "(local only)")
            assert d["columns"][0]["label"] == "(local only)" and d["columns"][0]["name"] == "stage"
            assert d["columns"][0]["choices"] == ["(local only)"]
            assert d["columns"][0]["source_name"] == "(local only)"
        assert datasets["open_ds"]["title"] == "Open dataset"
        tops = (await c.get("/api/usage")).json()["top_documents"]
        assert {t["title"] for t in tops} >= {"(local only)", "Annual report"}
        assert all(t["opens"] for t in tops)
        failed = (await c.get("/api/pipeline")).json()["failed"]
        assert failed and all(j["last_error"] == "(local only)" for j in failed)
        withdrawn = (await c.get("/api/audit?action=withdrawn")).json()["items"]
        refs = sorted(i["detail"]["source_ref"] for i in withdrawn)
        assert refs == ["(local only)", "(local only)", "open/path.md"]
        assert all(i["detail"]["source"] == "drive" for i in withdrawn)


async def test_groups_report_the_flag_in_both_places(local_seeded, indexer_pool, tmp_path):
    ctx = _ctx(indexer_pool, tmp_path)
    ctx.load_config = _local_config
    async with _client(ctx) as c:
        by_name = {g["name"]: g for g in (await c.get("/api/groups")).json()["groups"]}
    assert (by_name["secret"]["local_only"], by_name["secret"]["local_only_applied"]) == (True, True)
    assert (by_name["all"]["local_only"], by_name["all"]["local_only_applied"]) == (False, False)


async def test_nothing_is_masked_without_a_marked_group(seeded, client):
    r = await client.get("/api/renditions")
    assert {i["title"] for i in r.json()["items"]} == {"Annual report"}


# ---- profiles, stages, queue and candidates (plan 163, 3.3, 3.6, 3.8, 3.9) ----

CANARY = "CANARY-DOCUMENT-TEXT-MUST-NOT-LEAK"
NEW_PATHS = ("/api/profiles", "/api/enhancement/queue", "/api/candidates")


@pytest.fixture
def staged(fresh_db):
    """A published PDF with a native active text, an enhanced and a held native candidate, each assessed; the
    enhanced one has a ready build. Every free text field that could carry document text holds the canary."""
    from tests.integration.test_stage_tables import add_assessment, staged_doc
    from tests.support.processed import add_ready_build

    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        conn.execute("INSERT INTO kh.groups (name) VALUES ('all') ON CONFLICT DO NOTHING")
        conn.execute("INSERT INTO kh.groups (name, local_only) VALUES ('hr', true) ON CONFLICT DO NOTHING")
        ids = staged_doc(conn)
        checks = json.dumps(
            [
                {"check": "derived_coverage", "outcome": "pass", "reason": None, "locators": []},
                {"check": "text_agreement", "outcome": "fail", "reason": CANARY,
                 "locators": [{"page": 1, "box": [0, 0, 1, 1], "text": CANARY}]},
            ]
        )
        ids["flagged"] = add_assessment(
            conn, ids["enhanced"], quality_version=2, outcome="failed", checks=checks)
        for n, name in enumerate(("legacy", "active", "enhanced", "held")):  # the held one is the newest
            conn.execute("UPDATE kh.renditions SET created_at = %s WHERE id = %s",
                         (T0 + timedelta(minutes=n), ids[name]))
        ids["build"] = add_ready_build(conn, ids["doc"], ids["enhanced"], texts=(CANARY, CANARY))
        ids["active_build"] = add_ready_build(
            conn, ids["doc"], ids["active"], texts=(CANARY,), state="active")
        conn.execute(
            "UPDATE kh.renditions SET quality = %s::jsonb WHERE id = %s",
            (json.dumps({"reasons": ["table_uncertain", CANARY], "metrics": {"text_integrity": {}}}),
             ids["enhanced"]),
        )
        # a second, local-only document with a queued enhancement
        from tests.support.processed import add_processed_doc

        ids["hr_doc"], _ = add_processed_doc(conn, audience="hr", title="Salary review CANARY-TITLE")
        original = conn.execute("SELECT sha256 FROM kh.renditions WHERE document_id = %s LIMIT 1",
                                (ids["hr_doc"],)).fetchone()[0]
        for doc, sha, fp, state, reason, upstream in (
            (ids["doc"], None, "fp-vlm", "failed", CANARY, "unconfirmed"),
            (ids["hr_doc"], original, "fp-vlm", "queued", None, "not_contacted"),
        ):
            if sha is None:
                sha = conn.execute("SELECT sha256 FROM kh.renditions WHERE id = %s",
                                   (ids["active"],)).fetchone()[0]
            conn.execute(
                "INSERT INTO kh.enhancements (document_id, sha256, fingerprint, state, reason, requested_by,"
                " upstream, upstream_at) VALUES (%s, %s, %s, %s, %s, 'admin@example.test', %s,"
                " CASE WHEN %s = 'unconfirmed' THEN now() END)",
                (doc, sha, fp, state, reason, upstream, upstream),
            )
        conn.execute(
            "INSERT INTO kh.profile_state (kind, profile, content_type, converter, problems, effective,"
            " recognition_fingerprint, derived_fingerprint) VALUES ('profile', 'native-standard',"
            " 'application/pdf', 'native', '[]', %s::jsonb, 'fp-1', 'dfp-1'),"
            " ('profile', 'granite-full', 'application/pdf', 'enhancement', %s::jsonb, '{}', NULL, NULL)",
            (json.dumps({"ocr": True}), json.dumps(["enhancement_disabled"])),
        )
        conn.execute(
            "INSERT INTO kh.profile_state (kind, catalog) VALUES ('catalog', %s::jsonb)",
            (json.dumps({"pipelines": ["standard", "vlm"]}),),
        )
        conn.commit()
    return ids


async def test_profiles_with_problems_and_catalogue(staged, client):
    from knowledge_hub.api import admin_models as a

    r = await client.get("/api/profiles")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body = a.ProfileList.model_validate(r.json())
    rows = {p.profile: p for p in body.profiles}
    assert rows["native-standard"].converter == "native"
    assert rows["native-standard"].effective == {"ocr": True}
    assert (rows["native-standard"].recognition_fingerprint, rows["native-standard"].derived_fingerprint) == (
        "fp-1", "dfp-1")
    assert rows["granite-full"].problems == ["enhancement_disabled"]
    assert rows["granite-full"].recognition_fingerprint is None
    assert body.catalog == {"pipelines": ["standard", "vlm"]} and body.catalog_updated_at


async def test_stages_show_recognition_assessment_and_builds(staged, client):
    from knowledge_hub.api import admin_models as a

    r = await client.get(f"/api/documents/{staged['doc']}/stages")
    assert r.status_code == 200
    body = a.DocumentStages.model_validate(r.json())
    assert body.active_rendition == staged["active"] and body.title == "Scan"
    by_id = {x.id: x for x in body.renditions}
    assert set(by_id) == {staged["active"], staged["legacy"], staged["enhanced"], staged["held"]}
    assert by_id[staged["active"]].active and not by_id[staged["enhanced"]].active
    enhanced = by_id[staged["enhanced"]]
    assert enhanced.origin == "enhanced" and enhanced.recognition.kind == "enhanced"
    # the counting assessment is the newest row of the newest quality version; the canary is no code
    assert enhanced.assessment.id == staged["flagged"] and enhanced.assessment.outcome == "failed"
    assert enhanced.assessment.open_findings == 1
    flagged = next(c for c in enhanced.assessment.checks if c.check == "text_agreement")
    assert (flagged.reason, flagged.locators) == (None, 1)
    assert enhanced.reasons == ["table_uncertain"]
    assert [(b.state, b.chunks) for b in enhanced.builds] == [("ready", 2)]
    assert [(b.state, b.chunks) for b in by_id[staged["active"]].builds] == [("active", 1)]


async def test_stages_of_an_unknown_document_is_404(staged, client):
    assert (await client.get(f"/api/documents/{uuid.uuid4()}/stages")).status_code == 404
    assert (await client.get("/api/documents/not-an-id/stages")).status_code == 404


async def test_queue_with_the_four_statements_apart(staged, client):
    from knowledge_hub.api import admin_models as a
    from knowledge_hub.enhancement.queue import MODEL_SERVER_SENTENCE

    r = await client.get("/api/enhancement/queue")
    assert r.status_code == 200
    body = a.QueueAnswer.model_validate(r.json())
    c = body.control
    assert (c.admission, c.paused, c.draining, c.drained) == ("on", False, False, False)
    assert c.converter_child == "none" and c.upstream_unconfirmed == 1 and c.upstream_last
    assert (c.waiting, c.running, c.not_queued) == (1, 0, 0) and c.counts == {"queued": 1, "failed": 1}
    assert c.sentence == MODEL_SERVER_SENTENCE
    assert {row.state for row in body.items} == {"queued", "failed"}
    failed = next(row for row in body.items if row.state == "failed")
    assert failed.reason is None and failed.upstream == "unconfirmed"  # the canary is no code
    only = a.QueueAnswer.model_validate((await client.get("/api/enhancement/queue?state=queued")).json())
    assert [row.state for row in only.items] == ["queued"] and only.control.counts == c.counts
    assert (await client.get("/api/enhancement/queue?state=bogus")).status_code == 400


async def test_queue_read_does_not_change_the_queue(staged, client, fresh_db):
    def snapshot():
        with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
            return conn.execute(
                "SELECT id, state, attempts, updated_at FROM kh.enhancements ORDER BY id").fetchall()

    before = snapshot()
    assert (await client.get("/api/enhancement/queue")).status_code == 200
    assert snapshot() == before


async def test_queue_pages_by_cursor(staged, client):
    first = (await client.get("/api/enhancement/queue?limit=1")).json()
    assert len(first["items"]) == 1 and first["next"]
    second = (await client.get(f"/api/enhancement/queue?limit=1&before={first['next']}")).json()
    assert len(second["items"]) == 1 and second["next"] is None
    assert second["items"][0]["id"] != first["items"][0]["id"]


async def test_one_candidate_per_document_the_newest(staged, client):
    from knowledge_hub.api import admin_models as a

    r = await client.get("/api/candidates")
    assert r.status_code == 200
    body = a.CandidatePage.model_validate(r.json())
    assert [row.document for row in body.items] == [f"doc:{staged['doc']}"]
    held = body.items[0]
    assert held.candidate.rendition == staged["held"] and held.title == "Scan"
    assert not held.index_ready and held.candidate.build is None and held.assessment == "clear"
    assert (held.open_findings, held.checks) == (0, 0)
    assert (held.active.rendition, held.active.chunks) == (staged["active"], 1)


async def test_a_rejected_candidate_gives_way_to_the_next_with_its_numbers(staged, client, fresh_db):
    from knowledge_hub.api import admin_models as a

    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        conn.execute(
            "INSERT INTO kh.promotions (document_id, action, to_rendition, person)"
            " VALUES (%s, 'reject', %s, 'approver@example.test')", (staged["doc"], staged["held"]))
        conn.commit()
    body = a.CandidatePage.model_validate((await client.get("/api/candidates")).json())
    enhanced = body.items[0]
    assert enhanced.candidate.rendition == staged["enhanced"] and enhanced.candidate.origin == "enhanced"
    assert enhanced.index_ready
    assert (enhanced.candidate.build, enhanced.candidate.chunks) == (staged["build"], 2)
    assert (enhanced.assessment, enhanced.open_findings, enhanced.checks) == ("failed", 1, 2)


async def test_titles_of_local_only_documents_are_masked(staged, client):
    queue = (await client.get("/api/enhancement/queue")).json()
    titles = {row["document"]: row["title"] for row in queue["items"]}
    assert titles[f"doc:{staged['hr_doc']}"] == "(local only)" and titles[f"doc:{staged['doc']}"] == "Scan"
    stages = (await client.get(f"/api/documents/{staged['hr_doc']}/stages")).json()
    assert stages["title"] == "(local only)" and stages["group"] == "hr"
    assert "CANARY-TITLE" not in json.dumps([queue, stages])


async def test_no_answer_holds_document_text(staged, client):
    paths = [*NEW_PATHS, *(f"/api/documents/{staged[k]}/stages" for k in ("doc", "hr_doc"))]
    for path in paths:
        r = await client.get(path)
        assert r.status_code == 200, path
        assert "CANARY" not in r.text, path
