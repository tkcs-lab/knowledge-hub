"""The Garage bootstrap against a fake admin API (plan 112, 3.7)."""

import json

import httpx
import pytest

from knowledge_hub.distribution.garage import GarageBootstrap, GarageError

pytestmark = pytest.mark.unit

NODE = "n" * 16
KEY_ID = "GK" + "a" * 24


class FakeGarage:
    def __init__(self, nodes=1, status_body=None):
        self.requests: list[tuple[str, str, dict, dict]] = []
        self.roles: list[dict] = []
        self.version = 0
        self.keys: set[str] = set()
        self.buckets: dict[str, str] = {}
        self.nodes = nodes
        self.status_body = status_body

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        path = request.url.path
        params = dict(request.url.params)
        self.requests.append((request.method, path, params, body))
        assert request.headers["authorization"] == "Bearer tok"
        if path == "/v2/GetClusterHealth":
            return httpx.Response(200, json={"status": "healthy"})
        if path == "/v2/GetClusterStatus":
            if self.status_body is not None:
                return httpx.Response(200, json=self.status_body)
            return httpx.Response(200, json={"nodes": [{"id": NODE}] * self.nodes})
        if path == "/v2/GetClusterLayout":
            return httpx.Response(200, json={"version": self.version, "roles": list(self.roles)})
        if path == "/v2/UpdateClusterLayout":
            self.staged = body["roles"]
            return httpx.Response(200, json={})
        if path == "/v2/ApplyClusterLayout":
            self.version = body["version"]
            self.roles = [{"id": r["id"]} for r in self.staged]
            return httpx.Response(200, json={})
        if path == "/v2/GetKeyInfo":
            return httpx.Response(200 if params["id"] in self.keys else 404, json={})
        if path == "/v2/ImportKey":
            self.keys.add(body["accessKeyId"])
            return httpx.Response(200, json={})
        if path == "/v2/GetBucketInfo":
            bid = self.buckets.get(params["globalAlias"])
            return httpx.Response(200, json={"id": bid}) if bid else httpx.Response(404, json={})
        if path == "/v2/CreateBucket":
            self.buckets[body["globalAlias"]] = "b1"
            return httpx.Response(200, json={"id": "b1"})
        if path == "/v2/AllowBucketKey":
            return httpx.Response(200, json={})
        return httpx.Response(500)

    def posts(self):
        return [(p, b) for m, p, _q, b in self.requests if m == "POST"]


def bootstrap(fake):
    return GarageBootstrap(
        "http://garage:3903",
        "tok",
        KEY_ID,
        "secret",
        transport=httpx.MockTransport(fake),
        wait_seconds=0.1,
        wait_interval=0.01,
    )


async def test_fresh_cluster_bootstraps():
    fake = FakeGarage()
    lines = [c.render() for c in await bootstrap(fake).apply(False)]
    assert lines == ["+ garage layout", "+ garage key knowledge-hub", "+ bucket kh-blobs"]
    assert fake.posts() == [
        (
            "/v2/UpdateClusterLayout",
            {"roles": [{"id": NODE, "zone": "kh", "capacity": 1000000000000, "tags": ["kh"]}]},
        ),
        ("/v2/ApplyClusterLayout", {"version": 1}),
        ("/v2/ImportKey", {"accessKeyId": KEY_ID, "secretAccessKey": "secret", "name": "knowledge-hub"}),
        ("/v2/CreateBucket", {"globalAlias": "kh-blobs"}),
        (
            "/v2/AllowBucketKey",
            {
                "bucketId": "b1",
                "accessKeyId": KEY_ID,
                "permissions": {"read": True, "write": True, "owner": False},
            },
        ),
    ]


async def test_bootstrap_twice_changes_nothing():
    fake = FakeGarage()
    await bootstrap(fake).apply(False)
    fake.requests.clear()
    assert await bootstrap(fake).apply(False) == []
    assert [p for p, _ in fake.posts()] == ["/v2/AllowBucketKey"]
    assert await bootstrap(fake).plan() == []


async def test_missing_field_fails_closed():
    fake = FakeGarage(status_body={"other": []})
    expected = "garage: unexpected response from /v2/GetClusterStatus: missing nodes"
    with pytest.raises(GarageError, match=expected):
        await bootstrap(fake).apply(False)
    assert fake.posts() == []


async def test_two_nodes_refused():
    with pytest.raises(GarageError, match="garage: expected one node, found 2"):
        await bootstrap(FakeGarage(nodes=2)).plan()


async def test_plan_is_read_only():
    fake = FakeGarage()
    lines = [c.render() for c in await bootstrap(fake).plan()]
    assert lines == ["+ garage layout", "+ garage key knowledge-hub", "+ bucket kh-blobs"]
    assert fake.posts() == []


async def test_unreachable_after_wait():
    def down(request):
        raise httpx.ConnectError("refused")

    step = GarageBootstrap(
        "http://garage:3903", "tok", KEY_ID, "s", transport=httpx.MockTransport(down),
        wait_seconds=0.05, wait_interval=0.01,
    )
    with pytest.raises(GarageError, match="garage: not reachable after 0 s"):
        await step.plan()


async def test_error_status_is_reported():
    def refuse(request):
        return httpx.Response(200 if request.url.path == "/v2/GetClusterHealth" else 403)

    step = GarageBootstrap("http://garage:3903", "tok", KEY_ID, "s", transport=httpx.MockTransport(refuse))
    with pytest.raises(GarageError, match="garage: /v2/GetClusterStatus answered 403"):
        await step.plan()
