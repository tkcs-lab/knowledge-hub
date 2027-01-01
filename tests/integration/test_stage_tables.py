"""Migration 0032: recognitions, assessments, required checks and kh_app's rendition rule (plan 163, 3.3)."""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest
from psycopg import errors

from knowledge_hub.db.migrate import migrate
from tests.support.pg import FRESH_DB
from tests.support.processed import add_processed_doc
from tests.support.seed import add_policy

pytestmark = pytest.mark.integration

STAGE_TABLES = ("recognitions", "assessments", "required_checks")
VERBS = ("SELECT", "INSERT", "UPDATE", "DELETE")
ALL = set(VERBS)
# role -> table -> verbs granted; a role or table not listed has none (3.3)
MATRIX = {
    "kh_app": {"recognitions": {"SELECT"}, "assessments": {"SELECT"}},
    "kh_indexer": {"recognitions": ALL, "assessments": {"SELECT", "INSERT"}, "required_checks": {"SELECT"}},
    "kh_review": {},
    "kh_bi": {},
    "public": {},
}
CHECKS_V1 = {
    "table_text_coverage",
    "table_header",
    "table_groups",
    "table_boundary",
    "table_alignment",
    "control_state",
    "label_value",
    "text_agreement",
    "heading_scope",
    "cross_recognition",
    "derived_tables",
    "derived_headings",
    "derived_unknown_header",
    "derived_coverage",
    "derived_doubt",
}
DERIVED = {c for c in CHECKS_V1 if c.startswith("derived_")}
PROCESSED = (
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/tiff",
    "text/html",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)
NEW_FUNCTIONS = ("recognitions_frozen", "renditions_stage", "documents_first_active", "assessments_guard")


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


def sha(doc: str, db) -> str:
    return db.execute("SELECT sha256 FROM kh.renditions WHERE document_id = %s LIMIT 1", (doc,)).fetchone()[0]


def add_recognition(
    db,
    doc: str,
    original: str,
    *,
    kind: str = "native",
    fingerprint: str = "fp-1",
    attempt_no: int = 0,
    state: str = "succeeded",
    result: str | None = None,
) -> str:
    rid = uid()
    db.execute(
        "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile, state,"
        " result_id, native_sha256, finished_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, 'native-standard', 'running', NULL, NULL, NULL)",
        (rid, doc, original, fingerprint, attempt_no, kind),
    )
    if state != "running":
        db.execute(
            "UPDATE kh.recognitions SET state = %s, result_id = %s, native_sha256 = %s, finished_at = now()"
            " WHERE id = %s",
            (state, result or f"res-{rid}", f"nat-{rid}", rid),
        )
    return rid


def add_rendition(
    db,
    doc: str,
    original: str,
    recognition: str | None,
    *,
    derivation: str | None = None,
    state: str = "passed",
    **extra,
) -> str:
    rid = uid()
    row = dict(
        id=rid,
        document_id=doc,
        sha256=original,
        config_hash=f"cfg-{rid}",
        processor="docling",
        state=state,
        recognition_id=recognition,
        derivation_id=derivation or f"der-{rid}",
        artifacts=json.dumps(
            {
                "markdown": {"key": f"derived/{doc}/{rid}.md", "sha256": "m"},
                "chunks": {"key": f"derived/{doc}/{rid}.json", "sha256": f"chunks-{rid}"},
            }
        ),
        quality=json.dumps({"metrics": {"text_integrity": {}}}),
    )
    row.update(extra)
    cols = list(row)
    db.execute(
        f"INSERT INTO kh.renditions ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
        list(row.values()),
    )
    return rid


def assessment_row(db, rendition: str, **over) -> dict:
    rec, der, chunks = db.execute(
        "SELECT recognition_id, derivation_id, artifacts -> 'chunks' ->> 'sha256' FROM kh.renditions"
        " WHERE id = %s",
        (rendition,),
    ).fetchone()
    result = db.execute("SELECT result_id FROM kh.recognitions WHERE id = %s", (rec,)).fetchone()[0]
    row = dict(
        id=uid(),
        rendition_id=rendition,
        recognition_id=rec,
        result_id=result,
        derivation_id=der,
        chunks_sha256=chunks,
        quality_version=1,
        applicable=["derived_coverage"],
        outcome="clear",
        checks="[]",
    )
    row.update(over)
    return row


