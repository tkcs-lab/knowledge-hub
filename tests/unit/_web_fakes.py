"""Fakes shared by the web unit tests: IdP client, pools, context."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

from knowledge_hub.config import KhConfig, parse_config
from knowledge_hub.directory.model import Membership
from knowledge_hub.oauth.upstream import UpstreamError, VerifiedIdentity
from knowledge_hub.web.session import WebContext
from knowledge_hub.websession import Signer

KEY = b"k" * 40
PUBLIC = "https://hub.example.test"


class FakeUpstream:
    def __init__(self, email="ann@example.test", fail=False):
        self.email = email
        self.fail = fail

    def new_pkce(self):
        return "verifier", "challenge"

    async def authorization_url(self, state, nonce, challenge):
        self.nonce = nonce
        return f"https://idp.example.test/auth?state={state}"

    async def exchange(self, code, verifier):
        if self.fail:
            raise UpstreamError("upstream_status")
        return {"id_token": "t"}

    async def verify_id_token(self, id_token, nonce):
        return VerifiedIdentity(email=self.email, sub="s", hd=None)


class FakeConn:
    def __init__(self, log):
        self.log = log

    async def execute(self, sql, params=None):
        self.log.append((sql, params))


class FakePool:
    def __init__(self):
        self.log = []

    @asynccontextmanager
    async def connection(self, timeout=None):
        yield SimpleNamespace(
            execute=FakeConn(self.log).execute,
            transaction=lambda: _Tx(),
        )


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def make_config(**extra) -> KhConfig:
    data = {
        "people": {"ann": "ann@example.test", "bob": "bob@example.test", "cy": "cy@example.test"},
        "groups": {
            "eng": {"members": ["ann", "bob"], "approvers": ["ann"]},
            "ops": {"members": ["bob"], "approvers": ["bob"]},
        },
        "admins": ["cy@example.test"],
    }
    data.update(extra)
    return parse_config(data)


class Holder:
    def __init__(self, config):
        self.m = Membership.from_config(config)

    def current(self):
        return self.m


def make_web(config=None, upstream=None, clock=None, minutes=480, config_file=None):
    config = config or make_config()
    settings = SimpleNamespace(
        public_url=PUBLIC,
        trust_zone="public",
        session_minutes=minutes,
        config_file=config_file,
        read_session_key=lambda: KEY,
    )
    return WebContext(
        settings=settings,
        config=config,
        signer=Signer(KEY),
        key=KEY,
        upstream=upstream or FakeUpstream(),
        app_pool=FakePool(),
        review_pool=FakePool(),
        membership=Holder(config),
        now=clock or Clock(),
    )
