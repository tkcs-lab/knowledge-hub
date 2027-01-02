"""The durable queue of the enhancement (plan 163, 3.8 and 3.15).

Rows live in ``kh.enhancements``; the definers of migration 0037 decide what may enter and what the control
changes. This module is the worker's side: ``request``, ``admit_refused``, ``claim``, ``heartbeat``,
``finish`` and ``wait_for_runtime``. Every update after the claim names the lease token, so a worker
that lost its lease changes nothing. The state of a row decides no publication.

Four ends are kept apart and never inferred from one another: admission, ``drained``, the converter child and
the upstream request (see ``status``).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from psycopg import AsyncConnection

GRACE_SECONDS = 120
DEFAULT_LEASE_SECONDS = 600
BREAKER_FIRST_SECONDS = 60
BREAKER_MAX_SECONDS = 900
BACKOFF_SECONDS = 30
# consecutive ends of a run with upstream contact because the runtime went away; the last uses an attempt
AWAY_LIMIT = 3
MODEL_SERVER_SENTENCE = "This says nothing about the memory or the load of the model server."

OUTCOMES = ("succeeded", "failed", "killed", "timed_out", "crashed")
CHILDREN = ("terminated", "unknown")

Connection = AsyncConnection[Any]

# the runs whose upstream request is unconfirmed and that no administrator noted since
_UNCONFIRMED = (
    "FROM kh.enhancements e, kh.enhancement_control c WHERE e.upstream = 'unconfirmed'"
    " AND (c.acknowledged_at IS NULL OR e.upstream_at > c.acknowledged_at)"
)


@dataclass(frozen=True)
class Claimed:
    id: uuid.UUID
    document_id: uuid.UUID
    sha256: str
    fingerprint: str
    attempts: int
    lease_token: uuid.UUID


class Breaker:
    """The circuit breaker before a claim: 1, 2, 4 ... up to 15 minutes between two checks of the runtime."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.failures = 0
        self.next_check = 0.0

    def due(self) -> bool:
        return self.clock() >= self.next_check

    def delay(self) -> int:
        return min(BREAKER_FIRST_SECONDS * 2 ** max(self.failures - 1, 0), BREAKER_MAX_SECONDS)

    def record(self, ready: bool) -> None:
        if ready:
            self.failures = 0
            self.next_check = 0.0
            return
        self.failures += 1
        self.next_check = self.clock() + self.delay()


async def request(
    conn: Connection, document_id: uuid.UUID | str, sha256: str, fingerprint: str, *,
    origin: str, requested_by: str, max_queued: int,
) -> dict[str, Any]:
    """Ask for an enhancement; idempotent. ``origin`` is ``automatic`` or ``manual``.

    The answer is ``{"result": ...}``: ``queued``, ``exists``, ``queue_full`` and ``admission_off`` carry a
    row (the last two a ``not_queued`` one, for an automatic request); ``refused_*`` carries none. A refusal
    is an answer: the calling job goes on and nothing is published or withheld by it.
    """
    async with conn.transaction():
        cur = await conn.execute(
            "SELECT kh.enhancement_request(%s, %s, %s, %s, %s, %s)",
            (document_id, sha256, fingerprint, origin, requested_by, max_queued),
        )
        row = await cur.fetchone()
    assert row is not None
    return dict(row[0])


async def admit_refused(conn: Connection, *, max_queued: int) -> int:
    """Move rows from ``not_queued`` to ``queued``, oldest first, while admission is on and there is room."""
    async with conn.transaction():
        cur = await conn.execute("SELECT kh.enhancement_admit_refused(%s)", (max_queued,))
        row = await cur.fetchone()
    assert row is not None
    return int(row[0])


