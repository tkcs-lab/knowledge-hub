"""Measures search latency with N concurrent MCP sessions (streamable HTTP, hub key from a file).

usage: bench_search.py --url URL --key-file FILE --queries-file FILE
       [--concurrency 4] [--duration 60]
The queries file holds one query per line, blank lines ignored. Each worker calls `search` in a loop,
taking the queries round robin. Prints one JSON object: requests, errors, p50_ms, p95_ms, p99_ms and
modes (the count per `mode` of the answers, `hybrid` or `keyword`).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from collections import Counter
from pathlib import Path
from typing import Any


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile, q in 0..100; 0.0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def summarise(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """samples: {"ms": float, "mode": str | None, "error": bool}; errors count but add no latency."""
    ok = [float(s["ms"]) for s in samples if not s.get("error")]
    modes = Counter(s["mode"] for s in samples if not s.get("error") and s.get("mode"))
    return {
        "requests": len(samples),
        "errors": sum(1 for s in samples if s.get("error")),
        "p50_ms": round(percentile(ok, 50), 1),
        "p95_ms": round(percentile(ok, 95), 1),
        "p99_ms": round(percentile(ok, 99), 1),
        "modes": dict(modes),
    }


def _mode(result: Any) -> str | None:
    if result.is_error:
        return None
    body = result.structured_content
    if body is None:
        body = json.loads(result.content[0].text)
    mode = body.get("mode")
    return str(mode) if mode else None


async def _worker(
    index: int, url: str, key: str, queries: list[str], deadline: float, out: list[dict[str, Any]]
) -> None:
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    headers = {"Authorization": f"Bearer {key}"}
    async with httpx2.AsyncClient(headers=headers, timeout=120) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, *_):
            async with ClientSession(read, write) as session:
                await session.initialize()
                n = index
                while time.monotonic() < deadline:
                    query = queries[n % len(queries)]
                    n += 1
                    started = time.monotonic()
                    try:
                        result = await session.call_tool("search", {"query": query})
                        mode = _mode(result)
                        error = result.is_error
                    except Exception:  # a failed call is a counted error, not a crash of the run
                        mode, error = None, True
                    out.append({"ms": (time.monotonic() - started) * 1000, "mode": mode, "error": error})


async def run(url: str, key: str, queries: list[str], concurrency: int, duration: float) -> dict[str, Any]:
    samples: list[dict[str, Any]] = []
    deadline = time.monotonic() + duration
    results = await asyncio.gather(
        *(_worker(i, url, key, queries, deadline, samples) for i in range(concurrency)),
        return_exceptions=True,
    )
    failed = sum(1 for r in results if isinstance(r, BaseException))
    summary = summarise(samples)
    summary["errors"] += failed  # a worker that could not open its session counts once
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", required=True, help="MCP endpoint, for example https://hub.example/mcp")
    parser.add_argument("--key-file", type=Path, required=True, help="file holding a hub key")
    parser.add_argument("--queries-file", type=Path, required=True, help="one query per line")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--duration", type=float, default=60, help="seconds")
    args = parser.parse_args(argv)
    queries = [q.strip() for q in args.queries_file.read_text(encoding="utf-8").splitlines() if q.strip()]
    if not queries:
        parser.error("the queries file holds no query")
    if args.concurrency < 1:
        parser.error("--concurrency must be at least 1")
    key = args.key_file.read_text(encoding="utf-8").strip()
    summary = asyncio.run(run(args.url, key, queries, args.concurrency, args.duration))
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
