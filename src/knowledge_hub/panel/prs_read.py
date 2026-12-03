"""``GET /api/user/requests`` and ``.../{repo}/{number}`` (plan 107, 3.4): change requests, read only."""

from __future__ import annotations

from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from knowledge_hub.forgejo.reader import ForgejoError, ForgejoHttpError, ForgejoTooLarge, pull_summary
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.gate import AudienceRoute
from knowledge_hub.panel.membership import logins_of
from knowledge_hub.panel.person import PersonView, load_person_view

CACHE_SECONDS = 20
SUMMARY_MAX = 500
MAX_DIFF_BYTES = 204800
REVIEWABLE_STATUSES = frozenset({"added", "changed", "modified", "removed"})
NOT_REVIEWABLE = (
    "This request changes more than one Markdown document or is too large to review here. "
    "Ask an administrator."
)
CHANGED = "The request changed or now conflicts with a newer change. Reload and review it again."
UNAVAILABLE = "The document store did not answer. Try again."


def parse_requester(body: str, bot_login: str) -> tuple[str, str, str]:
    """Return ``(requested_by, kind, summary)`` from the trailer block of a pull request body."""
    text = (body or "").replace("\r\n", "\n")
    blocks = text.split("\n\n")
    for index in range(len(blocks) - 1, -1, -1):
        lines = blocks[index].split("\n")
        if len(lines) < 3 or len(lines) > 4:
            continue
        if not lines[0].startswith("Requested-by: ") or lines[2] != f"Written-by: {bot_login}":
            continue
        kind = "change"
        if len(lines) == 4:
            if lines[3].startswith("Deletes: doc:"):
                kind = "deletion"
            elif not lines[3].startswith("Moved-from: "):
                continue
        if not all(b.startswith(("Supersedes: ", "Revives: ")) for b in blocks[index + 1 :]):
            continue
        value = lines[0][len("Requested-by: ") :].strip()
        if value.startswith("u:") and len(value) > 2:
            who = value[2:].lower()
        elif value.startswith("key:") and len(value) > 4:
            who = "workflow"
        else:
            who = "unknown"
        summary = "\n\n".join(blocks[:index]).strip()[:SUMMARY_MAX]
        return who, kind, summary
    return "unknown", "change", text.strip()[:SUMMARY_MAX]


def review_ok(files: list[dict[str, Any]], diff_truncated: bool) -> bool:
    if diff_truncated or len(files) != 1:
        return False
    only = files[0]
    return str(only["path"]).endswith(".md") and only["status"] in REVIEWABLE_STATUSES


def build_item(view: PersonView, repo: str, group: str, pull: dict[str, Any]) -> dict[str, Any]:
    requested_by, kind, summary = parse_requester(pull["body"], view.config.bot_login)
    can_merge = group in view.approver_groups
    return {
        "repo": repo,
        "number": pull["number"],
        "group": group,
        "title": pull["title"],
        "summary": summary,
        "kind": kind,
        "requested_by": requested_by,
        "opened_at": pull["created_at"],
        "updated_at": pull["updated_at"],
        "head_sha": pull["head_sha"],
        "can_merge": can_merge,
        "can_close": can_merge or requested_by == view.person.email.lower(),
    }


def _is_request(view: PersonView, pull: dict[str, Any]) -> bool:
    return (
        pull["state"] == "open"
        and pull["author"].casefold() == view.config.bot_login.casefold()
        and pull["head_ref"].startswith("bot/")
        and pull["base_ref"] == "main"
    )


def _group_of_repo(view: PersonView, repo: str) -> str | None:
    group = view.config.group_for_repo(repo)
    return group if group is not None and group in view.held else None


async def visible_pull(
    ctx: PanelContext, view: PersonView, repo: str, number: int
) -> dict[str, Any] | None:
    """The pull request summary when the person may see it as a request, else ``None`` (read fresh)."""
    if not isinstance(number, int) or number < 1 or _group_of_repo(view, repo) is None:
        return None
    assert ctx.make_reader is not None
    reader = ctx.make_reader(view.config)
    try:
        raw = await reader.get_pull(repo, number)
    except ForgejoHttpError as exc:
        if exc.status == 404:
            return None
        raise
    pull = pull_summary(raw)
    return pull if _is_request(view, pull) and pull["number"] == number else None


async def _open_pulls(
    ctx: PanelContext, view: PersonView, reader: Any, repo: str
) -> tuple[list[dict[str, Any]], bool]:
    key = (view.config.org, repo)
    cached = ctx.pulls_cache.get(key)
    now = ctx.now()
    if cached is not None and now - cached[0] < CACHE_SECONDS:
        return cached[1], cached[2]
    raw, truncated = await reader.open_pulls(repo)
    pulls = [pull_summary(r) for r in raw]
    ctx.pulls_cache[key] = (now, pulls, truncated)
    return pulls, truncated


