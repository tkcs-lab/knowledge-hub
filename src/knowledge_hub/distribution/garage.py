"""The Garage bootstrap: layout, S3 key, bucket and permission through the admin API (plan 112, 3.7)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from knowledge_hub.distribution import versions
from knowledge_hub.setup.steps import Change

WAIT_SECONDS = 120.0
WAIT_INTERVAL = 2.0
LAYOUT_CAPACITY = 1_000_000_000_000
KEY_NAME = "knowledge-hub"


class GarageError(RuntimeError):
    """The Garage admin API is unreachable or answers something the bootstrap does not understand."""


def _field(data: Any, name: str, endpoint: str) -> Any:
    if not isinstance(data, dict) or name not in data or data[name] is None:
        raise GarageError(f"garage: unexpected response from {endpoint}: missing {name}")
    return data[name]


class GarageBootstrap:
    name = "garage"

    def __init__(
        self,
        admin_url: str,
        token: str,
        key_id: str,
        key_secret: str,
        *,
        bucket: str = versions.BUCKET,
        transport: httpx.AsyncBaseTransport | None = None,
        wait_seconds: float = WAIT_SECONDS,
        wait_interval: float = WAIT_INTERVAL,
    ) -> None:
        self._url = admin_url.rstrip("/")
        self._token = token
        self._key_id = key_id
        self._key_secret = key_secret
        self._bucket = bucket
        self._transport = transport
        self._wait_seconds = wait_seconds
        self._wait_interval = wait_interval

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._url,
            headers={"Authorization": f"Bearer {self._token}"},
            transport=self._transport,
            timeout=10.0,
        )

    @staticmethod
    def _ok(response: httpx.Response, endpoint: str) -> Any:
        if not 200 <= response.status_code < 300:
            raise GarageError(f"garage: {endpoint} answered {response.status_code}")
        try:
            return response.json()
        except ValueError:
            return {}

    async def _get(self, client: httpx.AsyncClient, endpoint: str, **params: str) -> Any:
        return self._ok(await client.get(endpoint, params=params or None), endpoint)

    async def _post(self, client: httpx.AsyncClient, endpoint: str, body: dict[str, Any]) -> Any:
        return self._ok(await client.post(endpoint, json=body), endpoint)

    async def _wait(self, client: httpx.AsyncClient) -> None:
        deadline = time.monotonic() + self._wait_seconds
        while True:
            try:
                if (await client.get("/v2/GetClusterHealth")).status_code == 200:
                    return
            except httpx.TransportError:
                pass
            if time.monotonic() >= deadline:
                raise GarageError(f"garage: not reachable after {int(self._wait_seconds)} s")
            await asyncio.sleep(self._wait_interval)

    async def health(self) -> str:
        """The ``status`` field of ``GetClusterHealth`` (``healthy`` when all is well)."""
        async with self._client() as client:
            data = await self._get(client, "/v2/GetClusterHealth")
            return str(_field(data, "status", "/v2/GetClusterHealth"))

    async def _node(self, client: httpx.AsyncClient) -> str:
        endpoint = "/v2/GetClusterStatus"
        nodes = _field(await self._get(client, endpoint), "nodes", endpoint)
        if not isinstance(nodes, list) or len(nodes) != 1:
            found = len(nodes) if isinstance(nodes, list) else 0
            raise GarageError(f"garage: expected one node, found {found}")
        return str(_field(nodes[0], "id", endpoint))

    async def _layout(self, client: httpx.AsyncClient, node: str) -> tuple[bool, int]:
        endpoint = "/v2/GetClusterLayout"
        data = await self._get(client, endpoint)
        version = _field(data, "version", endpoint)
        roles = _field(data, "roles", endpoint)
        if not isinstance(version, int) or not isinstance(roles, list):
            raise GarageError(f"garage: unexpected response from {endpoint}: missing version")
        return any(isinstance(r, dict) and r.get("id") == node for r in roles), version

    async def _lookup(self, client: httpx.AsyncClient, endpoint: str, **params: str) -> Any | None:
        response = await client.get(endpoint, params=params)
        if response.status_code in (400, 404):
            return None
        return self._ok(response, endpoint)

    async def _inspect(self, client: httpx.AsyncClient) -> tuple[list[Change], str | None]:
        """Steps 1 to 5 read-only: the lines that are missing and the bucket id when it exists."""
        await self._wait(client)
        node = await self._node(client)
        has_role, _ = await self._layout(client, node)
        lines: list[Change] = []
        if not has_role:
            lines.append(Change("+", "garage layout"))
        if await self._lookup(client, "/v2/GetKeyInfo", id=self._key_id) is None:
            lines.append(Change("+", f"garage key {KEY_NAME}"))
        info = await self._lookup(client, "/v2/GetBucketInfo", globalAlias=self._bucket)
        if info is None:
            lines.append(Change("+", f"bucket {self._bucket}"))
            return lines, None
        return lines, str(_field(info, "id", "/v2/GetBucketInfo"))

    async def plan(self) -> list[Change]:
        async with self._client() as client:
            lines, _ = await self._inspect(client)
            return lines

    async def apply(self, prune: bool) -> list[Change]:
        out: list[Change] = []
        async with self._client() as client:
            await self._wait(client)
            node = await self._node(client)
            has_role, version = await self._layout(client, node)
            if not has_role:
                role = {"id": node, "zone": "kh", "capacity": LAYOUT_CAPACITY, "tags": ["kh"]}
                await self._post(client, "/v2/UpdateClusterLayout", {"roles": [role]})
                await self._post(client, "/v2/ApplyClusterLayout", {"version": version + 1})
                out.append(Change("+", "garage layout"))
            if await self._lookup(client, "/v2/GetKeyInfo", id=self._key_id) is None:
                body = {"accessKeyId": self._key_id, "secretAccessKey": self._key_secret, "name": KEY_NAME}
                await self._post(client, "/v2/ImportKey", body)
                out.append(Change("+", f"garage key {KEY_NAME}"))
            endpoint = "/v2/GetBucketInfo"
            info = await self._lookup(client, endpoint, globalAlias=self._bucket)
            if info is None:
                endpoint = "/v2/CreateBucket"
                info = await self._post(client, endpoint, {"globalAlias": self._bucket})
                out.append(Change("+", f"bucket {self._bucket}"))
            bucket_id = str(_field(info, "id", endpoint))
            await self._post(
                client,
                "/v2/AllowBucketKey",
                {
                    "bucketId": bucket_id,
                    "accessKeyId": self._key_id,
                    "permissions": {"read": True, "write": True, "owner": False},
                },
            )
        return out
