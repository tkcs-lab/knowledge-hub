"""A stateful in-memory Forgejo for pull request reads and the Sudo client, behind ``httpx.MockTransport``.

Built from the plan (3.4, 3.5); the real endpoints are unverified here (phases mb1 and ma1 verify them).
``sudo_mode`` is ``honour`` (``GET /user`` answers the Sudo login) or ``ignore`` (the token owner).
``fake.requests`` logs (method, path, sudo header).
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx


class FakeForgejoPulls:
    def __init__(self, org: str = "kh", token_owner: str = "kh-admin", sudo_mode: str = "honour") -> None:
        self.org = org
        self.token_owner = token_owner
        self.sudo_mode = sudo_mode
        self.users: dict[str, dict[str, Any]] = {}
        self.pulls: dict[tuple[str, int], dict[str, Any]] = {}
        self.approvers: dict[str, set[str]] = {}  # repo -> logins allowed to merge
        self.no_merge: set[str] = set()  # logins whose merge answers 405
        self.requests: list[tuple[str, str, str | None]] = []
        self.bodies: list[dict[str, Any]] = []
        self.comments: list[tuple[str, int, str]] = []
        self.has_more_header = True
        self.transport = httpx.MockTransport(self._handle)
        self.add_user(token_owner, is_admin=True)

    # -- setup -----------------------------------------------------------------------------------

    def add_user(
        self, login: str, email: str | None = None, *, is_admin: bool = False, active: bool = True,
        prohibit_login: bool = False,
    ) -> None:
        self.users[login] = {
            "login": login, "email": email if email is not None else f"{login}@example.com",
            "is_admin": is_admin, "active": active, "prohibit_login": prohibit_login,
        }

    def add_pull(
        self, repo: str, number: int, *, title: str = "t", body: str | None = "b", author: str = "kh-bot",
        head_ref: str = "bot/x", base_ref: str = "main", head_sha: str | None = None, state: str = "open",
        files: list[dict[str, str]] | None = None, diff: str | bytes = "", conflict: bool = False,
        mergeable: bool = True,
    ) -> dict[str, Any]:
        pull = {
            "number": number, "title": title, "body": body, "user": {"login": author},
            "head": {"ref": head_ref, "sha": head_sha or f"{number:040x}"}, "base": {"ref": base_ref},
            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-02T00:00:00Z", "state": state,
            "html_url": "https://forgejo.test/x", "merged_by": None,
        }
        self.pulls[(repo, number)] = {
            "pull": pull, "files": files or [], "diff": diff, "conflict": conflict, "mergeable": mergeable,
        }
        return pull

    def pull(self, repo: str, number: int) -> dict[str, Any]:
        return self.pulls[(repo, number)]["pull"]

    def merged_by(self, repo: str, number: int) -> str | None:
        return self.pulls[(repo, number)]["pull"]["merged_by"]

    # -- handler ---------------------------------------------------------------------------------

    @staticmethod
    def _json(status: int, data: Any = None, headers: dict[str, str] | None = None) -> httpx.Response:
        return httpx.Response(status, json=data if data is not None else {}, headers=headers)

    def _paged(self, items: list[Any], params: httpx.QueryParams) -> httpx.Response:
        limit = int(params.get("limit", 50))
        page = int(params.get("page", 1))
        chunk = items[(page - 1) * limit : page * limit]
        headers = {}
        if self.has_more_header:
            headers["X-HasMore"] = "true" if page * limit < len(items) else "false"
        return self._json(200, chunk, headers)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        sudo = request.headers.get("Sudo")
        self.requests.append((method, path, sudo))
        body = json.loads(request.content) if request.content else {}
        if body:
            self.bodies.append(body)
        prefix = "/api/v1"
        if not path.startswith(prefix):
            return self._json(404)
        path = path[len(prefix):]

        if method == "GET" and (m := re.fullmatch(r"/users/([^/]+)", path)):
            user = self.users.get(m.group(1))
            return self._json(200, user) if user else self._json(404)
        if method == "GET" and path == "/user":
            login = sudo if sudo and self.sudo_mode == "honour" else self.token_owner
            user = self.users.get(login)
            return self._json(200, user) if user else self._json(404)

        m = re.fullmatch(
            rf"/repos/{self.org}/([^/]+)/(pulls|issues)(?:/(\d+)(\.diff|/files|/merge|/comments)?)?", path
        )
        if not m:
            return self._json(404)
        repo, kind, num, sub = m.group(1), m.group(2), m.group(3), m.group(4)

        if kind == "pulls" and num is None and method == "GET":
            params = request.url.params
            items = [
                e["pull"] for (r, _), e in sorted(self.pulls.items())
                if r == repo and e["pull"]["state"] == params.get("state", "open")
            ]
            return self._paged(items, params)

        if kind == "issues":
            if method == "POST" and sub == "/comments" and num:
                self.comments.append((repo, int(num), body.get("body", "")))
                return self._json(201, {"id": 1})
            return self._json(404)

        entry = self.pulls.get((repo, int(num))) if num else None
        if entry is None:
            return self._json(404)
        pull = entry["pull"]
        if sub is None:
            if method == "GET":
                return self._json(200, pull)
            if method == "PATCH":
                if "state" in body:
                    pull["state"] = body["state"]
                return self._json(201, pull)
        if sub == "/files" and method == "GET":
            items = [{"filename": f["path"], "status": f["status"]} for f in entry["files"]]
            return self._paged(items, request.url.params)
        if sub == ".diff" and method == "GET":
            data = entry["diff"]
            return httpx.Response(200, content=data.encode() if isinstance(data, str) else data)
        if sub == "/merge" and method == "POST":
            if body.get("head_commit_id") != pull["head"]["sha"]:
                return self._json(409)
            login = sudo or self.token_owner
            if login not in self.approvers.get(repo, set()):
                return self._json(403)
            if login in self.no_merge or not entry["mergeable"]:
                return self._json(405)
            if entry["conflict"]:
                return self._json(409)
            pull["state"] = "closed"
            pull["merged_by"] = login
            return self._json(200)
        return self._json(404)
