"""A public and a local app over one database: who gets a local-only group (plan 128, 3.1 and 3.3).

The groups come from ``stack_config()`` with ``hr`` marked ``local_only``. Hub keys and the browser session
(the read page) are used, never dynamic registration, which the local app has switched off.
"""

from __future__ import annotations

import pytest

from knowledge_hub.config import KhConfig
from tests.integration.test_read_page import read_sign_in, session_set_cookie
from tests.support.oauth_app import booted_stack, stack_config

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
