"""The restart after a configuration change is bounded, whatever the clients do (issue #139).

The real ``cli._serve`` with real uvicorn and the real config watcher; only the database is faked.
"""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
import time

import pytest

import knowledge_hub.app
import knowledge_hub.deps
import knowledge_hub.mcp.server
from knowledge_hub import cli
from knowledge_hub.config import load_config
from knowledge_hub.mcp.server import Deps
from knowledge_hub.settings import Settings

pytestmark = pytest.mark.unit

BASE = "people:\n  alice: alice@example.test\n"
CHANGED = BASE + "  bob: bob@example.test\n"
BIG = 30_000_000
TOOL_VERSION = "2025-06-18"
LISTEN_VERSION = "2026-07-28"


class FakePool:
    closed = False

    async def close(self):
        self.closed = True


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _settings(**kw) -> Settings:
    return Settings(env="test", oauth_dcr=False, workers=False, **kw)


class Hub:
    """``kh serve`` in the test's event loop, with probe tools and raw socket clients."""

    def __init__(self, path, port: int, settings: Settings) -> None:
        self.path = path
        self.port = port
        self.settings = settings
        self.pool = FakePool()
        self.restart = asyncio.Event()
        self.tool_started = asyncio.Event()
        self.restarted_at = 0.0
        self.writers: list[asyncio.StreamWriter] = []
        self.task: asyncio.Task | None = None

    def on_restart(self) -> None:
        self.restarted_at = time.monotonic()
        self.restart.set()

    async def start(self) -> None:
        config = load_config(self.path)
        self.task = asyncio.create_task(cli._serve(self.settings, config, self.port, self.on_restart))
        async with asyncio.timeout(10):
            while True:
                try:
                    _, writer = await asyncio.open_connection("127.0.0.1", self.port)
                except OSError:
                    assert not self.task.done(), self.task.result()
                    await asyncio.sleep(0.02)
                else:
                    writer.close()
                    return

    async def change_and_wait(self) -> tuple[int, float]:
        """Change kh.yaml; the exit code and the seconds from the restart request to the return."""
        assert self.task is not None
        self.path.write_text(CHANGED)
        code = await asyncio.wait_for(self.task, 15)
        return code, time.monotonic() - self.restarted_at

    async def connect(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        self.writers.append(writer)
        return reader, writer

    def request(self, method: str, params: dict, version: str = TOOL_VERSION) -> tuple[bytes, bytes]:
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        head = (
            "POST /mcp HTTP/1.1\r\n"
            f"host: 127.0.0.1:{self.port}\r\n"
            "content-type: application/json\r\n"
            "accept: application/json, text/event-stream\r\n"
            f"mcp-protocol-version: {version}\r\n"
            f"mcp-method: {method}\r\n"
            f"content-length: {len(body)}\r\n\r\n"
        ).encode()
        return head, body

    async def call(self, tool: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        reader, writer = await self.connect()
        head, body = self.request("tools/call", {"name": tool, "arguments": {}})
        writer.write(head + body)
        await writer.drain()
        await asyncio.wait_for(self.tool_started.wait(), 5)
        return reader, writer


async def _response(reader: asyncio.StreamReader) -> tuple[str, bytes]:
    async with asyncio.timeout(10):
        head = (await reader.readuntil(b"\r\n\r\n")).decode().lower().split("\r\n")
        length = next(int(h.split(":", 1)[1]) for h in head if h.startswith("content-length:"))
        return head[0], await reader.readexactly(length)


def _register_probes(server, hub: Hub) -> None:
    @server.tool()
    async def probe_hang() -> str:
        hub.tool_started.set()
        await asyncio.sleep(3600)
        return "never"

    @server.tool()
    async def probe_short() -> str:
        hub.tool_started.set()
        await hub.restart.wait()
        await asyncio.sleep(0.3)
        return "finished normally"

    @server.tool()
    async def probe_big() -> str:
        hub.tool_started.set()
        return "x" * BIG


@pytest.fixture(params=["public", "local"])
async def hub(request, tmp_path, monkeypatch):
    path = tmp_path / "kh.yaml"
    path.write_text(BASE)
    port = _free_port()
    settings = _settings(
        trust_zone=request.param,
        config_file=path,
        config_watch_seconds=1,
        allowed_hosts=f"127.0.0.1:{port}",
        dev_identity={"sub": "t", "principal_type": "n8n_workflow", "audiences": ["all"]},
    )
    served = Hub(path, port, settings)

    async def build_deps(settings, config):
        return Deps(settings=settings, config=config, app_pool=served.pool, indexer_pool=None)

    register = knowledge_hub.mcp.server.register_tools

    def register_with_probes(server, deps):
        register(server, deps)
        _register_probes(server, served)

    monkeypatch.setattr(knowledge_hub.deps, "build_deps", build_deps)
    monkeypatch.setattr(knowledge_hub.mcp.server, "register_tools", register_with_probes)
    monkeypatch.setattr(cli, "REQUEST_GRACE_SECONDS", 1)
    await served.start()
    try:
        yield served
    finally:
        for writer in served.writers:
            writer.transport.abort()
        if served.task is not None and not served.task.done():
            served.task.cancel()
            await asyncio.gather(served.task, return_exceptions=True)


async def test_no_client(hub):
    code, seconds = await hub.change_and_wait()
    assert code == 75
    assert seconds < 1
    assert hub.pool.closed


async def test_idle_keep_alive_client(hub):
    reader, writer = await hub.connect()
    writer.write(f"GET /mcp HTTP/1.1\r\nhost: 127.0.0.1:{hub.port}\r\n\r\n".encode())
    status, _ = await _response(reader)
    assert " 405 " in status
    code, seconds = await hub.change_and_wait()
    assert code == 75
    assert seconds < 1


async def test_listen_stream_is_refused_and_holds_nothing(hub):
    reader, writer = await hub.connect()
    meta = {
        "io.modelcontextprotocol/protocolVersion": LISTEN_VERSION,
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "1"},
    }
    head, body = hub.request("subscriptions/listen", {"notifications": {}, "_meta": meta}, LISTEN_VERSION)
    writer.write(head + body)
    async with asyncio.timeout(5):
        status = (await reader.readline()).decode()
    assert " 404 " in status
    async with asyncio.timeout(5):
        rest = await reader.readuntil(b"Method not found")
    assert rest
    code, seconds = await hub.change_and_wait()
    assert code == 75
    assert seconds < 1


async def test_running_request_finishes(hub):
    reader, _ = await hub.call("probe_short")
    answer = asyncio.create_task(_response(reader))
    code, _ = await hub.change_and_wait()
    assert code == 75
    status, body = await answer
    assert " 200 " in status
    assert b"finished normally" in body


@pytest.mark.parametrize("client", ["hung_call", "half_sent_body", "client_stops_reading"])
async def test_a_stuck_client_is_cut_off_after_the_grace(hub, client):
    if client == "hung_call":
        await hub.call("probe_hang")
    elif client == "half_sent_body":
        _, writer = await hub.connect()
        head, body = hub.request("tools/call", {"name": "probe_hang", "arguments": {}})
        writer.write(head + body[:10])
        await writer.drain()
    else:
        _, writer = await hub.connect()
        writer.transport.pause_reading()
        head, body = hub.request("tools/call", {"name": "probe_big", "arguments": {}})
        writer.write(head + body)
        await writer.drain()
        await asyncio.wait_for(hub.tool_started.wait(), 5)
    code, seconds = await hub.change_and_wait()
    assert code == 75
    assert 1 <= seconds < 3
    assert hub.pool.closed


class BusyWorker:
    stopped = False
    cancelled = False

    def stop(self):
        self.stopped = True

    async def run_forever(self):
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            self.cancelled = True
            raise


async def test_three_busy_workers_share_one_drain(tmp_path, monkeypatch):
    path = tmp_path / "kh.yaml"
    path.write_text(BASE)
    workers = [BusyWorker(), BusyWorker(), BusyWorker()]
    settings = _settings(config_file=path)
    deps = Deps(
        settings=settings,
        config=load_config(path),
        app_pool=FakePool(),
        indexer_pool=None,
        worker=workers[0],
        processing_worker=workers[1],
        enhancement_worker=workers[2],
    )
    monkeypatch.setattr(knowledge_hub.app, "DRAIN_SECONDS", 0.5)
    app = knowledge_hub.app.build_app(settings, deps)
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0)
        start = time.monotonic()
    seconds = time.monotonic() - start
    assert 0.5 <= seconds < 0.9
    assert all(w.stopped and w.cancelled for w in workers)


def test_the_deadline_ends_a_process_with_a_blocked_thread():
    code = (
        "import asyncio, time\n"
        "from knowledge_hub import cli\n"
        "cli.EXIT_DEADLINE_SECONDS = 0.5\n"
        "async def main():\n"
        "    cli._exit_deadline().start()\n"
        "    await asyncio.get_running_loop().run_in_executor(None, time.sleep, 30)\n"
        "asyncio.run(main())\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20)
    assert done.returncode == 75
    assert "leaving with code 75" in done.stderr
