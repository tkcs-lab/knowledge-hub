"""Migration 0033: builds, staged chunks, the enhancement queue, promotions, verifications, grants and
profile state, with the rights of plan 163, 3.3."""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest
from psycopg import errors

from tests.support.pg import FRESH_DB
from tests.support.processed import add_processed_doc
from tests.support.seed import add_policy

pytestmark = pytest.mark.integration

BUILD_TABLES = (
    "index_builds",
    "staged_chunks",
    "index_identity",
    "enhancements",
    "enhancement_control",
    "promotions",
    "verifications",
    "candidate_grants",
    "profile_state",
)
VERBS = ("SELECT", "INSERT", "UPDATE", "DELETE")
ALL = set(VERBS)
# role -> table -> verbs granted; a role or table not listed has none (3.3). kh_app selects staged_chunks
# only through its policy kh.staged_visible (0041, test_candidate_grants.py).
MATRIX = {
    "kh_app": {"staged_chunks": {"SELECT"}},
    "kh_indexer": {
        "index_builds": ALL,
        "staged_chunks": ALL,
        "enhancements": {"SELECT", "UPDATE", "DELETE"},  # rows enter through kh.enhancement_request (fix-9 F)
        "profile_state": ALL,
        "index_identity": {"SELECT", "INSERT", "UPDATE"},
        "promotions": {"SELECT"},
        "verifications": {"SELECT"},
        "candidate_grants": {"SELECT"},
        "enhancement_control": {"SELECT"},
    },
    "kh_review": {},
    "kh_bi": {},
    "public": {},
}
NEW_FUNCTIONS = ("index_builds_guard", "staged_chunks_guard", "append_only_guard")
FINISHED = "P0K14"


def uid() -> str:
    return str(uuid.uuid4())


@pytest.fixture
def db(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for name in ("all", "hr"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        add_policy(conn, "wf-all", "all")
        add_policy(conn, "wf-hr", "hr")
        conn.commit()
        yield conn
        conn.commit()


def role_conn(cluster, role: str, audiences: str = "all"):
    conn = psycopg.connect(cluster.dsn(role, FRESH_DB))
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false),"
        " set_config('kh.principal_type', 'claude_client', false),"
        " set_config('kh.sub', 'u:reader@example.test', false)",
        (audiences,),
    )
    return conn


def attempt(conn, query, params=()):
    """Run in a savepoint that is rolled back; return the rows (or rowcount) or the error class."""

    class _Rollback(Exception):
        pass

    try:
        with conn.transaction():
            cur = conn.execute(query, params)
            out = cur.fetchall() if cur.description else cur.rowcount
            raise _Rollback
    except _Rollback:
        return out
    except psycopg.Error as exc:
        return type(exc)


def sqlstate(conn, query, params=()) -> str | None:
    """The SQLSTATE the statement fails with (rolled back), or None when it succeeds (also rolled back)."""
    try:
        with conn.transaction():
            conn.execute(query, params)
            raise psycopg.errors.QueryCanceled  # roll back a success too
    except psycopg.errors.QueryCanceled:
        return None
    except psycopg.Error as exc:
        return exc.sqlstate


def insert(table: str, row: dict) -> tuple[str, list]:
    cols = list(row)
    return (
        f"INSERT INTO kh.{table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
        list(row.values()),
    )


def add_build(db, doc: str, rendition: str, *, state: str = "building", fingerprint: str = "ix-1") -> str:
    bid = uid()
    db.execute(
        "INSERT INTO kh.index_builds (id, document_id, rendition_id, fingerprint, audience, embedded,"
        " embedding_model, dimension) VALUES (%s, %s, %s, %s, 'all', true, 'fake', 1024)",
        (bid, doc, rendition, fingerprint),
    )
    if state != "building":
        set_state(db, bid, state)
    return bid


def set_state(db, build: str, state: str) -> None:
    if state in ("ready", "active", "retired"):
        n = db.execute("SELECT count(*) FROM kh.staged_chunks WHERE build_id = %s", (build,)).fetchone()[0]
        db.execute(
            "UPDATE kh.index_builds SET chunks = %s, chunks_sha256 = 'sum'"
            " WHERE id = %s AND state = 'building'",
            (n, build),
        )
    db.execute("UPDATE kh.index_builds SET state = %s WHERE id = %s", (state, build))


