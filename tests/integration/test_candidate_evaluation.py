"""Evaluation of a candidate under a person's own rights (plan 163, p30, 3.9).

Every case runs for an enhanced candidate and for a held native replacement. The service runs the normal
search statement with the staged rows of named builds in the person's own ``caller_tx``: the person's
present groups, the zone of the process, and a grant of the build decide what they see.
"""

from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from knowledge_hub.candidates import service
from knowledge_hub.config import DirectoryConfig, GroupConfig, KhConfig
from knowledge_hub.directory import store
from knowledge_hub.directory.model import DirectoryUser, GroupFetch, Membership
from knowledge_hub.embed.base import FakeEmbedder
from tests.integration.test_candidate_grants import (
    APPROVER,
    FINDING,
    GRANTEE,
    KINDS,
    MEMBER,
    SECRET,
    candidate,
    grant,
    reader,
)
from tests.integration.test_stage_tables import add_assessment, add_recognition, add_rendition
from tests.support.pg import FRESH_DB
from tests.support.processed import add_ready_build
from tests.support.seed import add_chunk, add_policy, vector_literal

pytestmark = pytest.mark.integration


def config(*, pat_in_all: bool = True) -> KhConfig:
    return KhConfig(
        people={"pat": GRANTEE, "sam": MEMBER, "ann": APPROVER},
        groups={
            "all": GroupConfig(members=(["pat"] if pat_in_all else []) + ["sam", "ann"], approvers=["ann"]),
            "hr": GroupConfig(members=["ann"], approvers=["ann"]),
            "loc": GroupConfig(members=["pat"], approvers=["pat"], local_only=True),
        },
        admins=["root@example.test"],
    )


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


def settings_for(db_settings, zone: str):
    return db_settings.model_copy(update={"trust_zone": zone})


async def search(app_pool, db_settings, c, *, email: str = GRANTEE, zone: str = "local", query: str = "zebra",
                 cfg: KhConfig | None = None, membership: Membership | None = None,
                 builds: list[str] | None = None):
    return await service.search_as(
        app_pool, settings_for(db_settings, zone), cfg or config(), FakeEmbedder(), email, query,
        [uuid.UUID(b) for b in (builds or [c["build"]])],
        membership or Membership.from_config(cfg or config()))


def staged(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r["candidate"]]


def second_candidate(admin, c: dict, kind: str, text: str) -> dict:
    """A second candidate of the same document and original, with its own build and text."""
    original = admin.execute("SELECT sha256 FROM kh.renditions WHERE id = %s", (c["active"],)).fetchone()[0]
    rec = add_recognition(admin, c["doc"], original, kind=kind, fingerprint=f"fp-{kind}-2", attempt_no=1)
    rendition = add_rendition(admin, c["doc"], original, rec)
    add_assessment(admin, rendition, outcome="uncertain", checks=json.dumps([FINDING]))
    build = add_ready_build(admin, c["doc"], rendition, texts=(text,))
    return {**c, "rendition": rendition, "build": build}


def evaluated(admin, build: str) -> list[tuple]:
    return admin.execute(
        "SELECT actor_sub, detail ->> 'surface' FROM kh.audit_events"
        " WHERE action = 'candidate_evaluated' AND target = %s ORDER BY id", (f"build:{build}",)).fetchall()


# ------------------------------------------------------------------------------ the grantee


@pytest.mark.parametrize("kind", KINDS)
async def test_the_grantee_finds_the_candidate_and_it_is_marked_with_its_findings(
    admin, fresh_db, app_pool, db_settings, kind
):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    rows = await search(app_pool, db_settings, c)
    hits = staged(rows)
    assert [h["id"] for h in hits] == [f"doc:{c['doc']}"]
    assert hits[0]["assessment"] == "not_assessed"
    assert hits[0]["findings"]["origin"] == kind and hits[0]["findings"]["outcome"] == "uncertain"
    assert len(hits[0]["findings"]["open_findings"]) == 1
    assert SECRET not in json.dumps(rows)  # ids and numbers only


@pytest.mark.parametrize("kind", KINDS)
async def test_search_as_writes_no_usage_event_and_one_audit_event(
    admin, fresh_db, app_pool, db_settings, kind
):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    before = admin.execute("SELECT count(*) FROM kh.usage_events").fetchone()[0]
    await search(app_pool, db_settings, c)
    assert admin.execute("SELECT count(*) FROM kh.usage_events").fetchone()[0] == before
    assert evaluated(admin, c["build"]) == [(f"u:{GRANTEE}", "cli_search")]


