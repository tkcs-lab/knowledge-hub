"""Talks to the hub of the CI distribution job over MCP (streamable HTTP, bearer key from a file).

usage: ci_distribution_check.py (ingest|rows|document|search|search-row|search-document|dump) KEYFILE [URL]
`ingest`, `rows` and `document` write a record, two rows of the dataset `deals` and a document. A search mode
exits 1 unless a hit is what the matching write mode wrote (matched by title; hits carry no source_ref).
`dump` prints, for a fixed list of queries, the fields of every hit that every release has (id, title,
authority, snippet, revision, pages, heading path, citation) one sorted JSON line per hit and nothing that a
later release added, so that the output before and after an upgrade can be compared with `diff`.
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
ROW_TITLE = "Quagga deal"
DOC_TITLE = "Distribution upgrade note"
SEARCHES = {
    "search": ("zanzibar", TITLE),
    "search-row": ("quagga", ROW_TITLE),
    "search-document": ("okapi", DOC_TITLE),
}
DUMP_QUERIES = ("zanzibar", "quagga", "okapi", "distribution", "deal", "note", "survives")
DUMP_FIELDS = (
    "id", "title", "authority", "audience", "source", "revision", "snippet", "page_from", "page_to",
    "heading_path", "citation", "outdated", "stale",
)
WRITES: dict[str, tuple[str, dict[str, Any]]] = {
    "ingest": ("ingest_record", {
        "source": "ci", "source_ref": "ci-1", "title": TITLE, "body": BODY,
        "audience": "all", "occurred_at": "2026-01-01T00:00:00+00:00",
    }),
    "rows": ("upsert_rows", {
        "dataset": "deals", "audience": "all",
        "rows": json.dumps([
            {"key": "k1", "source_updated_at": "2026-01-01T00:00:00+00:00",
             "fields": {"name": ROW_TITLE, "amount": 12.5}},
            {"key": "k2", "source_updated_at": "2026-01-02T00:00:00+00:00",
             "fields": {"name": "Second deal", "amount": None}},
        ]),
    }),
    "document": ("sync_document", {
        "source": "ci-docs", "source_ref": "note.md", "title": DOC_TITLE,
        "body": "# Note\n\nThe okapi paragraph survives the upgrade and the rollback.\n",
    }),
}


def _payload(result: Any) -> dict[str, Any]:
    if result.is_error:
        raise SystemExit(f"tool error: {result.content}")
    if result.structured_content is not None:
        return dict(result.structured_content)
    return json.loads(result.content[0].text)


async def dump(session: ClientSession) -> int:
    lines: list[str] = []
    for query in DUMP_QUERIES:
        out = _payload(await session.call_tool("search", {"query": query, "audience": "all"}))
        for hit in out.get("hits", []):
            shown = {name: hit.get(name) for name in DUMP_FIELDS}
            lines.append(json.dumps({"query": query, **shown}, sort_keys=True, ensure_ascii=False))
    if not lines:
        print("dump: no hit at all", file=sys.stderr)
        return 1
    print("\n".join(sorted(lines)))
    return 0


async def run(mode: str, key: str, url: str) -> int:
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx2.AsyncClient(headers=headers, timeout=60) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, *_):
            async with ClientSession(read, write) as session:
                await session.initialize()
                if mode == "dump":
                    return await dump(session)
                if mode in WRITES:
                    tool, args = WRITES[mode]
                    out = _payload(await session.call_tool(tool, args))
                    print(f"{mode}:", out.get("id") or json.dumps(out))
                    return 0
                query, title = SEARCHES[mode]
                hits: list[dict[str, Any]] = []
                for _ in range(24):  # the hub's worker embeds a new record asynchronously
                    found = await session.call_tool("search", {"query": query, "audience": "all"})
                    out = _payload(found)
                    hits = out.get("hits", [])
                    if any(h.get("title") == title for h in hits):
                        print(f"{mode}: ok ({len(hits)} hits)")
                        return 0
                    await asyncio.sleep(5)
                print(f"{mode}: no hit titled {title!r} among {len(hits)} hits", file=sys.stderr)
                return 1


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4) or argv[1] not in (*WRITES, *SEARCHES, "dump"):
        print(__doc__, file=sys.stderr)
        return 2
    with open(argv[2], encoding="utf-8") as fh:
        key = fh.read().strip()
    url = argv[3] if len(argv) == 4 else "http://127.0.0.1:8080/mcp"
    return asyncio.run(run(argv[1], key, url))


if __name__ == "__main__":
    sys.exit(main(sys.argv))
