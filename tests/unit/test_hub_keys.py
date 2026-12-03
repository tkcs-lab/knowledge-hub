"""Hub keys: format, parsing and the tool allowlist (plan 3.7, 3.10)."""

from __future__ import annotations

import contextlib
import hashlib
from types import SimpleNamespace

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from knowledge_hub.auth.claims import Call, Caller
from knowledge_hub.auth.keys import KEY_RE, KEY_TOOLS, WORKFLOW_URL_RE, new_key, parse_key
from knowledge_hub.config import KhConfig
from knowledge_hub.mcp import errors
from knowledge_hub.mcp.errors import TOOL_NOT_ALLOWED, ToolCall, tool_guard
from knowledge_hub.mcp.server import Deps, build_mcp
from knowledge_hub.settings import Settings


def test_new_key_format_and_hash():
    key_id, full, digest = new_key()
    assert KEY_RE.fullmatch(full)
    assert full.startswith(f"khk_{key_id}.")
    secret = full.split(".", 1)[1]
    assert len(secret) == 43
    assert digest == hashlib.sha256(secret.encode("ascii")).digest()
    assert parse_key(full) == (key_id, secret)


def test_two_keys_differ():
    a, b = new_key(), new_key()
    assert a[0] != b[0]
    assert a[1] != b[1]
    assert a[2] != b[2]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "khk_",
        "khk_abcdefghij.short",
        "khk_ABCDEFGHIJ." + "a" * 43,
        "khk_abcdefghi." + "a" * 43,
        "khk_abcdefghij" + "a" * 43,
        "khk_abcdefghij." + "a" * 44,
        "khk_abcdefghij." + "a" * 42 + "=",
        "khk_abcdef1hij." + "a" * 43,
        "kha_abcdefghij." + "a" * 43,
        "khk_abcdefghij." + "a" * 42 + "é",
        " khk_abcdefghij." + "a" * 43,
        "khk_abcdefghij." + "a" * 43 + "\n",
    ],
)
def test_parse_key_refuses(text):
    assert parse_key(text) is None


async def test_key_tools_match_registered_tools():
    deps = Deps(settings=Settings(env="test"), config=KhConfig(), app_pool=None, indexer_pool=None)
    names = {t.name for t in await build_mcp(deps).list_tools()}
    assert set(KEY_TOOLS) == names
    assert list(KEY_TOOLS) == sorted(KEY_TOOLS)


def _ctx(caller, call):
    scope = {"state": {"kh_caller": caller, "kh_call": call}}
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(scope=scope)))


def _caller(tools):
    return Caller("key:abc", "n8n_workflow", None, frozenset({"all"}), "abc", tools)


def _guarded(ran):
    deps = SimpleNamespace(ratelimiter=None, app_pool=None)

    @tool_guard("search", deps)
    async def search(call: ToolCall, query: str = "x"):
        ran.append(query)
        return "done"

    return search


async def test_tool_guard_refuses_outside_allowlist_without_calling(monkeypatch):
    ran: list[str] = []
    fn = _guarded(ran)
    ctx = _ctx(_caller(frozenset({"ingest_record"})), Call("search", {"query": "x"}))
    with pytest.raises(ToolError) as info:
        await fn(ctx, query="x")
    assert str(info.value) == TOOL_NOT_ALLOWED == "this credential may not call this tool"
    assert ran == []


@pytest.fixture
def no_db(monkeypatch):
    @contextlib.asynccontextmanager
    async def fake_tx(pool, caller, **kw):
        yield object()

    async def fake_write(deps, caller, events):
        return None

    monkeypatch.setattr(errors, "caller_tx", fake_tx)
    monkeypatch.setattr(errors, "write_events", fake_write)


@pytest.mark.parametrize("tools", [frozenset({"search"}), frozenset({"search", "usage"}), None])
async def test_tool_guard_allows_inside_allowlist_and_none(no_db, tools):
    ran: list[str] = []
    fn = _guarded(ran)
    ctx = _ctx(_caller(tools), Call("search", {"query": "x"}))
    assert await fn(ctx, query="x") == "done"
    assert ran == ["x"]


@pytest.fixture
def key_cli(monkeypatch, capsys):
    from knowledge_hub.auth import keys_cli
    from knowledge_hub.config import GroupConfig

    group = GroupConfig(members=["a"], approvers=["a"])
    cfg = KhConfig(people={"a": "a@example.test"}, groups={"all": group})
    monkeypatch.setattr(keys_cli, "load_settings", lambda: Settings(env="test"))
    monkeypatch.setattr(keys_cli, "load_config", lambda _path: cfg)

    def boom(*a, **k):
        raise AssertionError("connected")

    monkeypatch.setattr(keys_cli.psycopg.AsyncConnection, "connect", boom)

    def run(*argv):
        code = keys_cli.main(list(argv))
        return code, capsys.readouterr().out

    return keys_cli, run


@pytest.mark.parametrize("url", ["https://n8n.example.test", "https://n8n.example.test/workflow/12?x=1#a"])
def test_link_stored_and_listed(url):
    assert WORKFLOW_URL_RE.fullmatch(url)


def test_link_listed_in_header_and_json(monkeypatch, capsys):
    from knowledge_hub.auth import keys_cli

    assert keys_cli.HEADER.split("\t")[-1] == "workflow_url"

    class Conn:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def execute(self, sql, *a):
            assert "workflow_url" in sql

            class Cur:
                async def fetchall(self):
                    return [("abc", "n", "all", ["search"], None, None, "active", "https://x.test/w")]

            return Cur()

    async def connect(*a, **k):
        return Conn()

    monkeypatch.setattr(keys_cli.psycopg.AsyncConnection, "connect", connect)
    monkeypatch.setattr(keys_cli, "load_settings", lambda: Settings(env="test"))
    monkeypatch.setattr(keys_cli, "load_config", lambda _p: KhConfig())
    assert keys_cli.main(["list", "--json"]) == 0
    assert '"workflow_url": "https://x.test/w"' in capsys.readouterr().out
    assert keys_cli.main(["list"]) == 0
    assert capsys.readouterr().out.splitlines()[1].endswith("\tactive\thttps://x.test/w")


@pytest.mark.parametrize(
    "url",
    ["http://x.test/w", "https://x.test/a b", "https://x.test/w ", "https://u@x.test/w",
     "https://x.test/" + "a" * 286, "ftp://x.test"],
)
def test_bad_link(key_cli, url):
    _, run = key_cli
    code, out = run("create", "--group", "all", "--name", "n", "--workflow-url", url)
    assert code == 1
    assert out.strip() == "key: workflow-url is not valid"
