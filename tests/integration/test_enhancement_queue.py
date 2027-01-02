"""The durable queue of the second recognition (plan 163, 3.8 and 3.15; migration 0037)."""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid

import psycopg
import pytest

from knowledge_hub.admin import enhancement_cmd
from knowledge_hub.enhancement import queue
from tests.support.pg import FRESH_DB
from tests.support.seed import add_doc, add_policy

pytestmark = pytest.mark.integration

FP = "fp-enhanced-1"
ADMIN = "boss@example.org"
MAX = 10000


@pytest.fixture
def admin(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.groups (name) VALUES ('all') ON CONFLICT DO NOTHING")
        add_policy(
            conn,
            "wf-all",
            "all",
            kind="document",
            enhancement="automatic",
            enhancement_profile="granite-full",
        )
        add_policy(
            conn,
            "wf-hand",
            "all",
            kind="document",
            enhancement="on_request",
            enhancement_profile="granite-full",
        )
        add_policy(conn, "wf-off", "all", kind="document")
        yield conn


@pytest.fixture
async def indexer(fresh_db):
    async with await psycopg.AsyncConnection.connect(
        fresh_db.dsn("kh_indexer", FRESH_DB), autocommit=True
    ) as c:
        yield c


@pytest.fixture
async def migrator(fresh_db):
    async with await psycopg.AsyncConnection.connect(
        fresh_db.dsn("kh_migrator", FRESH_DB), autocommit=True
    ) as c:
        await c.execute(
            "SELECT set_config('kh.sub', %s, false), set_config('kh.principal_type', 'admin', false)",
            (f"admin:{ADMIN}",),
        )
        yield c


def doc(admin, policy="wf-all", **fields):
    return add_doc(admin, policy=policy, **fields)


_ADMIN: list = []


@pytest.fixture(autouse=True)
def _keep_admin(admin):
    _ADMIN[:] = [admin]
    yield
    _ADMIN.clear()


def ingestion_job(admin, document, sha) -> int:
    """A running process_revision job that carries the ingestion mark of a revision of this original: what
    an automatic request needs (fix-9 F). Only a superuser or a migrator definer writes the mark."""
    found = admin.execute("SELECT policy FROM kh.documents WHERE id = %s", (str(document),)).fetchone()
    if found is None:
        return 0
    (number,) = admin.execute(
        "SELECT coalesce(max(number), 0) + 1 FROM kh.document_revisions WHERE document_id = %s",
        (str(document),),
    ).fetchone()
    (rev,) = admin.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, sha256, size, content_type, title,"
        " labels, supersedes, derived_from, authority, policy, digest, state)"
        " VALUES (%s, %s, 'k', %s, 1, 'application/pdf', 'T', '{}', '{}', '{}', 'authoritative', %s, %s,"
        " 'pending') RETURNING id",
        (str(document), number, sha, found[0], f"{sha}-{number}"),
    ).fetchone()
    (job,) = admin.execute(
        "INSERT INTO kh.index_jobs (kind, payload, state, ingest_revision_id)"
        " VALUES ('process_revision', jsonb_build_object('revision_id', %s::text), 'running', %s)"
        " RETURNING id",
        (rev, rev),
    ).fetchone()
    return int(job)


async def ask(conn, document, sha="sha-1", origin="automatic", maximum=MAX, by=None):
    if by is None:
        by = f"job:{ingestion_job(_ADMIN[0], document, sha)}" if origin == "automatic" else "job:1"
    return await queue.request(conn, document, sha, FP, origin=origin, requested_by=by, max_queued=maximum)


def row(admin, row_id):
    return admin.execute(
        "SELECT state, attempts, upstream, converter_child, lease_token, lease_until, reason"
        " FROM kh.enhancements WHERE id = %s",
        (row_id,),
    ).fetchone()


def states(admin):
    return dict(admin.execute("SELECT state, count(*) FROM kh.enhancements GROUP BY state").fetchall())


async def control(migrator, action, target=None, note=""):
    cur = await migrator.execute(
        "SELECT kh.enhancement_control_set(%s, %s, %s, %s)", (action, target, f"admin:{ADMIN}", note)
    )
    return (await cur.fetchone())[0]


def expire(admin, row_id, seconds):
    admin.execute(
        "UPDATE kh.enhancements SET lease_until = now() - make_interval(secs => %s) WHERE id = %s",
        (seconds, row_id),
    )


async def running(indexer, admin, document="", sha="sha-1"):
    """Request and claim one row; returns (claimed, id)."""
    got = await ask(indexer, document, sha)
    claimed = await queue.claim(indexer)
    assert claimed is not None and str(claimed.id) == str(got["id"])
    return claimed


