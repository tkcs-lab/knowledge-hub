"""A public and a local app over one database: who gets a local-only group (plan 128, 3.1 and 3.3).

The groups come from ``stack_config()`` with ``hr`` marked ``local_only``. Hub keys and the browser session
(the read page) are used, never dynamic registration, which the local app has switched off.
"""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import psycopg
import pytest

from knowledge_hub.auth.claims import Caller
from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.db.caller_tx import caller_tx
from knowledge_hub.db.pool import make_review_pool
from knowledge_hub.review import service
from knowledge_hub.review.auth import ReviewContext, resolve, review_tx
from tests.integration.test_read_page import read_sign_in, session_set_cookie
from tests.integration.test_rest_reviews import Rig, add_policy
from tests.support.blobs import MemoryBlobStore
from tests.support.oauth_app import booted_stack, stack_config
from tests.support.pg import FRESH_DB

LOCAL_URL = "https://hub-local.test.example"
ALICE = "alice@example.test"  # group "all"
CAROL = "carol@example.test"  # group "hr", local-only
READ = ("search", "get_doc")


def zone_config() -> KhConfig:
    config = stack_config()
    config.groups["hr"].local_only = True
    return config


@pytest.fixture
async def zones(db_settings, fresh_db, seeded_db, tmp_path):
    """``(public, local)``: two apps, one database, one config."""
    (tmp_path / "local").mkdir()
    async with booted_stack(
        db_settings, fresh_db, seeded_db, tmp_path, read=True, config=zone_config()
    ) as public:
        async with booted_stack(
            db_settings, fresh_db, seeded_db, tmp_path / "local", read=True, config=zone_config(),
            public_url=LOCAL_URL, scope="kh:read",
            extra={"trust_zone": "local", "oauth_dcr": False, "oauth_scopes": "kh:read"},
        ) as local:
            yield public, local


async def test_public_instance_serves_no_local_only_group(zones):
    public, local = zones
    key = await public.create_key("hr", READ)
    # The same key is the member's own credential at the local address.
    on_local = await local.search_ids(key)
    assert on_local == [local.doc("hr")]
    # A person of the group signs in at the public address and finds the group withheld.
    called = await read_sign_in(public, CAROL, public.doc("hr"))
    assert called.status_code == 403
    assert session_set_cookie(called) is None
    page = await public.hub.get(f"/read/{public.doc('hr')}")
    assert page.status_code in (303, 404)
    assert "Body hr" not in page.text
    # The local address gives the same person the document.
    await read_sign_in(local, CAROL, local.doc("hr"))
    page = await local.hub.get(f"/read/{local.doc('hr')}")
    assert page.status_code == 200, page.text
    assert "Body hr" in page.text


async def test_non_member_gets_nothing_at_the_local_address(zones):
    _, local = zones
    key = await local.create_key("all", READ)
    assert local.doc("hr") not in await local.search_ids(key)
    await read_sign_in(local, ALICE, local.doc("hr"))
    page = await local.hub.get(f"/read/{local.doc('hr')}")
    assert page.status_code == 404
    assert "Body hr" not in page.text


async def test_key_of_a_local_only_group_is_refused_publicly(zones):
    public, local = zones
    key = await public.create_key("hr", READ)
    unknown = key.split(".", 1)[0] + "." + "x" * 40
    refused = await public.mcp_call(key, "search", {"query": "chunk"})
    answer = await public.mcp_call(unknown, "search", {"query": "chunk"})
    assert (refused.status, refused.text) == (answer.status, answer.text) == (401, answer.text)
    assert (await local.mcp_call(key, "search", {"query": "chunk"})).status != 401


# --- transactions and the review queue under each zone (plan 128, 3.3) -----------------------------------

SAM = "sam@example.test"  # member and approver of "all" and of the local-only "hr"


def review_config() -> KhConfig:
    def group(local_only: bool) -> GroupConfig:
        return GroupConfig(members=["sam"], approvers=["sam"], local_only=local_only)

    return KhConfig(people={"sam": SAM}, groups={"all": group(False), "hr": group(True)})