def insert_assessment(conn, row: dict):
    cols = list(row)
    return attempt(
        conn,
        f"INSERT INTO kh.assessments ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
        list(row.values()),
    )


def add_assessment(db, rendition: str, **over) -> str:
    row = assessment_row(db, rendition, **over)
    cols = list(row)
    db.execute(
        f"INSERT INTO kh.assessments ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
        list(row.values()),
    )
    return row["id"]


def staged_doc(db):
    """A published PDF whose active rendition has a native recognition and an assessment, plus an enhanced
    candidate and a held native replacement of the same original, each with an assessment."""
    doc, legacy = add_processed_doc(db)
    original = sha(doc, db)
    native = add_recognition(db, doc, original)
    active = add_rendition(db, doc, original, native)
    db.execute("UPDATE kh.documents SET active_rendition = %s WHERE id = %s", (active, doc))
    enhanced_rec = add_recognition(db, doc, original, kind="enhanced", fingerprint="fp-vlm")
    enhanced = add_rendition(db, doc, original, enhanced_rec)
    held_rec = add_recognition(db, doc, original, attempt_no=1)
    held = add_rendition(db, doc, original, held_rec)
    ids = {
        "doc": doc,
        "legacy": legacy,
        "native_rec": native,
        "active": active,
        "enhanced_rec": enhanced_rec,
        "enhanced": enhanced,
        "held_rec": held_rec,
        "held": held,
    }
    for name in ("active", "enhanced", "held"):
        ids[f"{name}_assessment"] = add_assessment(db, ids[name])
    db.commit()
    return ids


# --------------------------------------------------------------------------- rights


@pytest.mark.parametrize("role", sorted(MATRIX))
def test_privilege_matrix_per_role_table_and_verb(fresh_db, role):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for table in (*STAGE_TABLES, "renditions"):
            for verb in (*VERBS, "TRUNCATE", "REFERENCES", "TRIGGER"):
                got = conn.execute(
                    "SELECT has_table_privilege(%s, %s, %s)", (role, f"kh.{table}", verb)
                ).fetchone()[0]
                if table == "renditions":
                    want = {"kh_app": {"SELECT"}, "kh_indexer": ALL}.get(role, set())
                else:
                    want = MATRIX[role].get(table, set())
                assert got is (verb in want), (role, table, verb)


@pytest.mark.parametrize("role", ["kh_app", "kh_indexer", "kh_review"])
def test_each_verb_as_a_login_role(db, fresh_db, role):
    ids = staged_doc(db)
    statements = {
        "recognitions": {
            "SELECT": ("SELECT id FROM kh.recognitions", ()),
            "INSERT": (
                "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile)"
                " VALUES (%s, %s, 'x', 'fp-new', 0, 'native', 'p')",
                (uid(), ids["doc"]),
            ),
            "UPDATE": ("UPDATE kh.recognitions SET diagnostics = '{}' WHERE state = 'running'", ()),
            "DELETE": ("DELETE FROM kh.recognitions WHERE id = %s", (uid(),)),
        },
        "assessments": {
            "SELECT": ("SELECT id FROM kh.assessments", ()),
            "INSERT": None,  # a valid row, built below
            "UPDATE": ("UPDATE kh.assessments SET outcome = outcome WHERE id = %s", (uid(),)),
            "DELETE": ("DELETE FROM kh.assessments WHERE id = %s", (uid(),)),
        },
        "required_checks": {
            "SELECT": ("SELECT checks FROM kh.required_checks", ()),
            "INSERT": ("INSERT INTO kh.required_checks VALUES (9, 'x', 'y', ARRAY['z'])", ()),
            "UPDATE": ("UPDATE kh.required_checks SET checks = checks", ()),
            "DELETE": ("DELETE FROM kh.required_checks", ()),
        },
    }
    fresh = add_rendition(db, ids["doc"], sha(ids["doc"], db), ids["native_rec"])
    db.commit()
    row = assessment_row(db, fresh)
    cols = list(row)
    statements["assessments"]["INSERT"] = (
        f"INSERT INTO kh.assessments ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})",
        list(row.values()),
    )
    with role_conn(fresh_db, role) as conn:
        for table, verbs in statements.items():
            for verb, (query, params) in verbs.items():
                got = attempt(conn, query, params)
                if verb in MATRIX[role].get(table, set()):
                    assert got is not errors.InsufficientPrivilege and not isinstance(got, type), (
                        role,
                        table,
                        verb,
                        got,
                    )
                else:
                    assert got is errors.InsufficientPrivilege, (role, table, verb, got)