# --------------------------------------------------------------------------- fix-9 F: the mark in the definer


async def test_an_automatic_request_needs_a_running_ingestion_job_of_that_original(admin, indexer):
    d = doc(admin)
    assert (await ask(indexer, d, by="job:1"))["result"] == "refused_not_ingestion"
    assert (await ask(indexer, d, by="admin:someone"))["result"] == "refused_not_ingestion"
    other = ingestion_job(admin, d, "sha-other")  # a job of another original of the document
    assert (await ask(indexer, d, by=f"job:{other}"))["result"] == "refused_not_ingestion"
    job = ingestion_job(admin, d, "sha-1")
    admin.execute("UPDATE kh.index_jobs SET payload = payload || '{\"reprocess\": true}' WHERE id = %s",
                  (job,))
    assert (await ask(indexer, d, by=f"job:{job}"))["result"] == "refused_not_ingestion"  # a repeat
    admin.execute("UPDATE kh.index_jobs SET payload = payload - 'reprocess', state = 'done' WHERE id = %s",
                  (job,))
    assert (await ask(indexer, d, by=f"job:{job}"))["result"] == "refused_not_ingestion"  # not running
    admin.execute("UPDATE kh.index_jobs SET state = 'running' WHERE id = %s", (job,))
    assert (await ask(indexer, d, by=f"job:{job}"))["result"] == "queued"
    assert states(admin) == {"queued": 1}


async def test_the_worker_role_cannot_insert_an_enhancement_row(admin, indexer):
    d = doc(admin)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await indexer.execute(
            "INSERT INTO kh.enhancements (document_id, sha256, fingerprint, requested_by)"
            " VALUES (%s, 's', 'f', 'x')",
            (d,),
        )


# --------------------------------------------------------------------------- Same request twice


async def test_two_requesters_give_one_row(admin, fresh_db):
    d = doc(admin)
    async with (
        await psycopg.AsyncConnection.connect(fresh_db.dsn("kh_indexer", FRESH_DB), autocommit=True) as a,
        await psycopg.AsyncConnection.connect(fresh_db.dsn("kh_indexer", FRESH_DB), autocommit=True) as b,
    ):
        one, two = await asyncio.gather(ask(a, d), ask(b, d))
    assert sorted([one["result"], two["result"]]) == ["exists", "queued"]
    assert one["id"] == two["id"]
    assert admin.execute("SELECT count(*) FROM kh.enhancements").fetchone() == (1,)
    # another original, or another fingerprint, is another row
    async with await psycopg.AsyncConnection.connect(
        fresh_db.dsn("kh_indexer", FRESH_DB), autocommit=True
    ) as c:
        await ask(c, d, sha="sha-2")
    assert admin.execute("SELECT count(*) FROM kh.enhancements").fetchone() == (2,)


async def test_two_claimers_get_one_row(admin, fresh_db, indexer):
    await ask(indexer, doc(admin))
    async with (
        await psycopg.AsyncConnection.connect(fresh_db.dsn("kh_indexer", FRESH_DB), autocommit=True) as a,
        await psycopg.AsyncConnection.connect(fresh_db.dsn("kh_indexer", FRESH_DB), autocommit=True) as b,
    ):
        got = await asyncio.gather(queue.claim(a), queue.claim(b))
    assert sum(g is not None for g in got) == 1


async def test_one_run_at_a_time(admin, indexer):
    await ask(indexer, doc(admin), sha="a")
    await ask(indexer, doc(admin), sha="b")
    assert await queue.claim(indexer) is not None
    assert await queue.claim(indexer) is None


async def test_a_lost_lease_changes_nothing(admin, indexer):
    claimed = await running(indexer, admin, doc(admin))
    expire(admin, claimed.id, 200)  # the worker is gone for longer than the 120 seconds
    second = await queue.claim(indexer)
    assert second is not None and second.id == claimed.id and second.lease_token != claimed.lease_token
    before = row(admin, claimed.id)
    assert not await queue.heartbeat(indexer, claimed.id, claimed.lease_token)
    assert not await queue.mark_upstream_contact(indexer, claimed.id, claimed.lease_token)
    assert not await queue.finish(indexer, claimed.id, claimed.lease_token, "succeeded")
    assert not await queue.finish(indexer, claimed.id, claimed.lease_token, "failed")
    assert not await queue.wait_for_runtime(indexer, claimed.id, claimed.lease_token, queue.Breaker())
    assert row(admin, claimed.id) == before
    assert await queue.heartbeat(indexer, second.id, second.lease_token)


