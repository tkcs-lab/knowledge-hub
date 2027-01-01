"""The panel's operation allowlist: validation of the arguments and the ``kh`` argv (plan 63, 3.6).

Pure: no I/O and no subprocess. Every value reaches the command line after a ``--``
(or as the value of a ``--option=value`` token), so no value is ever read as an option.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from knowledge_hub.config import GROUP_RE, LABEL_RE, LOGIN_RE
from knowledge_hub.datasets.model import COLUMN_RE, COLUMN_TYPES, MAX_TEXT, DatasetError, check_dataset_name
from knowledge_hub.processing.formats import PROCESSED_TYPES
from knowledge_hub.processing.profiles import PRESET_NAMES, PROFILE_NAME_RE
from knowledge_hub.revisions import lifecycle

MAX_LIST = 50
MAX_IDS = 100
MAX_DESCRIPTION = 200
MAX_EMAIL = 254
CFG = "\0config"  # placeholder where ``argv`` inserts the common options
BY = "\0by"  # placeholder where ``argv`` inserts ``--by=<signed-in email>``
ITEM_ID_RE = re.compile(
    r"(doc|rec):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
SHA256_RE = re.compile(r"[0-9a-f]{64}")
DOC_ID_RE = re.compile(r"doc:[0-9a-f-]{36}")
KEY_ID_RE = re.compile(r"[a-z2-7]{10}")
MAX_REPROCESS_LIMIT = 10000
MAX_PROFILE_TEXT = 16384  # the same limit as ``kh profile set`` (a test compares them)
PROFILE_KEYS = frozenset({"extends", "recognition", "derivation"})
MAX_HOURS = 168
MAX_NOTE = 200
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
MAX_DOCS = 40  # plan 157, 3.5: the panel takes fewer documents than the command
DATASET_DELETE_MAX_ROWS = 100000


class OpError(ValueError):
    """A refused operation; ``reason`` is the text shown to the caller (a 400 ``bad_args``)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Op:
    name: str
    kind: str  # "cli" or "inproc"
    keys: tuple[str, ...]
    optional: tuple[str, ...]
    build: Callable[[dict[str, Any]], list[str]]
    config_op: bool = True
    needs_by: bool = False
    native_dry_run: bool = False  # the command has its own ``--dry-run`` (not the config-edit one)
    needs_digest: bool = False  # applies only with the ``preview_digest`` of a dry run (plan 157, 3.5)
    digest_key: str | None = None  # needs the digest only when this argument is true (``processing --all``)
    writes_config: bool = False  # writes ``kh.yaml`` but is no plain config edit (``profile.save``)

    @property
    def is_config_op(self) -> bool:
        return self.kind == "cli" and self.config_op

    @property
    def restarts_hub(self) -> bool:
        return self.is_config_op or self.writes_config

    @property
    def previewable(self) -> bool:
        return self.is_config_op or self.native_dry_run


@dataclass(frozen=True)
class ValidatedOp:
    op: Op
    args: dict[str, Any]
    dry_run: bool = False
    config_sha256: str | None = None
    preview_digest: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.op.name

    @property
    def kind(self) -> str:
        return self.op.kind


# ---- value rules: each returns the value or raises OpError ----


def _pattern(label: str, rx: re.Pattern[str]) -> Callable[[Any], str]:
    def check(value: Any) -> str:
        if not isinstance(value, str) or not rx.fullmatch(value):
            raise OpError(f"{label} is not valid")
        return value

    return check


def _group_name(value: Any) -> str:
    name = _pattern("group name", GROUP_RE)(value)
    if name == "owners" or name.endswith("-approve"):
        raise OpError("group name is not valid")
    return name


def _description(value: Any) -> str:
    if not isinstance(value, str):
        raise OpError("description must be a string")
    if len(value) > MAX_DESCRIPTION:
        raise OpError(f"description is longer than {MAX_DESCRIPTION} characters")
    if any(unicodedata.category(c) == "Cc" for c in value):
        raise OpError("description has a control character")
    return value


def _email(value: Any) -> str:
    if not isinstance(value, str) or len(value) > MAX_EMAIL or value.count("@") != 1:
        raise OpError("email is not valid")
    local, domain = value.split("@")
    if not local or not domain:
        raise OpError("email is not valid")
    if any(c.isspace() or unicodedata.category(c) == "Cc" for c in value):
        raise OpError("email is not valid")
    return value


