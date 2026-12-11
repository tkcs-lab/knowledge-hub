import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from knowledge_hub.web.static import static_routes
from tests.unit._web_fakes import make_config

pytestmark = pytest.mark.unit

FIXTURE = Path(__file__).parent.parent / "fixtures" / "webui"


def client(name=None, webui=FIXTURE):
    extra = {"ui": {"branding": {"name": name}}} if name else {}
    settings = SimpleNamespace(webui_directory=webui, branding_directory=None)
    return TestClient(Starlette(routes=static_routes(make_config(**extra), settings)))


def nonce_of(response):
    return re.search(r"'nonce-([^']+)'", response.headers["content-security-policy"]).group(1)


def test_client_route_served_by_the_hub():
    c = client()
    for path in ("/library/product:ember", "/", "/signin", "/search", "/datasets/x", "/reviews/r1",
                 "/doc/abc/v/2", "/rec/abc", "/profile"):
        r = c.get(path)
        assert r.status_code == 200, path
        assert '<div id="root">' in r.text
        assert r.headers["content-type"].startswith("text/html")
        assert r.headers["cache-control"] == "no-store"
    assert c.get("/nope").status_code == 404


def test_configured_name_in_the_page_title():
    assert "<title>Company Knowledge</title>" in client("Company Knowledge").get("/").text
    assert "<title>Knowledge Hub</title>" in client().get("/").text


def test_inline_script_refused():
    csp = client().get("/").headers["content-security-policy"]
    script = next(p for p in csp.split(";") if p.strip().startswith("script-src"))
    assert "script-src 'self'" in script
    assert "'unsafe-inline'" not in csp and "'unsafe-eval'" not in csp


def test_nonce_differs_per_response_and_is_in_page():
    c = client()
    a, b = c.get("/"), c.get("/")
    assert nonce_of(a) != nonce_of(b)
    assert f'content="{nonce_of(a)}"' in a.text


def test_503_without_build(tmp_path):
    r = client(webui=tmp_path / "missing").get("/")
    assert r.status_code == 503
    assert r.json()["detail"] == "the web application is not built"


def test_assets_immutable_and_guarded():
    c = client()
    r = c.get("/assets/app.js")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert c.get("/assets/missing.js").status_code == 404
    assert c.get("/assets/%2e%2e/index.html").status_code == 404
    assert c.get("/assets/..%2findex.html").status_code == 404


def test_branding_without_directory_is_404():
    assert client().get("/branding/logo.svg").status_code == 404