def staged_row(doc: str, build: str, ordinal: int = 0, **over) -> dict:
    row = dict(
        id=uid(),
        build_id=build,
        document_id=doc,
        ordinal=ordinal,
        heading_path="Heading",
        text=f"staged text {ordinal}",
        content_sha=f"c{ordinal}",
        embed_sha256=f"e{ordinal}",
        locator="{}",
    )
    row.update(over)
    return row


def add_staged(db, doc: str, build: str, ordinal: int = 0) -> str:
    row = staged_row(doc, build, ordinal)
    db.execute(*insert("staged_chunks", row))
    return row["id"]


def promotion_row(doc: str, **over) -> dict:
    row = dict(id=uid(), document_id=doc, action="reject", person="pat@example.test", evidence="{}")
    row.update(over)
    return row


def verification_row(doc: str, **over) -> dict:
    row = dict(
        id=uid(),
        document_id=doc,
        rendition_id=uid(),
        derivation_id="der-1",
        sha256="orig",
        revision_digest="dig",
        person="pat@example.test",
    )
    row.update(over)
    return row


def grant_row(build: str, **over) -> dict:
    row = dict(id=uid(), build_id=build, email="pat@example.test", granted_by="admin")
    row.update(over)
    return row


def built_doc(db) -> dict:
    """A published document with a ready build of its active rendition, two staged rows, a queued
    enhancement and a profile state row."""
    doc, rendition = add_processed_doc(db)
    build = add_build(db, doc, rendition)
    staged = [add_staged(db, doc, build, n) for n in range(2)]
    set_state(db, build, "ready")
    db.execute(
        "INSERT INTO kh.enhancements (document_id, sha256, fingerprint, requested_by)"
        " SELECT id, 'orig', 'fp-vlm', 'auto' FROM kh.documents WHERE id = %s",
        (doc,),
    )
    db.execute("INSERT INTO kh.profile_state (kind, profile, content_type) VALUES ('profile', 'p', 'x/y')")
    db.commit()
    return {"doc": doc, "rendition": rendition, "build": build, "staged": staged}


# --------------------------------------------------------------------------- rights


@pytest.mark.parametrize("role", sorted(MATRIX))
def test_privilege_matrix_per_role_table_and_verb(fresh_db, role):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for table in BUILD_TABLES:
            for verb in (*VERBS, "TRUNCATE", "REFERENCES", "TRIGGER"):
                got = conn.execute(
                    "SELECT has_table_privilege(%s, %s, %s)", (role, f"kh.{table}", verb)
                ).fetchone()[0]
                assert got is (verb in MATRIX[role].get(table, set())), (role, table, verb)