def _bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise OpError("value must be true or false")
    return value


def _list_of(item: Callable[[Any], Any], label: str) -> Callable[[Any], list[Any]]:
    def check(value: Any) -> list[Any]:
        if not isinstance(value, list):
            raise OpError(f"{label} must be a list")
        if len(value) > MAX_LIST:
            raise OpError(f"{label} has more than {MAX_LIST} items")
        return [item(v) for v in value]

    return check


def _ids(value: Any) -> list[int]:
    if not isinstance(value, list) or not value:
        raise OpError("ids must be a non-empty list")
    if len(value) > MAX_IDS:
        raise OpError(f"ids has more than {MAX_IDS} items")
    for v in value:
        if isinstance(v, bool) or not isinstance(v, int) or v < 1:
            raise OpError("ids must be positive integers")
    return list(value)


def _text(key: str, message: str | None = None) -> Callable[[Any], str]:
    """Free text as ``datasets.model.check_text`` accepts it (1-MAX_TEXT chars, no control character)."""

    def check(value: Any) -> str:
        if (
            not isinstance(value, str)
            or not value
            or len(value) > MAX_TEXT
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
        ):
            raise OpError(message or f"{key} is not valid")
        return value

    return check


PANEL_MAX_CHOICES = 50  # plan 3.11: the panel form takes fewer choices than the model allows


def _choices(value: Any) -> list[str]:
    items = _list_of(_text("choices"), "choices")(value)
    if not 1 <= len(items) <= PANEL_MAX_CHOICES or any("," in c for c in items):
        raise OpError("choices is not valid")
    return items


def _audiences(value: Any) -> list[str]:
    items = _list_of(_group_name, "audiences")(value)
    if not items:
        raise OpError("audiences must not be empty")
    return items


def _title_column(value: Any) -> str:
    if value == "":
        return value
    return _pattern("column name", COLUMN_RE)(value)


def _column_type(value: Any) -> str:
    if value not in COLUMN_TYPES:
        raise OpError("type is not valid")
    return value


