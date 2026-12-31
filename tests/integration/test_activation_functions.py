"""Migration 0034: kh.activate_build, kh.refresh_active_build and kh.publication_rule (plan 163, 3.7).

Nothing calls these functions yet; the tests call kh.refresh_active_build as kh_indexer, kh.activate_build
as the superuser (no role may execute it), and compare kh.publication_rule with kh.rendition_ready on every
case of test_rendition_definers.py.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import uuid

import psycopg
import pytest

import tests.integration.test_rendition_definers as rd
from knowledge_hub.processing.builds import index_fingerprint
from tests.support.pg import FRESH_DB
from tests.support.processed import add_processed_doc
from tests.support.seed import add_policy

pytestmark = pytest.mark.integration

PROVIDER, MODEL, DIM = "ollama", "fake", 1024
FINGERPRINT = index_fingerprint(PROVIDER, MODEL, DIM)
REFUSED = "P0K19"
CHECKED = json.dumps({"metrics": {"text_integrity": {"gate": 1}}})
INTERNAL = ("activate_build", "publication_rule", "index_fingerprint")


def uid() -> str:
    return str(uuid.uuid4())


@pytest.fixture
def db(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        for name in ("all", "hr"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        add_policy(conn, "wf-all", "all")
        add_policy(conn, "wf-hr", "hr")
        conn.execute(
            "INSERT INTO kh.index_identity (provider, model, dimension, schema_version)"
            " VALUES (%s, %s, %s, 1)",
            (PROVIDER, MODEL, DIM),
        )
        yield conn


def refresh(cluster, build: str) -> dict:
    with psycopg.connect(cluster.dsn("kh_indexer", FRESH_DB), autocommit=True) as conn:
        return conn.execute("SELECT kh.refresh_active_build(%s)", (build,)).fetchone()[0]


def refresh_error(cluster, build: str) -> str:
    with psycopg.connect(cluster.dsn("kh_indexer", FRESH_DB), autocommit=True) as conn:
        with pytest.raises(psycopg.Error) as exc:
            conn.execute("SELECT kh.refresh_active_build(%s)", (build,))
        return exc.value.sqlstate


def add_build(db, doc: str, rendition: str, *, texts=("first new text", "second new text"),
              audience: str = "all", state: str = "ready", chunks: int | None = None,
              fingerprint: str = FINGERPRINT) -> str:
    """A build with one staged row per text; ``chunks`` stores another count than the rows."""
    bid = uid()
    db.execute(
        "INSERT INTO kh.index_builds (id, document_id, rendition_id, fingerprint, audience, embedded,"
        " embedding_model, dimension) VALUES (%s, %s, %s, %s, %s, false, NULL, NULL)",
        (bid, doc, rendition, fingerprint, audience),
    )
    for n, text in enumerate(texts):
        db.execute(
            "INSERT INTO kh.staged_chunks (build_id, document_id, ordinal, heading_path, text, content_sha,"
            " embed_sha256, page_from, page_to, locator) VALUES (%s, %s, %s, 'New', %s, %s, %s, %s, %s,"
            " '{\"table\": false}')",
            (bid, doc, n, text, f"c-{bid}-{n}", hashlib.sha256(text.encode()).hexdigest(), n + 1, n + 1),
        )
    if state != "building":
        db.execute("UPDATE kh.index_builds SET chunks = %s, chunks_sha256 = 'sum' WHERE id = %s",
                   (len(texts) if chunks is None else chunks, bid))
        db.execute("UPDATE kh.index_builds SET state = %s WHERE id = %s", (state, bid))
    return bid


def chunks(db, doc: str) -> list[tuple]:
    return db.execute(
        "SELECT ordinal, text, revision_id::text, rendition_id::text, audience, authority, labels, owner_key"
        " FROM kh.chunks WHERE document_id = %s ORDER BY ordinal",
        (doc,),
    ).fetchall()


def texts(db, doc: str) -> list[str]:
    return [c[1] for c in chunks(db, doc)]


def build_state(db, build: str) -> str:
    return db.execute("SELECT state FROM kh.index_builds WHERE id = %s", (build,)).fetchone()[0]


def published(db, doc: str) -> str:
    return str(db.execute("SELECT published_revision FROM kh.documents WHERE id = %s", (doc,)).fetchone()[0])


def checked_doc(db, **kw) -> tuple[str, str]:
    """A published document whose active rendition passed with the figures of the text check."""
    doc, rendition = add_processed_doc(db, **kw)
    db.execute("UPDATE kh.renditions SET quality = %s::jsonb WHERE id = %s", (CHECKED, rendition))
    return doc, rendition


# --------------------------------------------------------------------------- refresh acts


def test_refresh_activates_the_build_of_a_passed_rendition(db, fresh_db):
    doc, rendition = checked_doc(db)
    rev = published(db, doc)
    build = add_build(db, doc, rendition)
    assert texts(db, doc) == ["extracted zebra"]
    got = refresh(fresh_db, build)
    assert got == {"action": "refreshed", "build": build, "revision": rev, "previous": None, "chunks": 2}
    assert [(c[0], c[1], c[2], c[3]) for c in chunks(db, doc)] == [
        (0, "first new text", rev, rendition), (1, "second new text", rev, rendition)]
    assert build_state(db, build) == "active"
    row = db.execute("SELECT page_from, locator, heading_path FROM kh.chunks WHERE document_id = %s"
                     " AND ordinal = 1", (doc,)).fetchone()
    assert row == (2, {"table": False}, "New")
    assert db.execute("SELECT activated_at IS NOT NULL FROM kh.index_builds WHERE id = %s",
                      (build,)).fetchone() == (True,)


def test_refresh_takes_an_accepted_degraded_rendition(db, fresh_db):
    doc, rendition = add_processed_doc(db, state="degraded", accepted_by="boss@example.test")
    build = add_build(db, doc, rendition)
    assert refresh(fresh_db, build)["action"] == "refreshed"
    assert texts(db, doc) == ["first new text", "second new text"]


def test_refresh_takes_an_old_unchecked_rendition(db, fresh_db):
    doc, rendition = add_processed_doc(db)  # passed, without the figures of the text check
    assert db.execute("SELECT quality #> '{metrics,text_integrity}' FROM kh.renditions WHERE id = %s",
                      (rendition,)).fetchone() == (None,)
    build = add_build(db, doc, rendition)
    assert refresh(fresh_db, build)["action"] == "refreshed"
    assert texts(db, doc) == ["first new text", "second new text"]


def test_refresh_of_the_active_build_repairs_deleted_chunks(db, fresh_db):
    doc, rendition = checked_doc(db)
    build = add_build(db, doc, rendition)
    refresh(fresh_db, build)
    db.execute("DELETE FROM kh.chunks WHERE document_id = %s", (doc,))
    assert texts(db, doc) == []
    got = refresh(fresh_db, build)
    assert got["action"] == "refreshed" and got["previous"] is None
    assert texts(db, doc) == ["first new text", "second new text"]
    assert build_state(db, build) == "active"


def test_a_second_build_retires_the_first(db, fresh_db):
    doc, rendition = checked_doc(db)
    first = add_build(db, doc, rendition)
    refresh(fresh_db, first)
    db.execute("UPDATE kh.index_identity SET model = 'other'")
    second = add_build(db, doc, rendition, texts=("rebuilt",),
                       fingerprint=index_fingerprint(PROVIDER, "other", DIM))
    assert refresh(fresh_db, second)["previous"] == first
    assert (build_state(db, first), build_state(db, second)) == ("retired", "active")
    assert texts(db, doc) == ["rebuilt"]


def test_new_chunks_carry_the_current_labels_authority_and_group(db, fresh_db):
    doc, rendition = checked_doc(db)
    db.execute("INSERT INTO kh.labels (name) VALUES ('finance') ON CONFLICT DO NOTHING")
    db.execute("UPDATE kh.documents SET labels = ARRAY['finance'], authority = 'reference', stale = true,"
               " audience = 'hr', policy = 'wf-hr' WHERE id = %s", (doc,))
    build = add_build(db, doc, rendition, audience="hr")
    assert refresh(fresh_db, build)["action"] == "refreshed"
    rows = chunks(db, doc)
    assert len(rows) == 2
    owner = {(c[4], c[5], tuple(c[6]), c[7]) for c in rows}
    assert owner == {("hr", "reference", ("finance",), f"doc:{doc}")}
    assert db.execute("SELECT bool_and(stale) FROM kh.chunks WHERE document_id = %s", (doc,)).fetchone() == (
        True,)


# --------------------------------------------------------------------------- refresh changes nothing


def assert_unchanged(db, cluster, doc: str, build: str) -> None:
    before = chunks(db, doc)
    state = build_state(db, build)
    assert refresh(cluster, build) == {"action": "none"}
    assert chunks(db, doc) == before
    assert build_state(db, build) == state


def test_draft_document_changes_nothing(db, fresh_db):
    doc, rendition = checked_doc(db)
    build = add_build(db, doc, rendition)
    db.execute("UPDATE kh.documents SET state = 'draft', published_revision = NULL WHERE id = %s", (doc,))
    assert_unchanged(db, fresh_db, doc, build)


def test_withdrawn_document_changes_nothing(db, fresh_db):
    doc, rendition = checked_doc(db)
    build = add_build(db, doc, rendition)
    db.execute("UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now() WHERE id = %s", (doc,))
    assert_unchanged(db, fresh_db, doc, build)


def test_moved_document_changes_nothing(db, fresh_db):
    doc, rendition = checked_doc(db)
    build = add_build(db, doc, rendition)  # made for the group all
    db.execute("UPDATE kh.documents SET audience = 'hr', policy = 'wf-hr' WHERE id = %s", (doc,))
    assert_unchanged(db, fresh_db, doc, build)
    assert {c[4] for c in chunks(db, doc)} == {"hr"}


def test_outdated_index_identity_changes_nothing(db, fresh_db):
    doc, rendition = checked_doc(db)
    build = add_build(db, doc, rendition)
    db.execute("UPDATE kh.index_identity SET dimension = 768")
    assert_unchanged(db, fresh_db, doc, build)


def test_missing_index_identity_changes_nothing(db, fresh_db):
    doc, rendition = checked_doc(db)
    build = add_build(db, doc, rendition)
    db.execute("DELETE FROM kh.index_identity")
    assert_unchanged(db, fresh_db, doc, build)


def test_build_of_another_rendition_changes_nothing(db, fresh_db):
    doc, active = checked_doc(db)
    other = uid()
    db.execute(
        "INSERT INTO kh.renditions (id, document_id, sha256, config_hash, processor, state, quality,"
        " artifacts)"
        " SELECT %s, document_id, sha256, 'cfg-2', 'docling', 'passed', %s::jsonb, '{}'"
        " FROM kh.renditions WHERE id = %s",
        (other, CHECKED, active),
    )
    build = add_build(db, doc, other)
    assert_unchanged(db, fresh_db, doc, build)


def test_unfinished_builds_change_nothing(db, fresh_db):
    doc, rendition = checked_doc(db)
    building = add_build(db, doc, rendition, state="building")
    assert_unchanged(db, fresh_db, doc, building)
    db.execute("UPDATE kh.index_builds SET state = 'failed' WHERE id = %s", (building,))
    assert_unchanged(db, fresh_db, doc, building)


def test_published_revision_of_another_original_changes_nothing(db, fresh_db):
    doc, rendition = checked_doc(db)
    build = add_build(db, doc, rendition)
    old = published(db, doc)
    new = db.execute(
        "INSERT INTO kh.document_revisions (document_id, number, blob_key, sha256, size, content_type, title,"
        " labels, supersedes, derived_from, authority, policy, digest, state, published_authority)"
        " SELECT document_id, 2, blob_key || '-2', 'other', size, content_type, title, labels, supersedes,"
        " derived_from, authority, policy, 'other', 'published', published_authority"
        " FROM kh.document_revisions WHERE id = %s RETURNING id",
        (old,),
    ).fetchone()[0]
    db.execute("UPDATE kh.documents SET published_revision = %s WHERE id = %s", (new, doc))
    assert_unchanged(db, fresh_db, doc, build)


def test_unknown_build_changes_nothing(db, fresh_db):
    assert refresh(fresh_db, uid()) == {"action": "none"}


# --------------------------------------------------------------------------- refusals


def test_wrong_number_of_staged_rows_raises_and_keeps_the_chunks(db, fresh_db):
    doc, rendition = checked_doc(db)
    build = add_build(db, doc, rendition, chunks=3)  # two staged rows
    assert refresh_error(fresh_db, build) == REFUSED
    assert texts(db, doc) == ["extracted zebra"]
    assert build_state(db, build) == "ready"


def activate(db, doc: str, rev: str, build: str) -> str | None:
    """The SQLSTATE kh.activate_build raises (rolled back), or None when it succeeds."""
    try:
        with db.transaction():
            db.execute("SELECT kh.activate_build(%s, %s, %s)", (doc, rev, build))
    except psycopg.Error as exc:
        return exc.sqlstate
    return None


def test_activate_build_raises_unless_the_document_is_published(db, fresh_db):
    doc, rendition = checked_doc(db)
    rev = published(db, doc)
    build = add_build(db, doc, rendition)
    db.execute("UPDATE kh.documents SET state = 'withdrawn', withdrawn_at = now() WHERE id = %s", (doc,))
    assert activate(db, doc, rev, build) == REFUSED
    db.execute("UPDATE kh.documents SET state = 'draft', published_revision = NULL WHERE id = %s", (doc,))
    assert activate(db, doc, rev, build) == REFUSED
    assert texts(db, doc) == ["extracted zebra"]


def test_activate_build_raises_for_another_revision_group_or_document(db, fresh_db):
    doc, rendition = checked_doc(db)
    rev = published(db, doc)
    build = add_build(db, doc, rendition)
    other_doc, other_rendition = checked_doc(db)
    assert activate(db, doc, uid(), build) == REFUSED
    assert activate(db, other_doc, published(db, other_doc), build) == REFUSED
    hr_build = add_build(db, doc, rendition, audience="hr")
    assert activate(db, doc, rev, hr_build) == REFUSED
    assert activate(db, doc, rev, build) is None
    assert texts(db, doc) == ["first new text", "second new text"]
    assert other_rendition


# --------------------------------------------------------------------------- rights


def test_no_role_may_execute_the_internal_functions(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for fn in INTERNAL:
            granted = conn.execute(
                "SELECT count(*) FROM pg_proc p,"
                " aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a"
                " WHERE p.pronamespace = 'kh'::regnamespace AND p.proname = %s AND a.grantee = 0",
                (fn,),
            ).fetchone()[0]
            assert granted == 0, fn
            for role in ("kh_app", "kh_indexer", "kh_review", "kh_bi"):
                q = ("SELECT has_function_privilege(%s, p.oid, 'EXECUTE') FROM pg_proc p"
                     " WHERE p.pronamespace = 'kh'::regnamespace AND p.proname = %s")
                assert conn.execute(q, (role, fn)).fetchone()[0] is False, (fn, role)


def test_only_kh_indexer_may_refresh(fresh_db):
    q = ("SELECT has_function_privilege(%s, 'kh.refresh_active_build(uuid)', 'EXECUTE')")
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        got = {role: conn.execute(q, (role,)).fetchone()[0] for role in ("kh_app", "kh_indexer", "kh_review",
                                                                          "kh_bi")}
    assert got == {"kh_app": False, "kh_indexer": True, "kh_review": False, "kh_bi": False}


@pytest.mark.parametrize("model", ["fake", 'q"uo\\te', "módell/ü 1", "tab\tnew\nline"])
def test_index_fingerprint_equals_the_hub_computation(db, model):
    db.execute("UPDATE kh.index_identity SET model = %s, provider = 'openai-compatible', dimension = 768,"
               " schema_version = 1", (model,))
    got = db.execute("SELECT kh.index_fingerprint()").fetchone()[0]
    assert got == index_fingerprint("openai-compatible", model, 768)


# --------------------------------------------------------------------------- kh.publication_rule


# The revision kh.rendition_ready (0028) would decide on for a rendition: the newest pending revision that
# its stored rule lets publish on its own, of the same original, for a passed and checked rendition of a
# document that is not withdrawn.
CANDIDATE = """
SELECT n.id::text FROM kh.renditions rn
  JOIN kh.documents d ON d.id = rn.document_id
  JOIN LATERAL (SELECT * FROM kh.document_revisions r
                 WHERE r.document_id = d.id AND r.state = 'pending'
                   AND r.base_revision IS NOT DISTINCT FROM d.published_revision
                   AND r.publish_rule IN ('now', 'reduced')
                 ORDER BY r.created_at DESC, r.id DESC LIMIT 1) n ON true
 WHERE rn.id = %s AND d.state <> 'withdrawn' AND rn.state = 'passed'
   AND rn.quality #> '{metrics,text_integrity}' IS NOT NULL AND n.sha256 = rn.sha256