# --------------------------------------------------------------------------- Runtime is offline


async def test_a_runtime_away_for_10000_minutes_uses_no_attempt(admin, indexer):
    await ask(indexer, doc(admin))
    now = [0.0]
    breaker = queue.Breaker(clock=lambda: now[0])
    checks = []

    async def not_ready():
        checks.append(now[0])
        return False

    for minute in range(10000):
        now[0] = minute * 60.0
        assert await queue.claim_when_ready(indexer, not_ready, breaker) is None
    assert len(checks) <= 10000 // 15 + 8  # 1, 2, 4, 8 minutes, then every 15
    assert all(b - a <= 15 * 60 for a, b in zip(checks, checks[1:], strict=False))
    assert [round((b - a) / 60) for a, b in zip(checks, checks[1:], strict=False)][:5] == [1, 2, 4, 8, 15]
    assert admin.execute("SELECT state, attempts FROM kh.enhancements").fetchone() == ("queued", 0)


async def test_a_run_that_finds_the_runtime_away_waits_without_an_attempt(admin, indexer):
    claimed = await running(indexer, admin, doc(admin))
    breaker = queue.Breaker()
    assert await queue.wait_for_runtime(indexer, claimed.id, claimed.lease_token, breaker)
    state, attempts, *_rest, lease, _until, reason = row(admin, claimed.id)
    assert (state, attempts, lease, reason) == ("waiting_runtime", 0, None, "runtime_not_ready")
    assert await queue.claim(indexer) is None  # not before the breaker's time
    admin.execute("UPDATE kh.enhancements SET not_before = now()")
    again = await queue.claim(indexer)
    assert again is not None and again.attempts == 0


# --------------------------------------------------------------------------- failure and retry


async def test_three_real_failures_give_failed_and_retry_works(admin, indexer, migrator):
    await ask(indexer, doc(admin))
    for n in (1, 2, 3):
        admin.execute("UPDATE kh.enhancements SET not_before = now()")
        claimed = await queue.claim(indexer)
        assert claimed is not None and claimed.attempts == n - 1
        assert await queue.finish(indexer, claimed.id, claimed.lease_token, "failed", reason="page_error")
    assert admin.execute("SELECT state, attempts, reason FROM kh.enhancements").fetchone() == (
        "failed",
        3,
        "page_error",
    )
    assert await queue.claim(indexer) is None
    rid = admin.execute("SELECT id FROM kh.enhancements").fetchone()[0]
    assert (await control(migrator, "retry", rid))["ok"]
    assert admin.execute("SELECT state, attempts FROM kh.enhancements").fetchone() == ("queued", 0)
    assert await queue.claim(indexer) is not None
    assert admin.execute(
        "SELECT count(*) FROM kh.audit_events WHERE action = 'enhancement_retry'"
    ).fetchone() == (1,)


# --------------------------------------------------------------------------- Drain


async def test_pause_claims_nothing_and_resume_claims_again(admin, indexer, migrator):
    await ask(indexer, doc(admin))
    await control(migrator, "pause")
    assert await queue.claim(indexer) is None
    assert (await queue.status(migrator))["drained"] is True
    await control(migrator, "resume")
    assert await queue.claim(indexer) is not None


async def test_drain_lets_the_running_row_finish_and_claims_nothing(admin, indexer, migrator):
    claimed = await running(indexer, admin, doc(admin))
    await ask(indexer, doc(admin), sha="other")
    await control(migrator, "drain")
    st = await queue.status(migrator)
    assert st["draining"] and st["running"] == 1 and st["drained"] is False
    assert await queue.claim(indexer) is None
    assert await queue.finish(indexer, claimed.id, claimed.lease_token, "succeeded")
    st = await queue.status(migrator)
    assert st["drained"] is True and st["waiting"] == 1
    assert await queue.claim(indexer) is None


async def test_drained_is_false_while_one_row_runs_even_when_paused(admin, indexer, migrator):
    await running(indexer, admin, doc(admin))
    await control(migrator, "pause")
    assert (await queue.status(migrator))["drained"] is False


async def test_a_crash_during_a_drain_before_and_after_120_seconds(admin, indexer, migrator):
    claimed = await running(indexer, admin, doc(admin))
    await queue.mark_upstream_contact(indexer, claimed.id, claimed.lease_token)
    await control(migrator, "drain")
    expire(admin, claimed.id, 60)
    st = await queue.status(migrator)
    assert st["drained"] is False and st["running"] == 1
    assert row(admin, claimed.id)[0] == "running"
    expire(admin, claimed.id, 130)
    st = await queue.status(migrator)
    assert st["drained"] is True and st["running"] == 0
    state, attempts, upstream, child, token, until, _reason = row(admin, claimed.id)
    assert (state, upstream, child, token, until) == ("queued", "unconfirmed", "unknown", None, None)
    assert attempts == 1
    assert st["unconfirmed"]["runs"] == 1 and st["converter_child"] == "unknown"


