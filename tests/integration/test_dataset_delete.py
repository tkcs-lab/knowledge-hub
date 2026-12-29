"""kh dataset delete: preview, digest, blockers and the transaction that removes a dataset (plan 157, 3.6)."""

from __future__ import annotations

import asyncio
import json

import psycopg
import pytest

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.datasets import cli, ddl
from knowledge_hub.datasets.model import Column
from knowledge_hub.setup.postgres import PostgresStep
from tests.support.datasets import make_dataset, migrator_dsn
from tests.support.seed import add_chunk, add_record

pytestmark = pytest.mark.integration

ADMIN = "admin@example.test"
CONFIG = KhConfig(
    admins=[ADMIN],
    people={"boss": "boss@example.test"},
    groups={
        "all": GroupConfig(members=["boss"], approvers=["boss"]),
        "mgmt": GroupConfig(members=["boss"], approvers=["boss"], local_only=True),
        "hr": GroupConfig(members=["boss"], approvers=["boss"]),
    },
)
NAME_COLS = (Column("name", "text", "Name", 0, embed=True, filterable=True),)


@pytest.fixture
def dsn(seeded_db, fresh_db):
    return migrator_dsn(fresh_db)


@pytest.fixture
def run(dsn, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "load_config", lambda path: CONFIG)

    class S:
        def dsn(self, role):
            return dsn

    monkeypatch.setattr(cli, "load_settings", lambda: S())
    cfg = tmp_path / "kh.yaml"
    cfg.write_text("")

    def go(*args: str, by: str = ADMIN) -> tuple[int, str]:
        code = cli.main(["delete", *args, "--by", by, "--config", str(cfg)])
        return code, capsys.readouterr().out.strip()

    return go


def q(dsn, query, *params):
    with psycopg.connect(dsn) as conn:
        return conn.execute(query, params or None).fetchall()


def q_exec(dsn, query):
    with psycopg.connect(dsn) as conn:
        conn.execute(query)


def fill(dsn, name="deals", n=3, audience="all", history=False):
    with psycopg.connect(dsn) as conn:
        for i in range(n):
            conn.execute(
                f"INSERT INTO kh_data.{name} (_key, _audience, _source_updated_at, name)"
                " VALUES (%s, %s, now(), %s)",
                (f"k{i}", audience, f"Name {i}"),
            )


def chunk_records(dsn, name="deals"):
    with psycopg.connect(dsn) as conn:
        ids = conn.execute("SELECT id FROM kh.records WHERE source = %s", (f"dataset:{name}",)).fetchall()
        for (rid,) in ids:
            add_chunk(conn, record_id=str(rid))


def preview(run, name="deals", *extra):
    code, out = run(name, "--dry-run", *extra)
    assert code == 0, out
    return json.loads(out)


def tables(dsn):
    return {
        r[0]
        for r in q(dsn, "SELECT tablename FROM pg_tables WHERE schemaname = 'kh_data'")
    }


@pytest.fixture
def deals(dsn, fresh_db):
    ds = make_dataset(fresh_db, columns=NAME_COLS, audiences=("all", "mgmt"))
    ddl.set_dataset(dsn, "deals", history=True)
    return ds


def test_delete_an_unreferenced_dataset(run, dsn, deals):
    ddl.create_dataset(dsn, "other", "Other", ("all",))
    ddl.add_column(dsn, "other", Column("name", "text", "Name", 0, embed=True))
    fill(dsn, "deals", 3)
    fill(dsn, "other", 2)
    chunk_records(dsn)
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO kh.dataset_syncs (dataset, audience, sync_id, finished_at)"
            " VALUES ('deals', 'all', 's1', now())"
        )
        conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload, state) VALUES ('dataset_refresh',"
            " '{\"dataset\": \"deals\"}', 'queued')"
        )
    other_before = q(dsn, "SELECT count(*) FROM kh.records WHERE source = 'dataset:other'")
    assert other_before == [(2,)]
    p = preview(run)
    assert p["operation"] == "dataset.delete" and p["dry_run"] is True and p["dataset"] == "deals"
    assert p["blockers"] == [] and p["warnings"] == [] and p["groups"] == ["all", "mgmt"]
    assert p["counts"]["rows"] == 3 and p["counts"]["history_rows"] == 3
    assert p["counts"]["records"] == 3 and p["counts"]["chunks"] == 3
    assert p["counts"]["syncs"] == 1 and p["counts"]["columns"] == 1
    assert p["counts"]["jobs"] >= 4  # three embed jobs and the refresh
    code, out = run("deals", "--confirm", p["digest"])
    assert code == 0, out
    done = json.loads(out)
    assert done["dry_run"] is False and done["counts"] == p["counts"]
    assert "deals" not in tables(dsn) and "deals__h" not in tables(dsn)
    for t in ("kh.columns", "kh.dataset_syncs"):
        assert q(dsn, f"SELECT count(*) FROM {t} WHERE dataset = 'deals'") == [(0,)]
    assert q(dsn, "SELECT count(*) FROM kh.datasets WHERE name = 'deals'") == [(0,)]
    assert q(dsn, "SELECT count(*) FROM kh.records WHERE source = 'dataset:deals'") == [(0,)]
    assert q(dsn, "SELECT count(*) FROM kh.chunks c JOIN kh.records r ON r.id = c.record_id"
             " WHERE r.source = 'dataset:deals'") == [(0,)]
    assert q(dsn, "SELECT count(*) FROM kh.chunks WHERE record_id IS NOT NULL") == [(3,)]  # the seed's
    assert q(dsn, "SELECT count(*) FROM kh.index_jobs WHERE payload ->> 'dataset' = 'deals'") == [(0,)]
    assert q(
        dsn,
        "SELECT count(*) FROM kh.index_jobs WHERE kind = 'embed_record' AND payload ->> 'id' NOT IN"
        " (SELECT id::text FROM kh.records)",
    ) == [(0,)]
    assert q(
        dsn, "SELECT count(*) FROM pg_policy WHERE polrelid::regclass::text LIKE 'kh_data.deals%'"
    ) == [(0,)]
    assert q(
        dsn, "SELECT count(*) FROM information_schema.role_table_grants WHERE table_name LIKE 'deals%'"
    ) == [(0,)]
    # the other dataset is untouched
    assert q(dsn, "SELECT count(*) FROM kh_data.other") == [(2,)]
    assert q(dsn, "SELECT count(*) FROM kh.records WHERE source = 'dataset:other'") == [(2,)]
    # it can be created again
    ddl.create_dataset(dsn, "deals", "Deals", ("all",))
    ddl.add_column(dsn, "deals", Column("name", "text", "Name", 0))


