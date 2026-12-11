"""The old review page's addresses answer redirects or 404 (plan 115, 3.21).

Scenario ``Old address redirects`` is ``test_old_address_redirects``.
"""

from __future__ import annotations

import uuid

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from knowledge_hub.app import build_review_redirects

pytestmark = pytest.mark.unit

REV = str(uuid.uuid4())


@pytest.fixture
def client() -> TestClient:
    return TestClient(Starlette(routes=build_review_redirects()), follow_redirects=False)


def test_old_address_redirects(client):
    one = client.get(f"/review/{REV}")
    assert one.status_code == 308 and one.headers["location"] == f"/reviews/{REV}"
    assert one.content == b""
    listed = client.get("/review")
    assert listed.status_code == 308 and listed.headers["location"] == "/reviews"
    # an upper-case uuid is the same revision
    upper = client.get(f"/review/{REV.upper()}")
    assert upper.status_code == 308 and upper.headers["location"] == f"/reviews/{REV}"
    assert client.head(f"/review/{REV}").status_code == 308


@pytest.mark.parametrize("path", ["/review", f"/review/{REV}", f"/review/{REV}/decision", "/review/logout"])
@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_post_to_old_address_is_404(client, path, method):
    resp = client.request(method, path, data={"decision": "approve"})
    assert resp.status_code == 404 and resp.content == b""


@pytest.mark.parametrize(
    "path",
    ["/review/login", "/review/callback", "/review/static/review.css", "/review/", "/review/not-a-uuid",
     f"/review/{REV}/decision", f"/review/{REV}/x/y"],
)
def test_other_old_paths_are_404(client, path):
    resp = client.get(path)
    assert resp.status_code == 404 and "location" not in resp.headers
