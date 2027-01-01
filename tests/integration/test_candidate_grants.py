"""Migration 0041: grants for the evaluation of a candidate (plan 163, 3.3 and 3.9).

Every case runs for both kinds of candidate: the rendition of an enhancement and a held native
replacement. A staged row is read by kh_app only for the person of an unexpired grant of a ready build,
while the document is published in that group and the caller's groups read it."""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest
from psycopg import errors

from tests.integration.test_build_tables import add_build, insert, promotion_row
from tests.integration.test_stage_lifecycle import admin_purge, admin_withdraw, move
from tests.integration.test_stage_tables import add_assessment, add_recognition, add_rendition
from tests.support.pg import FRESH_DB
from tests.support.processed import add_processed_doc, add_ready_build
from tests.support.seed import add_policy

pytestmark = pytest.mark.integration

GRANTEE = "pat@example.test"
MEMBER = "sam@example.test"
APPROVER = "ann@example.test"
ADMIN = "admin:root@example.test"
SECRET = "candidate zebra secret"
KINDS = ("enhanced", "native")
PUT = "SELECT kh.candidate_grant_put(%s, %s, %s, %s)"
REVOKE = "SELECT kh.candidate_grant_revoke(%s, %s, %s)"
FINDING = {"check": "table_header", "version": 1, "outcome": "finding", "reason": "no_header",
           "locators": [{"page": 1}]}


def uid() -> str:
    return str(uuid.uuid4())