def test_rls_is_forced_on_each_new_table(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        rows = conn.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
            " WHERE relnamespace = 'kh'::regnamespace AND relname = ANY(%s)",
            (list(STAGE_TABLES),),
        ).fetchall()
    assert sorted(rows) == sorted((t, True, True) for t in STAGE_TABLES)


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
            for role in ("kh_app", "kh_indexer", "kh_review"):
                q = (
                    "SELECT has_function_privilege(%s, p.oid, 'EXECUTE') FROM pg_proc p"
                    " WHERE p.pronamespace = 'kh'::regnamespace AND p.proname = %s"
                )
                assert conn.execute(q, (role, fn)).fetchone()[0] is False, (fn, role)


# --------------------------------------------------------------------------- what kh_app sees


def test_candidates_beside_the_active_rendition_are_invisible_to_kh_app(db, fresh_db):
    ids = staged_doc(db)
    with role_conn(fresh_db, "kh_app") as conn:
        renditions = {str(r[0]) for r in conn.execute("SELECT id FROM kh.renditions")}
        recognitions = {str(r[0]) for r in conn.execute("SELECT id FROM kh.recognitions")}
        assessments = {str(r[0]) for r in conn.execute("SELECT id FROM kh.assessments")}
    # the legacy rendition was active once (add_processed_doc), so it stays readable
    assert renditions == {ids["active"], ids["legacy"]}
    assert recognitions == {ids["native_rec"]}
    assert assessments == {ids["active_assessment"]}
    with role_conn(fresh_db, "kh_indexer") as conn:
        assert conn.execute("SELECT count(*) FROM kh.renditions").fetchone() == (4,)
        assert conn.execute("SELECT count(*) FROM kh.recognitions").fetchone() == (3,)
        assert conn.execute("SELECT count(*) FROM kh.assessments").fetchone() == (3,)


def test_nothing_of_an_unreadable_document_is_visible(db, fresh_db):
    staged_doc(db)
    with role_conn(fresh_db, "kh_app", "hr") as conn:
        for table in ("renditions", *STAGE_TABLES[:2]):
            assert conn.execute(f"SELECT count(*) FROM kh.{table}").fetchone() == (0,), table


def test_a_promoted_candidate_becomes_visible_and_the_old_one_stays(db, fresh_db):
    ids = staged_doc(db)
    db.execute("UPDATE kh.documents SET active_rendition = %s WHERE id = %s", (ids["enhanced"], ids["doc"]))
    db.commit()
    with role_conn(fresh_db, "kh_app") as conn:
        renditions = {str(r[0]) for r in conn.execute("SELECT id FROM kh.renditions")}
        recognitions = {str(r[0]) for r in conn.execute("SELECT id FROM kh.recognitions")}
        assessments = {str(r[0]) for r in conn.execute("SELECT id FROM kh.assessments")}
    assert renditions == {ids["active"], ids["legacy"], ids["enhanced"]}
    assert recognitions == {ids["enhanced_rec"]}
    assert assessments == {ids["enhanced_assessment"]}


