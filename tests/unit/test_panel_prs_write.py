"""Accept, Decline and Withdraw (plan 107, 3.5): order, outcomes, fixed texts, audit line."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.directory.model import Membership
from knowledge_hub.forgejo.reader import ForgejoReader
from knowledge_hub.forgejo.sudo import ForgejoSudo
from knowledge_hub.panel import gate
from knowledge_hub.panel.app import build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.settings import PanelSettings
from tests.support.forgejo_pulls_fake import FakeForgejoPulls

pytestmark = pytest.mark.unit

BOT = "kh-bot"
ANN = "ann@example.test"
BOB = "bob@example.test"
HEADERS = {"Origin": "http://testserver", "Content-Type": "application/json"}
SHA = f"{1:040x}"
MERGE = "/api/user/requests/kb-all/1/merge"
CLOSE = "/api/user/requests/kb-all/1/close"


class FakeMembership:
    extra: dict[str, str] = {}

    async def view(self, config):
        base = Membership.from_config(config)
        people = {**base.people, "dup1": "dup@example.test", "dup2": "dup@example.test", **self.extra}
        extra = frozenset(self.extra)
        members = {**base.members, "all": base.members["all"] | {"dup1", "dup2"} | extra}
        approvers = {**base.approvers, "all": base.approvers["all"] | extra}
        return dataclasses.replace(base, people=people, members=members, approvers=approvers)


def _config() -> KhConfig:
    return KhConfig(
        people={"ann": ANN, "bob": BOB},
        groups={"all": GroupConfig(members=["ann", "bob"], approvers=["ann"])},
    )


def trailer(who: str = f"u:{BOB}") -> str:
    return f"why\n\nRequested-by: {who}\nPrincipal: claude_client\nWritten-by: {BOT}"


class Env:
    def __init__(self, tmp_path: Path, who: str, *, sudo: bool = True, sudo_mode: str = "honour", extra=None):
        cfg = tmp_path / "kh.yaml"
        cfg.write_text("")
        self.fake = FakeForgejoPulls(sudo_mode=sudo_mode)
        self.fake.add_user("ann", ANN)
        self.fake.add_user("bob", BOB)
        self.fake.approvers["kb-all"] = {"ann"}
        self.fake.add_pull(
            "kb-all", 1, body=trailer(), files=[{"path": "a.md", "status": "changed"}], diff="d"
        )
        FakeMembership.extra = extra or {}

        def make_reader(config):
            return ForgejoReader("http://forgejo.test", "tok", "kh", transport=self.fake.transport)

        def make_sudo(config):
            return ForgejoSudo(
                "http://forgejo.test", "adm", "kh", frozenset({BOT, "kh-indexer"}),
                transport=self.fake.transport,
            )

        self.ctx = PanelContext(
            settings=PanelSettings(env="dev", config_file=cfg, dev_user=who),
            signer=None, upstream=None, load_config=_config, now=lambda: 1000.0,
            app_pool=object(), membership=FakeMembership(),
            make_reader=make_reader, make_sudo=make_sudo if sudo else None,
        )
        self.client = TestClient(build_panel_app(self.ctx))

    def post(self, path: str, body=None):
        return self.client.post(path, headers=HEADERS, json=body if body is not None else {"head_sha": SHA})

    def posts(self, suffix: str) -> int:
        return sum(1 for m, p, _ in self.fake.requests if m in ("POST", "PATCH") and p.endswith(suffix))


@pytest.fixture
def env(tmp_path):
    return lambda who=ANN, **kw: Env(tmp_path, who, **kw)


def audit_lines(capsys) -> list[dict]:
    return [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith('{"ts"')]


def test_approver_merges(env, capsys):
    e = env()
    r = e.post(MERGE)
    assert r.status_code == 200 and r.json() == {"state": "merged"}
    assert e.fake.merged_by("kb-all", 1) == "ann"
    (line,) = audit_lines(capsys)
    assert {k: line[k] for k in ("email", "login", "repo", "number", "head_sha", "action", "outcome")} == {
        "email": ANN, "login": "ann", "repo": "kb-all", "number": 1, "head_sha": SHA,
        "action": "merge", "outcome": "merged",
    }


def test_head_moved_409(env):
    e = env()
    e.fake.pull("kb-all", 1)["head"]["sha"] = f"{2:040x}"
    r = e.post(MERGE)
    assert r.status_code == 409 and r.json()["error"] == "changed"
    assert r.json()["detail"].startswith("The request changed")
    assert e.posts("/merge") == 0


def test_not_an_approver_403_and_no_merge_call(env):
    e = env(BOB)
    r = e.post(MERGE)
    assert r.status_code == 403 and r.json() == {"error": "forbidden", "detail": "You may not do this."}
    assert e.posts("/merge") == 0


def test_host_refuses_fixed_text(env):
    e = env()
    e.fake.pulls[("kb-all", 1)]["mergeable"] = False
    r = e.post(MERGE)
    assert r.status_code == 409 and r.json()["error"] == "refused"
    assert r.json()["detail"].startswith("The document store refused this.")
    assert "405" not in r.text and "forgejo" not in r.text.lower()


def test_no_account_409(env):
    e = env()
    del e.fake.users["ann"]
    r = e.post(MERGE)
    assert r.status_code == 409 and r.json()["error"] == "no_account"
    assert e.posts("/merge") == 0


def test_two_logins_403(env):
    e = env("dup@example.test")
    e.fake.pull("kb-all", 1)["body"] = trailer("u:dup@example.test")
    r = e.post(CLOSE, {"comment": ""})
    assert r.status_code == 403 and r.json()["error"] == "forbidden"
    assert e.posts("1") == 0


def test_reserved_login_403(env):
    e = env("root@example.test", extra={BOT: "root@example.test"})
    e.fake.add_user(BOT, "root@example.test")
    e.fake.approvers["kb-all"].add(BOT)
    r = e.post(MERGE)
    assert r.status_code == 403 and r.json()["error"] == "forbidden"
    assert e.posts("/merge") == 0


def test_site_admin_403(env):
    e = env()
    e.fake.users["ann"]["is_admin"] = True
    assert e.post(MERGE).status_code == 403
    assert e.posts("/merge") == 0


def test_sudo_ignored_403(env):
    e = env(sudo_mode="ignore")
    assert e.post(MERGE).status_code == 403
    assert e.posts("/merge") == 0


def test_not_reviewable_409(env):
    e = env()
    e.fake.pulls[("kb-all", 1)]["files"] = []
    r = e.post(MERGE)
    assert r.status_code == 409 and r.json()["error"] == "not_reviewable"
    assert e.posts("/merge") == 0


def test_old_session_401_reauth(env, monkeypatch):
    e = env()
    monkeypatch.setattr(gate, "current_person", lambda request, ctx: gate.Person(ANN, False, 0))
    e.ctx.now = lambda: 1000000.0
    r = e.post(MERGE)
    assert r.status_code == 401 and r.json()["error"] == "reauth"
    assert e.fake.requests == []


def test_withdraw_by_requester_with_comment(env, capsys):
    e = env(BOB)
    r = e.post(CLOSE, {"comment": "changed my mind\nsorry"})
    assert r.status_code == 200 and r.json() == {"state": "closed"}
    assert e.fake.pull("kb-all", 1)["state"] == "closed"
    assert e.fake.comments == [("kb-all", 1, "changed my mind\nsorry\n\nvia kh dashboard")]
    assert e.fake.merged_by("kb-all", 1) is None
    assert audit_lines(capsys)[-1]["action"] == "close"


def test_close_by_non_requester_non_approver_403(env):
    e = env(BOB)
    e.fake.pull("kb-all", 1)["body"] = trailer(f"u:{ANN}")
    r = e.post(CLOSE, {"comment": ""})
    assert r.status_code == 403
    assert e.fake.pull("kb-all", 1)["state"] == "open"


def test_unknown_number_404_alike_for_other_group(env):
    e = env()
    a = e.post("/api/user/requests/kb-all/99/merge")
    b = e.post("/api/user/requests/kb-other/1/merge")
    assert a.status_code == b.status_code == 404
    assert a.json() == b.json() == {"error": "not_found", "detail": ""}


def test_merge_body_is_fixed(env):
    e = env()
    e.post(MERGE, {"head_sha": SHA})
    (body,) = [b for b in e.fake.bodies if "Do" in b]
    assert body == {
        "Do": "merge", "head_commit_id": SHA, "MergeMessageField": f"Merged via the kh dashboard by {ANN}"
    }
    assert e.post(MERGE, {"head_sha": SHA, "Do": "squash"}).status_code == 400


def test_bad_args(env):
    e = env()
    for body in ({}, {"head_sha": "ABC"}, {"head_sha": "A" * 40}):
        r = e.post(MERGE, body)
        assert r.status_code == 400 and r.json() == {"error": "bad_args", "detail": "head_sha"}
    r = e.post(CLOSE, {"comment": "x" * 1001})
    assert r.status_code == 400 and r.json()["detail"] == "comment"
    assert e.post(CLOSE, {"comment": "a\x00b"}).status_code == 400
    assert e.posts("/merge") == 0


def test_not_configured_503(env):
    e = env(sudo=False)
    r = e.post(MERGE)
    assert r.status_code == 503 and r.json()["error"] == "not_configured"
    assert e.posts("/merge") == 0


def test_audit_line_for_refusal(env, capsys):
    e = env(BOB)
    e.post(MERGE)
    (line,) = audit_lines(capsys)
    assert line["login"] == "" and line["outcome"] == "forbidden" and line["action"] == "merge"
    assert line["email"] == BOB and line["head_sha"] == SHA and line["number"] == 1


def test_close_with_comment_prints_comment_and_close_lines(env, capsys):
    e = env(BOB)
    assert e.post(CLOSE, {"comment": "bye"}).status_code == 200
    lines = audit_lines(capsys)
    assert [(x["action"], x["outcome"], x["login"]) for x in lines] == [
        ("comment", "commented", "bob"),
        ("close", "closed", "bob"),
    ]


def test_close_without_comment_prints_one_line(env, capsys):
    e = env(BOB)
    assert e.post(CLOSE, {}).status_code == 200
    (line,) = audit_lines(capsys)
    assert (line["action"], line["outcome"]) == ("close", "closed")


def test_failed_comment_is_audited_and_request_stays_open(env, capsys, monkeypatch):
    from knowledge_hub.forgejo.reader import ForgejoError

    async def boom(self, *args, **kwargs):
        raise ForgejoError("down")

    monkeypatch.setattr(ForgejoSudo, "comment", boom)
    e = env(BOB)
    r = e.post(CLOSE, {"comment": "bye"})
    assert r.status_code == 502
    assert e.fake.pull("kb-all", 1)["state"] == "open"
    lines = audit_lines(capsys)
    assert [(x["action"], x["outcome"]) for x in lines] == [
        ("comment", "unavailable"),
        ("close", "unavailable"),
    ]


def test_non_ascii_digit_number_is_audited_not_a_500(env, capsys):
    e = env()
    r = e.post("/api/user/requests/kb-all/²/merge")
    assert r.status_code in (400, 404)
    (line,) = audit_lines(capsys)
    assert line["number"] == "²" and line["action"] == "merge"


def test_refused_comment_is_audited_as_forbidden_and_close_is_forbidden(env, capsys, monkeypatch):
    from knowledge_hub.forgejo.sudo import SudoRefused

    async def refuse(self, *args, **kwargs):
        raise SudoRefused("forbidden")

    monkeypatch.setattr(ForgejoSudo, "comment", refuse)
    e = env(BOB)
    r = e.post(CLOSE, {"comment": "bye"})
    assert r.status_code == 403
    assert e.fake.pull("kb-all", 1)["state"] == "open"
    lines = audit_lines(capsys)
    assert [(x["action"], x["outcome"]) for x in lines] == [
        ("comment", "forbidden"),
        ("close", "forbidden"),
    ]
