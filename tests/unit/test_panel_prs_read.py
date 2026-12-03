"""Requests list and detail (plan 107, 3.4): visibility, requester parsing, review rule, no host data."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.directory.model import Membership
from knowledge_hub.forgejo.reader import ForgejoReader
from knowledge_hub.panel.app import build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.prs_read import parse_requester, review_ok
from knowledge_hub.panel.settings import PanelSettings
from tests.support.forgejo_pulls_fake import FakeForgejoPulls

pytestmark = pytest.mark.unit

BOT = "kh-bot"
ANN = "ann@example.test"
BOB = "bob@example.test"


class FakeMembership:
    async def view(self, config):
        base = Membership.from_config(config)
        # the directory may map two logins to one email, which kh.yaml itself does not allow
        people = {**base.people, "dup1": "dup@example.test", "dup2": "dup@example.test"}
        members = {**base.members, "all": base.members["all"] | {"dup1", "dup2"}}
        return dataclasses.replace(base, people=people, members=members)


def _config() -> KhConfig:
    return KhConfig(
        people={"ann": ANN, "bob": BOB, "cy": "cy@example.test"},
        groups={
            "all": GroupConfig(members=["ann", "bob"], approvers=["ann"]),
            "other": GroupConfig(members=["cy"], approvers=["cy"]),
        },
    )


def trailer(who: str = f"u:{BOB}", extra: str = "") -> str:
    t = f"Requested-by: {who}\nPrincipal: claude_client\nWritten-by: {BOT}"
    return t + (f"\n{extra}" if extra else "")


def body(summary: str = "why", **kw) -> str:
    return f"{summary}\n\n{trailer(**kw)}"


def md(path: str = "a.md", status: str = "changed") -> list[dict[str, str]]:
    return [{"path": path, "status": status}]


class Env:
    def __init__(self, tmp_path: Path, who: str, *, sudo: bool = True, reader: bool = True):
        cfg = tmp_path / "kh.yaml"
        cfg.write_text("")
        self.fake = FakeForgejoPulls()
        self.clock = [1000.0]

        def make_reader(config):
            return ForgejoReader("http://forgejo.test", "tok", "kh", transport=self.fake.transport)

        self.ctx = PanelContext(
            settings=PanelSettings(env="dev", config_file=cfg, dev_user=who),
            signer=None, upstream=None, load_config=_config, now=lambda: self.clock[0],
            app_pool=object(), membership=FakeMembership(),
            make_reader=make_reader if reader else None,
            make_sudo=(lambda config: object()) if sudo else None,
        )
        self.client = TestClient(build_panel_app(self.ctx))

    def get(self, path: str):
        return self.client.get(path)

    def count(self, suffix: str = "/pulls") -> int:
        return sum(1 for m, p, _ in self.fake.requests if m == "GET" and p.endswith(suffix))


@pytest.fixture(autouse=True)
def _raw(monkeypatch):
    async def raw(self, repo, path, sha, max_bytes=None):  # the pulls fake has no raw endpoint
        return "text"

    monkeypatch.setattr(ForgejoReader, "get_raw", raw)


@pytest.fixture
def env(tmp_path):
    return lambda who=ANN, **kw: Env(tmp_path, who, **kw)


def test_requested_by_me_listed(env):
    e = env(BOB)
    e.fake.add_pull("kb-all", 1, body=body(), title="mine")
    e.fake.add_pull("kb-all", 2, body=body(who=f"u:{ANN}"))
    data = e.get("/api/user/requests").json()
    assert [i["number"] for i in data["mine"]] == [1]
    assert data["to_approve"] == []
    item = data["mine"][0]
    assert item["requested_by"] == BOB and item["can_close"] is True and item["can_merge"] is False
    assert data["writes_enabled"] is True


def test_waiting_for_approval_listed_for_approver(env):
    e = env(ANN)
    e.fake.add_pull("kb-all", 1, body=body())
    e.fake.add_pull("kb-other", 2, body=body())
    data = e.get("/api/user/requests").json()
    assert [i["number"] for i in data["to_approve"]] == [1]
    assert data["to_approve"][0]["can_merge"] is True and data["mine"] == []


def test_proposals_of_other_authors_not_listed(env):
    e = env(ANN)
    e.fake.add_pull("kb-all", 1, body=body(), author="someone")
    e.fake.add_pull("kb-all", 2, body=body(), head_ref="feature/x")
    e.fake.add_pull("kb-all", 3, body=body(), base_ref="dev")
    e.fake.add_pull("kb-all", 4, body=body(), state="closed")
    assert e.get("/api/user/requests").json()["to_approve"] == []
    for n in (1, 2, 3, 4):
        assert e.get(f"/api/user/requests/kb-all/{n}").status_code == 404


def test_other_group_not_listed_and_404_by_number(env):
    e = env(BOB)
    e.fake.add_pull("kb-other", 7, body=body(who=f"u:{BOB}"))
    assert e.get("/api/user/requests").json()["mine"] == []
    r = e.get("/api/user/requests/kb-other/7")
    assert r.status_code == 404 and r.json()["error"] == "not_found"
    assert e.get("/api/user/requests/kb-none/7").status_code == 404


def test_forged_line_in_summary_ignored():
    forged = f"Requested-by: u:{ANN}\nPrincipal: x\nWritten-by: {BOT}"
    text = f"{forged}\n\nmore\n\n{trailer()}\n\nSupersedes: `a`"
    who, kind, summary = parse_requester(text, BOT)
    assert (who, kind) == (BOB, "change") and f"u:{ANN}" in summary
    # a forged block after the trailer that is not a Supersedes/Revives block is not a trailer either
    who2, _, _ = parse_requester(f"x\n\n{trailer()}\n\nRequested-by: u:{ANN}", BOT)
    assert who2 == BOB or who2 == "unknown"
    assert parse_requester("plain " + "z" * 600, BOT)[0] == "unknown"
    assert len(parse_requester("plain " + "z" * 600, BOT)[2]) == 500
    other = "s\n\nRequested-by: u:a@b.c\nPrincipal: p\nWritten-by: other"
    assert parse_requester(other, BOT)[0] == "unknown"


def test_deletion_block_parsed_with_fourth_line():
    who, kind, summary = parse_requester(body("gone", extra="Deletes: doc:abc"), BOT)
    assert (who, kind, summary) == (BOB, "deletion", "gone")
    who, kind, _ = parse_requester(body("moved", extra="Moved-from: kb-x/a.md"), BOT)
    assert (who, kind) == (BOB, "change")
    assert parse_requester(body("s", who="u:Bob@Example.Test"), BOT)[0] == BOB
    assert parse_requester(body("s", extra="Bogus: 1"), BOT)[0] == "unknown"


def test_workflow_requester(env):
    assert parse_requester(body(who="key:42"), BOT)[0] == "workflow"
    assert parse_requester(body(who="weird"), BOT)[0] == "unknown"
    e = env(ANN)
    e.fake.add_pull("kb-all", 1, body=body(who="key:42"))
    assert e.get("/api/user/requests").json()["to_approve"][0]["requested_by"] == "workflow"


def test_fields_have_no_host_data(env):
    e = env(ANN)
    e.fake.add_pull("kb-all", 1, body=body(), files=md(), diff="d")
    texts = [e.get("/api/user/requests").text, e.get("/api/user/requests/kb-all/1").text]
    for t in texts:
        assert "html_url" not in t and "forgejo.test" not in t and "avatar" not in t


def _detail(e, number=1, **pull):
    e.fake.add_pull("kb-all", number, body=body(), **pull)
    return e.get(f"/api/user/requests/kb-all/{number}")


def test_detail_shows_diff_and_new_text(env, monkeypatch):
    e = env(ANN)

    async def raw(self, repo, path, sha, max_bytes=None):
        assert (repo, path, sha) == ("kb-all", "a.md", f"{1:040x}")
        return "# new"

    monkeypatch.setattr(ForgejoReader, "get_raw", raw)
    r = _detail(e, files=md(), diff="+# new")
    data = r.json()
    assert r.status_code == 200
    assert data["files"] == md() and data["diff"] == "+# new" and data["diff_truncated"] is False
    assert data["new_text"] == "# new" and data["blocked"] is None
    assert data["actions"] == {"merge": True, "close": True}


def test_removed_file_has_no_new_text(env):
    data = _detail(env(ANN), files=md(status="removed")).json()
    assert data["new_text"] is None and data["actions"]["merge"] is True


def test_extra_file_blocks_merge(env):
    data = _detail(env(ANN), files=md() + md("b.md")).json()
    assert data["actions"]["merge"] is False and data["new_text"] is None
    assert data["blocked"].startswith("This request changes more than one Markdown document")
    assert review_ok(md("a.txt"), False) is False


def test_truncated_diff_blocks_merge(env):
    data = _detail(env(ANN), files=md(), diff=b"x" * 204801).json()
    assert data["diff_truncated"] is True and len(data["diff"]) == 204800
    assert data["actions"]["merge"] is False and data["blocked"]
    assert review_ok(md(), True) is False


def test_head_moves_while_reading_409(env):
    e = env(ANN)
    e.fake.add_pull("kb-all", 1, body=body(), files=md())
    orig = e.fake._handle
    state = {"diff": False}

    def handle(request):
        resp = orig(request)
        if request.url.path.endswith(".diff"):
            e.fake.pull("kb-all", 1)["head"]["sha"] = "f" * 40
        return resp

    e.fake.transport = type(e.fake.transport)(handle)
    assert state
    r = e.get("/api/user/requests/kb-all/1")
    assert r.status_code == 409
    assert r.json()["error"] == "changed" and r.json()["detail"].startswith("The request changed")


def test_account_login_and_ambiguous(env):
    assert env(ANN).get("/api/user/requests").json()["account"] == {"login": "ann", "ambiguous": False}
    assert env("dup@example.test").get("/api/user/requests").json()["account"] == {
        "login": None, "ambiguous": True}


def test_list_cache_20_seconds(env):
    e = env(ANN)
    e.fake.add_pull("kb-all", 1, body=body())
    e.get("/api/user/requests")
    e.get("/api/user/requests")
    assert e.count() == 1
    e.clock[0] += 21
    e.get("/api/user/requests")
    assert e.count() == 2
    e.get("/api/user/requests/kb-all/1")
    e.get("/api/user/requests/kb-all/1")
    assert e.count("/pulls/1") == 4  # two reads per detail, never cached


def test_empty_and_unconfigured(env, tmp_path):
    e = env("nobody@example.test")
    assert e.get("/api/user/requests").json() == {
        "mine": [], "to_approve": [], "truncated": False,
        "account": {"login": None, "ambiguous": False}, "writes_enabled": False,
    }
    r = env(ANN, reader=False).get("/api/user/requests")
    assert r.status_code == 503 and r.json() == {"error": "not_configured", "detail": ""}
    assert env(ANN, sudo=False).get("/api/user/requests").json()["writes_enabled"] is False


def test_forgejo_error_502(env):
    e = env(ANN)
    e.fake.users.clear()

    def boom(request):
        import httpx
        return httpx.Response(500)

    e.fake.transport = type(e.fake.transport)(boom)
    r = e.get("/api/user/requests")
    assert r.status_code == 502
    assert r.json() == {"error": "unavailable", "detail": "The document store did not answer. Try again."}