async def test_a_crash_while_paused_is_reaped_too(admin, indexer, migrator):
    claimed = await running(indexer, admin, doc(admin))
    await control(migrator, "pause")
    expire(admin, claimed.id, 500)
    assert (await queue.status(migrator))["drained"] is True
    assert row(admin, claimed.id)[0] == "queued"


# --------------------------------------------------------------------------- Drained is not finished upstream


@pytest.mark.parametrize("how", ["cancelled", "killed", "timed_out", "crashed"])
async def test_an_ended_run_stays_unconfirmed_although_drained_is_true(admin, indexer, migrator, how):
    claimed = await running(indexer, admin, doc(admin))
    assert await queue.mark_upstream_contact(indexer, claimed.id, claimed.lease_token)
    await control(migrator, "pause")
    if how == "cancelled":
        assert (await control(migrator, "cancel", claimed.id))["ok"]
        assert not await queue.finish(indexer, claimed.id, claimed.lease_token, "killed", child="terminated")
    else:
        assert await queue.finish(indexer, claimed.id, claimed.lease_token, how, child="terminated")
    st = await queue.status(migrator)
    assert st["drained"] is True and st["running"] == 0
    assert row(admin, claimed.id)[2] == "unconfirmed"
    assert st["unconfirmed"]["runs"] == 1 and st["unconfirmed"]["last"] is not None
    assert st["converter_child"] == "terminated"
    assert st["sentence"] in enhancement_cmd.render_status(st)


async def test_only_a_full_answer_count_sets_completed(admin, indexer):
    short = await running(indexer, admin, doc(admin), sha="a")
    await queue.mark_upstream_contact(indexer, short.id, short.lease_token)
    assert await queue.finish(indexer, short.id, short.lease_token, "succeeded", requests=4, answers=3)
    assert row(admin, short.id)[2] == "unconfirmed"
    full = await running(indexer, admin, doc(admin), sha="b")
    await queue.mark_upstream_contact(indexer, full.id, full.lease_token)
    assert await queue.finish(indexer, full.id, full.lease_token, "succeeded", requests=4, answers=4)
    assert row(admin, full.id)[2] == "completed"
    untouched = await running(indexer, admin, doc(admin), sha="c")
    assert await queue.finish(indexer, untouched.id, untouched.lease_token, "succeeded")
    assert row(admin, untouched.id)[2] == "not_contacted"


async def test_a_later_success_never_erases_an_earlier_unconfirmed_run(admin, indexer, migrator):
    first = await running(indexer, admin, doc(admin))
    assert await queue.mark_upstream_contact(indexer, first.id, first.lease_token) == "fresh"
    expire(admin, first.id, 130)  # the worker is gone: reaped
    again = await queue.claim(indexer)
    assert again is not None and again.id == first.id
    assert await queue.mark_upstream_contact(indexer, again.id, again.lease_token) == "kept"
    assert await queue.finish(
        indexer, again.id, again.lease_token, "succeeded", requests=2, answers=2, kept_unconfirmed=True
    )
    assert row(admin, first.id)[2] == "unconfirmed"
    st = await queue.status(migrator)
    assert st["unconfirmed"]["runs"] == 1
    await control(migrator, "acknowledge_upstream")
    assert (await queue.status(migrator))["unconfirmed"]["runs"] == 0