async def claim(
    conn: Connection, *, lease_seconds: int = DEFAULT_LEASE_SECONDS, max_attempts: int = 3
) -> Claimed | None:
    """Claim one row, or none: never while paused or draining, never while another run holds a lease."""
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('enhancement:claim'))")
        await conn.execute("SELECT kh.enhancement_reap(%s, %s)", (max_attempts, GRACE_SECONDS))
        cur = await conn.execute(
            """
            UPDATE kh.enhancements
               SET state = 'running', lease_token = gen_random_uuid(),
                   lease_until = now() + make_interval(secs => %s), updated_at = now()
             WHERE id = (
                SELECT id FROM kh.enhancements
                 WHERE state IN ('queued', 'waiting_runtime') AND not_before <= now()
                   AND NOT EXISTS (SELECT 1 FROM kh.enhancement_control WHERE paused OR draining)
                   AND NOT EXISTS (SELECT 1 FROM kh.enhancements r
                                    WHERE r.state = 'running'
                                       OR (r.state = 'cancelled' AND r.lease_until IS NOT NULL))
                 ORDER BY not_before, created_at, id
                   FOR UPDATE SKIP LOCKED
                 LIMIT 1)
            RETURNING id, document_id, sha256, fingerprint, attempts, lease_token
            """,
            (lease_seconds,),
        )
        row = await cur.fetchone()
    return None if row is None else Claimed(*row)


async def claim_when_ready(
    conn: Connection, ready: Callable[[], Awaitable[bool]], breaker: Breaker, *,
    lease_seconds: int = DEFAULT_LEASE_SECONDS, max_attempts: int = 3,
) -> Claimed | None:
    """Ask the runtime's readiness only when the breaker allows, then claim. Not ready uses no attempt."""
    if not breaker.due():
        return None
    ok = await ready()
    breaker.record(ok)
    if not ok:
        return None
    return await claim(conn, lease_seconds=lease_seconds, max_attempts=max_attempts)


async def heartbeat(
    conn: Connection, row_id: uuid.UUID, token: uuid.UUID, *, lease_seconds: int = DEFAULT_LEASE_SECONDS
) -> bool:
    """Extend the lease; False when the run lost it or was cancelled, and must stop and write nothing."""
    async with conn.transaction():
        cur = await conn.execute(
            "UPDATE kh.enhancements SET lease_until = now() + make_interval(secs => %s), updated_at = now()"
            " WHERE id = %s AND lease_token = %s AND state = 'running' RETURNING id",
            (lease_seconds, row_id, token),
        )
        return await cur.fetchone() is not None


