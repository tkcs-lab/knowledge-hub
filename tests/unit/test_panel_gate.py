"""Route audiences, the person gate, the write limits and the recent sign-in rule (plan 107, 3.1)."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from knowledge_hub.config import GroupConfig, KhConfig
from knowledge_hub.panel import app as app_mod
from knowledge_hub.panel.app import build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.gate import (
    AudienceRoute,
    Person,
    Reauth,
    mark,
    require_recent,
)
from knowledge_hub.panel.settings import PanelSettings

pytestmark = pytest.mark.unit

AUDIENCES = {"public", "user", "admin"}
HEADERS = {"Origin": "http://testserver", "Content-Type": "application/json"}


def _config() -> KhConfig:
    return KhConfig(
        people={"a": "a@example.test"},
        groups={"all": GroupConfig(members=["a"], approvers=["a"])},
        admins=["a@example.test"],
    )


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _ctx(tmp_path: Path, clock: Clock | None = None, **who: str) -> PanelContext:
    cfg = tmp_path / "kh.yaml"
    cfg.write_text("")
    return PanelContext(
        settings=PanelSettings(env="dev", config_file=cfg, **who),
        signer=None,
        upstream=None,
        load_config=_config,
        now=clock or Clock(),
    )


async def _ok(request: Request):
    return JSONResponse({"ok": True})


async def _bare_ok(request: Request):
    return JSONResponse({"ok": True})


def _extra(ctx: PanelContext):
    from starlette.routing import Route

    return [
        *mark([Route("/api/user/write", _ok, methods=["POST"])], "user"),
        *mark([Route("/api/user/read", _ok, methods=["GET"])], "user"),
        Route("/api/bare", _bare_ok, methods=["GET"]),  # no audience: counts as admin
    ]


def _client(tmp_path: Path, monkeypatch, clock: Clock | None = None, **who: str) -> TestClient:
    monkeypatch.setattr(app_mod, "ROUTE_BUILDERS", (*app_mod.ROUTE_BUILDERS, _extra))
    return TestClient(build_panel_app(_ctx(tmp_path, clock, **who)), raise_server_exceptions=False)


def test_every_route_has_an_audience(tmp_path):
    app = build_panel_app(_ctx(tmp_path, dev_admin="a@example.test"))
    assert app.routes
    for route in app.routes:
        assert isinstance(route, AudienceRoute), route.path
        assert route.audience in AUDIENCES, route.path


def test_user_audience_routes_are_under_api_user_or_me_logout(tmp_path):
    app = build_panel_app(_ctx(tmp_path, dev_admin="a@example.test"))
    for route in app.routes:
        if route.audience == "user":
            assert route.path.startswith("/api/user/") or route.path in ("/api/me", "/api/logout")
    paths = {r.path: r.audience for r in app.routes}
    assert paths["/api/me"] == "user" and paths["/api/logout"] == "user"
    assert paths["/"] == "public" and paths["/healthz"] == "public"
    assert paths["/auth/login"] == "public" and paths["/auth/callback"] == "public"
    assert paths["/api/health"] == "admin" and paths["/api/ops"] == "admin"


def test_me_is_user_audience(tmp_path):
    ctx = _ctx(tmp_path, dev_user="bob@example.test")
    client = TestClient(build_panel_app(ctx))
    assert client.get("/api/me").json() == {"email": "bob@example.test", "is_admin": False}


def test_default_deny_when_audience_missing(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, dev_user="bob@example.test")
    r = client.get("/api/bare")
    assert r.status_code == 403
    assert r.json() == {"error": "forbidden", "detail": ""}
    admin = _client(tmp_path, monkeypatch, dev_admin="a@example.test")
    assert admin.get("/api/bare").status_code == 200


def test_method_mismatch_keeps_the_audience(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, dev_user="bob@example.test")
    assert client.post("/api/health", headers=HEADERS, content=b"{}").status_code == 403


def test_non_admin_gets_403_on_every_admin_route(tmp_path):
    app = build_panel_app(_ctx(tmp_path, dev_user="bob@example.test"))
    client = TestClient(app)
    admin_routes = [r for r in app.routes if r.audience == "admin"]
    assert admin_routes
    for route in admin_routes:
        path = route.path.replace("{id}", "x")
        for method in sorted(route.methods - {"HEAD"}):
            r = client.request(method, path, headers=HEADERS, content=b"{}")
            assert r.status_code == 403, (method, path)
            assert r.json() == {"error": "forbidden", "detail": ""}


def test_no_person_gets_401_on_api_and_passes_elsewhere(tmp_path):
    cfg = tmp_path / "kh.yaml"
    cfg.write_text("")
    ctx = _ctx(
        tmp_path,
        public_url="https://panel.example.test",
        oidc_issuer="https://idp.example.test",
        oidc_client_id="c",
        oidc_client_secret_file=cfg,
        oidc_allowed_domains="example.test",
        session_key_file=cfg,
    )
    client = TestClient(build_panel_app(ctx), base_url="https://panel.example.test")
    r = client.get("/api/me")
    assert r.status_code == 401
    assert r.json() == {"error": "unauthorized", "detail": "sign in required"}
    assert client.get("/api/health").status_code == 401
    assert client.get("/").status_code == 200


def test_body_cap_413(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, dev_user="bob@example.test")
    big = client.post("/api/user/write", headers=HEADERS, content=b"x" * 16385)
    assert big.status_code == 413
    assert big.json() == {"error": "too_large", "detail": ""}
    ok = client.post("/api/user/write", headers=HEADERS, content=b"x" * 16384)
    assert ok.status_code == 200
    no_length = client.post(
        "/api/user/write", headers={**HEADERS, "Transfer-Encoding": "chunked"}, content=iter([b"{}"])
    )
    assert no_length.status_code == 413
    assert client.get("/api/user/read").status_code == 200


def test_rate_limit_429(tmp_path, monkeypatch):
    clock = Clock()
    client = _client(tmp_path, monkeypatch, clock, dev_user="bob@example.test")
    for _ in range(10):
        assert client.post("/api/user/write", headers=HEADERS, content=b"{}").status_code == 200
    r = client.post("/api/user/write", headers=HEADERS, content=b"{}")
    assert r.status_code == 429
    assert r.json() == {"error": "rate_limited", "detail": ""}
    assert int(r.headers["retry-after"]) >= 1
    assert client.get("/api/user/read").status_code == 200
    clock.t += 60
    assert client.post("/api/user/write", headers=HEADERS, content=b"{}").status_code == 200


def test_require_recent():
    person = Person("a@example.test", False, 1000)
    require_recent(person, 1000 + 3600)
    with pytest.raises(Reauth) as err:
        require_recent(person, 1000 + 3601)
    resp = err.value.response()
    assert resp.status_code == 401
    assert resp.body == b'{"error":"reauth","detail":"sign in again"}'


def test_reauth_becomes_401(tmp_path, monkeypatch):
    from starlette.routing import Route

    async def stale(request: Request):
        require_recent(request.state.person, 10_000)
        return JSONResponse({"ok": True})

    def builder(c):
        return mark([Route("/api/user/s", stale, methods=["POST"])], "user")

    monkeypatch.setattr(app_mod, "ROUTE_BUILDERS", (*app_mod.ROUTE_BUILDERS, builder))
    clock = Clock()
    client = TestClient(build_panel_app(_ctx(tmp_path, clock, dev_user="bob@example.test")))
    r = client.post("/api/user/s", headers=HEADERS, content=b"{}")
    assert r.status_code == 401 and r.json()["error"] == "reauth"


def test_admin_route_outside_api_is_refused_without_a_session(tmp_path, monkeypatch):
    from starlette.routing import Route

    def extra(ctx):
        return [Route("/internal/page", _bare_ok, methods=["GET"])]  # no audience: admin

    monkeypatch.setattr(app_mod, "ROUTE_BUILDERS", (*app_mod.ROUTE_BUILDERS, extra))
    cfg = tmp_path / "kh.yaml"
    cfg.write_text("")
    ctx = _ctx(
        tmp_path,
        public_url="https://panel.example.test",
        oidc_issuer="https://idp.example.test",
        oidc_client_id="c",
        oidc_client_secret_file=cfg,
        oidc_allowed_domains="example.test",
        session_key_file=cfg,
    )
    client = TestClient(build_panel_app(ctx), base_url="https://panel.example.test")
    r = client.get("/internal/page")
    assert r.status_code == 401
    assert r.json() == {"error": "unauthorized", "detail": "sign in required"}


def test_head_and_options_on_admin_routes_are_not_open(tmp_path):
    app = build_panel_app(_ctx(tmp_path, dev_user="bob@example.test"))
    client = TestClient(app, raise_server_exceptions=False)
    admin_routes = [r for r in app.routes if r.audience == "admin"]
    assert admin_routes
    for route in admin_routes:
        path = route.path.replace("{id}", "x")
        for method in ("HEAD", "OPTIONS"):
            r = client.request(method, path, headers=HEADERS)
            assert r.status_code in (403, 405), (method, path, r.status_code)
            assert r.status_code != 200


def test_limits_are_checked_before_csrf(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch, dev_user="bob@example.test")
    bad_origin = {"Origin": "https://evil.test", "Content-Type": "application/json"}
    big = client.post("/api/user/write", headers=bad_origin, content=b"x" * 16385)
    assert big.status_code == 413  # the body cap answers before the origin check
