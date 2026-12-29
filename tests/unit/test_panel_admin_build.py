"""Panel serves the admin build (plan 115, 3.4 and 3.12)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from knowledge_hub.config import KhConfig
from knowledge_hub.panel.app import build_panel_app
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.session import Signer
from knowledge_hub.panel.settings import PanelSettings

pytestmark = pytest.mark.unit

PUBLIC = "https://panel.example.test"
FIXTURE = Path(__file__).parent.parent / "fixtures" / "panel_webui"


def _client(tmp_path: Path, webui_dir: Path | None = FIXTURE, name: str = "Example Knowledge") -> TestClient:
    cfg = tmp_path / "kh.yaml"
    cfg.write_text("")
    settings = PanelSettings(
        env="dev", config_file=cfg, public_url=PUBLIC, webui_dir=webui_dir,
        oidc_issuer="https://idp.example.test", oidc_client_id="c", oidc_client_secret_file=cfg,
        oidc_allowed_domains="example.test", session_key_file=cfg,
    )
    config = KhConfig.model_validate(
        {"admins": ["admin@example.test"], "ui": {"branding": {"name": name}}}
    )
    ctx = PanelContext(
        settings=settings, signer=Signer(b"k" * 32), upstream=None, load_config=lambda: config,
        now=lambda: 1000.0,
    )
    return TestClient(build_panel_app(ctx), base_url=PUBLIC, follow_redirects=False)


def _sign_in(client: TestClient, email: str) -> None:
    token = Signer(b"k" * 32).sign("session", {"email": email}, 3600, 1000.0)
    client.cookies.set("__Host-kh_panel", token, domain="panel.example.test")


def test_administrator_opens_the_admin_application(tmp_path):
    client = _client(tmp_path)
    _sign_in(client, "admin@example.test")
    for path in ("/", "/groups", "/documents", "/pipeline", "/usage"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "<title>Example Knowledge</title>" in r.text
        nonce = re.search(r'<meta name="kh-style-nonce" content="([^"]+)">', r.text).group(1)
        csp = r.headers["content-security-policy"]
        assert f"style-src 'self' 'nonce-{nonce}'" in csp
        assert "require-trusted-types-for 'script'" in csp
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["x-frame-options"] == "DENY"
    assert client.get("/api/ui/config").json()["name"] == "Example Knowledge"


def test_asset_without_session(tmp_path):
    client = _client(tmp_path)
    r = client.get("/assets/app.js")
    assert r.status_code == 200
    assert "admin" in r.text
    assert "immutable" in r.headers["cache-control"]
    assert client.get("/assets/missing.js").status_code == 404
    assert client.get("/assets/%2e%2e/admin.html").status_code == 404
    assert client.get("/assets/../admin.html").status_code == 404


def test_non_admin_is_redirected(tmp_path):
    client = _client(tmp_path)
    for path in ("/", "/groups", "/keys"):
        r = client.get(path)
        assert r.status_code == 302
        assert r.headers["location"] == "/auth/login"
    _sign_in(client, "other@example.test")
    assert client.get("/").status_code == 302
    assert client.get("/api/ui/config").status_code in (401, 403)


def test_unbuilt_application_is_503(tmp_path):
    client = _client(tmp_path, webui_dir=tmp_path / "nothing")
    _sign_in(client, "admin@example.test")
    assert client.get("/").status_code == 503


def test_unknown_branding_is_404(tmp_path):
    assert _client(tmp_path).get("/branding/logo.svg").status_code == 404