"""

admin = rd.admin
policies = rd.policies
live_key = rd.live_key
RENDITION_CASES = sorted(name for name, fn in vars(rd).items() if name.startswith("test_") and callable(fn))


def _held_events(conn) -> list[dict]:
    return [d for (d,) in conn.execute(
        "SELECT detail FROM kh.audit_events WHERE action = 'rendition_held' ORDER BY id").fetchall()]


@pytest.mark.parametrize("case", RENDITION_CASES)
def test_publication_rule_answers_as_rendition_ready(case, request, monkeypatch, fresh_db):
    """Each call of kh.rendition_ready in the case is compared with kh.publication_rule of the same revision,
    asked before: it publishes exactly when the reason is null and holds with the reason it names."""
    real_ready = rd.ready
    compared: list[str] = []

    def checked_ready(cluster, rendition: str) -> dict:
        with psycopg.connect(cluster.admin_dsn(FRESH_DB), autocommit=True) as su:
            row = su.execute(CANDIDATE, (rendition,)).fetchone()
            rule = su.execute("SELECT kh.publication_rule(%s)", (row[0],)).fetchone()[0] if row else None
            held_before = len(_held_events(su))
            got = real_ready(cluster, rendition)
            new_held = _held_events(su)[held_before:]
        with_revision = [e for e in new_held if "revision" in e]
        if got.get("action") == "published":
            assert row is not None and got["revision"] == row[0]
            assert rule["reason"] is None, rule
        elif got.get("action") == "held" and with_revision:
            assert row is not None and with_revision[0]["revision"] == row[0]
            assert rule["reason"] == with_revision[0]["reason"], rule
        else:
            assert row is None, (got, rule)
        compared.append(got["action"])
        return got

    monkeypatch.setattr(rd, "ready", checked_ready)
    fn = getattr(rd, case)
    fn(**{name: request.getfixturevalue(name) for name in inspect.signature(fn).parameters})
    if re.search(r"(?<![\w.])(ready|assert_held)\(", inspect.getsource(fn)):
        assert compared, case


def test_publication_rule_asks_for_a_person_for_a_revision_stored_for_review(admin, fresh_db, policies):
    got = rd.submit_pdf(admin, fresh_db, "manual", b"%PDF manual rule")
    assert admin.execute("SELECT kh.publication_rule(%s)", (got["revision_id"],)).fetchone()[0] == {
        "rule": "pending", "reason": "review_required"}


def test_publication_rule_has_no_side_effects(admin, fresh_db, policies):
    got = rd.submit_pdf(admin, fresh_db, "auto", b"%PDF no effects")
    admin.execute("DELETE FROM kh.policies WHERE name = 'auto'")
    count = "SELECT (SELECT count(*) FROM kh.audit_events), (SELECT count(*) FROM kh.index_jobs)"
    before = admin.execute(count).fetchone()
    assert admin.execute("SELECT kh.publication_rule(%s)", (got["revision_id"],)).fetchone()[0] == {
        "rule": "now", "reason": "policy_changed"}
    assert admin.execute(count).fetchone() == before
    assert rd.revision(admin, got["revision_id"])[0] == "pending"


def test_publication_rule_of_an_unknown_revision_raises(admin):
    with pytest.raises(psycopg.Error) as exc:
        admin.execute("SELECT kh.publication_rule(%s)", (uid(),))
    assert exc.value.sqlstate == "P0K13"
