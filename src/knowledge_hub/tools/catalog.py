"""``list_groups`` and ``list_repos``: which groups and repos exist (read-only, not limited by group)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from mcp.server.mcpserver import MCPServer

from knowledge_hub.catalog_view import build_groups, build_repos
from knowledge_hub.directory.model import Membership
from knowledge_hub.mcp.errors import ToolCall, tool_guard
from knowledge_hub.mcp.server import Deps

__all__ = ("build_groups", "build_repos", "list_groups", "list_repos", "read_index_state", "register")

log = logging.getLogger(__name__)


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


async def read_index_state(pool: Any) -> tuple[dict[str, tuple[str | None, str | None]], dict[str, int]]:
    """``(state, counts)``: the same two reads as the panel, on the indexer pool."""
    async with pool.connection() as conn:
        await conn.execute("SET TRANSACTION READ ONLY")
        try:
            rows = await (
                await conn.execute("SELECT repo, last_indexed_sha, indexed_at FROM kh.repo_state")
            ).fetchall()
            count_rows = await (
                await conn.execute("SELECT repo, count(*) FROM kh.documents GROUP BY repo")
            ).fetchall()
        finally:
            await conn.rollback()
    return {repo: (sha, _iso(at)) for repo, sha, at in rows}, {repo: n for repo, n in count_rows}


async def list_groups(call: ToolCall) -> dict[str, Any]:
    deps = call.deps
    membership = deps.membership.current() if deps.membership is not None else None
    if membership is None:
        membership = Membership.from_config(deps.config)
    return build_groups(deps.config, membership)


async def list_repos(call: ToolCall) -> dict[str, Any]:
    deps = call.deps
    state = counts = None
    if deps.indexer_pool is not None:
        try:
            state, counts = await read_index_state(deps.indexer_pool)
        except Exception:
            log.exception("list_repos: reading the index state failed")
            state = counts = None
    return build_repos(deps.config, state, counts)


def register(server: MCPServer, deps: Deps) -> None:
    server.tool(
        name="list_groups",
        description=(
            "List the groups with their repo, Slack channel and approvers (login and email) and the "
            "directory groups the approvers come from. Any signed-in caller may use it."
        ),
    )(tool_guard("list_groups", deps)(list_groups))
    server.tool(
        name="list_repos",
        description=(
            "List the indexed repos with their kind (group or tech), the audience that reads them, the "
            "directories and labels of tech repos and the index state (documents, last indexed commit "
            "and time). Any signed-in caller may use it."
        ),
    )(tool_guard("list_repos", deps)(list_repos))