async def test_a_kept_contact_moves_the_last_contact_time_and_an_acknowledgement_still_counts(
    admin, indexer, migrator
):
    def at(row_id):
        return admin.execute("SELECT upstream_at FROM kh.enhancements WHERE id = %s", (row_id,)).fetchone()[0]

    first = await running(indexer, admin, doc(admin))
    assert await queue.mark_upstream_contact(indexer, first.id, first.lease_token) == "fresh"
    admin.execute(
        "UPDATE kh.enhancements SET upstream_at = now() - interval '1 hour' WHERE id = %s", (first.id,))
    earlier = at(first.id)
    expire(admin, first.id, 130)
    again = await queue.claim(indexer)
    assert await queue.mark_upstream_contact(indexer, again.id, again.lease_token) == "kept"
    assert row(admin, first.id)[2] == "unconfirmed"
    assert at(first.id) > earlier  # the retry is the last contact
    st = await queue.status(migrator)
    assert st["unconfirmed"]["runs"] == 1 and st["unconfirmed"]["last"] == at(first.id).isoformat()
    await queue.finish(indexer, again.id, again.lease_token, "crashed", kept_unconfirmed=True)
    await control(migrator, "acknowledge_upstream")
    assert (await queue.status(migrator))["unconfirmed"]["runs"] == 0
    # a contact after the acknowledgement counts again, and nothing before it does
    expire(admin, first.id, 130)
    admin.execute(
        "UPDATE kh.enhancements SET state = 'queued', not_before = now() WHERE id = %s", (first.id,))
    third = await queue.claim(indexer)
    assert third is not None
    assert await queue.mark_upstream_contact(indexer, third.id, third.lease_token) == "fresh"
    assert (await queue.status(migrator))["unconfirmed"]["runs"] == 1


async def test_acknowledge_upstream_is_audited_and_a_statement_only(admin, indexer, migrator):
    claimed = await running(indexer, admin, doc(admin))
    await queue.mark_upstream_contact(indexer, claimed.id, claimed.lease_token)
    await queue.finish(indexer, claimed.id, claimed.lease_token, "crashed")
    assert (await queue.status(migrator))["unconfirmed"]["runs"] == 1
    got = await control(migrator, "acknowledge_upstream", note="looked at the server")
    assert got["ok"] and got["runs"] == 1
    st = await queue.status(migrator)
    assert st["unconfirmed"]["runs"] == 0 and st["unconfirmed"]["acknowledged_by"] == f"admin:{ADMIN}"
    assert row(admin, claimed.id)[2] == "unconfirmed"  # a person's note proves nothing about the row
    assert admin.execute(
        "SELECT actor_sub, detail ->> 'note' FROM kh.audit_events"
        " WHERE action = 'enhancement_acknowledge_upstream'"
    ).fetchone() == (f"admin:{ADMIN}", "looked at the server")


async def test_no_output_speaks_of_free_memory_or_a_gpu(admin, indexer, migrator):
    claimed = await running(indexer, admin, doc(admin))
    await queue.mark_upstream_contact(indexer, claimed.id, claimed.lease_token)
    await control(migrator, "drain")
    await queue.finish(indexer, claimed.id, claimed.lease_token, "timed_out")
    st = await queue.status(migrator)
    text = (json.dumps(st) + enhancement_cmd.render_status(st)).lower()
    for word in ("free", "gpu", "vram", "freed", "idle"):
        assert word not in text
    assert "nothing about the memory or the load of the model server" in text


# --------------------------------------------------------------------------- cancel


async def test_cancel_of_a_running_row_ends_the_lease_through_finish_and_writes_nothing(
    admin, indexer, migrator
):
    d = doc(admin)
    claimed = await running(indexer, admin, d)
    assert (await control(migrator, "cancel", claimed.id))["ok"]
    assert admin.execute("SELECT kh.document_leased(%s)", (d,)).fetchone() == ("enhancing",)
    assert not await queue.heartbeat(indexer, claimed.id, claimed.lease_token)
    assert await queue.claim(indexer) is None
    assert not await queue.finish(
        indexer, claimed.id, claimed.lease_token, "succeeded", requests=1, answers=1
    )
    state, attempts, upstream, *_ = row(admin, claimed.id)
    assert (state, attempts, upstream) == ("cancelled", 0, "not_contacted")
    assert row(admin, claimed.id)[4:6] == (None, None)
    assert admin.execute("SELECT kh.document_leased(%s)", (d,)).fetchone() == (None,)


async def test_cancel_queued_and_unknown_rows(admin, indexer, migrator):
    got = await ask(indexer, doc(admin))
    assert (await control(migrator, "cancel", uuid.UUID(got["id"])))["ok"]
    assert states(admin) == {"cancelled": 1}
    again = await control(migrator, "cancel", admin.execute("SELECT id FROM kh.enhancements").fetchone()[0])
    assert again == {"ok": False, "code": "not_cancellable", "state": "cancelled"}
    assert (await control(migrator, "cancel", uuid.uuid4()))["code"] == "not_found"


# --------------------------------------------------------------------------- restart


