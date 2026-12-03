"""Catalog answers shared by the MCP tools and the panel: no MCP imports."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from knowledge_hub.config import KhConfig
from knowledge_hub.directory.model import Membership


def build_groups(config: KhConfig, membership: Membership) -> dict[str, Any]:
    emails = {login.casefold(): email for login, email in membership.people.items()}
    groups = []
    for name in sorted(config.active_groups):
        group = config.groups[name]
        logins = sorted(membership.approvers.get(name, frozenset()))
        groups.append(
            {
                "name": name,
                "repo": config.repo_for_group(name),
                "slack_channel": group.slack_channel,
                "approvers": [{"login": login, "email": emails.get(login.casefold())} for login in logins],
                "approver_directory_groups": [
                    {"provider": provider, "group": ref}
                    for provider in sorted(group.directory)
                    for ref in group.directory[provider].approvers
                ],
            }
        )
    return {"groups": groups}


def build_repos(
    config: KhConfig,
    state: dict[str, tuple[str | None, str | None]] | None,
    counts: dict[str, int] | None,
) -> dict[str, Any]:
    have_index = state is not None and counts is not None

    def index_fields(repo: str) -> dict[str, Any]:
        if not have_index:
            return {"documents": None, "last_indexed_sha": None, "last_indexed_at": None}
        sha, at = state.get(repo, (None, None))  # type: ignore[union-attr]
        return {"documents": counts.get(repo, 0), "last_indexed_sha": sha, "last_indexed_at": at}  # type: ignore[union-attr]

    repos: list[dict[str, Any]] = []
    for name in sorted(config.active_groups):
        repo = config.repo_for_group(name)
        repos.append(
            {"name": repo, "kind": "group", "audience": name, "dirs": None, "labels": None}
            | index_fields(repo)
        )
    for repo in config.tech_repo_names:
        repos.append(
            {
                "name": repo,
                "kind": "tech",
                "audience": config.tech_audience(repo),
                "dirs": config.tech_dirs(repo),
                "labels": config.visible_labels(config.tech_labels(repo)),
            }
            | index_fields(repo)
        )
    return {"tech_org": config.tech_org, "repos": repos}


def build_labels(labels: Mapping[str, str], archived: frozenset[str]) -> list[dict[str, str]]:
    return [{"name": n, "description": labels[n]} for n in sorted(labels) if n not in archived]