def test_old_renditions_read_as_before(db, fresh_db):
    doc, legacy = add_processed_doc(db)
    db.commit()
    row = db.execute(
        "SELECT recognition_id, origin, first_active_at IS NOT NULL FROM kh.renditions WHERE id = %s",
        (legacy,),
    ).fetchone()
    assert row == (None, "native", True)
    with role_conn(fresh_db, "kh_app") as conn:
        got = conn.execute(
            "SELECT id, state, artifacts -> 'markdown' ->> 'key' FROM kh.renditions"
        ).fetchall()
    assert [(str(i), s, k is not None) for i, s, k in got] == [(legacy, "passed", True)]


# --------------------------------------------------------------------------- triggers


def test_two_attempts_with_one_fingerprint_live_side_by_side(db):
    doc, _ = add_processed_doc(db)
    original = sha(doc, db)
    first = add_recognition(db, doc, original, result="res-a")
    second = add_recognition(db, doc, original, attempt_no=1, result="res-b")
    one = add_rendition(db, doc, original, first)
    two = add_rendition(db, doc, original, second)
    add_assessment(db, one)
    add_assessment(db, two)
    rows = db.execute(
        "SELECT r.attempt, r.result_id, n.id FROM kh.recognitions r"
        " JOIN kh.renditions n ON n.recognition_id = r.id"
        " WHERE r.document_id = %s ORDER BY r.attempt",
        (doc,),
    ).fetchall()
    assert rows == [(0, "res-a", uuid.UUID(one)), (1, "res-b", uuid.UUID(two))]
    assert (
        attempt(
            db,
            "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind,"
            " profile) VALUES (%s, %s, %s, 'fp-1', 1, 'native', 'p')",
            (uid(), doc, original),
        )
        is errors.UniqueViolation
    )


def test_only_one_running_attempt_per_fingerprint(db):
    doc, _ = add_processed_doc(db)
    original = sha(doc, db)
    add_recognition(db, doc, original, state="running")
    q = (
        "INSERT INTO kh.recognitions (id, document_id, sha256, fingerprint, attempt, kind, profile)"
        " VALUES (%s, %s, %s, %s, 1, 'native', 'p')"
    )
    assert attempt(db, q, (uid(), doc, original, "fp-1")) is errors.UniqueViolation
    assert attempt(db, q, (uid(), doc, original, "fp-2")) == 1


def test_a_finished_recognition_cannot_change(db):
    doc, _ = add_processed_doc(db)
    original = sha(doc, db)
    running = add_recognition(db, doc, original, state="running")
    assert attempt(db, "UPDATE kh.recognitions SET pages = '[1]' WHERE id = %s", (running,)) == 1
    for state in ("succeeded", "partial", "failed", "abandoned"):
        rid = add_recognition(db, doc, original, fingerprint=f"fp-{state}", state=state)
        for change in ("state = 'running'", "artifacts = '{}'", "result_id = 'other'"):
            got = sqlstate(db, f"UPDATE kh.recognitions SET {change} WHERE id = %s", (rid,))
            assert got == "P0K14", (state, change)


def test_origin_comes_from_the_recognition(db):
    doc, _ = add_processed_doc(db)
    original = sha(doc, db)
    enhanced = add_recognition(db, doc, original, kind="enhanced")
    native = add_recognition(db, doc, original, fingerprint="fp-2")
    legacy = add_recognition(db, doc, original, kind="legacy", fingerprint="fp-3")
    no_origin = add_rendition(db, doc, original, enhanced)
    claimed_native = add_rendition(db, doc, original, enhanced, origin="native")
    claimed_enhanced = add_rendition(db, doc, original, native, origin="enhanced")
    from_legacy = add_rendition(db, doc, original, legacy)
    without = add_rendition(db, doc, original, None, origin="enhanced")
    got = dict(
        db.execute("SELECT id::text, origin FROM kh.renditions WHERE document_id = %s", (doc,)).fetchall()
    )
    assert got[no_origin] == "enhanced" and got[claimed_native] == "enhanced"
    assert got[claimed_enhanced] == "native" and got[from_legacy] == "native" and got[without] == "native"
    assert attempt(db, "UPDATE kh.renditions SET origin = 'native' WHERE id = %s", (no_origin,)) == 1
    assert db.execute("SELECT origin FROM kh.renditions WHERE id = %s", (no_origin,)).fetchone() == (
        "enhanced",
    )