@pytest.mark.parametrize("role", ["kh_app", "kh_indexer", "kh_review"])
def test_each_verb_as_a_login_role(db, fresh_db, role):
    ids = built_doc(db)
    doc, rendition = ids["doc"], ids["rendition"]
    open_build = add_build(db, doc, rendition, fingerprint="ix-2")
    db.commit()
    statements = {
        "index_builds": {
            "SELECT": ("SELECT id FROM kh.index_builds", ()),
            "INSERT": (
                "INSERT INTO kh.index_builds (document_id, rendition_id, fingerprint, audience, embedded)"
                " VALUES (%s, %s, 'ix-new', 'all', false)",
                (doc, rendition),
            ),
            "UPDATE": ("UPDATE kh.index_builds SET job_id = 1 WHERE id = %s", (open_build,)),
            "DELETE": ("DELETE FROM kh.index_builds WHERE id = %s", (open_build,)),
        },
        "staged_chunks": {
            "SELECT": ("SELECT id FROM kh.staged_chunks", ()),
            "INSERT": insert("staged_chunks", staged_row(doc, open_build)),
            "UPDATE": ("UPDATE kh.staged_chunks SET locator = '{}' WHERE build_id = %s", (open_build,)),
            "DELETE": ("DELETE FROM kh.staged_chunks WHERE build_id = %s", (open_build,)),
        },
        "index_identity": {
            "SELECT": ("SELECT * FROM kh.index_identity", ()),
            "INSERT": (
                "INSERT INTO kh.index_identity (provider, model, dimension, schema_version)"
                " VALUES ('fake', 'fake', 1024, 1)",
                (),
            ),
            "UPDATE": ("UPDATE kh.index_identity SET model = model", ()),
            "DELETE": ("DELETE FROM kh.index_identity", ()),
        },
        "enhancements": {
            "SELECT": ("SELECT id FROM kh.enhancements", ()),
            "INSERT": (
                "INSERT INTO kh.enhancements (document_id, sha256, fingerprint, requested_by)"
                " VALUES (%s, 'orig', 'fp-other', 'auto')",
                (doc,),
            ),
            "UPDATE": ("UPDATE kh.enhancements SET attempts = attempts", ()),
            "DELETE": ("DELETE FROM kh.enhancements", ()),
        },
        "enhancement_control": {
            "SELECT": ("SELECT admission FROM kh.enhancement_control", ()),
            "INSERT": ("INSERT INTO kh.enhancement_control (id) VALUES (true)", ()),
            "UPDATE": ("UPDATE kh.enhancement_control SET paused = true", ()),
            "DELETE": ("DELETE FROM kh.enhancement_control", ()),
        },
        "promotions": {
            "SELECT": ("SELECT id FROM kh.promotions", ()),
            "INSERT": insert("promotions", promotion_row(doc)),
            "UPDATE": ("UPDATE kh.promotions SET reason = reason", ()),
            "DELETE": ("DELETE FROM kh.promotions", ()),
        },
        "verifications": {
            "SELECT": ("SELECT id FROM kh.verifications", ()),
            "INSERT": insert("verifications", verification_row(doc)),
            "UPDATE": ("UPDATE kh.verifications SET note = note", ()),
            "DELETE": ("DELETE FROM kh.verifications", ()),
        },
        "candidate_grants": {
            "SELECT": ("SELECT id FROM kh.candidate_grants", ()),
            "INSERT": (
                "INSERT INTO kh.candidate_grants (build_id, email, granted_by, expires_at)"
                " VALUES (%s, 'pat@example.test', 'me', now() + interval '1 hour')",
                (ids["build"],),
            ),
            "UPDATE": ("UPDATE kh.candidate_grants SET expires_at = expires_at", ()),
            "DELETE": ("DELETE FROM kh.candidate_grants", ()),
        },
        "profile_state": {
            "SELECT": ("SELECT * FROM kh.profile_state", ()),
            "INSERT": (
                "INSERT INTO kh.profile_state (kind, catalog) VALUES ('catalog', '{}')",
                (),
            ),
            "UPDATE": ("UPDATE kh.profile_state SET problems = problems", ()),
            "DELETE": ("DELETE FROM kh.profile_state", ()),
        },
    }
    assert set(statements) == set(BUILD_TABLES)
    with role_conn(fresh_db, role) as conn:
        for table, verbs in statements.items():
            for verb, (query, params) in verbs.items():
                got = attempt(conn, query, params)
                if verb in MATRIX[role].get(table, set()):
                    assert not isinstance(got, type), (role, table, verb, got)
                else:
                    assert got is errors.InsufficientPrivilege, (role, table, verb, got)


def test_worker_role_cannot_forge_evidence_promotions_grants_or_queue_control(db, fresh_db):
    """Scenario "Worker role": the processing role cannot change an assessment, nor write a promotion, a
    grant or a queue control."""
    ids = built_doc(db)
    doc, rendition, build = ids["doc"], ids["rendition"], ids["build"]
    db.execute(*insert("promotions", promotion_row(doc)))
    db.execute(*insert("verifications", verification_row(doc)))
    db.execute(*insert("candidate_grants", grant_row(build, expires_at="2099-01-01")))
    db.commit()
    refused = [
        ("UPDATE kh.assessments SET outcome = 'clear'", ()),
        ("DELETE FROM kh.assessments", ()),
        insert("promotions", promotion_row(doc, action="promote", rule="auto", person=None)),
        ("UPDATE kh.promotions SET action = 'promote'", ()),
        ("DELETE FROM kh.promotions", ()),
        insert("verifications", verification_row(doc, rendition_id=rendition)),
        ("UPDATE kh.verifications SET person = 'someone'", ()),
        ("DELETE FROM kh.verifications", ()),
        insert("candidate_grants", grant_row(build, email="eve@example.test", expires_at="2099-01-01")),
        ("UPDATE kh.candidate_grants SET expires_at = '2199-01-01'", ()),
        ("DELETE FROM kh.candidate_grants", ()),
        ("INSERT INTO kh.enhancement_control (id) VALUES (true) ON CONFLICT DO NOTHING", ()),
        ("UPDATE kh.enhancement_control SET admission = true, paused = false", ()),
        ("UPDATE kh.enhancement_control SET probe = '{\"passed\": true}'", ()),
        ("DELETE FROM kh.enhancement_control", ()),
    ]
    with role_conn(fresh_db, "kh_indexer") as conn:
        for query, params in refused:
            assert attempt(conn, query, params) is errors.InsufficientPrivilege, query
        # what it may do: read them
        for table in ("promotions", "verifications", "candidate_grants", "enhancement_control"):
            assert conn.execute(f"SELECT count(*) FROM kh.{table}").fetchone() == (1,), table


