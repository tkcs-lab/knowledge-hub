"""``kh.yaml`` model and loader (plan 3.4). Pure, no I/O except ``load_config``.

Every error text starts with ``config:``.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal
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
from knowledge_hub.processing.profiles import ProfilesConfig, known_profile


class ConfigError(ValueError):
    pass


AUDIENCE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
GROUP_RE = AUDIENCE_RE
LOGIN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,38}")
LABEL_RE = re.compile(r"[a-z0-9][a-z0-9_.:-]{0,62}")
DIR_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}(/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99})*")

BOT_LOGIN = "kh-bot"  # fixed service logins, no longer configurable
INDEXER_LOGIN = "kh-indexer"

BRANDING_FILE_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,62}\.(svg|png|ico|woff2)")
FACET_PREFIX_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,30}:")
COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}")
FONT_FAMILY_RE = re.compile(r"[A-Za-z0-9 -]{1,60}")
MAX_FACETS = 8

MAX_LABELS = 500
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
    members: list[str] = []
    approvers: list[str] = []
    directory: dict[str, GroupDirectoryConfig] = {}
    archived: bool = False
    clients: list[str] = []
    local_only: bool = False

    @field_validator("directory")
    @classmethod
    def _directory_keys(cls, value: dict[str, GroupDirectoryConfig]) -> dict[str, GroupDirectoryConfig]:
        for key in value:
            if not PROVIDER_KEY_RE.fullmatch(key):
                raise ValueError(f"directory provider name {key} is not valid")
        return value

CLIENT_HOST_RE = re.compile(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?")
LOCAL_CLIENT_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _printable(value: str, low: int, high: int, key: str) -> str:
    if not (low <= len(value) <= high) or not value.isprintable():
        raise ValueError(f"{key}: must be {low}-{high} printable characters")
    return value


class UiBranding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = "Knowledge Hub"
    short_name: str | None = None
    primary_color: str = "#285B86"
    secondary_color: str = "#176958"
    default_theme: Literal["light", "dark", "auto"] = "auto"
    welcome_title: str = ""
    welcome_text: str = ""
    logo: str = ""
    icon: str = ""
    favicon: str = ""
    font_family: str = ""
    font_file: str = ""

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _printable(value, 1, 60, "ui.branding.name")

    @field_validator("short_name")
    @classmethod
    def _short_name(cls, value: str | None) -> str | None:
        return None if value is None else _printable(value, 1, 20, "ui.branding.short_name")

    @field_validator("welcome_title")
    @classmethod
    def _welcome_title(cls, value: str) -> str:
        return _printable(value, 0, 120, "ui.branding.welcome_title")

    @field_validator("welcome_text")
    @classmethod
    def _welcome_text(cls, value: str) -> str:
        if len(value) > 500 or not all(c.isprintable() or c in "\n\t" for c in value):
            raise ValueError("ui.branding.welcome_text: must be at most 500 printable characters")
        return value

    @field_validator("primary_color", "secondary_color")
    @classmethod
    def _color(cls, value: str, info: Any) -> str:
        if not COLOR_RE.fullmatch(value):
            raise ValueError(f"ui.branding.{info.field_name}: must be #RRGGBB")
        return value

    @field_validator("logo", "icon", "favicon", "font_file")
    @classmethod
    def _file(cls, value: str, info: Any) -> str:
        if value and not BRANDING_FILE_RE.fullmatch(value):
            raise ValueError(f"ui.branding.{info.field_name}: not a safe branding file name")
        return value

    @field_validator("font_family")
    @classmethod
    def _font_family(cls, value: str) -> str:
        if value and not FONT_FAMILY_RE.fullmatch(value):
            raise ValueError("ui.branding.font_family: must be 1-60 letters, digits, spaces or hyphens")
        return value

    @property
    def effective_short_name(self) -> str:
        return self.short_name if self.short_name is not None else self.name


class UiFacet(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prefix: str
    title: str

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        return _printable(value, 1, 40, "ui.facets.title")


class UiConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    branding: UiBranding = Field(default_factory=UiBranding)
    facets: list[UiFacet] = Field(default_factory=list)

    @model_validator(mode="after")
    def _rules(self) -> UiConfig:
        if len(self.facets) > MAX_FACETS:
            raise ValueError(f"ui.facets has more than {MAX_FACETS} entries")
        seen: set[str] = set()
        for i, facet in enumerate(self.facets):
            if not FACET_PREFIX_RE.fullmatch(facet.prefix):
                raise ValueError(f"ui.facets[{i}].prefix: not a valid prefix")
            if facet.prefix in seen:
                raise ValueError(f"ui.facets[{i}].prefix: {facet.prefix} is listed twice")
            seen.add(facet.prefix)
        return self


class KhConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    org: str = "kh"
    hub_url: str | None = None
    people: dict[str, str] = Field(default_factory=dict)
    admins: list[str] = Field(default_factory=list)
    groups: dict[str, GroupConfig] = Field(default_factory=dict)
    labels: dict[str, str] = Field(default_factory=dict)
    archived_labels: list[str] = Field(default_factory=list)
    directory: DirectoryConfig = Field(default_factory=DirectoryConfig)
    authority: dict[str, AuthorityCategory] = Field(default_factory=default_authority)
    policies: dict[str, PolicyConfig] = {}
    ui: UiConfig = UiConfig()
    processing: ProfilesConfig = Field(default_factory=ProfilesConfig)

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
    def _client_hosts(self) -> KhConfig:
        for name, group in self.groups.items():
            for value in group.clients:
                if (
                    not CLIENT_HOST_RE.fullmatch(value)
                    or value in LOCAL_CLIENT_HOSTS
                    or value.endswith(".localhost")
                ):
                    raise ValueError(f"group {name}: client host {value} is not valid")
        return self

    @model_validator(mode="after")
    def _validate(self) -> KhConfig:
        bots = {BOT_LOGIN.casefold(), INDEXER_LOGIN.casefold()}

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
        for name, group in self.groups.items():
            if not GROUP_RE.fullmatch(name):
                raise ValueError(f"group name {name!r} is not valid")
            if name.casefold() == "owners":
                raise ValueError(f"group name {name!r} is reserved")
            if f"{name}-approve" in names:
                raise ValueError(f"group {name}-approve collides with the approve team of group {name}")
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

        for i, facet in enumerate(self.ui.facets):
            if not any(label.startswith(facet.prefix) for label in self.labels):
                raise ValueError(f"ui.facets[{i}].prefix: no label starts with {facet.prefix}")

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

            if group.local_only and not self.groups[policy.group].local_only:
                raise ValueError(f"{where}: a local-only group cannot approve for a public group")

            self._validate_processing(name, policy)

            policy.authority = authority
            policy.max_authority = max_authority
            policy.approvers = approvers
            if policy.kind == "document" and policy.on_update is None:
                policy.on_update = "approval"

    def _validate_processing(self, name: str, policy: PolicyConfig) -> None:
        where = f"policies.{name}"
        named = self.processing.profiles
        if policy.processing is not None and not known_profile(policy.processing, named):
            raise ValueError(f"{where}.processing: unknown profile {policy.processing!r}")
        enhancement = policy.enhancement
        if enhancement.profile is not None and not known_profile(enhancement.profile, named):
            raise ValueError(f"{where}.enhancement.profile: unknown profile {enhancement.profile!r}")
        if policy.override_approvers is not None and not self.is_active(policy.override_approvers):
            raise ValueError(
                f"{where}.override_approvers: {policy.override_approvers!r} is not an active group"
            )

    @property
    def bot_login(self) -> str:
        return BOT_LOGIN

    @property
    def indexer_login(self) -> str:
        return INDEXER_LOGIN

    @property
    def bots(self) -> frozenset[str]:
        return frozenset({BOT_LOGIN, INDEXER_LOGIN})

    @property
    def active_groups(self) -> list[str]:
        return [name for name, group in self.groups.items() if not group.archived]

    def is_active(self, name: str) -> bool:
        return name in self.groups and not self.groups[name].archived

    def is_served(self, name: str, zone: str) -> bool:
        """The group is active and, if local-only, the zone is ``local``."""
        return self.is_active(name) and (not self.groups[name].local_only or zone == "local")

    def split_served(self, names: Iterable[str], zone: str) -> tuple[frozenset[str], frozenset[str]]:
        """``(served, withheld)``: withheld are the active local-only names the zone removed."""
        served: set[str] = set()
        withheld: set[str] = set()
        for name in names:
            if self.is_served(name, zone):
                served.add(name)
            elif self.is_active(name):
                withheld.add(name)
        return frozenset(served), frozenset(withheld)

    @property
    def archived_label_set(self) -> frozenset[str]:
        return frozenset(self.archived_labels)

    def visible_labels(self, labels: Iterable[str]) -> list[str]:
        hidden = self.archived_label_set
        return [label for label in labels if label not in hidden]

    def audiences_for_client(self, audiences: Iterable[str], host: str | None) -> frozenset[str]:
        """The audiences a client host may read: a group without ``clients`` is open to every client."""
        kept: set[str] = set()
        for name in audiences:
            group = self.groups.get(name)
            if group is None or not group.clients or (host is not None and host in group.clients):
                kept.add(name)
        return frozenset(kept)

    def audiences_for_email(self, email: str | None, zone: str = "public") -> frozenset[str]:
        if not email:
            return frozenset()
        low = email.lower()
        logins = {login.casefold() for login, e in self.people.items() if e == low}
        if not logins:
            return frozenset()
        return frozenset(
            name
            for name, group in self.groups.items()
            if self.is_served(name, zone) and logins & {m.casefold() for m in group.members}
        )


def _policy_digest_form(policy: PolicyConfig) -> dict[str, Any]:
    """The policy as dumped for the digest; processing keys that hold their defaults are left out, so a
    ``kh.yaml`` without them keeps the digest it had before plan 163."""
    full = policy.model_dump(mode="json")
    changed = policy.model_dump(mode="json", exclude_defaults=True)
    return {k: v for k, v in full.items() if k not in PROCESSING_KEYS or k in changed}


PROCESSING_KEYS = frozenset({"processing", "verification", "override_approvers", "enhancement"})


def governance_digest(cfg: KhConfig) -> str:
    """SHA-256 of the canonical JSON of the ``authority`` and ``policies`` sections (plan 109, 3.3)."""
    payload = {
        "authority": {k: v.model_dump(mode="json") for k, v in cfg.authority.items()},
        "policies": {k: _policy_digest_form(v) for k, v in cfg.policies.items()},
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
