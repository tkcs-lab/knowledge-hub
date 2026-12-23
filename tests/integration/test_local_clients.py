"""Registered confidential OAuth clients bound to the local zone (plan 128, 3.5, migration 0027).

Two apps run over one database: the public one (dynamic registration, public clients) and the local one
(registered clients with a secret only). Both share the OAuth tables, so the zone decides what a client
or a token is.
"""

from __future__ import annotations

import psycopg
import pytest

from tests.support.oauth_app import booted_stack, stack_config

pytestmark = pytest.mark.integration

LOCAL_URL = "https://hub-local.test.example"
OWUI_REDIRECT = "https://owui.test.example/oauth/clients/mcp:kh/callback"  # not in the allowlist
ALICE = "alice@example.test"


@pytest.fixture
async def zones(db_settings, fresh_db, seeded_db, tmp_path):
    """``(public, local)``: two apps, one database, one config."""
    (tmp_path / "local").mkdir()
    async with booted_stack(db_settings, fresh_db, seeded_db, tmp_path, config=stack_config()) as public:
        async with booted_stack(
            db_settings, fresh_db, seeded_db, tmp_path / "local", config=stack_config(),
            public_url=LOCAL_URL, scope="kh:read",
            extra={"trust_zone": "local", "oauth_dcr": False, "oauth_scopes": "kh:read"},
        ) as local:
            yield public, local


async def test_registered_client_signs_in_exchanges_and_refreshes_with_its_secret(zones):
    """Scenarios: Registered client signs in, Local instance serves members."""
    _, local = zones
    client_id, secret = local.insert_registered_client(OWUI_REDIRECT)
    signed = await local.sign_in(ALICE, client_id=client_id, redirect_uri=OWUI_REDIRECT)
    assert signed.consent_shown and signed.code, signed.location
    assert signed.location.startswith(OWUI_REDIRECT + "?")
    tokens = await local.tokens(signed, secret=secret)
    assert tokens["scope"] == "kh:read" and tokens["refresh_token"]
    assert await local.search_ids(tokens["access_token"]) == [local.doc("all")]
    refreshed = await local.refresh(client_id, tokens["refresh_token"], secret=secret)
    assert refreshed.status_code == 200, refreshed.text
    assert await local.search_ids(refreshed.json()["access_token"]) == [local.doc("all")]
    revoked = await local.revoke(client_id, refreshed.json()["access_token"], secret=secret)
    assert revoked.status_code == 200, revoked.text
    after = await local.mcp_call(refreshed.json()["access_token"], "search", {"query": "chunk"})
    assert after.status == 401


async def test_wrong_and_missing_secret_give_401(zones):
    """Scenario: Wrong secret."""
    _, local = zones
    client_id, secret = local.insert_registered_client(OWUI_REDIRECT)
    signed = await local.sign_in(ALICE, client_id=client_id, redirect_uri=OWUI_REDIRECT)
    wrong = await local.exchange(signed, secret=secret + "x")
    missing = await local.exchange(signed)
    empty = await local.exchange(signed, secret="")
    for resp in (wrong, missing, empty):
        assert resp.status_code == 401, resp.text
        assert resp.json()["error"] == "invalid_client"
    # The code was not spent by the refusals.
    tokens = await local.tokens(signed, secret=secret)
    assert (await local.refresh(client_id, tokens["refresh_token"], secret="nope")).status_code == 401
    assert (await local.revoke(client_id, tokens["access_token"], secret="nope")).status_code == 401
    assert (await local.revoke(client_id, tokens["access_token"], secret="")).status_code == 401
    assert await local.search_ids(tokens["access_token"]) == [local.doc("all")]


async def test_the_table_refuses_a_registered_client_without_a_digest(zones):
    _, local = zones
    client_id, _ = local.insert_registered_client(OWUI_REDIRECT)
    with pytest.raises(psycopg.errors.CheckViolation):
        local.sql("UPDATE kh.oauth_clients SET secret_sha256 = NULL WHERE client_id = %s", (client_id,))
    with pytest.raises(psycopg.errors.CheckViolation):
        local.sql(
            "INSERT INTO kh.oauth_clients (client_id, info, zone, registered_by)"
            " VALUES ('kh_x', '{}', 'local', 't')"
        )
    # a dynamically registered client has no secret
    local.sql("INSERT INTO kh.oauth_clients (client_id, info) VALUES ('dcr_x', '{}')")