@pytest.fixture
async def review_rig(web_settings, fresh_db, tmp_path):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        for name in ("all", "hr"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        conn.execute("UPDATE kh.groups SET local_only = true WHERE name = 'hr'")
        add_policy(conn, "hr-docs", "hr", "hr")
        add_policy(conn, "all-docs", "all", "all")
        conn.execute("INSERT INTO kh.approvers (audience, email) VALUES ('hr', %s), ('all', %s)", (SAM, SAM))
    pw = tmp_path / "review.pw"
    pw.write_text("unused-with-trust-auth")
    settings = web_settings.model_copy(update={"db_review_password_file": pw})
    pool = make_review_pool(settings)
    await pool.open(wait=True)
    blobs = MemoryBlobStore()

    def context(zone: str | None) -> ReviewContext:
        # ``None``: a settings object that names no zone at all
        ns = dict(review_session_minutes=5) | ({} if zone is None else {"trust_zone": zone})
        return ReviewContext(
            settings=SimpleNamespace(**ns), config=review_config(), signer=None, key=b"", upstream=None,
            pool=pool, membership=None, blobs=blobs,
        )

    try:
        yield Rig(None, fresh_db, blobs), context
    finally:
        await pool.close()


async def test_caller_tx_sets_the_zone_and_narrows_the_audiences(app_pool, fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        for name in ("all", "hr"):
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        conn.execute("UPDATE kh.groups SET local_only = true WHERE name = 'hr'")
    base = Caller(sub="u:x", principal_type="user", email=None, audiences=frozenset({"all", "hr"}),
                  token_id=None)
    seen = {}
    for zone in ("public", "local", "nonsense"):
        async with caller_tx(app_pool, dataclasses.replace(base, zone=zone)) as conn:
            cur = await conn.execute("SELECT current_setting('kh.audiences'), current_setting('kh.zone')")
            seen[zone] = await cur.fetchone()
    assert seen == {
        "public": ("all", "public"), "local": ("all,hr", "local"), "nonsense": ("all", "nonsense"),
    }


async def test_missing_zone_counts_as_public(review_rig, fresh_db):
    rig, context = review_rig
    hr = await rig.submit("hr-docs", "hr", b"hr body", title="HR plan")
    ctx = context("local")
    who = resolve(ctx, SAM, 0)
    # the transaction sets no zone: the definers see a public session
    async with ctx.pool.connection(timeout=5) as conn, conn.transaction():
        await conn.execute(
            "SELECT set_config('kh.audiences', 'all,hr', true),"
            " set_config('kh.principal_type', 'reviewer', true), set_config('kh.sub', %s, true)",
            (who.sub,))
        cur = await conn.execute("SELECT count(*) FROM kh.pending_for_reviewer()")
        assert (await cur.fetchone())[0] == 0
        cur = await conn.execute("SELECT kh.revision_view(%s::uuid)", (hr["revision_id"],))
        assert (await cur.fetchone())[0] is None
    # a settings object without a trust_zone resolves a public reviewer
    assert resolve(context(None), SAM, 0).zone == "public"
    nameless = context(None)
    async with review_tx(nameless, resolve(nameless, SAM, 0)) as conn:
        cur = await conn.execute("SELECT current_setting('kh.zone')")
        assert (await cur.fetchone())[0] == "public"


async def test_review_tx_sets_the_zone_and_the_audiences(review_rig):
    _, context = review_rig
    seen = {}
    for zone in ("public", "local"):
        ctx = context(zone)
        who = resolve(ctx, SAM, 0)
        async with review_tx(ctx, who) as conn:
            cur = await conn.execute("SELECT current_setting('kh.audiences'), current_setting('kh.zone')")
            seen[zone] = await cur.fetchone()
    assert seen == {"public": ("all", "public"), "local": ("all,hr", "local")}


async def test_review_queue_hides_local_only_proposals(review_rig):
    rig, context = review_rig
    hr = (await rig.submit("hr-docs", "hr", b"hr body", title="HR plan"))["revision_id"]
    pub = (await rig.submit("all-docs", "all", b"all body", title="All plan"))["revision_id"]
    public, local = context("public"), context("local")
    # the same approver: public lists only the public proposal, local lists both
    assert {i.revision for i in await service.pending_for(public, SAM)} == {pub}
    assert {i.revision for i in await service.pending_for(local, SAM)} == {pub, hr}
    # a hidden proposal looks unknown, to show and to decide
    with pytest.raises(service.NotFound):
        await service.proposal(public, SAM, hr)
    shown = await service.proposal(local, SAM, hr)
    assert shown.view["title"] == "HR plan"
    reject = service.Decision(decision="reject", digest=shown.digest)
    with pytest.raises(service.NotFound):
        await service.decide(public, SAM, hr, reject)
    assert rig.revision(hr)[0] == "pending"
    await service.decide(local, SAM, hr, reject)
    assert rig.revision(hr)[0] != "pending"


@pytest.mark.parametrize("how", ["archived", "absent"])
@pytest.mark.parametrize("zone", ["public", "local"])
async def test_proposal_of_an_unserved_group_is_not_listed(review_rig, fresh_db, how, zone):
    """Scenario "Proposal of an unserved group is not listed": the document's own group is archived
    or missing from kh.yaml, while the approver group ("all") is served: no approver sees it."""
    rig, context = review_rig
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.groups (name) VALUES ('gone') ON CONFLICT DO NOTHING")
        add_policy(conn, "gone-docs", "gone", "all")
    gone = (await rig.submit("gone-docs", "gone", b"gone body", title="Gone plan"))["revision_id"]
    pub = (await rig.submit("all-docs", "all", b"all body", title="All plan"))["revision_id"]
    ctx = context(zone)
    if how == "archived":
        config = review_config()
        config.groups["gone"] = GroupConfig(members=["sam"], approvers=["sam"], archived=True)
        ctx = dataclasses.replace(ctx, config=config)
    assert "gone" not in ctx.config.groups or ctx.config.groups["gone"].archived
    # the approver group is served, the document group is not: the queue lists the other proposal only
    listed = {i.revision for i in await service.pending_for(ctx, SAM)}
    assert gone not in listed
    assert pub in listed
    # and it looks unknown, to show and to decide
    with pytest.raises(service.NotFound):
        await service.proposal(ctx, SAM, gone)
    reject = service.Decision(decision="reject", digest="0" * 64)
    with pytest.raises(service.NotFound):
        await service.decide(ctx, SAM, gone, reject)
    assert rig.revision(gone)[0] == "pending"


def test_applied_local_groups_are_read_for_the_embedder(db_settings, fresh_db, seeded_db):
    from knowledge_hub.embed.factory import read_applied_local_groups

    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        conn.execute("UPDATE kh.groups SET local_only = true WHERE name = 'hr'")
        conn.commit()
    assert read_applied_local_groups(db_settings) == {"hr"}