@pytest.fixture
def admin(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        for name in ("all", "hr", "loc"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        conn.execute("UPDATE kh.groups SET local_only = true WHERE name = 'loc'")
        add_policy(conn, "wf-all", "all")
        add_policy(conn, "wf-hr", "hr")
        add_policy(conn, "wf-loc", "loc")
        conn.execute("INSERT INTO kh.approvers (audience, email) VALUES ('all', %s)", (APPROVER,))
        yield conn


def candidate(admin, kind: str, audience: str = "all") -> dict:
    """A published document with its active native text and a candidate of ``kind`` beside it: a passed
    rendition of the same original with an assessment that has a finding and a ready build of one staged
    row."""
    doc, active = add_processed_doc(admin, audience=audience)
    original = admin.execute("SELECT sha256 FROM kh.renditions WHERE id = %s", (active,)).fetchone()[0]
    rec = add_recognition(admin, doc, original, kind=kind, fingerprint=f"fp-{kind}")
    rendition = add_rendition(admin, doc, original, rec)
    assert admin.execute("SELECT origin FROM kh.renditions WHERE id = %s", (rendition,)).fetchone()[0] == kind
    assessment = add_assessment(admin, rendition, outcome="uncertain", checks=json.dumps([FINDING]))
    build = add_ready_build(admin, doc, rendition, texts=(SECRET,))
    return {"doc": doc, "active": active, "rendition": rendition, "assessment": assessment, "build": build}


def migrator(cluster, sub: str = ADMIN) -> psycopg.Connection:
    conn = psycopg.connect(cluster.dsn("kh_migrator", FRESH_DB), autocommit=True)
    conn.execute("SELECT set_config('kh.sub', %s, false), set_config('kh.principal_type', 'admin', false)",
                 (sub,))
    return conn


def grant(cluster, build: str, email: str = GRANTEE, hours: int = 24) -> dict:
    with migrator(cluster) as conn:
        return conn.execute(PUT, (build, email, hours, ADMIN)).fetchone()[0]


def reader(cluster, sub: str = f"u:{GRANTEE}", audiences: str = "all", ptype: str = "claude_client",
           role: str = "kh_app", zone: str = "cloud") -> psycopg.Connection:
    conn = psycopg.connect(cluster.dsn(role, FRESH_DB), autocommit=True)
    conn.execute(
        "SELECT set_config('kh.audiences', %s, false), set_config('kh.zone', %s, false),"
        " set_config('kh.principal_type', %s, false), set_config('kh.sub', %s, false),"
        " set_config('kh.policy', '', false)",
        (audiences, zone, ptype, sub),
    )
    return conn


def sees(cluster, c: dict, **kw) -> dict:
    """What the caller reaches of the candidate: its staged texts (all rows of the table, and those of the
    build), the visibility answer, the findings and the number of audited evaluations."""
    with reader(cluster, **kw) as conn:
        return {
            "rows": [r[0] for r in conn.execute("SELECT text FROM kh.staged_chunks ORDER BY text")],
            "of_build": conn.execute("SELECT count(*) FROM kh.staged_chunks WHERE build_id = %s",
                                     (c["build"],)).fetchone()[0],
            "visible": conn.execute("SELECT kh.staged_visible(%s)", (c["build"],)).fetchone()[0],
            "findings": conn.execute("SELECT kh.candidate_findings(%s)", (c["rendition"],)).fetchone()[0],
            "evaluated": conn.execute("SELECT kh.candidate_evaluated(%s, 'test')",
                                      ([c["build"]],)).fetchone()[0],
        }


NOTHING = {"rows": [], "of_build": 0, "visible": False, "findings": None, "evaluated": 0}


def evaluated_events(admin, build: str) -> list[tuple]:
    return admin.execute(
        "SELECT actor_sub, policy, detail ->> 'surface' FROM kh.audit_events"
        " WHERE action = 'candidate_evaluated' AND target = %s ORDER BY id", (f"build:{build}",)).fetchall()


# --------------------------------------------------------------------------- the grantee


@pytest.mark.parametrize("kind", KINDS)
def test_the_grantee_reads_the_candidate_and_is_audited(admin, fresh_db, kind):
    c = candidate(admin, kind)
    got = grant(fresh_db, c["build"])
    assert (got["ok"], got["code"], got["email"]) == (True, "granted", GRANTEE)
    seen = sees(fresh_db, c)
    assert (seen["rows"], seen["of_build"], seen["visible"], seen["evaluated"]) == ([SECRET], 1, True, 1)
    f = seen["findings"]
    assert (f["rendition"], f["origin"], f["assessment"], f["outcome"]) == (
        c["rendition"], kind, c["assessment"], "uncertain")
    assert f["checks"] == [FINDING] and len(f["open_findings"]) == 1
    assert evaluated_events(admin, c["build"]) == [(f"u:{GRANTEE}", "wf-all", "test")]
    # the grant is audited with the person who gave it
    detail = admin.execute("SELECT actor_sub, detail FROM kh.audit_events WHERE action = 'candidate_grant'"
                           " AND target = %s", (f"build:{c['build']}",)).fetchone()
    assert detail[0] == ADMIN
    assert (detail[1]["email"], detail[1]["hours"], detail[1]["origin"], detail[1]["by"]) == (
        GRANTEE, 24, kind, ADMIN)


@pytest.mark.parametrize("kind", KINDS)
def test_the_grant_is_matched_case_insensitively_by_its_stored_lower_case(admin, fresh_db, kind):
    c = candidate(admin, kind)
    assert grant(fresh_db, c["build"], email="  Pat@Example.TEST ")["email"] == GRANTEE
    assert sees(fresh_db, c)["of_build"] == 1


@pytest.mark.parametrize("kind", KINDS)
def test_the_grantee_outside_the_group_sees_nothing(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    assert sees(fresh_db, c, audiences="hr") == NOTHING
    assert sees(fresh_db, c, audiences="") == NOTHING
    assert evaluated_events(admin, c["build"]) == []


# --------------------------------------------------------------------------- everyone else


@pytest.mark.parametrize("kind", KINDS)
def test_another_member_of_the_group_sees_nothing(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    assert sees(fresh_db, c, sub=f"u:{MEMBER}") == NOTHING
    # a sub that only starts with the grantee's address is another person
    assert sees(fresh_db, c, sub=f"u:{GRANTEE}.evil") == NOTHING
    assert sees(fresh_db, c, sub="u:") == NOTHING
    assert evaluated_events(admin, c["build"]) == []


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("sub", ["key:feed-1", f"key:{GRANTEE}", GRANTEE, f"n8n-token:{GRANTEE}",
                                 f"u:{GRANTEE}"])
def test_a_hub_key_never_matches_a_grant(admin, fresh_db, kind, sub):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    assert sees(fresh_db, c, sub=sub, ptype="n8n_workflow") == NOTHING


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("sub", [ADMIN, f"admin:{GRANTEE}", f"u:{GRANTEE}"])
def test_an_administrator_identity_never_matches_a_grant(admin, fresh_db, kind, sub):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    assert sees(fresh_db, c, sub=sub, ptype="admin") == NOTHING


@pytest.mark.parametrize("kind", KINDS)
def test_no_caller_setting_sees_nothing(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    with psycopg.connect(fresh_db.dsn("kh_app", FRESH_DB), autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 0
        assert conn.execute("SELECT kh.staged_visible(%s)", (c["build"],)).fetchone()[0] is False


@pytest.mark.parametrize("kind", KINDS)
def test_other_roles_read_no_staged_row_and_call_no_reader_function(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    with reader(fresh_db, role="kh_review") as conn:
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("SELECT count(*) FROM kh.staged_chunks")
    # kh_bi cannot log in; it holds no right on the table (test_build_tables.py)
    for role in ("kh_review", "kh_indexer"):
        with reader(fresh_db, role=role) as conn:
            for sql, args in (("SELECT kh.staged_visible(%s)", (c["build"],)),
                              ("SELECT kh.candidate_evaluated(%s, 'x')", ([c["build"]],))):
                with pytest.raises(errors.InsufficientPrivilege):
                    conn.execute(sql, args)


@pytest.mark.parametrize("kind", KINDS)
def test_only_the_migrator_grants_and_revokes(admin, fresh_db, kind):
    c = candidate(admin, kind)
    for role in ("kh_app", "kh_indexer", "kh_review"):
        with reader(fresh_db, role=role) as conn:
            for sql, args in ((PUT, (c["build"], GRANTEE, 24, "me")), (REVOKE, (c["build"], GRANTEE, "me"))):
                with pytest.raises(errors.InsufficientPrivilege):
                    conn.execute(sql, args)
    assert admin.execute("SELECT count(*) FROM kh.candidate_grants").fetchone()[0] == 0


# --------------------------------------------------------------------------- time, revocation, findings


@pytest.mark.parametrize("kind", KINDS)
def test_an_expired_grant_sees_nothing(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    admin.execute("UPDATE kh.candidate_grants SET expires_at = now() - interval '1 second'")
    assert sees(fresh_db, c) == NOTHING
    # putting the grant again renews it
    assert grant(fresh_db, c["build"], hours=1)["ok"] is True
    assert admin.execute("SELECT count(*), bool_and(expires_at > now() + interval '59 minutes'"
                         " AND expires_at <= now() + interval '1 hour') FROM kh.candidate_grants"
                         ).fetchone() == (1, True)
    assert sees(fresh_db, c)["of_build"] == 1


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("hours", [None, 0, -1, 169, 10_000])
def test_a_grant_lasts_at_most_168_hours(admin, fresh_db, kind, hours):
    c = candidate(admin, kind)
    with migrator(fresh_db) as conn:
        with pytest.raises(psycopg.Error) as exc:
            conn.execute(PUT, (c["build"], GRANTEE, hours, ADMIN))
        assert exc.value.sqlstate == "22023"
        got = conn.execute(PUT, (c["build"], GRANTEE, 168, ADMIN)).fetchone()[0]
    assert got["ok"] is True
    assert admin.execute("SELECT expires_at <= now() + interval '168 hours' FROM kh.candidate_grants"
                         ).fetchone()[0] is True


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("email", "by"), [("", ADMIN), ("pat", ADMIN), ("a@b@c", ADMIN), ("a b@c", ADMIN),
                                            (None, ADMIN), (GRANTEE, ""), (GRANTEE, None)])
def test_a_grant_names_one_person_and_who_gave_it(admin, fresh_db, kind, email, by):
    c = candidate(admin, kind)
    with migrator(fresh_db) as conn:
        with pytest.raises(psycopg.Error) as exc:
            conn.execute(PUT, (c["build"], email, 24, by))
    assert exc.value.sqlstate == "22023"


@pytest.mark.parametrize("kind", KINDS)
def test_a_revoked_grant_sees_nothing_and_is_audited(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    with migrator(fresh_db) as conn:
        got = conn.execute(REVOKE, (c["build"], "PAT@example.test", ADMIN)).fetchone()[0]
        assert got["code"] == "revoked"
        assert conn.execute(REVOKE, (c["build"], GRANTEE, ADMIN)).fetchone()[0]["code"] == "not_found"
    assert sees(fresh_db, c) == NOTHING
    assert admin.execute("SELECT actor_sub, detail ->> 'email' FROM kh.audit_events"
                         " WHERE action = 'candidate_grant_revoke'").fetchall() == [(ADMIN, GRANTEE)]


@pytest.mark.parametrize("kind", KINDS)
def test_a_grant_is_of_its_build_only(admin, fresh_db, kind):
    c = candidate(admin, kind)
    other = candidate(admin, kind)
    grant(fresh_db, c["build"])
    assert sees(fresh_db, c)["rows"] == [SECRET]           # one row: the other build stays hidden
    assert sees(fresh_db, other) == {**NOTHING, "rows": [SECRET]}


@pytest.mark.parametrize("kind", KINDS)
def test_an_approver_reads_the_findings_without_a_grant(admin, fresh_db, kind):
    c = candidate(admin, kind)
    with reader(fresh_db, sub=f"u:{APPROVER}", role="kh_review", ptype="reviewer") as conn:
        f = conn.execute("SELECT kh.candidate_findings(%s)", (c["rendition"],)).fetchone()[0]
    assert (f["assessment"], f["origin"], f["checks"]) == (c["assessment"], kind, [FINDING])
    # another person as reviewer, and the approver through kh_app without a grant, get nothing
    with reader(fresh_db, sub=f"u:{MEMBER}", role="kh_review", ptype="reviewer") as conn:
        assert conn.execute("SELECT kh.candidate_findings(%s)", (c["rendition"],)).fetchone()[0] is None
    assert sees(fresh_db, c, sub=f"u:{APPROVER}") == NOTHING
    assert sees(fresh_db, c, sub=f"u:{APPROVER}", ptype="reviewer") == NOTHING


@pytest.mark.parametrize("kind", KINDS)
def test_an_unknown_rendition_and_a_hidden_one_answer_alike(admin, fresh_db, kind):
    c = candidate(admin, kind)
    with reader(fresh_db) as conn:
        assert conn.execute("SELECT kh.candidate_findings(%s)", (uid(),)).fetchone()[0] is None
        assert conn.execute("SELECT kh.candidate_findings(%s)", (c["rendition"],)).fetchone()[0] is None
        assert conn.execute("SELECT kh.staged_visible(%s)", (uid(),)).fetchone()[0] is False


# --------------------------------------------------------------------------- what may be granted


@pytest.mark.parametrize("kind", KINDS)
def test_only_a_ready_build_of_a_candidate_is_granted(admin, fresh_db, kind):
    c = candidate(admin, kind)
    with migrator(fresh_db) as conn:
        assert conn.execute(PUT, (uid(), GRANTEE, 24, ADMIN)).fetchone()[0]["code"] == "not_found"
        building = add_build(admin, c["doc"], c["rendition"], fingerprint="ix-open")
        assert conn.execute(PUT, (building, GRANTEE, 24, ADMIN)).fetchone()[0]["code"] == "build_not_ready"
        # the active text is no candidate: its index is already in kh.chunks
        active = add_ready_build(admin, c["doc"], c["active"], texts=("x",))
        assert conn.execute(PUT, (active, GRANTEE, 24, ADMIN)).fetchone()[0]["code"] == "not_candidate"
        admin.execute("UPDATE kh.renditions SET state = 'failed' WHERE id = %s", (c["rendition"],))
        assert conn.execute(PUT, (c["build"], GRANTEE, 24, ADMIN)).fetchone()[0]["code"] == "not_candidate"
    assert admin.execute("SELECT count(*) FROM kh.candidate_grants").fetchone()[0] == 0


@pytest.mark.parametrize("kind", KINDS)
def test_a_build_of_another_group_is_neither_granted_nor_visible(admin, fresh_db, kind):
    c = candidate(admin, kind)
    stray = add_ready_build(admin, c["doc"], c["rendition"], texts=("stray",), audience="hr")
    assert grant(fresh_db, stray)["code"] == "build_group_changed"
    # even a grant written past the definer does not show it
    admin.execute("INSERT INTO kh.candidate_grants (build_id, email, granted_by, expires_at)"
                  " VALUES (%s, %s, 'x', now() + interval '1 hour')", (stray, GRANTEE))
    with reader(fresh_db, audiences="all,hr") as conn:
        assert conn.execute("SELECT count(*) FROM kh.staged_chunks").fetchone()[0] == 0


@pytest.mark.parametrize("kind", KINDS)
def test_a_build_that_became_active_is_no_longer_read_through_the_grant(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    admin.execute("UPDATE kh.documents SET active_rendition = %s WHERE id = %s", (c["rendition"], c["doc"]))
    assert sees(fresh_db, c)["of_build"] == 0


@pytest.mark.parametrize("kind", KINDS)
def test_a_new_published_original_ends_the_evaluation_of_the_old_one(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    old = admin.execute("SELECT published_revision FROM kh.documents WHERE id = %s", (c["doc"],)
                        ).fetchone()[0]
    admin.execute("UPDATE kh.document_revisions SET state = 'retired' WHERE id = %s", (old,))
    new = admin.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, sha256, size, content_type, title,"
        " labels, supersedes, derived_from, authority, policy, digest, state, published_authority)"
        " SELECT document_id, 2, blob_key || '-2', 'new-original', size, content_type, title, labels,"
        " supersedes, derived_from, authority, policy, 'new-digest', 'published', published_authority"
        " FROM kh.document_revisions WHERE id = %s RETURNING id", (old,)).fetchone()[0]
    admin.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (new, c["doc"]))
    assert sees(fresh_db, c) == NOTHING
    assert grant(fresh_db, c["build"])["code"] == "not_candidate"


@pytest.mark.parametrize("kind", KINDS)
def test_a_rejected_candidate_is_no_longer_evaluated(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    admin.execute(*insert("promotions", promotion_row(c["doc"], to_rendition=c["rendition"])))
    assert sees(fresh_db, c) == NOTHING
    assert grant(fresh_db, c["build"])["code"] == "not_candidate"


@pytest.mark.parametrize("kind", KINDS)
def test_a_local_only_group_is_read_only_in_the_local_zone(admin, fresh_db, kind):
    c = candidate(admin, kind, audience="loc")
    grant(fresh_db, c["build"])
    assert sees(fresh_db, c, audiences="loc", zone="cloud") == NOTHING
    seen = sees(fresh_db, c, audiences="loc", zone="local")
    assert (seen["rows"], seen["visible"]) == ([SECRET], True)
    assert seen["findings"]["assessment"] == c["assessment"]
    for zone, found in (("cloud", False), ("local", True)):
        with reader(fresh_db, sub=f"u:{APPROVER}", role="kh_review", ptype="reviewer", audiences="loc",
                    zone=zone) as conn:
            admin.execute("INSERT INTO kh.approvers (audience, email) VALUES ('loc', %s)"
                          " ON CONFLICT DO NOTHING", (APPROVER,))
            got = conn.execute("SELECT kh.candidate_findings(%s)", (c["rendition"],)).fetchone()[0]
            assert (got is not None) is found, zone


# --------------------------------------------------------------------------- move, withdrawal, purge


@pytest.mark.parametrize("kind", KINDS)
def test_a_move_ends_the_evaluation(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    move(fresh_db, c["doc"], "hr")
    assert sees(fresh_db, c, audiences="all,hr") == NOTHING
    assert admin.execute("SELECT count(*) FROM kh.candidate_grants").fetchone()[0] == 0


@pytest.mark.parametrize("kind", KINDS)
def test_a_withdrawal_ends_the_evaluation(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    assert admin_withdraw(fresh_db, c["doc"]) == 1
    assert sees(fresh_db, c) == NOTHING
    assert admin.execute("SELECT count(*) FROM kh.candidate_grants").fetchone()[0] == 0
    with reader(fresh_db, sub=f"u:{APPROVER}", role="kh_review", ptype="reviewer") as conn:
        assert conn.execute("SELECT kh.candidate_findings(%s)", (c["rendition"],)).fetchone()[0] is None


@pytest.mark.parametrize("kind", KINDS)
def test_a_document_that_is_no_longer_published_hides_its_candidate(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    admin.execute("UPDATE kh.documents SET state = 'withdrawn' WHERE id = %s", (c["doc"],))
    assert sees(fresh_db, c) == NOTHING


@pytest.mark.parametrize("kind", KINDS)
def test_a_purge_removes_the_grant(admin, fresh_db, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    admin_withdraw(fresh_db, c["doc"])
    assert admin_purge(fresh_db, c["doc"]) == 1
    assert admin.execute("SELECT count(*) FROM kh.candidate_grants").fetchone()[0] == 0
    assert sees(fresh_db, c) == NOTHING


# --------------------------------------------------------------------------- definitions


NEW = ("candidate_grant_put", "candidate_grant_revoke", "staged_visible", "candidate_findings",
       "candidate_evaluated")
EXECUTE = {
    "candidate_grant_put": {"kh_migrator"},
    "candidate_grant_revoke": {"kh_migrator"},
    "staged_visible": {"kh_app"},
    "candidate_findings": {"kh_app", "kh_review"},
    "candidate_evaluated": {"kh_app"},
}


def test_the_functions_are_definers_with_a_pinned_path_and_no_public_right(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for fn in NEW:
            row = conn.execute(
                "SELECT pg_get_userbyid(p.proowner), p.prosecdef, p.proconfig, p.oid FROM pg_proc p"
                " WHERE p.pronamespace = 'kh'::regnamespace AND p.proname = %s", (fn,)).fetchall()
            assert [r[:3] for r in row] == [("kh_migrator", True, ["search_path=kh, pg_temp"])], fn
            for role in ("public", "kh_app", "kh_indexer", "kh_review", "kh_bi"):
                got = conn.execute("SELECT has_function_privilege(%s, %s, 'EXECUTE')", (role, row[0][3])
                                   ).fetchone()[0]
                assert got is (role in EXECUTE[fn]), (fn, role)


def test_kh_app_may_only_select_staged_rows(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for verb in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
            got = conn.execute("SELECT has_table_privilege('kh_app', 'kh.staged_chunks', %s)", (verb,)
                               ).fetchone()[0]
            assert got is (verb == "SELECT"), verb
        policies = conn.execute("SELECT policyname, cmd, roles::text[], qual FROM pg_policies"
                                " WHERE schemaname = 'kh' AND tablename = 'staged_chunks'"
                                " AND 'kh_app' = ANY (roles)").fetchall()
        assert policies == [("kh_app_select", "SELECT", ["kh_app"], "kh.staged_visible(build_id)")]
        for table in ("index_builds", "candidate_grants"):
            assert conn.execute("SELECT has_table_privilege('kh_app', %s, 'SELECT')", (f"kh.{table}",)
                                ).fetchone()[0] is False
