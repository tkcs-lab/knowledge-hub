"""Read-only Forgejo client for the indexer, and the plumbing the bot client shares.

Errors carry a fixed text with the method, path and status only: never the token, never the body.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

PAGE = 50
TREE_PAGE = 1000
MAX_PAGES = 1000


class ForgejoError(Exception):
    """A Forgejo call failed. The message never contains the token."""


class ForgejoHttpError(ForgejoError):
    """A call answered with a status that was not accepted; ``status`` is that HTTP status."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class ForgejoTooLarge(ForgejoError):
    """A response was longer than the caller's byte limit."""


class ForgejoRefused(ForgejoError):
    """A write was refused locally by the guard before anything was sent."""


def q(part: str) -> str:
    return quote(part, safe="")


class _Http:
    def __init__(
        self,
        base_url: str,
        token: str,
        org: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.org = org
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/api/v1",
            headers={"Authorization": f"token {token}", "Accept": "application/json"},
            transport=transport,
            timeout=timeout,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def _repo(self, repo: str) -> str:
        return f"/repos/{q(self.org)}/{q(repo)}"

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        ok: tuple[int, ...] = (200,),
        missing: bool = False,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response | None:
        """Send one request; ``missing`` turns HTTP 404 into ``None``."""
        try:
            resp = await self._http.request(
                method, path, params=params, json=body, headers=headers
            )
        except httpx.HTTPError as exc:
            raise ForgejoError(f"{method} {path} failed: {type(exc).__name__}") from None
        if missing and resp.status_code == 404:
            return None
        if resp.status_code not in ok:
            raise ForgejoHttpError(f"{method} {path} failed: HTTP {resp.status_code}", resp.status_code)
        return resp

    async def _get_capped(
        self, path: str, *, params: dict[str, Any] | None = None, max_bytes: int | None
    ) -> tuple[bytes, bool]:
        """GET ``path`` and read at most ``max_bytes + 1`` bytes; the flag is True when it was cut."""
        buf = bytearray()
        try:
            async with self._http.stream("GET", path, params=params) as resp:
                if resp.status_code != 200:
                    raise ForgejoHttpError(f"GET {path} failed: HTTP {resp.status_code}", resp.status_code)
                async for chunk in resp.aiter_bytes():
                    buf.extend(chunk)
                    if max_bytes is not None and len(buf) > max_bytes:
                        break
        except httpx.HTTPError as exc:
            raise ForgejoError(f"GET {path} failed: {type(exc).__name__}") from None
        if max_bytes is None:
            return bytes(buf), False
        return bytes(buf[:max_bytes]), len(buf) > max_bytes

    async def _json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        ok: tuple[int, ...] = (200,),
        missing: bool = False,
        headers: dict[str, str] | None = None,
    ) -> Any:
        resp = await self._request(
            method, path, params=params, body=body, ok=ok, missing=missing, headers=headers
        )
        if resp is None:
            return None
        try:
            return resp.json()
        except ValueError:
            raise ForgejoError(f"{method} {path} failed: invalid JSON") from None

    async def head_sha(self, repo: str, branch: str) -> str:
        data = await self._json("GET", f"{self._repo(repo)}/branches/{quote(branch, safe='/')}")
        try:
            sha = data["commit"]["id"]
        except (KeyError, TypeError):
            raise ForgejoError("branch response has no commit id") from None
        if not isinstance(sha, str) or not sha:
            raise ForgejoError("branch response has no commit id")
        return sha


