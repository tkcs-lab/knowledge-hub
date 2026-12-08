"""Talks to the hub of the CI distribution job over MCP (streamable HTTP, bearer key from a file).

usage: ci_distribution_check.py (ingest|search) KEYFILE [URL]
`search` exits 1 unless a hit is the record `ingest` wrote (matched by title; hits carry no source_ref).
"""
from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

TITLE = "ci-1 distribution check"
BODY = "The distribution pipeline marker zanzibar survives backup and restore."


def _payload(result: Any) -> dict[str, Any]:
    if result.is_error:
        raise SystemExit(f"tool error: {result.content}")
    if result.structured_content is not None:
        return dict(result.structured_content)
    return json.loads(result.content[0].text)


async def run(mode: str, key: str, url: str) -> int:
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx2.AsyncClient(headers=headers, timeout=60) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, *_):
            async with ClientSession(read, write) as session:
                await session.initialize()
                if mode == "ingest":
                    args = {
                        "source": "ci", "source_ref": "ci-1", "title": TITLE, "body": BODY,
                        "audience": "all", "occurred_at": "2026-01-01T00:00:00+00:00",
                    }
                    out = _payload(await session.call_tool("ingest_record", args))
                    print("ingest:", out.get("id"), "existed" if out.get("existed") else "new")
                    return 0
                hits: list[dict[str, Any]] = []
                for _ in range(24):  # the hub's worker embeds a new record asynchronously
                    found = await session.call_tool("search", {"query": "zanzibar", "audience": "all"})
                    out = _payload(found)
                    hits = out.get("hits", [])
                    if any(h.get("title") == TITLE for h in hits):
                        print(f"search: ok ({len(hits)} hits)")
                        return 0
                    await asyncio.sleep(5)
                print(f"search: no hit titled {TITLE!r} among {len(hits)} hits", file=sys.stderr)
                return 1


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4) or argv[1] not in ("ingest", "search"):
        print(__doc__, file=sys.stderr)
        return 2
    with open(argv[2], encoding="utf-8") as fh:
        key = fh.read().strip()
    url = argv[3] if len(argv) == 4 else "http://127.0.0.1:8080/mcp"
    return asyncio.run(run(argv[1], key, url))


if __name__ == "__main__":
    sys.exit(main(sys.argv))