async def test_a_process_restart_keeps_everything(admin, fresh_db):
    async with await psycopg.AsyncConnection.connect(
        fresh_db.dsn("kh_indexer", FRESH_DB), autocommit=True
    ) as one:
        d = doc(admin)
        await ask(one, d)
        await ask(one, d, sha="sha-2")
        claimed = await queue.claim(one)
    async with await psycopg.AsyncConnection.connect(
        fresh_db.dsn("kh_migrator", FRESH_DB), autocommit=True
    ) as two:
        await two.execute(
            "SELECT set_config('kh.sub', 'admin:x', false), set_config('kh.principal_type', 'admin', false)"
        )
        await two.execute("SELECT kh.enhancement_control_set('pause', NULL, 'admin:x', '')")
        await two.execute("SELECT kh.enhancement_control_set('admission_off', NULL, 'admin:x', '')")
    async with await psycopg.AsyncConnection.connect(
        fresh_db.dsn("kh_migrator", FRESH_DB), autocommit=True
    ) as three:
        st = await queue.status(three)
    assert (st["admission"], st["paused"], st["running"], st["waiting"]) == ("off", True, 1, 1)
    assert row(admin, claimed.id)[4] == claimed.lease_token


# --------------------------------------------------------------------------- roles


async def test_other_roles_cannot_control_and_the_indexer_cannot_write_the_probe(fresh_db, indexer, admin):
    calls = [
        ("SELECT kh.enhancement_control_set('pause', NULL, 'x', '')", ()),
        ("SELECT kh.enhancement_probe_put('{\"passed\": true}'::jsonb)", ()),
    ]
    for role in ("kh_indexer", "kh_app", "kh_review"):
        async with await psycopg.AsyncConnection.connect(
            fresh_db.dsn(role, FRESH_DB), autocommit=True
        ) as conn:
            for sql, params in calls:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    await conn.execute(sql, params)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await indexer.execute("UPDATE kh.enhancement_control SET paused = true")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        await indexer.execute("UPDATE kh.enhancement_control SET probe = '{}'")
    assert admin.execute("SELECT paused, probe FROM kh.enhancement_control").fetchone() == (False, {})


async def test_probe_put_and_every_control_action_are_audited(admin, migrator):
    await migrator.execute(
        "SELECT kh.enhancement_probe_put(%s::jsonb)", (json.dumps({"passed": True, "code": "ok"}),)
    )
    assert admin.execute("SELECT probe ->> 'code' FROM kh.enhancement_control").fetchone() == ("ok",)
    for action in ("admission_off", "admission_on", "pause", "drain", "resume"):
        assert (await control(migrator, action))["ok"]
    got = dict(
        admin.execute(
            "SELECT action, count(*) FROM kh.audit_events WHERE action LIKE 'enhancement_%%' GROUP BY action"
        ).fetchall()
    )
    assert got == {
        "enhancement_probe": 1,
        "enhancement_admission_off": 1,
        "enhancement_admission_on": 1,
        "enhancement_pause": 1,
        "enhancement_drain": 1,
        "enhancement_resume": 1,
    }
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        await control(migrator, "explode")
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        await migrator.execute("SELECT kh.enhancement_probe_put('[]'::jsonb)")


# --------------------------------------------------------------------------- Room in the queue again


async def test_a_full_queue_and_stopped_admission_each_refuse_and_nothing_is_published(
    admin, indexer, migrator
):
    d = doc(admin)
    published = admin.execute(
        "SELECT state, published_revision FROM kh.documents WHERE id = %s", (d,)
    ).fetchone()
    first = await ask(indexer, doc(admin), maximum=1)
    assert first["result"] == "queued"
    full = await ask(indexer, d, maximum=1)  # no error: an answer
    assert full["result"] == "queue_full" and full["state"] == "not_queued"
    await control(migrator, "admission_off")
    stopped = await ask(indexer, d, sha="sha-2", maximum=5)
    assert stopped["result"] == "admission_off" and stopped["state"] == "not_queued"
    assert states(admin) == {"queued": 1, "not_queued": 2}
    assert (
        admin.execute("SELECT state, published_revision FROM kh.documents WHERE id = %s", (d,)).fetchone()
        == published
    )
    # no job but the ingestion jobs the automatic requests came from
    assert admin.execute("SELECT count(*) FROM kh.index_jobs WHERE ingest_revision_id IS NULL"
                         ).fetchone() == (0,)
    st = await queue.status(migrator)
    assert st["not_queued"] == 2 and "not_queued: 2" in enhancement_cmd.render_status(st)
    # while admission is off nothing comes back
    assert await queue.admit_refused(indexer, max_queued=5) == 0


