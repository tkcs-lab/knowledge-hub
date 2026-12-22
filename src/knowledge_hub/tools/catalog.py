"""``list_groups`` and ``list_authority``: which groups and authority categories exist (read-only)."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer
from psycopg.rows import dict_row

from knowledge_hub.auth.claims import Caller
from knowledge_hub.config import KhConfig
from knowledge_hub.directory.model import Membership
from knowledge_hub.mcp.errors import ToolCall, tool_guard
from knowledge_hub.mcp.server import Deps


def build_groups(
    config: KhConfig, membership: Membership, caller: Caller | None = None, zone: str = "public"
) -> dict[str, Any]:
    """The active groups; a local-only group only in the local zone and only to a caller who holds it."""
    emails = {login.casefold(): email for login, email in membership.people.items()}
    groups = []
    for name in sorted(config.active_groups):
        group = config.groups[name]
        if group.local_only and not (zone == "local" and caller is not None and name in caller.audiences):
            continue
        logins = sorted(membership.approvers.get(name, frozenset()))
        groups.append(
            {
                "name": name,
                "approvers": [{"login": login, "email": emails.get(login.casefold())} for login in logins],
                "approver_directory_groups": [
                    {"provider": provider, "group": ref}
                    for provider in sorted(group.directory)
                    for ref in group.directory[provider].approvers
                ],
            }
        )
    return {"groups": groups}


async def list_groups(call: ToolCall) -> dict[str, Any]:
    deps = call.deps
    membership = deps.membership.current() if deps.membership is not None else None
    if membership is None:
        membership = Membership.from_config(deps.config)
    return build_groups(deps.config, membership, call.caller, call.caller.zone)


async def list_authority(call: ToolCall) -> dict[str, Any]:
    async with call.conn.cursor(row_factory=dict_row) as cur:
        await cur.execute("SELECT name, rank, weight, description FROM kh.authority ORDER BY rank DESC, name")
        rows = await cur.fetchall()
    return {"authority": [dict(r) for r in rows]}


def register(server: MCPServer, deps: Deps) -> None:
    server.tool(
        name="list_groups",
        description=(
            "List the groups with their approvers (login and email) and the directory groups the "
            "approvers come from. Any signed-in caller may use it."
        ),
    )(tool_guard("list_groups", deps)(list_groups))
    server.tool(
        name="list_authority",
        description=(
            "List the authority categories, highest rank first, with rank, search weight and "
            "description. Use a name as min_authority or authority in search. "
            "Any signed-in caller may use it."
        ),
    )(tool_guard("list_authority", deps)(list_authority))
