import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from knowledge_hub.app import PUBLIC_PATHS
from knowledge_hub.auth.hostguard import PublicHostGuard

pytestmark = pytest.mark.unit


def public_client():
    async def ok(request):
        return PlainTextResponse("ok")

    paths = [
        "/", "/signin", "/search", "/profile", "/assets/a.js", "/branding/x.svg", "/library/x", "/doc/1",
        "/rec/1", "/reviews/1", "/datasets/d", "/auth/login", "/api/v1/me", "/ingest/upload", "/metrics",
        "/healthz", "/api/admin/groups", "/v1/info", "/v1/convert", "/ui", "/ui/x",
    ]
    app = Starlette(routes=[Route(p, ok) for p in paths])
    guard = PublicHostGuard(app, "hub.example.test", PUBLIC_PATHS)
    return TestClient(guard, base_url="https://hub.example.test")


@pytest.mark.parametrize(
    "path", ["/", "/signin", "/search", "/profile", "/assets/a.js", "/branding/x.svg", "/library/x",
             "/doc/1", "/rec/1", "/reviews/1", "/datasets/d", "/auth/login", "/api/v1/me"],
)
def test_application_paths_public(path):
    assert public_client().get(path).status_code == 200


@pytest.mark.parametrize("path", ["/v1/info", "/v1/convert", "/ui", "/ui/x"])
def test_no_converter_interface_reachable(path):
    assert public_client().get(path).status_code == 404


def test_no_admin_api_on_the_hub():
    assert public_client().get("/api/admin/groups").status_code == 404


@pytest.mark.parametrize("path", ["/ingest/upload", "/metrics", "/healthz"])
def test_internal_paths_stay_404_on_public_host(path):
    assert public_client().get(path).status_code == 404