def _percent(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise OpError("max_outdated_percent must be an integer from 0 to 100")
    return value


def _content_type(value: Any) -> str:
    if value not in PROCESSED_TYPES:
        raise OpError("content_type is not valid")
    return value


def _reprocess_limit(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_REPROCESS_LIMIT:
        raise OpError(f"limit must be an integer from 1 to {MAX_REPROCESS_LIMIT}")
    return value


def _docs(value: Any) -> list[str]:
    if not isinstance(value, list) or not value:
        raise OpError("docs must be a non-empty list")
    if len(value) > MAX_DOCS:
        raise OpError(f"docs has more than {MAX_DOCS} items")
    for v in value:
        try:
            lifecycle.parse_id(v)
        except (lifecycle.BadDocumentId, TypeError):
            raise OpError("docs must be document ids") from None
    return list(value)


_key_id = _pattern("key id", KEY_ID_RE)


def _profile_name(value: Any) -> str:
    if not isinstance(value, str) or not PROFILE_NAME_RE.fullmatch(value) or value in PRESET_NAMES:
        raise OpError("profile name is 1 to 40 of a-z, 0-9 and -, and not a built-in name")
    return value


def _profile_text(value: Any) -> str:
    """One JSON object of at most ``MAX_PROFILE_TEXT`` characters, no control character, only the three
    sections of a profile; ``kh profile set`` checks it again and runs the converter's resolver on it."""
    if not isinstance(value, str) or not value or len(value) > MAX_PROFILE_TEXT:
        raise OpError(f"text must be 1 to {MAX_PROFILE_TEXT} characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise OpError("text has a control character; send compact JSON")
    try:
        body = json.loads(value)
    except ValueError:
        raise OpError("text is not valid JSON") from None
    if not isinstance(body, dict) or not body:
        raise OpError("text must be a JSON object")
    extra = sorted(set(body) - PROFILE_KEYS)
    if extra:
        raise OpError(f"text has an unexpected section: {str(extra[0])[:40]}")
    return value


def _uuid(label: str) -> Callable[[Any], str]:
    return _pattern(label, UUID_RE)


def _hours(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_HOURS:
        raise OpError(f"hours must be an integer from 1 to {MAX_HOURS}")
    return value


def _note(value: Any) -> str:
    bad = isinstance(value, str) and any(ord(c) < 32 or ord(c) == 127 for c in value)
    if not isinstance(value, str) or len(value) > MAX_NOTE or bad:
        raise OpError(f"note is at most {MAX_NOTE} characters without control characters")
    return value


def _admission(value: Any) -> str:
    if value not in ("on", "off"):
        raise OpError("state must be on or off")
    return value
DATASET_NAME_MESSAGE = (
    "dataset name is not valid: use lower case letters, digits and single underscores, "
    "start with a letter, do not end with an underscore, at most 40 characters"
)
TITLE_MESSAGE = "title must be 1 to 200 characters without control characters"


def _dataset(value: Any) -> str:
    try:
        return check_dataset_name(value)
    except DatasetError:
        raise OpError(DATASET_NAME_MESSAGE) from None


_column = _pattern("column name", COLUMN_RE)
_item_id = _pattern("item id", ITEM_ID_RE)
_label = _pattern("label name", LABEL_RE)
_login = _pattern("login", LOGIN_RE)
_logins = _list_of(_login, "logins")

RULES: dict[str, Callable[[Any], Any]] = {
    "description": _description,
    "login": _login,
    "email": _email,
    "from_groups": _bool,
    "members": _logins,
    "approvers": _logins,
    "confirm": _bool,
    "group": _group_name,
    "with_approver": _bool,
    "ids": _ids,
    "id": _item_id,
    "from_group": _group_name,
    "to_group": _group_name,
    "dataset": _dataset,
    "ref": _dataset,
    "column": _column,
    "new_name": _column,
    "title_column": _title_column,
    "type": _column_type,
    "title": _text("title", TITLE_MESSAGE),
    "label": _text("label"),
    "source_name": _text("source_name"),
    "choices": _choices,
    "audiences": _audiences,
    "max_outdated_percent": _percent,
    "filterable": _bool,
    "embed": _bool,
    "sensitive": _bool,
    "indexed": _bool,
    "history": _bool,
    "doc": _pattern("document id", DOC_ID_RE),
    "docs": _docs,
    "delete_saved_queries": _bool,
    "content_type": _content_type,
    "all": _bool,
    "limit": _reprocess_limit,
    "retry_failed": _bool,
    "cancel_queued": _bool,
    "text": _profile_text,
    "enhancement_id": _uuid("enhancement id"),
    "build": _uuid("build id"),
    "hours": _hours,
    "note": _note,
    "state": _admission,
}

# ``name`` means a label or a group depending on the op.
_NAME_RULES: dict[str, Callable[[Any], str]] = {
    "label": _label, "group": _group_name, "profile": _profile_name,
}


# ---- argv builders (the part after ``kh``; ``cfg`` options are added by ``argv``) ----


def _csv(values: list[str]) -> str:
    return ",".join(values)


def _cmd(
    words: list[str],
    options: Callable[[dict[str, Any]], list[str]],
    positionals: Callable[[dict[str, Any]], list[str]],
):
    def build(args: dict[str, Any]) -> list[str]:
        return [*words, CFG, *options(args), "--", *positionals(args)]

    return build


def _no_options(args: dict[str, Any]) -> list[str]:
    return []


def _name_only(words: list[str]) -> Callable[[dict[str, Any]], list[str]]:
    return _cmd(words, _no_options, lambda a: [a["name"]])


def _flag(args: dict[str, Any], key: str, option: str) -> list[str]:
    return [option] if args.get(key) else []


COLUMN_FLAGS = ("filterable", "embed", "sensitive", "indexed")


def _dataset_cmd(sub: str, options: Callable[[dict[str, Any]], list[str]], positionals: tuple[str, ...]):
    def build(args: dict[str, Any]) -> list[str]:
        return ["dataset", sub, CFG, *options(args), BY, "--", *[args[k] for k in positionals]]

    return build


def _opt(args: dict[str, Any], key: str, option: str | None = None, join: bool = False) -> list[str]:
    if key not in args:
        return []
    value = _csv(args[key]) if join else args[key]
    return [f"--{option or key}={value}"]


def _create_options(a: dict[str, Any]) -> list[str]:
    return [
        f"--title={a['title']}",
        f"--audiences={_csv(a['audiences'])}",
        *_opt(a, "description"),
    ]


def _add_column_options(a: dict[str, Any]) -> list[str]:
    out = [f"--type={a['type']}"]
    out += _opt(a, "label")
    out += _opt(a, "choices", join=True)
    out += _opt(a, "ref")
    out += _opt(a, "source_name", "source-name")
    for flag in COLUMN_FLAGS:
        out += _flag(a, flag, f"--{flag}")
    return out


def _bool_options(a: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    return [f"--{k}" if a[k] else f"--no-{k}" for k in keys if k in a]


def _set_flags_options(a: dict[str, Any]) -> list[str]:
    return [*_bool_options(a, COLUMN_FLAGS), *_opt(a, "label"), *_opt(a, "source_name", "source-name")]


def _set_options(a: dict[str, Any]) -> list[str]:
    out = _opt(a, "title") + _opt(a, "description") + _opt(a, "title_column", "title-column")
    out += _opt(a, "audiences", join=True)
    out += _opt(a, "max_outdated_percent", "max-outdated-percent")
    out += _bool_options(a, ("history",))
    return out + _flag(a, "confirm", "--yes")


def _set_choices(a: dict[str, Any]) -> list[str]:
    return ["dataset", "set-choices", CFG, BY, "--", a["dataset"], a["column"], _csv(a["choices"])]


def _documents_cmd(sub: str) -> Callable[[dict[str, Any]], list[str]]:
    return lambda a: ["document", sub, CFG, BY, "--", *a["docs"]]


def _dataset_delete(a: dict[str, Any]) -> list[str]:
    out = ["dataset", "delete", CFG, *_flag(a, "delete_saved_queries", "--delete-saved-queries")]
    return [*out, f"--max-rows={DATASET_DELETE_MAX_ROWS}", BY, "--", a["dataset"]]


def _reprocess_cmd(args: dict[str, Any]) -> list[str]:
    out = ["reprocess", CFG]
    out += _opt(args, "doc") + _opt(args, "content_type", "content-type")
    out += _flag(args, "all", "--all") + _flag(args, "retry_failed", "--retry-failed")
    out += _flag(args, "cancel_queued", "--cancel-queued")
    return out + _opt(args, "limit")


def _processing_cmd(action: str) -> Callable[[dict[str, Any]], list[str]]:
    def build(a: dict[str, Any]) -> list[str]:
        out = ["processing", action, CFG]
        out += _flag(a, "all", "--all") + _opt(a, "doc", "document") + _opt(a, "group") + _opt(a, "limit")
        return out

    return build


def _enhancement_cmd(action: str, positional: str | None = None) -> Callable[[dict[str, Any]], list[str]]:
    def build(a: dict[str, Any]) -> list[str]:
        out = ["enhancement", action, CFG, BY]
        if action == "acknowledge-upstream":
            out += _opt(a, "note")
        if action == "request":
            out += _opt(a, "doc", "document")
        return [*out, "--", a[positional]] if positional else out

    return build


def _grant_cmd(a: dict[str, Any]) -> list[str]:
    return ["candidates", "grant", CFG, BY, f"--build={a['build']}", f"--email={a['email']}",
            f"--hours={a['hours']}"]


def _revoke_cmd(a: dict[str, Any]) -> list[str]:
    return ["candidates", "revoke", CFG, BY, f"--build={a['build']}", f"--email={a['email']}"]


def _backfill_cmd(mode: str) -> Callable[[dict[str, Any]], list[str]]:
    return lambda a: ["processing", "backfill", CFG, f"--{mode}", *_opt(a, "limit")]


def _inproc(_args: dict[str, Any]) -> list[str]:
    raise OpError("this operation runs in the panel process and has no command line")


def _plain(words: list[str]) -> Callable[[dict[str, Any]], list[str]]:
    return lambda args: list(words)


def _setup_plan(args: dict[str, Any]) -> list[str]:
    return ["setup", "plan", CFG]


def _cli(
    name: str,
    keys: tuple[str, ...],
    build: Callable[[dict[str, Any]], list[str]],
    optional: tuple[str, ...] = (),
    config_op: bool = True,
    needs_by: bool = False,
    native_dry_run: bool = False,
    needs_digest: bool = False,
    digest_key: str | None = None,
    writes_config: bool = False,
) -> Op:
    return Op(
        name, "cli", keys, optional, build, config_op, needs_by, native_dry_run, needs_digest, digest_key,
        writes_config,
    )


def _in(name: str, optional: tuple[str, ...] = ()) -> Op:
    return Op(name, "inproc", (), optional, _inproc)


def _build_ops() -> dict[str, Op]:
    ops: list[Op] = [
        _cli(
            "label.add",
            ("name", "description"),
            _cmd(
                ["label", "add"],
                lambda a: [f"--description={a['description']}"],
                lambda a: [a["name"]],
            ),
        ),
        _cli(
            "label.describe",
            ("name", "description"),
            _cmd(["label", "rename"], _no_options, lambda a: [a["name"], a["description"]]),
        ),
        _cli("label.archive", ("name",), _name_only(["label", "archive"])),
        _cli("label.unarchive", ("name",), _name_only(["label", "unarchive"])),
        _cli("label.remove", ("name",), _name_only(["label", "remove"])),
        _cli(
            "person.add",
            ("login", "email"),
            _cmd(["person", "add"], _no_options, lambda a: [a["login"], a["email"]]),
        ),
        _cli(
            "person.remove",
            ("login", "from_groups"),
            _cmd(
                ["person", "remove"],
                lambda a: _flag(a, "from_groups", "--from-groups"),
                lambda a: [a["login"]],
            ),
        ),
        _cli(
            "group.add",
            ("name", "members", "approvers"),
            _cmd(
                ["group", "add"],
                lambda a: [f"--members={_csv(a['members'])}", f"--approvers={_csv(a['approvers'])}"],
                lambda a: [a["name"]],
            ),
        ),
        _cli("group.archive", ("name",), _name_only(["group", "archive"])),
        _cli("group.unarchive", ("name",), _name_only(["group", "unarchive"])),
        _cli(
            "group.remove",
            ("name", "confirm"),
            _cmd(["group", "remove"], lambda a: _flag(a, "confirm", "--yes"), lambda a: [a["name"]]),
        ),
        _cli(
            "member.add",
            ("group", "login"),
            _cmd(["group", "member", "add"], _no_options, lambda a: [a["group"], a["login"]]),
        ),
        _cli(
            "member.remove",
            ("group", "login", "with_approver"),
            _cmd(
                ["group", "member", "remove"],
                lambda a: _flag(a, "with_approver", "--with-approver"),
                lambda a: [a["group"], a["login"]],
            ),
        ),
        _cli(
            "approver.add",
            ("group", "login"),
            _cmd(["group", "approver", "add"], _no_options, lambda a: [a["group"], a["login"]]),
        ),
        _cli(
            "approver.remove",
            ("group", "login"),
            _cmd(["group", "approver", "remove"], _no_options, lambda a: [a["group"], a["login"]]),
        ),
        _cli("health.setup_plan", (), _setup_plan, config_op=False),
        _cli("health.index_check", (), _plain(["check"]), config_op=False),
        _cli(
            "item.move",
            ("id", "from_group", "to_group"),
            lambda a: [
                "move",
                CFG,
                f"--from={a['from_group']}",
                f"--to={a['to_group']}",
                BY,
                "--",
                a["id"],
            ],
            config_op=False,
            needs_by=True,
        ),
        _cli(
            "dataset.create",
            ("dataset", "title", "audiences"),
            _dataset_cmd("create", _create_options, ("dataset",)),
            optional=("description",),
            config_op=False,
            needs_by=True,
        ),
        _cli(
            "dataset.add_column",
            ("dataset", "column", "type"),
            _dataset_cmd("add-column", _add_column_options, ("dataset", "column")),
            optional=("label", "choices", "ref", "source_name", *COLUMN_FLAGS),
            config_op=False,
            needs_by=True,
        ),
        _cli(
            "dataset.rename_column",
            ("dataset", "column", "new_name"),
            _dataset_cmd("rename-column", _no_options, ("dataset", "column", "new_name")),
            config_op=False,
            needs_by=True,
        ),
        _cli(
            "dataset.drop_column",
            ("dataset", "column", "confirm"),
            _dataset_cmd("drop-column", lambda a: _flag(a, "confirm", "--yes"), ("dataset", "column")),
            config_op=False,
            needs_by=True,
        ),
        _cli(
            "dataset.set_flags",
            ("dataset", "column"),
            _dataset_cmd("set-flags", _set_flags_options, ("dataset", "column")),
            optional=("label", "source_name", *COLUMN_FLAGS),
            config_op=False,
            needs_by=True,
        ),
        _cli(
            "dataset.set_choices",
            ("dataset", "column", "choices"),
            _set_choices,
            config_op=False,
            needs_by=True,
        ),
        _cli(
            "dataset.set",
            ("dataset",),
            _dataset_cmd("set", _set_options, ("dataset",)),
            optional=(
                "title", "description", "title_column", "audiences", "max_outdated_percent",
                "history", "confirm",
            ),
            config_op=False,
            needs_by=True,
        ),
        _cli("documents.reindex", (), _plain(["reindex"]), config_op=False),
        _cli(
            "documents.reprocess",
            (),
            _reprocess_cmd,
            optional=("doc", "content_type", "all", "limit", "retry_failed", "cancel_queued"),
            config_op=False,
            native_dry_run=True,
        ),
        _cli(
            "documents.withdraw",
            ("docs",),
            _documents_cmd("withdraw"),
            config_op=False,
            needs_by=True,
            native_dry_run=True,
            needs_digest=True,
        ),
        _cli(
            "documents.purge",
            ("docs",),
            _documents_cmd("purge"),
            config_op=False,
            needs_by=True,
            native_dry_run=True,
            needs_digest=True,
        ),
        _cli(
            "dataset.delete",
            ("dataset",),
            _dataset_delete,
            optional=("delete_saved_queries",),
            config_op=False,
            needs_by=True,
            native_dry_run=True,
            needs_digest=True,
        ),
        _cli(
            "key.revoke",
            ("id", "confirm"),
            lambda a: ["key", "revoke", "--", a["id"]],
            config_op=False,
        ),
        _cli(
            "profile.save",
            ("name", "text"),
            lambda a: ["profile", "set", CFG, BY, "--", a["name"], a["text"]],
            config_op=False,
            needs_by=True,
            native_dry_run=True,
            needs_digest=True,
            writes_config=True,
        ),
        *(
            _cli(
                f"processing.{action}",
                (),
                _processing_cmd(action),
                optional=("all", "doc", "group", "limit"),
                config_op=False,
                native_dry_run=True,
                digest_key="all",
            )
            for action in ("rederive", "reassess", "reindex")
        ),
        _cli("processing.backfill_preview", (), _backfill_cmd("dry-run"), config_op=False),
        _cli(
            "processing.backfill_apply", ("confirm",), _backfill_cmd("apply"), optional=("limit",),
            config_op=False,
        ),
        _cli("processing.backfill_revert", ("confirm",), _backfill_cmd("revert"), config_op=False),
        _cli(
            "enhancement.request", ("doc",), _enhancement_cmd("request"), config_op=False, needs_by=True
        ),
        _cli(
            "enhancement.admission", ("state",), _enhancement_cmd("admission", "state"), config_op=False,
            needs_by=True,
        ),
        *(
            _cli(f"enhancement.{a}", (), _enhancement_cmd(a), config_op=False, needs_by=True)
            for a in ("pause", "drain", "resume")
        ),
        *(
            _cli(
                f"enhancement.{a}", ("enhancement_id",), _enhancement_cmd(a, "enhancement_id"),
                config_op=False, needs_by=True,
            )
            for a in ("cancel", "retry")
        ),
        _cli(
            "enhancement.acknowledge_upstream", (), _enhancement_cmd("acknowledge-upstream"),
            optional=("note",), config_op=False, needs_by=True,
        ),
        _cli("candidates.grant", ("build", "email", "hours"), _grant_cmd, config_op=False, needs_by=True),
        _cli("candidates.revoke", ("build", "email"), _revoke_cmd, config_op=False, needs_by=True),
        _in("profiles.validate"),
        _in("jobs.retry", optional=("ids",)),
        _in("jobs.reclaim"),
        _in("embeddings.requeue"),
    ]
    return {o.name: o for o in ops}


OPS: dict[str, Op] = _build_ops()
PREVIEWABLE_OPS: list[str] = sorted(name for name, op in OPS.items() if op.previewable)

# which kind of name each op takes
_NAME_KIND = {
    "profile.save": "profile",
    "label.add": "label",
    "label.describe": "label",
    "label.archive": "label",
    "label.unarchive": "label",
    "label.remove": "label",
    "group.add": "group",
    "group.archive": "group",
    "group.unarchive": "group",
    "group.remove": "group",
}


def validate(
    op: str, args: object, dry_run: object, config_sha256: object, preview_digest: object = None
) -> ValidatedOp:
    spec = OPS.get(op) if isinstance(op, str) else None
    if spec is None:
        raise OpError("unknown operation")
    if not isinstance(args, dict) or not all(isinstance(k, str) for k in args):
        raise OpError("args must be an object")
    allowed = {*spec.keys, *spec.optional}
    extra = sorted(set(args) - allowed)
    if extra:
        raise OpError(f"unexpected argument: {extra[0][:40]}")
    missing = [k for k in spec.keys if k not in args]
    if missing:
        raise OpError(f"missing argument: {missing[0]}")
    clean: dict[str, Any] = {}
    for key, value in args.items():
        if key == "name":
            rule = _NAME_RULES[_NAME_KIND[op]]
        elif key == "id" and op == "key.revoke":
            rule = _key_id
        else:
            rule = RULES[key]
        clean[key] = rule(value)
    if not isinstance(dry_run, bool):
        raise OpError("dry_run must be true or false")
    if dry_run and not spec.previewable:
        raise OpError("dry_run is not available for this operation")
    if op == "key.revoke" and clean["confirm"] is not True:
        raise OpError("confirm must be true")
    if op == "documents.reprocess":
        _check_reprocess(clean, dry_run)
    if spec.digest_key is not None:
        _check_selection(clean)
    if op.startswith("processing.backfill") and "confirm" in clean and clean["confirm"] is not True:
        raise OpError("confirm must be true")
    sha: str | None = None
    if config_sha256 is not None:
        if not spec.is_config_op:
            raise OpError("config_sha256 is not available for this operation")
        if not isinstance(config_sha256, str) or not SHA256_RE.fullmatch(config_sha256):
            raise OpError("config_sha256 must be 64 lower case hex digits")
        sha = config_sha256
    digest = _check_digest(spec, dry_run, preview_digest, clean)
    return ValidatedOp(spec, clean, dry_run, sha, digest)


def _check_digest(spec: Op, dry_run: bool, value: object, args: dict[str, Any]) -> str | None:
    if not spec.needs_digest and not (spec.digest_key and args.get(spec.digest_key) is True):
        if value is not None:
            raise OpError("preview_digest is not available for this operation")
        return None
    if dry_run:
        if value is not None:
            raise OpError("preview_digest is not available with a dry run")
        return None
    if value is None:
        raise OpError("preview_digest is required: preview first")
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
        raise OpError("preview_digest must be 64 lower case hex digits")
    return value


def _check_selection(args: dict[str, Any]) -> None:
    """``kh processing rederive|reassess|reindex``: exactly one of ``all`` (true), ``doc`` or ``group``."""
    if "all" in args and args["all"] is not True:
        raise OpError("all must be true when it is given")
    if len([k for k in ("all", "doc", "group") if k in args]) != 1:
        raise OpError("give exactly one of all, doc or group")


def _check_reprocess(args: dict[str, Any], dry_run: bool) -> None:
    if args.get("cancel_queued"):
        if set(args) != {"cancel_queued"}:
            raise OpError("cancel_queued takes no other argument")
        if dry_run:
            raise OpError("dry_run is not available with cancel_queued")
        return
    chosen = [k for k in ("doc", "content_type") if k in args] + (["all"] if args.get("all") else [])
    if len(chosen) != 1:
        raise OpError("give exactly one of doc, content_type or all")


def argv(valid: ValidatedOp, config_file: str, by: str | None = None) -> list[str]:
    """The ``kh`` arguments (without the interpreter) for a validated ``cli`` operation."""
    built = valid.op.build(valid.args)
    if valid.op.needs_by:
        if by is None:
            raise OpError("signed-in email is missing")
        built = [f"--by={by}" if t == BY else t for t in built]
    common: list[str] = [f"--config={config_file}"]
    if valid.op.is_config_op:
        if valid.dry_run:
            common.append("--dry-run")
        if valid.config_sha256 is not None:
            common.append(f"--if-sha256={valid.config_sha256}")
    if valid.op.native_dry_run and valid.dry_run:
        common.append("--dry-run")
    if valid.preview_digest is not None:
        common.append(f"--confirm={valid.preview_digest}")
    if CFG not in built:
        return built
    i = built.index(CFG)
    if valid.name == "health.setup_plan":
        return [*built[:i], *common]
    return [*built[:i], *common, *built[i + 1 :]]