def test_group_can_be_removed_afterwards(run, dsn, deals, db_settings):
    fill(dsn, "deals", 2, audience="mgmt")
    q_exec(dsn, "DELETE FROM kh.records WHERE audience = 'mgmt' AND source = 'seed'")  # the seeded one
    step = PostgresStep(CONFIG, db_settings, None)
    first = asyncio.run(step.remove_group("mgmt", write=False))
    assert first.prefix == "!", first.render()
    code, out = run("deals", "--confirm", preview(run)["digest"])
    assert code == 0, out
    removed = asyncio.run(step.remove_group("mgmt", write=True))
    assert removed.prefix == "-", removed.render()
    assert q(dsn, "SELECT count(*) FROM kh.groups WHERE name = 'mgmt'") == [(0,)]


def test_referenced_dataset_is_refused(run, dsn, fresh_db):
    make_dataset(fresh_db, name="deals", audiences=("all",))  # has a ref column to accounts
    p = preview(run, "accounts")
    assert p["blockers"] == ["column deals.account references this dataset"]
    code, out = run("accounts", "--confirm", p["digest"])
    assert (code, out) == (1, "dataset: column deals.account references this dataset")
    assert "accounts" in tables(dsn)


def _save_query(dsn, group, name, dataset="deals"):
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO kh.saved_queries (audience, name, dataset, spec, created_by_sub)"
            " VALUES (%s, %s, %s, '{}', 'u:x')",
            (group, name, dataset),
        )


def test_saved_queries_need_an_explicit_choice(run, dsn, deals):
    _save_query(dsn, "all", "pipeline")
    _save_query(dsn, "mgmt", "secret-forecast")
    p = preview(run)
    assert p["blockers"] == ["2 saved queries use this dataset; pass --delete-saved-queries to delete them"]
    # a local-only group's query name is masked
    assert p["saved_queries"] == ["all/pipeline", "mgmt/(local only)"]
    assert "secret-forecast" not in json.dumps(p)
    code, out = run("deals", "--confirm", p["digest"])
    assert code == 1 and out.startswith("dataset: 2 saved queries use this dataset")
    p2 = preview(run, "deals", "--delete-saved-queries")
    assert p2["blockers"] == [] and p2["digest"] != p["digest"]
    code, out = run("deals", "--confirm", p2["digest"], "--delete-saved-queries")
    assert code == 0, out
    assert q(dsn, "SELECT count(*) FROM kh.saved_queries") == [(0,)]


def test_saved_query_list_is_limited(run, dsn, deals):
    for i in range(23):
        _save_query(dsn, "all", f"q{i:02d}")
    p = preview(run)
    assert len(p["saved_queries"]) == 21 and p["saved_queries"][-1] == "and 3 more"


def test_running_refresh_blocks_a_stale_one_does_not(run, dsn, deals):
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO kh.index_jobs (kind, payload, state, lease_until) VALUES ('dataset_refresh',"
            " '{\"dataset\": \"deals\"}', 'running', now() + interval '5 minutes')"
        )
    p = preview(run)
    assert p["blockers"] == ["a refresh of this dataset is running; try again"]
    code, out = run("deals", "--confirm", p["digest"])
    assert (code, out) == (1, "dataset: a refresh of this dataset is running; try again")
    with psycopg.connect(dsn) as conn:
        conn.execute("UPDATE kh.index_jobs SET lease_until = now() - interval '1 minute'")
    p = preview(run)
    assert p["blockers"] == []
    assert run("deals", "--confirm", p["digest"])[0] == 0