def test_a_rendition_names_a_recognition_of_its_own_document_and_original(db):
    doc, _ = add_processed_doc(db)
    other, _ = add_processed_doc(db)
    rec = add_recognition(db, doc, sha(doc, db))
    with pytest.raises(errors.CheckViolation):
        with db.transaction():
            add_rendition(db, other, sha(other, db), rec)
    with pytest.raises(errors.CheckViolation):
        with db.transaction():
            add_rendition(db, doc, "another-original", rec)


def test_first_active_at_is_set_once_by_the_trigger(db, fresh_db):
    doc, legacy = add_processed_doc(db)
    original = sha(doc, db)
    rec = add_recognition(db, doc, original)
    new = add_rendition(db, doc, original, rec, first_active_at="2020-01-01T00:00:00Z")
    assert db.execute("SELECT first_active_at FROM kh.renditions WHERE id = %s", (new,)).fetchone() == (None,)
    db.execute("UPDATE kh.renditions SET first_active_at = now() WHERE id = %s", (new,))
    assert db.execute("SELECT first_active_at FROM kh.renditions WHERE id = %s", (new,)).fetchone() == (None,)
    db.commit()
    with role_conn(fresh_db, "kh_indexer") as conn:  # the worker cannot make a candidate visible either
        conn.execute("UPDATE kh.renditions SET first_active_at = now() WHERE id = %s", (new,))
        conn.commit()
    assert db.execute("SELECT first_active_at FROM kh.renditions WHERE id = %s", (new,)).fetchone() == (None,)
    db.execute("UPDATE kh.documents SET active_rendition = %s WHERE id = %s", (new, doc))
    first = db.execute("SELECT first_active_at FROM kh.renditions WHERE id = %s", (new,)).fetchone()[0]
    assert first is not None
    db.commit()
    db.execute("UPDATE kh.documents SET active_rendition = %s WHERE id = %s", (legacy, doc))
    db.execute("UPDATE kh.documents SET active_rendition = %s WHERE id = %s", (new, doc))
    assert db.execute("SELECT first_active_at FROM kh.renditions WHERE id = %s", (new,)).fetchone() == (
        first,
    )


def test_an_assessment_must_name_its_rendition(db):
    ids = staged_doc(db)
    good = assessment_row(db, ids["held"], compared_result_id="x")
    assert insert_assessment(db, good) == 1
    foreign = db.execute(
        "SELECT derivation_id FROM kh.renditions WHERE id = %s", (ids["active"],)
    ).fetchone()[0]
    for over in (
        {"derivation_id": foreign},
        {"derivation_id": "made-up"},
        {"result_id": "res-other"},
        {"chunks_sha256": "chunks-other"},
        {"recognition_id": ids["native_rec"]},
    ):
        assert insert_assessment(db, assessment_row(db, ids["held"], **over)) is errors.CheckViolation, over
    legacy = assessment_row(db, ids["active"], rendition_id=ids["legacy"])
    assert insert_assessment(db, legacy) is errors.CheckViolation


def test_assessments_are_unique_per_rendition_version_and_compared_result(db):
    ids = staged_doc(db)
    assert insert_assessment(db, assessment_row(db, ids["active"])) is errors.UniqueViolation
    assert insert_assessment(db, assessment_row(db, ids["active"], quality_version=2)) == 1
    assert insert_assessment(db, assessment_row(db, ids["active"], compared_result_id="n")) == 1