async def test_admit_refused_queues_once_when_there_is_room_oldest_first(admin, indexer, migrator):
    docs = [doc(admin) for _ in range(3)]
    ids = []
    await ask(indexer, doc(admin), maximum=1)
    for d in docs:
        ids.append((await ask(indexer, d, maximum=1))["id"])
    assert states(admin) == {"queued": 1, "not_queued": 3}
    assert await queue.admit_refused(indexer, max_queued=1) == 0  # still full
    assert await queue.admit_refused(indexer, max_queued=2) == 1  # one place
    oldest = admin.execute(
        "SELECT id FROM kh.enhancements WHERE state = 'queued' ORDER BY created_at DESC LIMIT 1"
    ).fetchone()[0]
    assert str(oldest) == str(ids[0])
    assert await queue.admit_refused(indexer, max_queued=10) == 2
    assert await queue.admit_refused(indexer, max_queued=10) == 0  # once
    assert states(admin) == {"queued": 4}


async def test_admit_refused_never_brings_back_cancelled_or_failed_rows(admin, indexer, migrator):
    a = (await ask(indexer, doc(admin), maximum=0))["id"]
    b = (await ask(indexer, doc(admin), maximum=0))["id"]
    c = (await ask(indexer, doc(admin), maximum=0))["id"]
    assert (await control(migrator, "cancel", a))["ok"]
    admin.execute("UPDATE kh.enhancements SET state = 'failed' WHERE id = %s", (b,))
    assert await queue.admit_refused(indexer, max_queued=10) == 1
    assert row(admin, a)[0] == "cancelled" and row(admin, b)[0] == "failed" and row(admin, c)[0] == "queued"


async def test_admit_refused_cancels_a_row_of_a_withdrawn_document_or_a_policy_that_is_off(admin, indexer):
    d1, d2 = doc(admin), doc(admin)
    a = (await ask(indexer, d1, maximum=0))["id"]
    b = (await ask(indexer, d2, maximum=0))["id"]
    admin.execute("UPDATE kh.documents SET state = 'withdrawn' WHERE id = %s", (d1,))
    admin.execute("UPDATE kh.documents SET policy = 'wf-off' WHERE id = %s", (d2,))
    assert await queue.admit_refused(indexer, max_queued=10) == 0
    assert (row(admin, a)[0], row(admin, a)[6]) == ("cancelled", "withdrawn")
    assert (row(admin, b)[0], row(admin, b)[6]) == ("cancelled", "policy_off")


async def test_a_policy_switched_on_later_queues_no_published_text(admin, indexer):
    d = doc(admin, policy="wf-off")  # published text under a policy that is off
    assert (await ask(indexer, d))["result"] == "refused_policy_off"
    admin.execute(
        "UPDATE kh.policies SET enhancement = 'automatic', enhancement_profile = 'granite-full'"
        " WHERE name = 'wf-off'"
    )
    assert await queue.admit_refused(indexer, max_queued=10) == 0
    assert admin.execute("SELECT count(*) FROM kh.enhancements").fetchone() == (0,)


async def test_requests_are_refused_without_a_row_for_a_withdrawn_document_and_a_policy_that_is_off(
    admin, indexer
):
    withdrawn = doc(admin, state="withdrawn")
    assert (await ask(indexer, withdrawn))["result"] == "refused_document_withdrawn"
    assert (await ask(indexer, doc(admin, policy="wf-off")))["result"] == "refused_policy_off"
    assert (await ask(indexer, doc(admin, policy="wf-hand")))[
        "result"
    ] == "refused_policy_off"  # not automatic
    assert (await ask(indexer, uuid.uuid4()))["result"] == "refused_document_not_found"
    assert admin.execute("SELECT count(*) FROM kh.enhancements").fetchone() == (0,)


async def test_a_request_by_hand_is_refused_while_admission_is_off_and_leaves_no_row(
    admin, indexer, migrator
):
    await control(migrator, "admission_off")
    got = await ask(indexer, doc(admin, policy="wf-hand"), origin="manual")
    assert got == {"result": "admission_off"}
    assert admin.execute("SELECT count(*) FROM kh.enhancements").fetchone() == (0,)


async def test_a_request_by_hand_is_not_limited_by_the_queue_and_is_audited(admin, indexer):
    await ask(indexer, doc(admin), maximum=1)
    got = await ask(indexer, doc(admin, policy="wf-hand"), origin="manual", maximum=1)
    assert got["result"] == "queued"
    assert admin.execute(
        "SELECT count(*) FROM kh.audit_events WHERE action = 'enhancement_requested'"
    ).fetchone() == (1,)