def test_dataset_changed_since_the_preview(run, dsn, deals):
    fill(dsn, "deals", 1)
    p = preview(run)
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "INSERT INTO kh_data.deals (_key, _audience, _source_updated_at, name)"
            " VALUES ('late', 'all', now(), 'Late')"
        )
    code, out = run("deals", "--confirm", p["digest"])
    assert (code, out) == (2, "dataset: the dataset changed since the preview; preview again")
    assert "deals" in tables(dsn)
    # an update of a row also changes the digest
    p = preview(run)
    with psycopg.connect(dsn) as conn:
        conn.execute("UPDATE kh_data.deals SET name = 'Changed' WHERE _key = 'late'")
    assert run("deals", "--confirm", p["digest"])[0] == 2


def test_dry_run_writes_nothing(run, dsn, deals):
    fill(dsn, "deals", 2)
    before = q(dsn, "SELECT count(*) FROM kh.audit_events WHERE action = 'dataset_deleted'")
    preview(run)
    assert "deals" in tables(dsn)
    assert q(dsn, "SELECT count(*) FROM kh_data.deals") == [(2,)]
    assert q(dsn, "SELECT count(*) FROM kh.audit_events WHERE action = 'dataset_deleted'") == before


def test_max_rows_is_a_blocker(run, dsn, deals):
    fill(dsn, "deals", 3)  # three live rows and three history rows
    p = preview(run, "deals", "--max-rows", "5")
    assert p["blockers"] == ["6 rows are more than the limit of 5; run kh dataset delete on the host"]
    assert run("deals", "--confirm", p["digest"], "--max-rows", "5")[0] == 1
    p = preview(run, "deals", "--max-rows", "6")
    assert p["blockers"] == []


def test_audit_event_names_the_administrator(run, dsn, deals):
    fill(dsn, "deals", 2)
    assert run("deals", "--confirm", preview(run)["digest"])[0] == 0
    rows = q(
        dsn,
        "SELECT actor_sub, actor_type, target, detail ->> 'rows' FROM kh.audit_events"
        " WHERE action = 'dataset_deleted'",
    )
    assert rows == [(f"admin:{ADMIN}", "admin", "dataset:deals", "2")]


def test_non_admin_and_missing_flag_and_unknown(run, deals):
    assert run("deals", "--dry-run", by="nobody@example.test") == (
        1,
        "dataset: nobody@example.test is not an administrator",
    )
    assert run("deals") == (2, "dataset: give --dry-run or --confirm")
    assert run("deals", "--dry-run", "--confirm", "x" * 64)[0] == 2
    assert run("nope", "--dry-run") == (1, "dataset: unknown dataset nope")
    assert run("nope", "--confirm", "0" * 64) == (1, "dataset: unknown dataset nope")


def test_held_data_table_lock_answers_try_again(run, dsn, deals, monkeypatch):
    p = preview(run)
    monkeypatch.setattr(ddl, "_begin", lambda conn: conn.execute("SET LOCAL lock_timeout = '200ms'"))
    with psycopg.connect(dsn) as holder:
        holder.execute("LOCK TABLE kh_data.deals IN ROW EXCLUSIVE MODE")  # what an upsert holds
        code, out = run("deals", "--confirm", p["digest"])
    assert (code, out) == (1, "dataset: another operation is using this dataset; try again")
    assert "deals" in tables(dsn)


def test_replaced_by_that_names_a_mirror_is_cleared(run, dsn, deals):
    fill(dsn, "deals", 1)
    with psycopg.connect(dsn) as conn:
        mirror = conn.execute("SELECT id FROM kh.records WHERE source = 'dataset:deals'").fetchone()[0]
        add_record(
            conn, source="wf", outdated=True, outdated_at="2026-01-01T00:00:00Z", outdated_by="x",
            replaced_by=f"rec:{mirror}",
        )
    assert run("deals", "--confirm", preview(run)["digest"])[0] == 0
    assert q(dsn, "SELECT replaced_by FROM kh.records WHERE source = 'wf'") == [("",)]


def test_list_as_json_no_longer_shows_it(run, dsn, deals, capsys):
    assert run("deals", "--confirm", preview(run)["digest"])[0] == 0
    code = cli.main(["list", "--json"])
    assert code == 0
    assert json.loads(capsys.readouterr().out) == []


def test_output_keys_are_in_plan_order_and_start_with_the_digest(run, deals):
    code, out = run("deals", "--dry-run")
    assert code == 0
    assert out.startswith('{"digest": "') and len(out.split('"')[3]) == 64
    assert list(json.loads(out)) == [
        "digest", "operation", "dry_run", "dataset", "blockers", "warnings", "counts", "groups",
        "saved_queries",
    ]
