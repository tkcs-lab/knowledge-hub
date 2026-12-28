"""The browser application, the read page and the MCP endpoint are switched separately (plan 151, 3.1)."""

from __future__ import annotations

import itertools
import re
import uuid
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from starlette.testclient import TestClient

from knowledge_hub.app import build_app
from knowledge_hub.config import KhConfig
from knowledge_hub.mcp.server import Deps
from knowledge_hub.ratelimit import RateLimiter
from knowledge_hub.read.app import ReadContext
from knowledge_hub.settings import Settings
from knowledge_hub.tools.sync import _review_url
from knowledge_hub.web.routes import WebContext
from knowledge_hub.websession import Signer

pytestmark = pytest.mark.unit

PUBLIC = "https://hub.example.test"
OTHER = "knowledge-hub:8080"
KEY = b"k" * 48
UUID = str(uuid.uuid4())
OAUTH_ENV = {
    "KH_PUBLIC_URL": PUBLIC,
    "KH_OIDC_ISSUER": "https://idp.example.test",
    "KH_OIDC_CLIENT_ID": "id",
    "KH_OIDC_ALLOWED_DOMAINS": "example.test",
}

# fixed application paths; the /api/v1 routes are derived from an app with the application on
WEB_PATHS = ["/auth/login", "/library", "/assets/x", "/", "/reviews", "/datasets", "/profile"]
READ_PATHS = ["/read/x", "/read/login", f"/doc/{UUID}"]
MCP_PATHS = [
    "/mcp", "/authorize", "/token", "/register", "/revoke",
    "/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource/mcp",
]


@pytest.fixture
def files(tmp_path, monkeypatch):
    for name in ("session.key", "cursor.key", "oidc.secret"):
        (tmp_path / name).write_bytes(KEY)
    for k, v in OAUTH_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("KH_OIDC_CLIENT_SECRET_FILE", str(tmp_path / "oidc.secret"))
    monkeypatch.setenv("KH_CURSOR_KEY_FILE", str(tmp_path / "cursor.key"))
    return tmp_path


def _bare(monkeypatch):
    for k in (*OAUTH_ENV, "KH_OIDC_CLIENT_SECRET_FILE", "KH_CURSOR_KEY_FILE"):
        monkeypatch.delenv(k, raising=False)


# ---- start-up errors, in the order of the plan


def test_session_key_without_the_application_switch(files, monkeypatch):
    monkeypatch.setenv("KH_SESSION_KEY_FILE", str(files / "session.key"))
    with pytest.raises(ValidationError, match="KH_SESSION_KEY_FILE is set: set KH_WEB_APP to true or false"):
        Settings()


def test_session_key_without_an_interface(files, monkeypatch):
    monkeypatch.setenv("KH_SESSION_KEY_FILE", str(files / "session.key"))
    monkeypatch.setenv("KH_WEB_APP", "false")
    with pytest.raises(ValidationError, match="KH_SESSION_KEY_FILE is set but KH_WEB_APP and KH_READ_PAGE"):
        Settings()


@pytest.mark.parametrize("name", ["KH_WEB_APP", "KH_READ_PAGE"])
def test_interface_without_sign_in_settings(files, monkeypatch, name):
    _bare(monkeypatch)
    monkeypatch.setenv(name, "true")
    with pytest.raises(ValidationError, match="need KH_PUBLIC_URL and the KH_OIDC_ settings"):
        Settings()


@pytest.mark.parametrize("name", ["KH_WEB_APP", "KH_READ_PAGE"])
def test_interface_without_the_key_file(files, monkeypatch, name):
    monkeypatch.setenv(name, "true")
    with pytest.raises(ValidationError, match="KH_SESSION_KEY_FILE is required when"):
        Settings()


def test_application_without_the_cursor_key(files, monkeypatch):
    monkeypatch.delenv("KH_CURSOR_KEY_FILE")
    monkeypatch.setenv("KH_SESSION_KEY_FILE", str(files / "session.key"))
    monkeypatch.setenv("KH_WEB_APP", "true")
    with pytest.raises(ValidationError, match="KH_CURSOR_KEY_FILE is required"):
        Settings()