def test_an_assessment_cannot_change_and_goes_only_with_its_rendition(db):
    ids = staged_doc(db)
    assessment = ids["held_assessment"]
    assert (
        sqlstate(db, "UPDATE kh.assessments SET outcome = 'failed' WHERE id = %s", (assessment,)) == "P0K14"
    )
    assert sqlstate(db, "DELETE FROM kh.assessments WHERE id = %s", (assessment,)) == "P0K14"
    db.execute("DELETE FROM kh.renditions WHERE id = %s", (ids["held"],))
    assert db.execute("SELECT count(*) FROM kh.assessments WHERE id = %s", (assessment,)).fetchone() == (0,)
    db.execute("DELETE FROM kh.documents WHERE id = %s", (ids["doc"],))
    for table in ("renditions", "recognitions"):
        assert db.execute(
            f"SELECT count(*) FROM kh.{table} WHERE document_id = %s", (ids["doc"],)
        ).fetchone() == (0,)
    assert db.execute("SELECT count(*) FROM kh.assessments").fetchone() == (0,)


def test_a_recognition_with_renditions_is_not_deleted_first(db):
    ids = staged_doc(db)
    assert (
        attempt(db, "DELETE FROM kh.recognitions WHERE id = %s", (ids["held_rec"],))
        is errors.ForeignKeyViolation
    )
    db.execute("DELETE FROM kh.renditions WHERE id = %s", (ids["held"],))
    assert attempt(db, "DELETE FROM kh.recognitions WHERE id = %s", (ids["held_rec"],)) == 1


# --------------------------------------------------------------------------- required checks and policies


def test_required_checks_of_quality_version_1(db):
    rows = db.execute(
        "SELECT content_type, pipeline, checks FROM kh.required_checks WHERE quality_version = 1"
    ).fetchall()
    assert {ct for ct, _, _ in rows} == set(PROCESSED)
    # quality version 2 (migration 0043) is added beside version 1, which stays as written
    versions = db.execute("SELECT DISTINCT quality_version FROM kh.required_checks ORDER BY 1").fetchall()
    assert versions == [(1,), (2,)]
    assert db.execute(
        "SELECT count(*) FROM kh.required_checks WHERE quality_version = 1 AND not_applicable <> '{}'"
    ).fetchone()[0] == 0
    for ct, pipeline, checks in rows:
        assert len(checks) == len(set(checks)) and set(checks) <= CHECKS_V1, (ct, pipeline)
        assert DERIVED <= set(checks), (ct, pipeline)
        assert ("cross_recognition" in checks) is (pipeline == "vlm"), (ct, pipeline)
    by = {(ct, p): set(c) for ct, p, c in rows}
    assert by[("application/pdf", "vlm")] == CHECKS_V1
    assert by[("application/pdf", "standard")] == CHECKS_V1 - {"cross_recognition"}
    for picture in ("image/png", "image/jpeg", "image/tiff"):
        assert by[(picture, "standard")] == by[("image/png", "standard")]
        assert "control_state" in by[(picture, "standard")]
        assert "text_agreement" not in by[(picture, "standard")]
    for ct in PROCESSED[4:]:
        assert set(p for c, p in by if c == ct) == {"simple"}, ct


def test_policies_get_the_processing_defaults(db):
    row = db.execute(
        "SELECT processing, enhancement, enhancement_profile, provisional, verification, override_approvers,"
        " promotion, auto_requires FROM kh.policies WHERE name = 'wf-all'"
    ).fetchone()
    assert row == (None, "off", None, "hold", "none", None, "review", [])
    for column, value in (
        ("enhancement", "always"),
        ("provisional", "maybe"),
        ("verification", "some"),
        ("promotion", "manual"),
    ):
        assert (
            attempt(db, f"UPDATE kh.policies SET {column} = %s WHERE name = 'wf-all'", (value,))
            is errors.CheckViolation
        ), column


# --------------------------------------------------------------------------- the upgrade


UPGRADE_DB = "kh_upgrade_0032"