async def mark_upstream_contact(conn: Connection, row_id: uuid.UUID, token: uuid.UUID) -> str | None:
    """Before the run may contact the model server: ``upstream`` becomes ``unconfirmed``.

    Answers ``"fresh"`` when this run made the mark, ``"kept"`` when an earlier run's unconfirmed mark that
    no administrator noted is still open (it stays unconfirmed, its time moves to this contact: a later run
    never erases it, plan 3.8) and
    ``None`` when the run lost its lease.
    """
    async with conn.transaction():
        cur = await conn.execute(
            "SELECT e.upstream = 'unconfirmed' AND (c.acknowledged_at IS NULL"
            " OR e.upstream_at > c.acknowledged_at) FROM kh.enhancements e, kh.enhancement_control c"
            " WHERE e.id = %s AND e.lease_token = %s AND e.state = 'running' FOR UPDATE OF e",
            (row_id, token),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        if row[0]:
            # the mark stays unconfirmed; this contact is the latest one, and a later acknowledgement
            # (acknowledged_at > upstream_at) still covers it, an earlier one never does
            await conn.execute(
                "UPDATE kh.enhancements SET upstream_at = now(), updated_at = now() WHERE id = %s", (row_id,)
            )
            return "kept"
        await conn.execute(
            "UPDATE kh.enhancements SET upstream = 'unconfirmed', upstream_at = now(), updated_at = now()"
            " WHERE id = %s",
            (row_id,),
        )
        return "fresh"


async def finish(
    conn: Connection, row_id: uuid.UUID, token: uuid.UUID, outcome: str, *, requests: int = 0,
    answers: int = 0, reason: str | None = None, child: str | None = None, max_attempts: int = 3,
    kept_unconfirmed: bool = False,
) -> bool:
    """End a run. True when the run was alive and its result may be stored, False otherwise.

    ``succeeded`` sets ``upstream`` to ``completed`` only when ``answers`` counts every one of ``requests``;
    any other outcome leaves an unconfirmed upstream unconfirmed. ``kept_unconfirmed`` is true for a run
    whose contact found an earlier run's open unconfirmed mark: it never sets ``completed``. A failure
    uses an attempt: back to
    ``queued`` after a backoff, ``failed`` at ``max_attempts``. A run that was cancelled meanwhile only
    loses its lease (the end of that lease goes through here) and stores nothing. A wrong token changes
    nothing.
    """
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome is one of {', '.join(OUTCOMES)}")
    if child is not None and child not in CHILDREN:
        raise ValueError("child is terminated or unknown")
    async with conn.transaction():
        cur = await conn.execute(
            "SELECT state, attempts, upstream FROM kh.enhancements"
            " WHERE id = %s AND lease_token = %s AND state IN ('running', 'cancelled') FOR UPDATE",
            (row_id, token),
        )
        row = await cur.fetchone()
        if row is None:
            return False
        state, attempts, upstream = row
        if state == "cancelled":
            await conn.execute(
                "UPDATE kh.enhancements SET lease_until = NULL, lease_token = NULL, updated_at = now(),"
                " converter_child = coalesce(%s, converter_child) WHERE id = %s",
                (child, row_id),
            )
            return False
        if outcome == "succeeded":
            done = upstream == "unconfirmed" and not kept_unconfirmed and requests > 0 and answers >= requests
            await conn.execute(
                "UPDATE kh.enhancements SET state = 'succeeded', reason = NULL, lease_until = NULL,"
                " lease_token = NULL, away_after_contact = 0,"
                " converter_child = coalesce(%s, converter_child),"
                " upstream = CASE WHEN %s THEN 'completed' ELSE upstream END, updated_at = now()"
                " WHERE id = %s",
                (child, done, row_id),
            )
            return True
        attempts += 1
        final = attempts >= max_attempts
        await conn.execute(
            "UPDATE kh.enhancements SET state = %s, attempts = %s, reason = %s, lease_until = NULL,"
            " lease_token = NULL, away_after_contact = 0, converter_child = coalesce(%s, converter_child),"
            " not_before = now() + make_interval(secs => %s), updated_at = now() WHERE id = %s",
            ("failed" if final else "queued", attempts, reason or outcome, child,
             BACKOFF_SECONDS * attempts, row_id),
        )
        return True


async def wait_for_runtime(
    conn: Connection, row_id: uuid.UUID, token: uuid.UUID, breaker: Breaker, *, contacted: bool = False,
    max_attempts: int = 3, away_limit: int = AWAY_LIMIT,
) -> bool:
    """The runtime is away: ``waiting_runtime`` until the breaker's next check; no attempt is used.

    ``contacted``: the run had marked its upstream contact, so pages may have been sent. Such ends are counted
    on the row (``away_after_contact``); the ``away_limit``-th in a row uses an attempt instead (reason
    ``runtime_unavailable``), so a run that the runtime drops mid-way cannot send the same pages for ever
    (fix-9 J). An end before any contact (the runtime was offline) is not counted and uses none."""
    breaker.record(False)
    async with conn.transaction():
        if contacted:
            cur = await conn.execute(
                "UPDATE kh.enhancements SET away_after_contact = away_after_contact + 1, updated_at = now()"
                " WHERE id = %s AND lease_token = %s AND state = 'running' RETURNING away_after_contact,"
                " attempts",
                (row_id, token),
            )
            got = await cur.fetchone()
            if got is None:
                return False
            away, attempts = got
            if away >= away_limit:
                attempts += 1
                await conn.execute(
                    "UPDATE kh.enhancements SET state = %s, attempts = %s, reason = 'runtime_unavailable',"
                    " away_after_contact = 0, lease_until = NULL, lease_token = NULL,"
                    " not_before = now() + make_interval(secs => %s), updated_at = now() WHERE id = %s",
                    ("failed" if attempts >= max_attempts else "queued", attempts,
                     max(breaker.delay(), BACKOFF_SECONDS * attempts), row_id),
                )
                return True
        cur = await conn.execute(
            "UPDATE kh.enhancements SET state = 'waiting_runtime', reason = 'runtime_not_ready',"
            " lease_until = NULL, lease_token = NULL, not_before = now() + make_interval(secs => %s),"
            " updated_at = now() WHERE id = %s AND lease_token = %s AND state = 'running' RETURNING id",
            (breaker.delay(), row_id, token),
        )
        return await cur.fetchone() is not None


async def status(conn: Connection, *, max_attempts: int = 3) -> dict[str, Any]:
    """The state of the queue as ``kh enhancement status --json`` prints it (3.15).

    ``drained`` is true when the queue is paused or draining and no row runs. A cancelled row that still
    holds its lease counts as running: its process may still be there.
    """
    async with conn.transaction():
        await conn.execute("SELECT kh.enhancement_reap(%s, %s)", (max_attempts, GRACE_SECONDS))
        cur = await conn.execute(
            "SELECT admission, paused, draining, note, acknowledged_at, acknowledged_by"
            " FROM kh.enhancement_control"
        )
        ctl = await cur.fetchone()
        assert ctl is not None
        cur = await conn.execute("SELECT state, count(*) FROM kh.enhancements GROUP BY state")
        counts = {s: int(n) for s, n in await cur.fetchall()}
        cur = await conn.execute(
            "SELECT count(*) FROM kh.enhancements WHERE state = 'running'"
            " OR (state = 'cancelled' AND lease_until IS NOT NULL)"
        )
        running_row = await cur.fetchone()
        assert running_row is not None
        running = int(running_row[0])
        cur = await conn.execute(
            "SELECT coalesce(extract(epoch FROM now() - min(not_before)), 0)::int FROM kh.enhancements"
            " WHERE state IN ('queued', 'waiting_runtime')"
        )
        wait_row = await cur.fetchone()
        assert wait_row is not None
        cur = await conn.execute(
            "SELECT converter_child FROM kh.enhancements WHERE converter_child IS NOT NULL"
            " ORDER BY updated_at DESC LIMIT 1"
        )
        child = await cur.fetchone()
        cur = await conn.execute(
            f"SELECT e.id, e.document_id, e.state, e.upstream_at {_UNCONFIRMED}"
            " ORDER BY e.upstream_at DESC, e.id LIMIT 50"
        )
        runs = [
            {"id": str(i), "document_id": str(d), "state": s, "at": None if t is None else t.isoformat()}
            for i, d, s, t in await cur.fetchall()
        ]
        cur = await conn.execute(
            f"SELECT count(*), max(e.upstream_at) {_UNCONFIRMED}"
        )
        total, last = await cur.fetchone() or (0, None)
    admission, paused, draining, note, ack_at, ack_by = ctl
    return {
        "admission": "on" if admission else "off",
        "paused": bool(paused),
        "draining": bool(draining),
        "drained": bool(paused or draining) and running == 0,
        "waiting": counts.get("queued", 0) + counts.get("waiting_runtime", 0),
        "running": running,
        "oldest_wait_seconds": max(int(wait_row[0]), 0),
        "converter_child": child[0] if child else "none",
        "not_queued": counts.get("not_queued", 0),
        "counts": counts,
        "unconfirmed": {
            "runs": int(total),
            "last": None if last is None else last.isoformat(),
            "acknowledged_at": None if ack_at is None else ack_at.isoformat(),
            "acknowledged_by": ack_by,
            "note": note,
            "items": runs,
        },
        "sentence": MODEL_SERVER_SENTENCE,
    }