def test_defaults(monkeypatch):
    s = Settings()
    assert (s.web_app, s.read_page, s.mcp, s.portal_url) == (False, False, True, None)
    assert not s.web_enabled and not s.read_enabled


def test_read_page_alone_is_enough(files, monkeypatch):
    monkeypatch.setenv("KH_SESSION_KEY_FILE", str(files / "session.key"))
    monkeypatch.setenv("KH_WEB_APP", "false")
    monkeypatch.setenv("KH_READ_PAGE", "true")
    s = Settings()
    assert s.read_enabled and not s.web_enabled and not s.review_enabled


def test_portal_url_rules(files, monkeypatch):
    monkeypatch.setenv("KH_PORTAL_URL", "")
    assert Settings().portal_url is None
    monkeypatch.setenv("KH_PORTAL_URL", "https://portal.example.test")
    assert Settings().portal_url == "https://portal.example.test"
    monkeypatch.setenv("KH_PORTAL_URL", "https://portal.example.test/x")
    with pytest.raises(ValidationError, match="KH_PORTAL_URL must be an https URL"):
        Settings()
    monkeypatch.setenv("KH_PORTAL_URL", PUBLIC)
    with pytest.raises(ValidationError, match="KH_PORTAL_URL must differ from KH_PUBLIC_URL"):
        Settings()
    monkeypatch.setenv("KH_PORTAL_URL", "https://portal.example.test")
    monkeypatch.setenv("KH_TRUST_ZONE", "local")
    monkeypatch.setenv("KH_OAUTH_DCR", "false")
    monkeypatch.setenv("KH_OAUTH_SCOPES", "kh:read")
    with pytest.raises(ValidationError, match="KH_PORTAL_URL is only for the public zone"):
        Settings()


def test_short_session_key_is_checked_first(files, monkeypatch):
    (files / "session.key").write_bytes(b"k" * 16)
    monkeypatch.setenv("KH_SESSION_KEY_FILE", str(files / "session.key"))
    with pytest.raises(ValidationError, match="must hold at least 32 bytes"):
        Settings()


# ---- routes


class _Membership:
    def audiences_for_email(self, *_a):
        return frozenset()


def _app(tmp_path, monkeypatch, *, web: bool, read: bool, mcp: bool):
    for name in ("session.key", "cursor.key", "oidc.secret"):
        (tmp_path / name).write_bytes(KEY)
    for k, v in OAUTH_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("KH_OIDC_CLIENT_SECRET_FILE", str(tmp_path / "oidc.secret"))
    monkeypatch.setenv("KH_CURSOR_KEY_FILE", str(tmp_path / "cursor.key"))
    monkeypatch.setenv("KH_ENV", "test")
    monkeypatch.setenv("KH_ALLOWED_HOSTS", f"hub.example.test,{OTHER}")
    monkeypatch.setenv("KH_MCP", "true" if mcp else "false")
    if web or read:
        monkeypatch.setenv("KH_SESSION_KEY_FILE", str(tmp_path / "session.key"))
        monkeypatch.setenv("KH_WEB_APP", "true" if web else "false")
        monkeypatch.setenv("KH_READ_PAGE", "true" if read else "false")
    settings = Settings()
    config = KhConfig.model_validate({"people": {"a": "a@example.test"}, "admins": ["a@example.test"]})
    pool = object()
    webctx = readctx = None
    if settings.web_enabled:
        webctx = WebContext(
            settings=settings, config=config, signer=Signer(KEY), key=KEY, upstream=None,
            app_pool=pool, review_pool=None, membership=_Membership(), blobs=None,
        )
    if settings.read_enabled:
        readctx = ReadContext(
            settings=settings, config=config, signer=Signer(KEY), upstream=None, membership=_Membership()
        )
    oauth = {"provider": SimpleNamespace(), "flow": SimpleNamespace()}
    deps = Deps(
        settings=settings, config=config, app_pool=pool, indexer_pool=None,
        ratelimiter=RateLimiter(1000), oauth=oauth, web=webctx, read=readctx,
    )
    return settings, deps, build_app(settings, deps)


