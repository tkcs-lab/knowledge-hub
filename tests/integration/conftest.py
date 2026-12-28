"""Fixtures of the REST tests: the app over the migrated database with a signed browser session cookie."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable

import httpx
import psycopg
import pytest

from knowledge_hub.app import build_app
from knowledge_hub.config import parse_config
from knowledge_hub.directory.model import Membership
from knowledge_hub.mcp.server import Deps
from knowledge_hub.ratelimit import RateLimiter
from knowledge_hub.web.people import SESSION_COOKIE, SESSION_PURPOSE
from knowledge_hub.web.session import WebContext
from knowledge_hub.websession import Signer
from tests.support.blobs import MemoryBlobStore
from tests.support.pg import FRESH_DB

WEB_KEY = b"w" * 40
CURSOR_KEY = b"c" * 32
PUBLIC_URL = "https://hub.test.example"
ADMIN_URL = "https://admin.test.example"
PERSON = "pat@example.test"
EVERY_GROUP = ("all", "mgmt", "hr", "finance")
FACETS = [{"prefix": "product:", "title": "Products"}, {"prefix": "secret:", "title": "Secret"}]
LABELS = {"product:ember": "Ember", "product:flint": "Flint", "secret:plan": "Plan", "topic:a": "A"}


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: timing tests over a large data set")


class _Holder:
    def __init__(self, config):
        self.m = Membership.from_config(config)

    def current(self):
        return self.m


def web_config(groups: Iterable[str], approver_groups: Iterable[str], admin: bool):
    """People ``pat`` (the signed-in person) and ``boss`` (approver of every group pat does not approve)."""
    groups, approvers = set(groups), set(approver_groups)
    data = {
        "people": {"pat": PERSON, "boss": "boss@example.test"},
        "groups": {
            name: {
                "members": (["pat"] if name in groups or name in approvers else [])
                + ([] if name in approvers else ["boss"]),
                "approvers": ["pat"] if name in approvers else ["boss"],
            }
            for name in sorted({*EVERY_GROUP, *groups, *approvers})
        },
        "labels": LABELS,
        "admins": [PERSON] if admin else [],
        "ui": {"facets": FACETS},
    }
    return parse_config(data)


@pytest.fixture
def web_settings(db_settings, tmp_path):
    key, cursor, secret = tmp_path / "session.key", tmp_path / "cursor.key", tmp_path / "oidc.secret"
    key.write_bytes(WEB_KEY)
    cursor.write_bytes(CURSOR_KEY)
    secret.write_text("secret")
    return db_settings.model_copy(
        update={
            "env": "test",
            "public_url": PUBLIC_URL,
            "admin_url": ADMIN_URL,
            "oidc_issuer": "https://idp.test.example",
            "oidc_client_id": "kh",
            "oidc_client_secret_file": secret,
            "oidc_allowed_domains": "example.test",
            "session_key_file": key,
            "web_app": True,
            "read_page": True,
            "cursor_key_file": cursor,
            "rate_limit_per_min": 100000,
        }
    )


def ensure_groups(fresh_db, names: Iterable[str]) -> None:
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB)) as conn:
        for name in names:
            conn.execute("INSERT INTO kh.groups (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
        conn.commit()


def session_cookie(email: str = PERSON, *, iat: int | None = None) -> str:
    now = time.time()
    token = Signer(WEB_KEY).sign(SESSION_PURPOSE, {"email": email, "iat": int(iat or now)}, 3600, now)
    return f"{SESSION_COOKIE}={token}"


@pytest.fixture
def web_deps(web_settings, app_pool):
    """Callable ``(config) -> (deps, web)`` for tests that mount their own routes."""

    def make(config):
        web = WebContext(
            settings=web_settings,
            config=config,
            signer=Signer(WEB_KEY),
            key=WEB_KEY,
            upstream=None,
            app_pool=app_pool,
            review_pool=None,
            membership=_Holder(config),
            blobs=None,
        )
        deps = Deps(
            settings=web_settings,
            config=config,
            app_pool=app_pool,
            indexer_pool=None,
            ratelimiter=RateLimiter(100000),
            blobs=MemoryBlobStore(),
            web=web,
        )
        return deps, web

    return make


@pytest.fixture
async def web_client(web_settings, web_deps, fresh_db) -> Callable[..., httpx.AsyncClient]:
    """``web_client(groups, approver_groups=(), admin=False, signed_in=True)``: a client of the whole app
    whose requests carry a session cookie of the person ``pat`` holding those groups."""
    ensure_groups(fresh_db, EVERY_GROUP)
    clients: list[httpx.AsyncClient] = []

    def make(groups, approver_groups=(), admin=False, signed_in=True) -> httpx.AsyncClient:
        config = web_config(groups, approver_groups, admin)
        deps, _ = web_deps(config)
        app = build_app(web_settings, deps)
        headers = {"Cookie": session_cookie()} if signed_in else {}
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=PUBLIC_URL, headers=headers
        )
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()