async def test_retry_is_refused_while_admission_is_off_or_a_lease_is_held(admin, indexer, migrator):
    claimed = await running(indexer, admin, doc(admin))
    assert (await control(migrator, "retry", claimed.id))["code"] == "not_retryable"
    await control(migrator, "cancel", claimed.id)
    assert (await control(migrator, "retry", claimed.id))["code"] == "still_running"
    await queue.finish(indexer, claimed.id, claimed.lease_token, "killed")
    await control(migrator, "admission_off")
    assert (await control(migrator, "retry", claimed.id))["code"] == "admission_off"
    await control(migrator, "admission_on")
    assert (await control(migrator, "retry", claimed.id))["ok"]


# --------------------------------------------------------------------------- kh enhancement request


def profile(admin, content_type="text/markdown", fingerprint=FP):
    admin.execute(
        "INSERT INTO kh.profile_state (kind, profile, content_type, converter, recognition_fingerprint)"
        " VALUES ('profile', 'granite-full', %s, 'enhancement', %s) ON CONFLICT DO NOTHING",
        (content_type, fingerprint),
    )


async def test_request_with_on_request_and_with_off(admin, db_settings):
    profile(admin)
    hand, off = doc(admin, policy="wf-hand"), doc(admin, policy="wf-off")
    got = await enhancement_cmd.do_request(db_settings, ADMIN, uuid.UUID(hand))
    assert got["result"] == "queued"
    again = await enhancement_cmd.do_request(db_settings, ADMIN, uuid.UUID(hand))
    assert again["result"] == "exists" and again["id"] == got["id"]
    assert admin.execute("SELECT requested_by, fingerprint FROM kh.enhancements").fetchone() == (
        f"admin:{ADMIN}",
        FP,
    )
    with pytest.raises(enhancement_cmd.EnhancementError) as err:
        await enhancement_cmd.do_request(db_settings, ADMIN, uuid.UUID(off))
    assert err.value.code == "refused_policy_off"
    assert admin.execute("SELECT count(*) FROM kh.enhancements").fetchone() == (1,)
    # the automatic policy accepts a request by hand too
    auto = await enhancement_cmd.do_request(db_settings, ADMIN, uuid.UUID(doc(admin)))
    assert auto["result"] == "queued"


async def test_request_without_a_resolved_profile_says_profile_not_resolved(admin, db_settings):
    with pytest.raises(enhancement_cmd.EnhancementError) as err:
        await enhancement_cmd.do_request(db_settings, ADMIN, uuid.UUID(doc(admin, policy="wf-hand")))
    assert err.value.code == "profile_not_resolved"
    profile(admin, fingerprint=None)
    with pytest.raises(enhancement_cmd.EnhancementError) as err:
        await enhancement_cmd.do_request(db_settings, ADMIN, uuid.UUID(doc(admin, policy="wf-hand")))
    assert err.value.code == "profile_not_resolved"
    assert admin.execute("SELECT count(*) FROM kh.enhancements").fetchone() == (0,)


async def test_the_command_line_controls_and_prints_the_status(
    admin, db_settings, capsys, monkeypatch, tmp_path
):
    config = tmp_path / "kh.yaml"
    config.write_text("groups: {}\n")
    monkeypatch.setattr(enhancement_cmd, "load_config", lambda _p: type("C", (), {"admins": [ADMIN]})())
    monkeypatch.setattr(enhancement_cmd, "load_settings", lambda: db_settings)
    parser = argparse.ArgumentParser()
    enhancement_cmd.register(parser.add_subparsers(dest="command", required=True))

    def kh(*argv):
        args = parser.parse_args(["enhancement", *argv])
        return args.func(args)

    common = ["--by", ADMIN, "--config", str(config)]
    assert await asyncio.to_thread(kh, "pause", *common) == 0
    assert await asyncio.to_thread(kh, "admission", "off", *common) == 0
    capsys.readouterr()
    assert await asyncio.to_thread(kh, "status", "--config", str(config), "--json") == 0
    st = json.loads(capsys.readouterr().out)
    assert (st["admission"], st["paused"], st["drained"]) == ("off", True, True)
    for key in ("waiting", "running", "oldest_wait_seconds", "converter_child", "unconfirmed", "not_queued"):
        assert key in st
    assert await asyncio.to_thread(kh, "status", "--config", str(config)) == 0
    text = capsys.readouterr().out
    assert "admission: off" in text and "drained: true" in text and queue.MODEL_SERVER_SENTENCE in text
    assert await asyncio.to_thread(kh, "cancel", str(uuid.uuid4()), *common) == 1
    assert "not_found" in capsys.readouterr().out
    assert await asyncio.to_thread(kh, "pause", "--by", "nobody@example.org", "--config", str(config)) == 1
