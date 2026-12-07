"""``kh.yaml`` model and loader (plan 3.4). Pure, no I/O except ``load_config``.

Every error text starts with ``config:``.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from knowledge_hub.policy.model import (
    AUTHORITY_NAME_RE,
    MAX_AUTHORITY_CATEGORIES,
    POLICY_NAME_RE,
    SOURCE_RE,
    AuthorityCategory,
    PolicyConfig,
    default_authority,
)


class ConfigError(ValueError):
    pass


AUDIENCE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
GROUP_RE = AUDIENCE_RE
LOGIN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,38}")
LABEL_RE = re.compile(r"[a-z0-9][a-z0-9_.:-]{0,62}")
REPO_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,99}")
DIR_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}(/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99})*")
SLACK_CHANNEL_RE = re.compile(r"#[a-z0-9][a-z0-9_-]{0,79}")

TECH_AUDIENCE = "all"

MAX_LABELS = 500
MAX_TECH_DIRS = 20
MAX_LABEL_DESCRIPTION = 200
MAX_EMAIL = 254
MAX_ADMINS = 50


def _check_logins(logins: list[str], where: str) -> None:
    seen: set[str] = set()
    for login in logins:
        if not LOGIN_RE.fullmatch(login):
            raise ValueError(f"{where} login {login!r} is not a valid login")
        folded = login.casefold()
        if folded in seen:
            raise ValueError(f"{where} login {login!r} is listed twice")
        seen.add(folded)


PROVIDER_KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,30}")
PROVIDER_RE = re.compile(r"none|[a-z][a-z0-9_]{0,30}")
DOMAIN_RE = re.compile(r"[a-z0-9][a-z0-9.-]{0,252}")


class GroupDirectoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    members: list[str] = []
    approvers: list[str] = []

    @field_validator("members", "approvers")
    @classmethod
    def _references(cls, values: list[str]) -> list[str]:
        seen: set[str] = set()
        for ref in values:
            if not ref or len(ref) > MAX_EMAIL:
                raise ValueError(f"directory reference {ref!r} is not valid")
            if ref in seen:
                raise ValueError(f"directory reference {ref} is listed twice")
            seen.add(ref)
        return values


class DirectoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = "none"
    domains: list[str] = []
    refresh_seconds: int = Field(300, ge=60, le=3600)
    max_stale_seconds: int = Field(21600, le=604800)
    shrink_guard_percent: int = Field(50, ge=1, le=99)

    @field_validator("provider")
    @classmethod
    def _provider(cls, value: str) -> str:
        if not PROVIDER_RE.fullmatch(value):
            raise ValueError(f"directory.provider {value!r} is not valid")
        return value

    @field_validator("domains")
    @classmethod
    def _domains(cls, values: list[str]) -> list[str]:
        out: list[str] = []
        for value in values:
            low = value.lower()
            if not DOMAIN_RE.fullmatch(low):
                raise ValueError(f"directory.domains entry {value!r} is not valid")
            if low in out:
                raise ValueError(f"directory.domains lists {low} twice")
            out.append(low)
        return out

    @model_validator(mode="after")
    def _rules(self) -> DirectoryConfig:
        if self.max_stale_seconds < 2 * self.refresh_seconds:
            raise ValueError("directory.max_stale_seconds must be at least twice refresh_seconds")
        if self.provider != "none" and not self.domains:
            raise ValueError("directory.domains is required when directory.provider is set")
        return self


class GroupConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    repo: str | None = None
    members: list[str] = []
    approvers: list[str] = []
    directory: dict[str, GroupDirectoryConfig] = {}
    archived: bool = False
    slack_channel: str | None = None

    @field_validator("repo")
    @classmethod
    def _repo_name(cls, value: str | None) -> str | None:
        if value is not None and not REPO_RE.fullmatch(value):
            raise ValueError(f"repo {value!r} is not a valid repository name")
        return value

    @field_validator("directory")
    @classmethod
    def _directory_keys(cls, value: dict[str, GroupDirectoryConfig]) -> dict[str, GroupDirectoryConfig]:
        for key in value:
            if not PROVIDER_KEY_RE.fullmatch(key):
                raise ValueError(f"directory provider name {key} is not valid")
        return value

    @field_validator("slack_channel")
    @classmethod
    def _slack_channel(cls, value: str | None) -> str | None:
        if value is not None and not SLACK_CHANNEL_RE.fullmatch(value):
            raise ValueError(f"slack_channel {value!r} is not a valid Slack channel (#name, lower case)")
        return value


class TechRepoConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    labels: list[str] = []
    dirs: list[str] = Field(default_factory=lambda: ["docs"])
    audience: str = TECH_AUDIENCE
    origin_url: str | None = None

    @field_validator("origin_url")
    @classmethod
    def _origin_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.query
            or parts.fragment
            or "?" in value
            or "#" in value
            or parts.username is not None
            or parts.password is not None
        ):
            raise ValueError("origin_url must be null or an https URL without query or fragment")
        return value.rstrip("/")


class KhConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    org: str = "kh"
    bot_login: str = "kh-bot"
    indexer_login: str = "kh-indexer"
    forgejo_web_url: str | None = None
    hub_url: str | None = None
    people: dict[str, str] = Field(default_factory=dict)
    admins: list[str] = Field(default_factory=list)
    groups: dict[str, GroupConfig] = Field(default_factory=dict)
    labels: dict[str, str] = Field(default_factory=dict)
    archived_labels: list[str] = Field(default_factory=list)
    tech_org: str | None = None
    tech_repos: dict[str, TechRepoConfig] = Field(default_factory=dict)
    directory: DirectoryConfig = Field(default_factory=DirectoryConfig)
    authority: dict[str, AuthorityCategory] = Field(default_factory=default_authority)
    policies: dict[str, PolicyConfig] = {}

    @field_validator("forgejo_web_url")
    @classmethod
    def _web_url(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith("https://"):
            raise ValueError("forgejo_web_url must be null or an https URL")
        return value

    @field_validator("hub_url")
    @classmethod
    def _hub_url(cls, value: str | None) -> str | None:
        if value is None:
            return value
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path not in ("", "/"):
            raise ValueError("hub_url must be null or an http(s) URL without a path")
        if parts.query or parts.fragment:
            raise ValueError("hub_url must be null or an http(s) URL without a path")
        return value

    @model_validator(mode="after")
    def _validate(self) -> KhConfig:
        _check_logins([self.bot_login], "bot_login")
        _check_logins([self.indexer_login], "indexer_login")
        if self.bot_login.casefold() == self.indexer_login.casefold():
            raise ValueError("bot_login and indexer_login must differ")
        bots = {self.bot_login.casefold(), self.indexer_login.casefold()}

        folded_people: dict[str, str] = {}
        emails: dict[str, str] = {}
        normalised: dict[str, str] = {}
        for login, email in self.people.items():
            if not LOGIN_RE.fullmatch(login):
                raise ValueError(f"people login {login!r} is not a valid login")
            if login.casefold() in folded_people:
                raise ValueError(f"people login {login!r} is listed twice")
            folded_people[login.casefold()] = login
            if login.casefold() in bots:
                raise ValueError(f"people login {login!r} is a bot account")
            if email.count("@") != 1 or len(email) > MAX_EMAIL or not all(email.split("@")):
                raise ValueError(f"people {login} email {email!r} is not a valid email")
            low = email.lower()
            if low in emails:
                raise ValueError(f"email {low} belongs to two people")
            emails[low] = login
            normalised[login] = low
        self.people = normalised

        if len(self.admins) > MAX_ADMINS:
            raise ValueError(f"admins has more than {MAX_ADMINS} entries")
        admin_seen: list[str] = []
        for email in self.admins:
            if email.count("@") != 1 or len(email) > MAX_EMAIL or not all(email.split("@")):
                raise ValueError(f"admins entry {email!r} is not a valid email")
            low = email.lower()
            if low in admin_seen:
                raise ValueError(f"admins lists {low} twice")
            admin_seen.append(low)
        self.admins = admin_seen

        names = set(self.groups)
        repos: dict[str, str] = {}
        for name, group in self.groups.items():
            if not GROUP_RE.fullmatch(name):
                raise ValueError(f"group name {name!r} is not valid")
            if name.casefold() == "owners":
                raise ValueError(f"group name {name!r} is reserved")
            if f"{name}-approve" in names:
                raise ValueError(f"group {name}-approve collides with the approve team of group {name}")
            if group.repo is None:
                group.repo = f"kb-{name}"
                if not REPO_RE.fullmatch(group.repo):
                    raise ValueError(f"repo {group.repo!r} is not a valid repository name")
            if group.repo in repos:
                raise ValueError(f"repo {group.repo} is used by groups {repos[group.repo]} and {name}")
            repos[group.repo] = name
            _check_logins(group.members, f"group {name} members")
            _check_logins(group.approvers, f"group {name} approvers")
            if not group.approvers and not any(d.approvers for d in group.directory.values()):
                raise ValueError(f"group {name} needs at least one approver")
            directory_members = any(d.members for d in group.directory.values())
            members = {m.casefold() for m in group.members}
            for login in group.members:
                if login.casefold() in bots:
                    raise ValueError(f"group {name} member {login} is a bot account")
                if login.casefold() not in folded_people:
                    raise ValueError(f"group {name} member {login} is not in people")
            for login in group.approvers:
                if not directory_members and login.casefold() not in members:
                    raise ValueError(f"group {name} approver {login} is not a member")

        if len(self.labels) > MAX_LABELS:
            raise ValueError(f"labels has more than {MAX_LABELS} entries")
        for label, description in self.labels.items():
            if not LABEL_RE.fullmatch(label):
                raise ValueError(f"label {label!r} is not a valid label name")
            if len(description) > MAX_LABEL_DESCRIPTION:
                raise ValueError(f"label {label} description is longer than {MAX_LABEL_DESCRIPTION}")
        seen_archived: set[str] = set()
        for name in self.archived_labels:
            if name not in self.labels:
                raise ValueError(f"archived_labels entry {name!r} is not in labels")
            if name in seen_archived:
                raise ValueError(f"archived_labels lists {name!r} twice")
            seen_archived.add(name)

        if self.tech_org:
            if not LOGIN_RE.fullmatch(self.tech_org):
                raise ValueError(f"tech_org {self.tech_org!r} is not a valid login")
            if self.tech_org.casefold() == self.org.casefold():
                raise ValueError("tech_org must differ from org")
        if self.tech_repos:
            if not self.tech_org:
                raise ValueError("tech_repos needs tech_org")
            for repo_name, tech in self.tech_repos.items():
                if not REPO_RE.fullmatch(repo_name):
                    raise ValueError(f"tech repo {repo_name!r} is not a valid repository name")
                if repo_name in repos:
                    raise ValueError(f"tech repo {repo_name} is also the repo of group {repos[repo_name]}")
                if tech.audience not in self.groups:
                    raise ValueError(f"tech repo {repo_name} audience {tech.audience!r} is not a group")
                if self.groups[tech.audience].archived:
                    raise ValueError(f"tech repo {repo_name} audience {tech.audience} is archived")
                seen_tech: set[str] = set()
                for label in tech.labels:
                    if label not in self.labels:
                        raise ValueError(f"tech repo {repo_name} label {label!r} is not in labels")
                    if label in seen_tech:
                        raise ValueError(f"tech repo {repo_name} lists label {label!r} twice")
                    seen_tech.add(label)
                if not tech.dirs:
                    raise ValueError(f"tech repo {repo_name} needs at least one dir")
                if len(tech.dirs) > MAX_TECH_DIRS:
                    raise ValueError(f"tech repo {repo_name} has more than {MAX_TECH_DIRS} dirs")
                seen_dirs: set[str] = set()
                for directory in tech.dirs:
                    if not DIR_RE.fullmatch(directory):
                        raise ValueError(f"tech repo {repo_name} dir {directory!r} is not a valid directory")
                    if directory in seen_dirs:
                        raise ValueError(f"tech repo {repo_name} lists dir {directory!r} twice")
                    seen_dirs.add(directory)
        self._validate_authority()
        self._validate_policies()
        return self

    def _validate_authority(self) -> None:
        if not self.authority:
            raise ValueError("authority needs at least one category")
        if len(self.authority) > MAX_AUTHORITY_CATEGORIES:
            raise ValueError(f"authority has more than {MAX_AUTHORITY_CATEGORIES} categories")
        ranks: set[int] = set()
        for name, category in self.authority.items():
            if not AUTHORITY_NAME_RE.fullmatch(name):
                raise ValueError(f"authority name {name!r} is not valid")
            if category.rank in ranks:
                raise ValueError(f"authority rank {category.rank} is used twice")
            ranks.add(category.rank)

    @property
    def authority_ranks(self) -> dict[str, int]:
        return {name: category.rank for name, category in self.authority.items()}

    @property
    def top_authority(self) -> str:
        return max(self.authority, key=lambda name: self.authority[name].rank)

    @property
    def lowest_authority(self) -> str:
        return min(self.authority, key=lambda name: self.authority[name].rank)

    def _validate_policies(self) -> None:
        ranks = self.authority_ranks
        top = ranks[self.top_authority]
        seen_pairs: dict[tuple[str, str], str] = {}
        for name, policy in self.policies.items():
            where = f"policy {name}"
            if not POLICY_NAME_RE.fullmatch(name):
                raise ValueError(f"policy name {name!r} is not valid")
            if not self.is_active(policy.group):
                raise ValueError(f"{where} group {policy.group!r} is not an active group")
            if not policy.sources:
                raise ValueError(f"{where} needs a source")
            for source in policy.sources:
                if not SOURCE_RE.fullmatch(source):
                    raise ValueError(f"{where} source {source!r} is not valid")
            for key in policy.sources:
                other = seen_pairs.get((policy.group, key))
                if other is not None and other != name:
                    raise ValueError(f"{where} shares group and source with {other}")
                seen_pairs[(policy.group, key)] = name
            if not policy.operations:
                raise ValueError(f"{where} needs at least one operation")
            for label in policy.labels:
                if label not in self.labels:
                    raise ValueError(f"{where} label {label!r} is not in labels")

            authority = policy.authority or self.lowest_authority
            max_authority = policy.max_authority or authority
            for category in (authority, max_authority, policy.reduced_authority):
                if category is not None and category not in ranks:
                    raise ValueError(f"{where} authority {category!r} is not a category")
            if ranks[authority] > ranks[max_authority]:
                raise ValueError(f"{where} authority is above max_authority")
            if policy.reduced_authority is None and policy.on_update == "publish_reduced":
                raise ValueError(f"{where} on_update publish_reduced needs reduced_authority")
            if policy.reduced_authority is not None and policy.on_update != "publish_reduced":
                raise ValueError(f"{where} reduced_authority needs on_update publish_reduced")

            reaches_top = ranks[max_authority] >= top
            if policy.kind == "record":
                if policy.publish != "auto":
                    raise ValueError(f"{where} record policies need publish auto")
                if policy.on_update is not None:
                    raise ValueError(f"{where} record policies cannot set on_update")
                if reaches_top:
                    raise ValueError(f"{where} record policies cannot reach the top authority")
            elif reaches_top and (
                policy.publish == "auto" or policy.on_update in ("publish", "publish_reduced")
            ):
                raise ValueError(f"{where} publishes automatically at the top authority")

            approvers = policy.approvers or policy.group
            group = self.groups.get(approvers)
            if group is None or group.archived:
                raise ValueError(f"{where} approvers {approvers!r} is not an active group")
            if not group.approvers and not any(d.approvers for d in group.directory.values()):
                raise ValueError(f"{where} approvers {approvers!r} has no approver")

            policy.authority = authority
            policy.max_authority = max_authority
            policy.approvers = approvers
            if policy.kind == "document" and policy.on_update is None:
                policy.on_update = "approval"

    def is_tech_repo(self, repo: str) -> bool:
        return repo in self.tech_repos

    def tech_labels(self, repo: str) -> list[str]:
        return list(self.tech_repos[repo].labels)

    def tech_dirs(self, repo: str) -> list[str]:
        return list(self.tech_repos[repo].dirs)

    def tech_audience(self, repo: str) -> str:
        return self.tech_repos[repo].audience

    @property
    def tech_repo_names(self) -> list[str]:
        return sorted(self.tech_repos)

    @property
    def active_groups(self) -> list[str]:
        return [name for name, group in self.groups.items() if not group.archived]

    def is_active(self, name: str) -> bool:
        return name in self.groups and not self.groups[name].archived

    @property
    def archived_label_set(self) -> frozenset[str]:
        return frozenset(self.archived_labels)

    def visible_labels(self, labels: Iterable[str]) -> list[str]:
        hidden = self.archived_label_set
        return [label for label in labels if label not in hidden]

    @property
    def bots(self) -> frozenset[str]:
        return frozenset({self.bot_login, self.indexer_login})

    def repo_for_group(self, name: str) -> str:
        repo = self.groups[name].repo
        assert repo is not None
        return repo

    def group_for_repo(self, repo: str) -> str | None:
        for name, group in self.groups.items():
            if group.repo == repo:
                return name
        return None

    def audiences_for_email(self, email: str | None) -> frozenset[str]:
        if not email:
            return frozenset()
        low = email.lower()
        logins = {login.casefold() for login, e in self.people.items() if e == low}
        if not logins:
            return frozenset()
        return frozenset(
            name
            for name, group in self.groups.items()
            if not group.archived and logins & {m.casefold() for m in group.members}
        )


def governance_digest(cfg: KhConfig) -> str:
    """SHA-256 of the canonical JSON of the ``authority`` and ``policies`` sections (plan 109, 3.3)."""
    payload = {
        "authority": {k: v.model_dump(mode="json") for k, v in cfg.authority.items()},
        "policies": {k: v.model_dump(mode="json") for k, v in cfg.policies.items()},
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _wrap(exc: ValidationError) -> ConfigError:
    first = exc.errors()[0]
    where = ".".join(str(p) for p in first["loc"])
    msg = first["msg"].removeprefix("Value error, ")
    if msg.startswith("config:"):
        return ConfigError(msg)
    if first["type"] == "value_error":
        return ConfigError(f"config: {msg}")
    return ConfigError(f"config: {msg}" + (f" ({where})" if where else ""))


def parse_config(data: dict[str, Any] | None) -> KhConfig:
    try:
        return KhConfig.model_validate(data or {})
    except ValidationError as exc:
        raise _wrap(exc) from exc


def load_config(path: str | Path | None = None) -> KhConfig:
    if path is None:
        return KhConfig()
    try:
        data = yaml.safe_load(Path(path).read_text())
    except OSError as exc:
        raise ConfigError(f"config: cannot read {path}: {exc.strerror}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"config: invalid YAML in {path}") from exc
    if data is not None and not isinstance(data, dict):
        raise ConfigError("config: top level must be a mapping")
    return parse_config(data)