def _statuses(app, host: str, paths: list[str]) -> dict[str, int]:
    client = TestClient(app, base_url=f"http://{host}", follow_redirects=False)
    return {p: client.get(p).status_code for p in paths}


def _api_paths() -> list[str]:
    """Every /api/v1 route of an app with the application on, path parameters filled with a stand-in."""
    import tempfile
    from pathlib import Path

    from _pytest.monkeypatch import MonkeyPatch

    with MonkeyPatch.context() as mp, tempfile.TemporaryDirectory() as tmp:
        _s, _d, app = _app(Path(tmp), mp, web=True, read=True, mcp=True)
    paths = set()
    for route in getattr(app, "app", app).routes:
        path = getattr(route, "path", "")
        if path.startswith("/api/v1/"):
            paths.add(re.sub(r"\{[^}]+\}", "x", path))
    assert len(paths) >= 10, paths
    return sorted(paths)


API_PATHS = _api_paths()


@pytest.mark.parametrize("web,read,mcp", list(itertools.product([False, True], repeat=3)))
@pytest.mark.parametrize("host", ["hub.example.test", OTHER])
def test_switched_off_paths_answer_404(tmp_path, monkeypatch, web, read, mcp, host):
    _settings, _deps, app = _app(tmp_path, monkeypatch, web=web, read=read, mcp=mcp)
    if not web:
        for path, status in _statuses(app, host, [*WEB_PATHS, *API_PATHS]).items():
            assert status == 404, path
    if not read:  # "Page off": also when the application is on
        assert _statuses(app, host, ["/read/x", "/read/login"]) == {"/read/x": 404, "/read/login": 404}
    if not read and not web:
        assert _statuses(app, host, [f"/doc/{UUID}"]) == {f"/doc/{UUID}": 404}
    if not mcp:
        for path, status in _statuses(app, host, MCP_PATHS).items():
            assert status == 404, path
        post = TestClient(app, base_url=f"http://{host}").post
        assert post("/mcp", json={}).status_code == 404
        assert post("/token", data={}).status_code == 404
        assert post("/register", json={}).status_code == 404
    else:
        assert _statuses(app, host, ["/.well-known/oauth-authorization-server"]) != {
            "/.well-known/oauth-authorization-server": 404
        }


@pytest.mark.parametrize("web,read,mcp", list(itertools.product([False, True], repeat=3)))
def test_ingest_and_health_never_depend_on_a_switch(tmp_path, monkeypatch, web, read, mcp):
    _settings, _deps, app = _app(tmp_path, monkeypatch, web=web, read=read, mcp=mcp)
    paths = [r.path for r in getattr(app, "app", app).routes if hasattr(r, "path")]
    assert "/ingest/upload" in paths and "/healthz" in paths and "/readyz" in paths
    assert ("/mcp" in paths) is mcp
    assert TestClient(app, base_url=f"http://{OTHER}").get("/healthz").status_code == 200


def test_read_page_without_the_application_serves_read_paths(tmp_path, monkeypatch):
    _s, _d, app = _app(tmp_path, monkeypatch, web=False, read=True, mcp=True)
    assert _statuses(app, "hub.example.test", ["/read/static/read.css"])["/read/static/read.css"] == 200
    assert _statuses(app, "hub.example.test", ["/library", "/api/v1/me", "/reviews"]) == {
        "/library": 404, "/api/v1/me": 404, "/reviews": 404,
    }


def test_old_document_link_redirects_to_the_citation_page(tmp_path, monkeypatch):
    _s, _d, app = _app(tmp_path, monkeypatch, web=False, read=True, mcp=True)
    client = TestClient(app, base_url="http://hub.example.test", follow_redirects=False)
    resp = client.get(f"/doc/{UUID}")
    assert resp.status_code == 307
    assert resp.headers["location"] == f"/read/doc:{UUID}"
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["referrer-policy"] == "no-referrer"
    for bad in (UUID.upper(), "nope", f"{UUID}/v/1", UUID.replace("-", "")):
        assert client.get(f"/doc/{bad}").status_code == 404, bad