class ForgejoReader(_Http):
    async def default_branch(self, repo: str) -> str:
        data = await self._json("GET", self._repo(repo))
        branch = data.get("default_branch") if isinstance(data, dict) else None
        if not isinstance(branch, str) or not branch:
            raise ForgejoError("repository response has no default_branch")
        return branch

    async def list_tree(self, repo: str, sha: str) -> list[dict[str, Any]]:
        """All entries of the recursive tree at ``sha`` (``path``, ``sha``, ``type``, ``size``)."""
        entries: list[dict[str, Any]] = []
        for page in range(1, MAX_PAGES + 1):
            data = await self._json(
                "GET",
                f"{self._repo(repo)}/git/trees/{q(sha)}",
                params={"recursive": "true", "per_page": TREE_PAGE, "page": page},
            )
            if not isinstance(data, dict):
                raise ForgejoError("tree response is not an object")
            batch = data.get("tree") or []
            entries.extend(
                {"path": e["path"], "sha": e["sha"], "type": e["type"], "size": e.get("size", 0)}
                for e in batch
            )
            total = data.get("total_count")
            if not batch or (total is not None and len(entries) >= total) or (
                total is None and len(batch) < TREE_PAGE
            ):
                break
        return entries

    async def get_raw(self, repo: str, path: str, sha: str, max_bytes: int | None = None) -> str:
        raw, cut = await self._get_capped(
            f"{self._repo(repo)}/raw/{quote(path, safe='/')}", params={"ref": sha},
            max_bytes=max_bytes,
        )
        if cut:
            raise ForgejoTooLarge(f"GET raw {path} failed: too large")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ForgejoError(f"GET raw {path} failed: not UTF-8") from None

    async def is_ancestor(self, repo: str, base: str, head: str) -> bool:
        """Whether ``base`` is an ancestor of (or equal to) ``head``; any 404 or error answers False.

        The compare API lists the commits of the right side that the left side lacks, so comparing
        ``head...base`` is empty exactly when ``base`` is reachable from ``head``.
        """
        try:
            data = await self._json("GET", f"{self._repo(repo)}/compare/{q(head)}...{q(base)}", missing=True)
        except ForgejoError:
            return False
        if not isinstance(data, dict):
            return False
        total = data.get("total_commits")
        if not isinstance(total, int):
            commits = data.get("commits")
            if not isinstance(commits, list):
                return False
            total = len(commits)
        return total == 0

    async def _pulls_pages(
        self, path: str, params: dict[str, Any], max_pages: int
    ) -> tuple[list[Any], bool]:
        items: list[Any] = []
        more = False
        for page in range(1, max_pages + 1):
            resp = await self._request("GET", path, params={**params, "limit": PAGE, "page": page})
            assert resp is not None
            try:
                batch = resp.json()
            except ValueError:
                raise ForgejoError(f"GET {path} failed: invalid JSON") from None
            if not isinstance(batch, list):
                raise ForgejoError(f"GET {path} failed: not a list")
            items.extend(batch)
            flag = resp.headers.get("X-HasMore")
            more = flag.lower() == "true" if flag is not None else len(batch) >= PAGE
            if not more:
                break
        return items, more

    async def open_pulls(self, repo: str) -> tuple[list[dict[str, Any]], bool]:
        """Open pull requests, at most 2 pages of 50; the flag is True when more exist."""
        return await self._pulls_pages(f"{self._repo(repo)}/pulls", {"state": "open"}, 2)

    async def get_pull(self, repo: str, number: int) -> dict[str, Any]:
        data = await self._json("GET", f"{self._repo(repo)}/pulls/{int(number)}")
        if not isinstance(data, dict):
            raise ForgejoError("pull response is not an object")
        return data

    async def pull_files(self, repo: str, number: int) -> tuple[list[dict[str, Any]], bool]:
        raw, more = await self._pulls_pages(f"{self._repo(repo)}/pulls/{int(number)}/files", {}, 3)
        files = []
        for f in raw:
            try:
                files.append({"path": f["filename"], "status": f["status"]})
            except (KeyError, TypeError):
                raise ForgejoError("pull files response has an item without filename or status") from None
        return files, more

    async def pull_diff(self, repo: str, number: int, max_bytes: int = 204800) -> tuple[str, bool]:
        raw, cut = await self._get_capped(
            f"{self._repo(repo)}/pulls/{int(number)}.diff", max_bytes=max_bytes
        )
        return raw.decode("utf-8", errors="replace"), cut


def pull_summary(raw: dict[str, Any]) -> dict[str, Any]:
    """Reduce a pull request response to the fields the dashboard uses."""
    try:
        return {
            "number": raw["number"],
            "title": raw["title"],
            "body": raw.get("body") or "",
            "author": raw["user"]["login"],
            "head_ref": raw["head"]["ref"],
            "head_sha": raw["head"]["sha"],
            "base_ref": raw["base"]["ref"],
            "created_at": raw["created_at"],
            "updated_at": raw["updated_at"],
            "state": raw["state"],
        }
    except (KeyError, TypeError, AttributeError):
        raise ForgejoError("pull request response misses a field") from None