async def test_the_table_bounds_the_zone(zones):
    _, local = zones
    with pytest.raises(psycopg.errors.CheckViolation):
        local.insert_registered_client(OWUI_REDIRECT, zone="private")


async def test_clients_do_not_cross_zones(zones):
    """Scenario: Clients do not cross zones."""
    public, local = zones
    dcr_id = await public.register_client()
    local_id, _ = local.insert_registered_client(OWUI_REDIRECT)
    from tests.support.oauth_app import CLAUDE_REDIRECT, pkce

    _, challenge = pkce()
    at_local = await local.authorize(dcr_id, CLAUDE_REDIRECT, challenge)
    assert at_local.status_code == 400 and at_local.json()["error"] == "invalid_request"
    at_public = await public.authorize(local_id, OWUI_REDIRECT, challenge)
    assert at_public.status_code == 400 and at_public.json()["error"] == "invalid_request"
    assert (await public.token({"grant_type": "authorization_code", "client_id": local_id,
                                "code": "x", "code_verifier": "y" * 43,
                                "redirect_uri": OWUI_REDIRECT})).status_code == 401


async def test_dynamic_registration_is_off_locally_and_forces_the_public_zone(zones):
    public, local = zones
    assert (await local.register(OWUI_REDIRECT)).status_code == 404
    client_id = await public.register_client()
    assert public.sql("SELECT zone, registered_by FROM kh.oauth_clients WHERE client_id = %s",
                      (client_id,)) == [("public", None)]


async def test_a_token_of_the_other_zone_is_refused(zones):
    """Scenario: Token from the other zone."""
    public, local = zones
    _, public_tokens = await public.login(ALICE)
    assert await public.search_ids(public_tokens["access_token"]) == [public.doc("all")]
    assert (await local.mcp_call(public_tokens["access_token"], "search", {"query": "chunk"})).status == 401

    client_id, secret = local.insert_registered_client(OWUI_REDIRECT)
    signed = await local.sign_in(ALICE, client_id=client_id, redirect_uri=OWUI_REDIRECT)
    local_tokens = await local.tokens(signed, secret=secret)
    assert (await public.mcp_call(local_tokens["access_token"], "search", {"query": "chunk"})).status == 401
    assert (await public.refresh(client_id, local_tokens["refresh_token"])).status_code == 401


async def test_a_registered_client_is_not_purged(zones):
    """Scenario: Registered client is not purged."""
    public, _ = zones
    client_id, _ = public.insert_registered_client(OWUI_REDIRECT, zone="local")
    public.sql("UPDATE kh.oauth_clients SET created_at = now() - interval '2 hours',"
               " last_used_at = now() - interval '60 days' WHERE client_id = %s", (client_id,))
    stale = await public.register_client()  # a public registration deletes stale never-authorised clients
    public.sql("UPDATE kh.oauth_clients SET created_at = now() - interval '2 hours' WHERE client_id = %s",
               (stale,))
    await public.register_client()
    public.sql("SELECT kh.oauth_purge()")
    left = {r[0] for r in public.sql("SELECT client_id FROM kh.oauth_clients")}
    assert client_id in left and stale not in left


async def test_registered_clients_are_exempt_from_the_client_limit(zones):
    public, _ = zones
    for _i in range(3):
        public.insert_registered_client(OWUI_REDIRECT)
    # The limit counts dynamically registered clients only: three registered ones leave room for one.
    assert public.sql("SELECT kh.oauth_client_put('dcr-1', '{}'::jsonb, 1)") == [(True,)]
    assert public.sql("SELECT kh.oauth_client_put('dcr-2', '{}'::jsonb, 1)") == [(False,)]