def test_old_document_link_is_the_applications_when_it_is_on(tmp_path, monkeypatch):
    _s, _d, app = _app(tmp_path, monkeypatch, web=True, read=True, mcp=True)
    client = TestClient(app, base_url="http://hub.example.test", follow_redirects=False)
    assert client.get(f"/doc/{UUID}").status_code != 307


def test_old_review_links_answer_404_without_the_application(tmp_path, monkeypatch):
    _s, _d, app = _app(tmp_path, monkeypatch, web=False, read=True, mcp=True)
    assert _statuses(app, "hub.example.test", [f"/reviews/{UUID}", f"/review/{UUID}", "/review"]) == {
        f"/reviews/{UUID}": 404, f"/review/{UUID}": 404, "/review": 404,
    }


# ---- review_url


def _deps_for(**env):
    settings = Settings.model_construct(**env)
    return SimpleNamespace(settings=settings)


def test_review_url_of_the_instance_with_the_application(tmp_path, monkeypatch):
    settings, deps, _app_ = _app(tmp_path, monkeypatch, web=True, read=True, mcp=True)
    assert _review_url(deps, "r1", "pending") == f"{PUBLIC}/reviews/r1"
    assert _review_url(deps, "r1", "published") == ""


def test_review_url_points_at_the_portal_without_the_application(tmp_path, monkeypatch):
    monkeypatch.setenv("KH_PORTAL_URL", "https://portal.example.test/")  # trailing slash is refused
    with pytest.raises(ValidationError):
        _app(tmp_path, monkeypatch, web=False, read=True, mcp=True)
    monkeypatch.setenv("KH_PORTAL_URL", "https://portal.example.test")
    _s, deps, _a = _app(tmp_path, monkeypatch, web=False, read=True, mcp=True)
    assert _review_url(deps, "r1", "pending") == "https://portal.example.test/reviews/r1"


def test_review_url_is_empty_without_application_or_portal(tmp_path, monkeypatch):
    _s, deps, _a = _app(tmp_path, monkeypatch, web=False, read=True, mcp=True)
    assert _review_url(deps, "r1", "pending") == ""


def test_mcp_endpoint_off_leaves_the_application_signing_in(tmp_path, monkeypatch):
    """Scenario "MCP endpoint off": the sign-in of an enabled application is still served."""
    _s, _d, app = _app(tmp_path, monkeypatch, web=True, read=True, mcp=False)
    client = TestClient(app, base_url=f"http://{OTHER}", raise_server_exceptions=False)
    assert client.get("/auth/login").status_code != 404  # no IdP in this test: a 500 is not a 404
    assert client.get("/mcp").status_code == 404


def test_page_off_leaves_no_hub_links(tmp_path, monkeypatch):
    """Scenario "Page off": /read answers 404 and every hub link is empty."""
    from knowledge_hub.links import hub_url

    settings, _d, app = _app(tmp_path, monkeypatch, web=True, read=False, mcp=True)
    assert hub_url(settings, f"doc:{UUID}") == ""
    assert _statuses(app, "hub.example.test", [f"/read/doc:{UUID}"]) == {f"/read/doc:{UUID}": 404}


class _Worker:
    def __init__(self) -> None:
        self.started = False
        self.stopped = False
        self._stop = None

    async def run_forever(self) -> None:
        import asyncio

        self.started = True
        self._stop = asyncio.Event()
        await self._stop.wait()

    def stop(self) -> None:
        self.stopped = True
        if self._stop is not None:
            self._stop.set()


def test_background_work_with_every_interface_off(tmp_path, monkeypatch):
    """Scenario "Background work with every interface off": the lifespan runs, /healthz answers and the
    indexing worker is run."""
    settings, deps, app = _app(tmp_path, monkeypatch, web=False, read=False, mcp=False)
    worker = deps.worker = _Worker()
    with TestClient(app, base_url=f"http://{OTHER}") as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/mcp").status_code == 404
        import time

        for _ in range(100):
            if worker.started:
                break
            time.sleep(0.01)
        assert worker.started
    assert worker.stopped