def test_rls_is_forced_on_each_new_table(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        rows = conn.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
            " WHERE relnamespace = 'kh'::regnamespace AND relname = ANY(%s)",
            (list(BUILD_TABLES),),
        ).fetchall()
    assert sorted(rows) == sorted((t, True, True) for t in BUILD_TABLES)


def test_new_functions_are_not_executable_by_public(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for fn in NEW_FUNCTIONS:
            granted = conn.execute(
                "SELECT count(*) FROM pg_proc p,"
                " aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a"
                " WHERE p.pronamespace = 'kh'::regnamespace AND p.proname = %s AND a.grantee = 0",
                (fn,),
            ).fetchone()[0]
            assert granted == 0, fn
            for role in ("kh_app", "kh_indexer", "kh_review", "kh_bi"):
                q = (
                    "SELECT has_function_privilege(%s, p.oid, 'EXECUTE') FROM pg_proc p"
                    " WHERE p.pronamespace = 'kh'::regnamespace AND p.proname = %s"
                )
                assert conn.execute(q, (role, fn)).fetchone()[0] is False, (fn, role)


def test_kh_app_reads_no_build_or_staged_row(db, fresh_db):
    built_doc(db)
    with role_conn(fresh_db, "kh_app") as conn:
        for table in BUILD_TABLES:
            if table == "staged_chunks":
                # without a grant the policy shows no row (0041)
                assert conn.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 0
                continue
            assert attempt(conn, f"SELECT * FROM kh.{table}") is errors.InsufficientPrivilege, table


# --------------------------------------------------------------------------- the ready trigger


def test_staged_rows_are_written_while_the_build_is_building(db, fresh_db):
    doc, rendition = add_processed_doc(db)
    build = add_build(db, doc, rendition)
    db.commit()
    with role_conn(fresh_db, "kh_indexer") as conn:
        conn.execute(*insert("staged_chunks", staged_row(doc, build, 0)))
        conn.execute(*insert("staged_chunks", staged_row(doc, build, 1)))
        assert (
            conn.execute(
                "UPDATE kh.staged_chunks SET locator = '{\"page\": 1}' WHERE build_id = %s", (build,)
            ).rowcount
            == 2
        )
        assert (
            conn.execute(
                "DELETE FROM kh.staged_chunks WHERE build_id = %s AND ordinal = 1", (build,)
            ).rowcount
            == 1
        )
        conn.execute(
            "UPDATE kh.index_builds SET chunks = 1, chunks_sha256 = 's', state = 'ready' WHERE id = %s",
            (build,),
        )
        conn.commit()
    assert db.execute("SELECT count(*) FROM kh.staged_chunks WHERE build_id = %s", (build,)).fetchone() == (
        1,
    )


@pytest.mark.parametrize("state", ["ready", "active", "retired"])
def test_staged_rows_are_frozen_once_the_build_is_ready(db, fresh_db, state):
    ids = built_doc(db)
    doc, build = ids["doc"], ids["build"]
    if state != "ready":
        set_state(db, build, "active")
    if state == "retired":
        set_state(db, build, "retired")
    db.commit()
    for role in ("kh_indexer", "kh_migrator"):
        with role_conn(fresh_db, role) as conn:
            assert sqlstate(conn, *insert("staged_chunks", staged_row(doc, build, 9))) == FINISHED, role
            assert (
                sqlstate(conn, "UPDATE kh.staged_chunks SET text = 'forged' WHERE build_id = %s", (build,))
                == FINISHED
            ), role
            assert (
                sqlstate(conn, "DELETE FROM kh.staged_chunks WHERE id = %s", (ids["staged"][0],)) == FINISHED
            ), role
            # a row cannot be moved into the finished build from an open one either
            other = add_build(db, doc, ids["rendition"], fingerprint=f"ix-{role}")
            add_staged(db, doc, other, 0)
            db.commit()
            assert (
                sqlstate(
                    conn, "UPDATE kh.staged_chunks SET build_id = %s WHERE build_id = %s", (build, other)
                )
                == FINISHED
            ), role
    assert db.execute("SELECT count(*) FROM kh.staged_chunks WHERE build_id = %s", (build,)).fetchone() == (
        2,
    )


def test_a_failed_build_can_be_cleared_and_retried(db, fresh_db):
    doc, rendition = add_processed_doc(db)
    build = add_build(db, doc, rendition)
    add_staged(db, doc, build, 0)
    set_state(db, build, "failed")
    db.commit()
    with role_conn(fresh_db, "kh_indexer") as conn:
        assert conn.execute("DELETE FROM kh.staged_chunks WHERE build_id = %s", (build,)).rowcount == 1
        conn.execute("UPDATE kh.index_builds SET state = 'building' WHERE id = %s", (build,))
        conn.execute(*insert("staged_chunks", staged_row(doc, build, 0)))
        conn.commit()


@pytest.mark.parametrize("state", ["ready", "active", "retired"])
def test_a_finished_build_cannot_be_reopened_or_changed(db, fresh_db, state):
    ids = built_doc(db)
    build = ids["build"]
    if state != "ready":
        set_state(db, build, "active")
    if state == "retired":
        set_state(db, build, "retired")
    db.commit()
    with role_conn(fresh_db, "kh_indexer") as conn:
        for change in (
            "state = 'building'",
            "state = 'failed'",
            "chunks = 7",
            "chunks_sha256 = 'x'",
            "fingerprint = 'ix-9'",
            "audience = 'hr'",
            "embedded = false",
            "embedding_model = 'other'",
            "dimension = 8",
        ):
            assert (
                sqlstate(conn, f"UPDATE kh.index_builds SET {change} WHERE id = %s", (build,)) == FINISHED
            ), change
        # moving between the finished states and recording the job or time is allowed
        assert (
            sqlstate(
                conn, "UPDATE kh.index_builds SET activated_at = now(), job_id = 5 WHERE id = %s", (build,)
            )
            is None
        )


def test_the_staged_rows_go_with_their_build(db, fresh_db):
    ids = built_doc(db)
    with role_conn(fresh_db, "kh_indexer") as conn:
        assert conn.execute("DELETE FROM kh.index_builds WHERE id = %s", (ids["build"],)).rowcount == 1
        conn.commit()
    assert db.execute("SELECT count(*) FROM kh.staged_chunks").fetchone() == (0,)


def test_builds_and_rows_go_with_their_rendition_and_document(db):
    ids = built_doc(db)
    set_state(db, ids["build"], "active")
    db.execute(*insert("candidate_grants", grant_row(ids["build"], expires_at="2099-01-01")))
    db.commit()
    db.execute("UPDATE kh.documents SET active_rendition = NULL WHERE id = %s", (ids["doc"],))
    db.execute("DELETE FROM kh.chunks WHERE rendition_id = %s", (ids["rendition"],))
    db.execute("DELETE FROM kh.renditions WHERE id = %s", (ids["rendition"],))
    for table in ("index_builds", "staged_chunks", "candidate_grants"):
        assert db.execute(f"SELECT count(*) FROM kh.{table}").fetchone() == (0,), table
    db.rollback()
    db.execute("DELETE FROM kh.documents WHERE id = %s", (ids["doc"],))
    for table in ("index_builds", "staged_chunks", "candidate_grants", "enhancements"):
        assert db.execute(f"SELECT count(*) FROM kh.{table}").fetchone() == (0,), table
    db.rollback()


def test_a_staged_row_is_of_its_builds_document(db):
    ids = built_doc(db)
    other, other_rendition = add_processed_doc(db)
    open_build = add_build(db, ids["doc"], ids["rendition"], fingerprint="ix-2")
    db.commit()
    assert sqlstate(db, *insert("staged_chunks", staged_row(other, open_build))) == "23514"
    assert sqlstate(db, *insert("staged_chunks", staged_row(ids["doc"], uid()))) == "23503"


def test_a_build_is_of_a_rendition_of_its_own_document(db):
    ids = built_doc(db)
    other, other_rendition = add_processed_doc(db)
    db.commit()
    assert (
        sqlstate(
            db,
            "INSERT INTO kh.index_builds (document_id, rendition_id, fingerprint, audience, embedded)"
            " VALUES (%s, %s, 'ix', 'all', true)",
            (ids["doc"], other_rendition),
        )
        == "23514"
    )


# --------------------------------------------------------------------------- keys


def test_one_active_build_per_document(db):
    ids = built_doc(db)
    doc, rendition = ids["doc"], ids["rendition"]
    set_state(db, ids["build"], "active")
    second = add_build(db, doc, rendition, fingerprint="ix-2", state="ready")
    db.commit()
    assert sqlstate(db, "UPDATE kh.index_builds SET state = 'active' WHERE id = %s", (second,)) == "23505"
    # the switch: retire the old one first, in one transaction
    set_state(db, ids["build"], "retired")
    set_state(db, second, "active")
    third = add_build(db, doc, rendition, fingerprint="ix-3", state="retired")
    other, other_rendition = add_processed_doc(db)
    add_build(db, other, other_rendition, state="active")
    db.commit()
    rows = db.execute(
        "SELECT id::text, state FROM kh.index_builds WHERE document_id = %s ORDER BY fingerprint", (doc,)
    ).fetchall()
    assert rows == [(ids["build"], "retired"), (second, "active"), (third, "retired")]


def test_a_build_is_unique_per_rendition_fingerprint_group_and_embedding(db):
    ids = built_doc(db)
    q = (
        "INSERT INTO kh.index_builds (document_id, rendition_id, fingerprint, audience, embedded)"
        " VALUES (%s, %s, %s, %s, %s)"
    )
    assert sqlstate(db, q, (ids["doc"], ids["rendition"], "ix-1", "all", True)) == "23505"
    for other in (("ix-2", "all", True), ("ix-1", "hr", True), ("ix-1", "all", False)):
        assert sqlstate(db, q, (ids["doc"], ids["rendition"], *other)) is None, other


def test_one_enhancement_per_document_original_and_fingerprint(db):
    ids = built_doc(db)
    q = (
        "INSERT INTO kh.enhancements (document_id, sha256, fingerprint, requested_by)"
        " VALUES (%s, %s, %s, 'auto')"
    )
    assert sqlstate(db, q, (ids["doc"], "orig", "fp-vlm")) == "23505"
    assert sqlstate(db, q, (ids["doc"], "orig-2", "fp-vlm")) is None
    assert sqlstate(db, q, (ids["doc"], "orig", "fp-2")) is None
    row = db.execute("SELECT state, upstream, attempts, converter_child FROM kh.enhancements").fetchone()
    assert row == ("queued", "not_contacted", 0, None)


def test_the_single_rows(db):
    assert db.execute("SELECT admission, paused, note, probe FROM kh.enhancement_control").fetchall() == [
        (True, False, "", {})
    ]
    assert sqlstate(db, "INSERT INTO kh.enhancement_control (id) VALUES (true)") == "23505"
    assert sqlstate(db, "INSERT INTO kh.enhancement_control (id) VALUES (false)") == "23514"
    db.execute(
        "INSERT INTO kh.index_identity (provider, model, dimension, schema_version)"
        " VALUES ('ollama', 'bge-m3', 1024, 1)"
    )
    assert (
        sqlstate(
            db,
            "INSERT INTO kh.index_identity (provider, model, dimension, schema_version)"
            " VALUES ('ollama', 'other', 1024, 1)",
        )
        == "23505"
    )
    db.execute("INSERT INTO kh.profile_state (kind, catalog) VALUES ('catalog', '{}')")
    assert (
        sqlstate(db, "INSERT INTO kh.profile_state (kind, catalog) VALUES ('catalog', '{\"a\": 1}')")
        == "23505"
    )
    assert (
        sqlstate(
            db, "INSERT INTO kh.profile_state (kind, profile, content_type) VALUES ('catalog', 'p', 't')"
        )
        == "23514"
    )
    assert sqlstate(db, "INSERT INTO kh.profile_state (kind, profile) VALUES ('profile', 'p')") == "23514"
    db.rollback()


def test_a_grant_names_a_lower_case_email_once_per_build(db):
    ids = built_doc(db)
    db.execute(*insert("candidate_grants", grant_row(ids["build"], expires_at="2099-01-01")))
    assert (
        sqlstate(db, *insert("candidate_grants", grant_row(ids["build"], expires_at="2099-01-01"))) == "23505"
    )
    bad = grant_row(ids["build"], email="Pat@Example.test", expires_at="2099-01-01")
    assert sqlstate(db, *insert("candidate_grants", bad)) == "23514"
    db.rollback()


def test_job_kinds_build_index_and_validate_profiles(db, fresh_db):
    with role_conn(fresh_db, "kh_indexer") as conn:
        for kind in ("build_index", "validate_profiles"):
            assert sqlstate(conn, "INSERT INTO kh.index_jobs (kind) VALUES (%s)", (kind,)) is None, kind
        assert sqlstate(conn, "INSERT INTO kh.index_jobs (kind) VALUES ('build')") == "23514"


# --------------------------------------------------------------------------- promotions and verifications


def test_removing_a_rendition_and_build_keeps_the_promotion_and_verification(db):
    ids = built_doc(db)
    doc, rendition, build = ids["doc"], ids["rendition"], ids["build"]
    promotion = promotion_row(
        doc,
        action="reject",
        to_rendition=rendition,
        to_build=build,
        sha256="orig",
        fingerprint="fp",
        derivation_id="der-1",
        evidence=json.dumps({"outcome": "uncertain"}),
    )
    verification = verification_row(doc, rendition_id=rendition)
    db.execute(*insert("promotions", promotion))
    db.execute(*insert("verifications", verification))
    db.commit()
    db.execute("DELETE FROM kh.index_builds WHERE id = %s", (build,))
    db.execute("UPDATE kh.documents SET active_rendition = NULL WHERE id = %s", (doc,))
    db.execute("DELETE FROM kh.chunks WHERE rendition_id = %s", (rendition,))
    db.execute("DELETE FROM kh.renditions WHERE id = %s", (rendition,))
    db.commit()
    assert db.execute(
        "SELECT to_rendition::text, to_build::text, derivation_id FROM kh.promotions WHERE id = %s",
        (promotion["id"],),
    ).fetchone() == (rendition, build, "der-1")
    assert db.execute(
        "SELECT rendition_id::text FROM kh.verifications WHERE id = %s", (verification["id"],)
    ).fetchone() == (rendition,)


def test_promotions_and_verifications_are_append_only(db):
    ids = built_doc(db)
    db.execute(*insert("promotions", promotion_row(ids["doc"])))
    db.execute(*insert("verifications", verification_row(ids["doc"])))
    db.commit()
    for table, column in (("promotions", "reason"), ("verifications", "note")):
        assert sqlstate(db, f"UPDATE kh.{table} SET {column} = 'x'") == FINISHED, table
        assert sqlstate(db, f"DELETE FROM kh.{table}") == FINISHED, table
    # they go with their document
    db.execute("DELETE FROM kh.documents WHERE id = %s", (ids["doc"],))
    for table in ("promotions", "verifications"):
        assert db.execute(f"SELECT count(*) FROM kh.{table}").fetchone() == (0,), table
    db.rollback()


def test_a_promotion_names_a_rule_or_a_person_and_a_known_action(db):
    ids = built_doc(db)
    assert sqlstate(db, *insert("promotions", promotion_row(ids["doc"], person=None))) == "23514"
    assert sqlstate(db, *insert("promotions", promotion_row(ids["doc"], action="publish"))) == "23514"
    for action in ("promote", "reject", "rollback", "override", "accept_native"):
        assert sqlstate(db, *insert("promotions", promotion_row(ids["doc"], action=action))) is None, action
