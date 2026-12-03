"""Guarded client that acts as a person (Forgejo ``Sudo`` header) with a site-admin token.

Never exported from ``knowledge_hub.forgejo`` and never imported by ``knowledge_hub.app``. The ``Sudo``
header is sent per request only, never as the ``sudo`` query parameter. Errors never carry the token.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from knowledge_hub.config import LOGIN_RE
from knowledge_hub.forgejo.reader import ForgejoError, _Http, q

_REPO_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_ANY_STATUS = tuple(range(100, 600))


class SudoRefused(Exception):
    """The actor check or an input check refused; ``code`` is ``no_account``, ``forbidden`` or ``invalid``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ForgejoSudo(_Http):
    def __init__(
        self,
        base_url: str,
        token: str,
        org: str,
        reserved: frozenset[str],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(base_url, token, org, transport=transport)
        self._reserved = frozenset(r.lower() for r in reserved)

    async def _request(self, *args: Any, **kwargs: Any) -> httpx.Response | None:
        """Keep no cookies: a cookie set on one person's call must never ride on another's."""
        self._http.cookies.clear()
        try:
            return await super()._request(*args, **kwargs)
        finally:
            self._http.cookies.clear()

    @staticmethod
    def _check(
        repo: str | None = None, number: Any = None, login: str | None = None, sha: str | None = None
    ) -> None:
        if repo is not None and not _REPO_RE.fullmatch(repo):
            raise SudoRefused("invalid")
        if number is not None and (not isinstance(number, int) or isinstance(number, bool) or number < 1):
            raise SudoRefused("invalid")
        if login is not None and not LOGIN_RE.fullmatch(login):
            raise SudoRefused("invalid")
        if sha is not None and not _SHA_RE.fullmatch(sha):
            raise SudoRefused("invalid")

    async def verify_actor(self, login: str, email: str) -> None:
        self._check(login=login)
        if login.lower() in self._reserved:
            raise SudoRefused("forbidden")
        try:
            user = await self._json("GET", f"/users/{q(login)}", missing=True)
        except ForgejoError:
            raise SudoRefused("forbidden") from None
        if user is None:
            raise SudoRefused("no_account")
        if (
            not isinstance(user, dict)
            or not isinstance(user.get("email"), str)
            or user["email"].lower() != email.lower()
            or user.get("active") is not True
            or user.get("prohibit_login") is True
            or user.get("is_admin") is not False
        ):
            raise SudoRefused("forbidden")
        try:
            me = await self._json("GET", "/user", headers={"Sudo": login})
        except ForgejoError:
            raise SudoRefused("forbidden") from None
        got = me.get("login") if isinstance(me, dict) else None
        if not isinstance(got, str) or got.lower() != login.lower():
            raise SudoRefused("forbidden")

    async def merge(self, repo: str, number: int, head_sha: str, login: str, email: str) -> str:
        self._check(repo, number, login, head_sha)
        try:
            resp = await self._request(
                "POST",
                f"{self._repo(repo)}/pulls/{number}/merge",
                body={
                    "Do": "merge",
                    "head_commit_id": head_sha,
                    "MergeMessageField": f"Merged via the kh dashboard by {email}",
                },
                ok=_ANY_STATUS,
                headers={"Sudo": login},
            )
        except ForgejoError:
            return "unavailable"
        assert resp is not None
        status = resp.status_code
        if status == 200:
            return "merged"
        if status == 409:
            return "changed"
        if status in (403, 405, 422):
            return "refused"
        return "unavailable"

    async def close(self, repo: str, number: int, login: str) -> None:
        self._check(repo, number, login)
        await self._request(
            "PATCH",
            f"{self._repo(repo)}/pulls/{number}",
            body={"state": "closed"},
            ok=(200, 201),
            headers={"Sudo": login},
        )

    async def comment(self, repo: str, number: int, text: str, login: str) -> None:
        self._check(repo, number, login)
        await self._request(
            "POST",
            f"{self._repo(repo)}/issues/{number}/comments",
            body={"body": f"{text}\n\nvia kh dashboard"},
            ok=(201,),
            headers={"Sudo": login},
        )
