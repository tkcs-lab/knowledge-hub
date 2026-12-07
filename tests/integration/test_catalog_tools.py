"""list_groups and list_authority: open to every kh:read caller, also one in no group."""

from __future__ import annotations

import pytest

from tests.support.principals import KH_CONFIG, alice_all, dave_none, wf_token

pytestmark = pytest.mark.integration

CALLERS = [alice_all, dave_none, wf_token]


@pytest.mark.parametrize("tool", ["list_groups", "list_authority"])
async def test_same_answer_for_every_caller(mcp_client, seeded_db, tool):
    answers = []
    for who in CALLERS:
        res = await mcp_client.call(who, tool)
        assert not res.is_error, res.text
        answers.append(res.data)
    assert answers[0] == answers[1] == answers[2]


async def test_list_groups_names_every_active_group(mcp_client, seeded_db):
    res = await mcp_client.call(dave_none, "list_groups")
    names = [g["name"] for g in res.data["result"]["groups"]]
    assert names == sorted(KH_CONFIG.active_groups)


async def test_list_groups_without_repositories(mcp_client, seeded_db):
    res = await mcp_client.call(dave_none, "list_groups")
    assert not res.is_error, res.text
    for group in res.data["result"]["groups"]:
        assert set(group) == {"name", "approvers", "approver_directory_groups"}


async def test_list_repos_is_not_a_tool(mcp_client, seeded_db):
    res = await mcp_client.call(alice_all, "list_repos")
    assert res.is_error


async def test_list_authority_answers_the_categories_highest_rank_first(mcp_client, seeded_db):
    res = await mcp_client.call(dave_none, "list_authority")
    assert not res.is_error, res.text
    items = res.data["result"]["authority"]
    assert [i["name"] for i in items] == ["authoritative", "reference", "unverified"]
    assert [i["rank"] for i in items] == [3, 2, 1]
    assert set(items[0]) == {"name", "rank", "weight", "description"}