def _rev(conn, doc: str, number: int, original: str, state: str) -> str:
    rid = uid()
    conn.execute(
        "INSERT INTO kh.document_revisions (id, document_id, number, blob_key, sha256, size, content_type,"
        " title, labels, supersedes, derived_from, authority, policy, digest, state, published_authority,"
        " decided_at) VALUES (%s, %s, %s, 'docs/x', %s, 1, 'application/pdf', 't', '{}', '{}', '{}',"
        " 'authoritative', 'wf-all', %s, %s, 'authoritative', now())",
        (rid, doc, number, original, rid, state),
    )
    return rid


def _old_rendition(conn, doc: str, original: str, state: str, finished: str, markdown: bool = True) -> str:
    rid = uid()
    art = {"markdown": {"key": f"derived/{doc}/{rid}.md", "sha256": "m"}} if markdown else {}
    conn.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, artifacts,"
        " finished_at) VALUES (%s, %s, %s, %s, 'docling', %s, %s::jsonb, %s::timestamptz)",
        (rid, doc, original, rid, state, json.dumps(art), finished),
    )
    return rid


def test_the_upgrade_fills_first_active_at_for_old_rows(migrated_db):
    with psycopg.connect(migrated_db.admin_dsn(), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {UPGRADE_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {UPGRADE_DB} OWNER kh_migrator")
    with psycopg.connect(migrated_db.admin_dsn(UPGRADE_DB), autocommit=True) as conn:
        conn.execute("CREATE EXTENSION vector")
    dsn = migrated_db.dsn("kh_migrator", UPGRADE_DB)
    migrate(dsn, stop_after="0031_admin_purge.sql")
    with psycopg.connect(migrated_db.admin_dsn(UPGRADE_DB)) as conn:
        conn.execute("INSERT INTO kh.groups (name) VALUES ('all')")
        add_policy(conn, "wf-all", "all")
        doc = uid()
        conn.execute(
            "INSERT INTO kh.documents (id, doc_key, audience, title, authority, source, source_ref,"
            " policy, state) VALUES (%s, %s, 'all', 't', 'authoritative', 'drive', %s, 'wf-all',"
            " 'published')",
            (doc, doc, doc),
        )
        _rev(conn, doc, 1, "orig-x", "retired")  # neither active nor superseded: newest usable is shown
        _rev(conn, doc, 2, "orig-y", "retired")  # has a superseded one
        published = _rev(conn, doc, 3, "orig-z", "published")
        x_old = _old_rendition(conn, doc, "orig-x", "passed", "2026-01-01")
        x_new = _old_rendition(conn, doc, "orig-x", "degraded", "2026-02-01")
        x_failed = _old_rendition(conn, doc, "orig-x", "failed", "2026-03-01", markdown=False)
        y_superseded = _old_rendition(conn, doc, "orig-y", "superseded", "2026-04-01")
        y_never = _old_rendition(conn, doc, "orig-y", "passed", "2026-05-01")
        z_active = _old_rendition(conn, doc, "orig-z", "passed", "2026-06-01")
        z_held = _old_rendition(conn, doc, "orig-z", "passed", "2026-07-01")
        conn.execute(
            "UPDATE kh.documents SET published_revision = %s, active_rendition = %s WHERE id = %s",
            (published, z_active, doc),
        )
        conn.commit()
    assert migrate(dsn, stop_after="0032_processing_stages.sql") == ["0032_processing_stages.sql"]
    with psycopg.connect(migrated_db.admin_dsn(UPGRADE_DB)) as conn:
        marked = {
            str(r[0]) for r in conn.execute("SELECT id FROM kh.renditions WHERE first_active_at IS NOT NULL")
        }
        origins = {r[0] for r in conn.execute("SELECT origin FROM kh.renditions")}
    assert marked == {x_new, y_superseded, z_active}
    assert {x_old, x_failed, y_never, z_held}.isdisjoint(marked)
    assert origins == {"native"}
    with psycopg.connect(migrated_db.dsn("kh_app", UPGRADE_DB)) as conn:
        conn.execute("SELECT set_config('kh.audiences', 'all', false)")
        seen = {str(r[0]) for r in conn.execute("SELECT id FROM kh.renditions")}
    assert seen == marked
