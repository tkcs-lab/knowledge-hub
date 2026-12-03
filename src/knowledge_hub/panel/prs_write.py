"""``POST /api/user/requests/{repo}/{number}/merge`` and ``close`` (plan 107, 3.5): Accept, Decline, Withdraw.

The host call is made as the person (Forgejo ``Sudo``) after the actor check; one audit line per attempt.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from knowledge_hub.forgejo.reader import ForgejoError, pull_summary
from knowledge_hub.forgejo.sudo import SudoRefused
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.gate import AudienceRoute, Reauth, require_recent
from knowledge_hub.panel.membership import logins_of
from knowledge_hub.panel.person import PersonView, load_person_view
from knowledge_hub.panel.prs_read import (
    CHANGED,
    MAX_DIFF_BYTES,
    NOT_REVIEWABLE,
    UNAVAILABLE,
    parse_requester,
    review_ok,
    visible_pull,
)

COMMENT_MAX = 1000
_SHA = re.compile(r"[0-9a-f]{40}")
NO_ACCOUNT = "You have no account in the document store for your login. Ask an administrator."
REFUSED = (
    "The document store refused this. The request may conflict with a newer change, or your approver "
    "rights may not be applied yet. Try again in a few minutes."
)
FORBIDDEN = "You may not do this."


def _error(status: int, code: str, detail: str = "") -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=status)


class _Done(Exception):
    """Ends an attempt with a response and the audit outcome."""

    def __init__(self, response: Response, outcome: str) -> None:
        self.response = response
        self.outcome = outcome


def _fail(status: int, outcome: str, detail: str = "") -> _Done:
    return _Done(_error(status, outcome, detail), outcome)


async def _body(request: Request) -> dict[str, Any]:
    try:
        data = json.loads(await request.body())
    except ValueError:
        raise _fail(400, "bad_args", "body") from None
    if not isinstance(data, dict):
        raise _fail(400, "bad_args", "body")
    return data


def _merge_args(data: dict[str, Any]) -> str:
    for key in data:
        if key != "head_sha":
            raise _fail(400, "bad_args", str(key)[:40])
    sha = data.get("head_sha")
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise _fail(400, "bad_args", "head_sha")
    return sha


def _close_args(data: dict[str, Any]) -> str:
    for key in data:
        if key != "comment":
            raise _fail(400, "bad_args", str(key)[:40])
    text = data.get("comment", "")
    if (
        not isinstance(text, str)
        or len(text) > COMMENT_MAX
        or any((ord(c) < 32 and c != "\n") or ord(c) == 127 for c in text)
    ):
        raise _fail(400, "bad_args", "comment")
    return text


async def _audited_comment(
    sudo: Any, audit: dict[str, Any], repo: str, number: int, text: str, login: str
) -> None:
    """Posts the close comment and prints its own audit line before the close call."""
    line = {**audit, "action": "comment"}
    try:
        await sudo.comment(repo, number, text, login)
    except ForgejoError:
        line["outcome"] = "unavailable"
        raise
    except SudoRefused:
        line["outcome"] = "forbidden"
        raise
    except BaseException:
        line["outcome"] = "error"
        raise
    else:
        line["outcome"] = "commented"
    finally:
        print(json.dumps(line), flush=True)


async def _attempt(
    ctx: PanelContext, view: PersonView, request: Request, action: str, audit: dict[str, Any]
) -> Response:
    person = view.person
    require_recent(person, ctx.now())
    data = await _body(request)
    text = ""
    if action == "merge":
        audit["head_sha"] = head_sha = _merge_args(data)
    else:
        head_sha = ""
        text = _close_args(data)
    try:
        number = int(request.path_params["number"])
    except ValueError:
        raise _fail(404, "not_found") from None
    repo = request.path_params["repo"]
    audit["repo"], audit["number"] = repo, number
    if ctx.make_reader is None:
        raise _fail(503, "not_configured")
    try:
        pull = await visible_pull(ctx, view, repo, number)
    except ForgejoError:
        raise _fail(502, "unavailable", UNAVAILABLE) from None
    if pull is None:
        raise _fail(404, "not_found")
    group = view.config.group_for_repo(repo)
    approver = group in view.approver_groups
    requester = parse_requester(pull["body"], view.config.bot_login)[0]
    if action == "merge":
        allowed = approver
    else:
        allowed = approver or requester == person.email.lower()
    if not allowed:
        raise _fail(403, "forbidden", FORBIDDEN)
    if ctx.make_sudo is None:
        raise _fail(503, "not_configured")
    logins = logins_of(view.membership, person.email)
    if not logins:
        raise _fail(409, "no_account", NO_ACCOUNT)
    if len(logins) > 1:
        raise _fail(403, "forbidden", FORBIDDEN)
    login = audit["login"] = logins[0]
    sudo = ctx.make_sudo(view.config)
    try:
        await sudo.verify_actor(login, person.email)
    except SudoRefused as exc:
        if exc.code == "no_account":
            raise _fail(409, "no_account", NO_ACCOUNT) from None
        raise _fail(403, "forbidden", FORBIDDEN) from None
    try:
        if action == "merge":
            reader = ctx.make_reader(view.config)
            again = pull_summary(await reader.get_pull(repo, number))
            if again["head_sha"] != head_sha:
                raise _fail(409, "changed", CHANGED)
            files, files_cut = await reader.pull_files(repo, number)
            _, diff_cut = await reader.pull_diff(repo, number, MAX_DIFF_BYTES)
            if not review_ok(files, diff_cut or files_cut):
                raise _fail(409, "not_reviewable", NOT_REVIEWABLE)
            outcome = await sudo.merge(repo, number, head_sha, login, person.email)
            if outcome == "merged":
                audit["outcome"] = "merged"
                return JSONResponse({"state": "merged"})
            if outcome == "changed":
                raise _fail(409, "changed", CHANGED)
            if outcome == "refused":
                raise _fail(409, "refused", REFUSED)
            raise _fail(502, "unavailable", UNAVAILABLE)
        if text:
            await _audited_comment(sudo, audit, repo, number, text, login)
        await sudo.close(repo, number, login)
    except ForgejoError:
        raise _fail(502, "unavailable", UNAVAILABLE) from None
    except SudoRefused:
        raise _fail(403, "forbidden", FORBIDDEN) from None
    audit["outcome"] = "closed"
    return JSONResponse({"state": "closed"})


def _write_route(ctx: PanelContext, action: str):  # type: ignore[no-untyped-def]
    async def handler(request: Request) -> Response:
        view = await load_person_view(request, ctx)
        if isinstance(view, JSONResponse):
            return view
        person = view.person
        raw_number = str(request.path_params["number"])
        audit: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="seconds"),
            "email": person.email,
            "login": "",
            "session_iat": person.iat,
            "repo": request.path_params["repo"],
            "number": int(raw_number) if raw_number.isascii() and raw_number.isdigit() else raw_number,
            "head_sha": "",
            "action": action,
            "outcome": "",
        }
        try:
            response = await _attempt(ctx, view, request, action, audit)
        except _Done as done:
            audit["outcome"] = done.outcome
            response = done.response
        except Reauth:
            audit["outcome"] = "reauth"
            print(json.dumps(audit), flush=True)
            raise
        except BaseException:
            audit["outcome"] = "error"
            print(json.dumps(audit), flush=True)
            raise
        print(json.dumps(audit), flush=True)
        return response

    return handler


def build_prs_write_routes(ctx: PanelContext) -> list[AudienceRoute]:
    return [
        AudienceRoute(
            f"/api/user/requests/{{repo}}/{{number}}/{action}",
            _write_route(ctx, action),
            audience="user",
            methods=["POST"],
        )
        for action in ("merge", "close")
    ]