@pytest.mark.parametrize("kind", KINDS)
async def test_two_grants_of_one_document_do_not_mix(admin, fresh_db, app_pool, db_settings, kind):
    first = candidate(admin, kind)
    other = second_candidate(admin, first, "native" if kind == "enhanced" else "enhanced", "second lynx text")
    grant(fresh_db, first["build"])
    both = [first["build"], other["build"]]
    assert [h["id"] for h in staged(await search(app_pool, db_settings, first, builds=both))] == [
        f"doc:{first['doc']}"]
    assert staged(await search(app_pool, db_settings, first, builds=both, query="lynx")) == []
    assert len(staged(await search(app_pool, db_settings, first, builds=both, query="zebra"))) == 1
    grant(fresh_db, other["build"])
    assert len(staged(await search(app_pool, db_settings, first, builds=both, query="lynx"))) == 1


@pytest.mark.parametrize("kind", KINDS)
async def test_a_member_without_a_grant_sees_nothing(admin, fresh_db, app_pool, db_settings, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    assert staged(await search(app_pool, db_settings, c, email=MEMBER)) == []
    assert evaluated(admin, c["build"]) == []
    assert staged(await search(app_pool, db_settings, c, email=GRANTEE)) != []


@pytest.mark.parametrize("kind", KINDS)
async def test_a_removed_group_membership_shows_nothing(admin, fresh_db, app_pool, db_settings, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    assert staged(await search(app_pool, db_settings, c)) != []
    gone = config(pat_in_all=False)
    assert staged(await search(app_pool, db_settings, c, cfg=gone)) == []
    member = Membership.from_config(gone)
    assert staged(await search(app_pool, db_settings, c, membership=member, cfg=gone)) == []


@pytest.mark.parametrize("kind", KINDS)
async def test_the_public_instance_shows_nothing_of_a_local_only_document(
    admin, fresh_db, app_pool, db_settings, kind
):
    c = candidate(admin, kind, audience="loc")
    grant(fresh_db, c["build"])
    assert staged(await search(app_pool, db_settings, c, zone="public")) == []
    assert [h["id"] for h in staged(await search(app_pool, db_settings, c, zone="local"))] == [
        f"doc:{c['doc']}"]


@pytest.mark.parametrize("kind", KINDS)
async def test_one_grant_works_through_the_public_and_the_local_instance(
    admin, fresh_db, app_pool, db_settings, kind
):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    for zone in ("public", "local"):
        assert len(staged(await search(app_pool, db_settings, c, zone=zone))) == 1, zone


@pytest.mark.parametrize("kind", KINDS)
async def test_an_expired_grant_ends_the_evaluation(admin, fresh_db, app_pool, db_settings, kind):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"])
    assert staged(await search(app_pool, db_settings, c)) != []
    admin.execute("UPDATE kh.candidate_grants SET expires_at = now() - interval '1 second'")
    assert staged(await search(app_pool, db_settings, c)) == []
    with pytest.raises(service.EvaluationRefused):
        await service.compare(app_pool, settings_for(db_settings, "local"), config(), GRANTEE, c["rendition"],
                              Membership.from_config(config()))


@pytest.mark.parametrize("kind", KINDS)
async def test_the_service_grants_and_revokes_and_a_grant_is_bounded(
    admin, fresh_db, app_pool, db_settings, kind
):
    c = candidate(admin, kind)
    build = uuid.UUID(c["build"])
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        await service.grant(db_settings, build, GRANTEE, 169, "root@example.test")
    got = await service.grant(db_settings, build, GRANTEE, 168, "root@example.test")
    assert (got["ok"], got["code"]) == (True, "granted")
    assert len(staged(await search(app_pool, db_settings, c))) == 1
    assert (await service.revoke(db_settings, build, GRANTEE, "root@example.test"))["code"] == "revoked"
    assert staged(await search(app_pool, db_settings, c)) == []
    assert (await service.revoke(db_settings, build, GRANTEE, "root@example.test"))["code"] == "not_found"


# ------------------------------------------------------------------------------ identities


@pytest.mark.parametrize(
    "address",
    ["admin:root@example.test", "key:wf-all", "n8n-token:t1@example.test", "nobody@example.test", "", "pat"],
)
async def test_an_identity_that_is_no_person_is_refused(admin, fresh_db, app_pool, db_settings, address):
    c = candidate(admin, "enhanced")
    grant(fresh_db, c["build"])
    with pytest.raises(service.EvaluationRefused):
        await search(app_pool, db_settings, c, email=address)
    assert evaluated(admin, c["build"]) == []


@pytest.mark.parametrize("ptype", ["n8n_workflow", "admin", "reviewer", "hub_key"])
def test_a_principal_that_is_no_person_reads_no_staged_row_even_with_the_address(
    admin, fresh_db, ptype
):
    c = candidate(admin, "enhanced")
    grant(fresh_db, c["build"])
    with reader(fresh_db, ptype=ptype) as conn:
        assert conn.execute("SELECT count(*) FROM kh.staged_chunks WHERE build_id = %s",
                            (c["build"],)).fetchone()[0] == 0


# ------------------------------------------------------------------------------ compare and list


@pytest.mark.parametrize("kind", KINDS)
async def test_compare_reports_differences_by_section_findings_and_numbers(
    admin, fresh_db, app_pool, db_settings, kind
):
    c = candidate(admin, kind)
    add_chunk(admin, document_id=c["doc"], ordinal=0, text="active 108.3 text", rendition_id=c["active"],
              embedding=vector_literal("active"), embedding_model=FakeEmbedder.model)
    admin.execute("ALTER TABLE kh.staged_chunks DISABLE TRIGGER USER")  # a finished build is never edited
    admin.execute("UPDATE kh.staged_chunks SET text = 'candidate 108.8 zebra' WHERE build_id = %s",
                  (c["build"],))
    admin.execute("ALTER TABLE kh.staged_chunks ENABLE TRIGGER USER")
    grant(fresh_db, c["build"])
    out = await service.compare(app_pool, settings_for(db_settings, "local"), config(), GRANTEE,
                                uuid.UUID(c["rendition"]), Membership.from_config(config()))
    assert out["candidate"] is True and out["document"] == f"doc:{c['doc']}"
    assert out["sections"][0]["status"] == "changed"
    assert out["sections"][0]["numbers_only_active"] == ["108.3"]
    assert out["sections"][0]["numbers_only_candidate"] == ["108.8"]
    assert out["candidate_findings"]["origin"] == kind and out["candidate_findings"]["outcome"] == "uncertain"
    assert out["numbers"] == {"candidate": ["108.8"], "active": ["108.3"]}
    assert "zebra" not in json.dumps(out)
    assert evaluated(admin, c["build"]) == [(f"u:{GRANTEE}", "cli_compare")]
    with pytest.raises(service.EvaluationRefused):  # a member without a grant gets nothing
        await service.compare(app_pool, settings_for(db_settings, "local"), config(), MEMBER,
                              uuid.UUID(c["rendition"]), Membership.from_config(config()))


@pytest.mark.parametrize("kind", KINDS)
async def test_list_shows_ready_candidate_builds_with_live_grants_and_marks_each_row(
    admin, fresh_db, app_pool, db_settings, kind
):
    c = candidate(admin, kind)
    grant(fresh_db, c["build"], hours=2)
    rows = await service.list_candidates(db_settings)
    assert [r["build"] for r in rows] == [c["build"]]
    assert rows[0]["candidate"] is True and rows[0]["origin"] == kind
    assert [g["email"] for g in rows[0]["grants"]] == [GRANTEE]
    admin.execute("UPDATE kh.candidate_grants SET expires_at = now() - interval '1 minute'")
    assert (await service.list_candidates(db_settings))[0]["grants"] == []


# ------------------------------------------------------------------------------ the present membership


def directory_config() -> KhConfig:
    """``pat`` is in no static group or people list: only the directory knows them."""
    return KhConfig(
        people={"ann": APPROVER},
        groups={"all": GroupConfig(members=["ann"], approvers=["ann"])},
        directory=DirectoryConfig(provider="keycloak", domains=["example.test"], refresh_seconds=60,
                                  max_stale_seconds=600),
    )


async def test_a_person_the_directory_adds_is_evaluated_and_one_it_no_longer_lists_is_not(
    admin, fresh_db, app_pool, indexer_pool, db_settings
):
    c = candidate(admin, "enhanced")
    grant(fresh_db, c["build"])
    cfg = directory_config()
    settings = settings_for(db_settings, "local")
    static = await service.present_membership(cfg, settings)  # no snapshot yet: the static membership
    with pytest.raises(service.EvaluationRefused):
        await search(app_pool, db_settings, c, cfg=cfg, membership=static)
    fetched = {"all": GroupFetch(members=(DirectoryUser(GRANTEE, True, True, "pat"),), approvers=())}
    async with indexer_pool.connection() as conn:
        await store.put_snapshot(conn, store.fetched_to_snapshot("keycloak", fetched))
        await conn.commit()
    present = await service.present_membership(cfg, settings)
    assert present.audiences_for_email(GRANTEE, lambda g: True) == frozenset({"all"})
    assert len(staged(await search(app_pool, db_settings, c, cfg=cfg, membership=present))) == 1
    async with indexer_pool.connection() as conn:  # the next snapshot no longer lists them
        await store.put_snapshot(conn, store.fetched_to_snapshot("keycloak", {"all": GroupFetch((), ())}))
        await conn.commit()
    gone = await service.present_membership(cfg, settings)
    with pytest.raises(service.EvaluationRefused):
        await search(app_pool, db_settings, c, cfg=cfg, membership=gone)
    with pytest.raises(service.EvaluationRefused):
        await service.compare(app_pool, settings, cfg, GRANTEE, uuid.UUID(c["rendition"]), gone)