def _error(status: int, code: str, detail: str = "") -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=status)


def _account(view: PersonView) -> dict[str, Any]:
    logins = logins_of(view.membership, view.person.email)
    return {"login": logins[0] if len(logins) == 1 else None, "ambiguous": len(logins) > 1}


async def _list(ctx: PanelContext, view: PersonView) -> Response:
    if not view.held:
        return JSONResponse(
            {
                "mine": [],
                "to_approve": [],
                "truncated": False,
                "account": {"login": None, "ambiguous": False},
                "writes_enabled": False,
            }
        )
    if ctx.make_reader is None:
        return _error(503, "not_configured")
    reader = ctx.make_reader(view.config)
    email = view.person.email.lower()
    mine: list[dict[str, Any]] = []
    to_approve: list[dict[str, Any]] = []
    truncated = False
    try:
        for group in sorted(view.held):
            repo = view.config.repo_for_group(group)
            pulls, cut = await _open_pulls(ctx, view, reader, repo)
            truncated = truncated or cut
            for pull in pulls:
                if not _is_request(view, pull):
                    continue
                item = build_item(view, repo, group, pull)
                if item["requested_by"] == email:
                    mine.append(item)
                if group in view.approver_groups:
                    to_approve.append(item)
    except ForgejoError:
        return _error(502, "unavailable", UNAVAILABLE)
    newest = lambda item: (item["updated_at"], item["number"])  # noqa: E731
    mine.sort(key=newest, reverse=True)
    to_approve.sort(key=newest, reverse=True)
    return JSONResponse(
        {
            "mine": mine,
            "to_approve": to_approve,
            "truncated": truncated,
            "account": _account(view),
            "writes_enabled": ctx.make_sudo is not None,
        }
    )


async def _detail(ctx: PanelContext, view: PersonView, repo: str, number: int) -> Response:
    if _group_of_repo(view, repo) is None or number < 1:
        return _error(404, "not_found")
    if ctx.make_reader is None:
        return _error(503, "not_configured")
    group = _group_of_repo(view, repo)
    assert group is not None
    reader = ctx.make_reader(view.config)
    try:
        pull = await visible_pull(ctx, view, repo, number)
        if pull is None:
            return _error(404, "not_found")
        files, files_cut = await reader.pull_files(repo, number)
        diff, diff_cut = await reader.pull_diff(repo, number, MAX_DIFF_BYTES)
        again = await reader.get_pull(repo, number)
        if pull_summary(again)["head_sha"] != pull["head_sha"]:
            return _error(409, "changed", CHANGED)
        new_text = None
        only = files[0] if len(files) == 1 and not files_cut else None
        if only is not None and only["path"].endswith(".md") and only["status"] != "removed":
            try:
                text = await reader.get_raw(repo, only["path"], pull["head_sha"], MAX_DIFF_BYTES)
            except ForgejoTooLarge:
                pass
            except ForgejoHttpError as exc:
                if exc.status != 404:
                    raise
            else:
                if len(text.encode("utf-8")) <= MAX_DIFF_BYTES:
                    new_text = text
    except ForgejoHttpError as exc:
        if exc.status == 404:
            return _error(404, "not_found")
        return _error(502, "unavailable", UNAVAILABLE)
    except ForgejoError:
        return _error(502, "unavailable", UNAVAILABLE)
    item = build_item(view, repo, group, pull)
    reviewable = review_ok(files, diff_cut or files_cut)
    writes = ctx.make_sudo is not None
    return JSONResponse(
        {
            **item,
            "files": files,
            "diff": diff,
            "diff_truncated": diff_cut,
            "new_text": new_text,
            "actions": {
                "merge": bool(item["can_merge"] and writes and reviewable),
                "close": bool(item["can_close"] and writes),
            },
            "blocked": None if reviewable else NOT_REVIEWABLE,
        }
    )


def build_prs_read_routes(ctx: PanelContext) -> list[AudienceRoute]:
    async def requests(request: Request) -> Response:
        view = await load_person_view(request, ctx)
        if isinstance(view, JSONResponse):
            return view
        return await _list(ctx, view)

    async def request_detail(request: Request) -> Response:
        view = await load_person_view(request, ctx)
        if isinstance(view, JSONResponse):
            return view
        try:
            number = int(request.path_params["number"])
        except ValueError:
            return _error(404, "not_found")
        return await _detail(ctx, view, request.path_params["repo"], number)

    return [
        AudienceRoute("/api/user/requests", requests, audience="user", methods=["GET"]),
        AudienceRoute("/api/user/requests/{repo}/{number}", request_detail, audience="user", methods=["GET"]),
    ]
