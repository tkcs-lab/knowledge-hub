"""``kh dataset``: define datasets and their columns, as an administrator (plan 72, 3.2)."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import logging
import os
import sys
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

from knowledge_hub.config import KhConfig, load_config
from knowledge_hub.datasets import bi, ddl, lifecycle
from knowledge_hub.datasets.importer import ImportRefused, import_csv
from knowledge_hub.datasets.model import SYNC_RE, Column, Dataset, DatasetError
from knowledge_hub.deps import build_deps, close_deps
from knowledge_hub.mcp.errors import KhError
from knowledge_hub.settings import load_settings

log = logging.getLogger(__name__)


class _Refused(Exception):
    def __init__(self, text: str, code: int = 1) -> None:
        super().__init__(text)
        self.code = code


def _csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def build_parser() -> argparse.ArgumentParser:
    env = os.environ.get("KH_CONFIG_FILE")
    parser = argparse.ArgumentParser(prog="kh dataset")
    sub = parser.add_subparsers(dest="command", required=True)

    def mutating(name: str, help_: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_)
        p.add_argument("--by", required=True, help="email of the administrator")
        p.add_argument("--config", type=Path, default=Path(env) if env else None, help="path of kh.yaml")
        return p

    p = mutating("create", "create a dataset")
    p.add_argument("name")
    p.add_argument("--title", required=True)
    p.add_argument("--audiences", required=True, type=_csv)
    p.add_argument("--description", default="")

    p = mutating("delete", "delete a dataset, its rows and its mirrored records")
    p.add_argument("name")
    p.add_argument("--dry-run", action="store_true", help="print what would be deleted and a digest")
    p.add_argument("--confirm", metavar="DIGEST", help="delete; the digest of a preview")
    p.add_argument("--delete-saved-queries", action="store_true")
    p.add_argument("--max-rows", type=int, metavar="N", help="refuse a dataset with more rows (and history)")

    p = mutating("add-column", "add a column")
    p.add_argument("dataset")
    p.add_argument("column")
    p.add_argument("--type", required=True, dest="col_type")
    p.add_argument("--label")
    p.add_argument("--choices", type=_csv, default=[])
    p.add_argument("--ref", default="")
    p.add_argument("--source-name", default="")
    for flag in ("filterable", "embed", "sensitive", "indexed"):
        p.add_argument(f"--{flag}", action="store_true")

    p = mutating("rename-column", "rename a column")
    p.add_argument("dataset")
    p.add_argument("old")
    p.add_argument("new")

    p = mutating("drop-column", "drop a column and its values")
    p.add_argument("dataset")
    p.add_argument("column")
    p.add_argument("--yes", action="store_true")

    p = mutating("set-flags", "change a column's flags, label or source name")
    p.add_argument("dataset")
    p.add_argument("column")
    for flag in ("filterable", "embed", "sensitive", "indexed"):
        p.add_argument(f"--{flag}", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--label")
    p.add_argument("--source-name")

    p = mutating("set-choices", "replace the choices of a choice column")
    p.add_argument("dataset")
    p.add_argument("column")
    p.add_argument("choices", type=_csv)

    p = mutating("set", "change a dataset")
    p.add_argument("dataset")
    p.add_argument("--title")
    p.add_argument("--description")
    p.add_argument("--title-column")
    p.add_argument("--audiences", type=_csv)
    p.add_argument("--max-outdated-percent", type=int)
    p.add_argument("--history", action=argparse.BooleanOptionalAction, default=None)
    p.add_argument("--yes", action="store_true")
    p.add_argument(
        "--declassify",
        action="store_true",
        help="allow a local-only dataset to change to audiences that are not local-only",
    )

    p = mutating("import", "import a CSV file")
    p.add_argument("dataset")
    p.add_argument("file", type=Path)
    p.add_argument("--audience", required=True)
    p.add_argument("--key-column", default="key")
    p.add_argument("--updated-column", default="source_updated_at")
    p.add_argument("--sync-id", default="")
    p.add_argument("--finish", action="store_true")
    p.add_argument("--force", action="store_true")

    bi_p = sub.add_parser("bi-role", help="read-only database logins for BI tools")
    bi_sub = bi_p.add_subparsers(dest="bi_command", required=True)
    for name, arg in (("create", "group"), ("rotate", "role"), ("drop", "role")):
        p = bi_sub.add_parser(name)
        p.add_argument(arg)
        p.add_argument("--by", required=True, help="email of the administrator")
        p.add_argument("--config", type=Path, default=Path(env) if env else None, help="path of kh.yaml")
        if name == "drop":
            p.add_argument("--yes", action="store_true")
    p = bi_sub.add_parser("list")
    p.add_argument("--json", action="store_true")

    for name, help_ in (("list", "list datasets"), ("show", "show a dataset")):
        p = sub.add_parser(name, help=help_)
        if name == "show":
            p.add_argument("dataset")
        p.add_argument("--json", action="store_true")
    return parser


def _flags(col: Column) -> str:
    return ",".join(f for f in ("filterable", "embed", "sensitive", "indexed") if getattr(col, f))


def _print_dataset(ds: Dataset, *, columns: bool) -> None:
    print(f"{ds.name}\t{ds.title}\t{','.join(ds.audiences)}\t{len(ds.columns)} columns")
    if columns:
        for c in ds.columns:
            print(f"{c.name}\t{c.type}\t{_flags(c)}")


def _check_audiences(config: KhConfig, audiences: list[str]) -> None:
    for audience in audiences:
        if not config.is_active(audience):
            raise _Refused(f"audience {audience} is not an active group")


def _mutate(args: argparse.Namespace, config: KhConfig, dsn: str) -> str:
    cmd = args.command
    if cmd == "create":
        _check_audiences(config, args.audiences)
        ddl.create_dataset(dsn, args.name, args.title, args.audiences, args.description)
        return f"created {args.name}"
    if cmd == "add-column":
        col = Column(
            name=args.column,
            type=args.col_type,
            label=args.label or args.column,
            ordinal=0,
            choices=tuple(args.choices),
            ref_dataset=args.ref,
            source_name=args.source_name,
            filterable=args.filterable,
            embed=args.embed,
            sensitive=args.sensitive,
            indexed=args.indexed,
        )
        ddl.add_column(dsn, args.dataset, col)
        return f"added column {args.column} to {args.dataset}"
    if cmd == "rename-column":
        ddl.rename_column(dsn, args.dataset, args.old, args.new)
        return f"renamed column {args.old} to {args.new} in {args.dataset}"
    if cmd == "drop-column":
        if not args.yes:
            raise _Refused(f"add --yes to drop column {args.column} and its values", 2)
        ddl.drop_column(dsn, args.dataset, args.column)
        return f"dropped column {args.column} from {args.dataset}"
    if cmd == "set-flags":
        ddl.set_flags(
            dsn,
            args.dataset,
            args.column,
            filterable=args.filterable,
            embed=args.embed,
            sensitive=args.sensitive,
            indexed=args.indexed,
            label=args.label,
            source_name=args.source_name,
        )
        return f"updated column {args.column} of {args.dataset}"
    if cmd == "set-choices":
        ddl.set_choices(dsn, args.dataset, args.column, args.choices)
        return f"updated choices of {args.column} in {args.dataset}"
    if args.audiences is not None:
        _check_audiences(config, args.audiences)
    if args.history is False and not args.yes and ddl.get_dataset(dsn, args.dataset).history:
        raise _Refused(f"add --yes to drop the history of {args.dataset}", 2)
    ddl.set_dataset(
        dsn,
        args.dataset,
        title=args.title,
        description=args.description,
        title_column=args.title_column,
        audiences=args.audiences,
        max_outdated_percent=args.max_outdated_percent,
        history=args.history,
        declassify=args.declassify,
        by=args.by.lower(),
        local_groups={n for n, g in config.groups.items() if g.local_only},
    )
    return f"updated {args.dataset}"


def _dataset_of(args: argparse.Namespace) -> str:
    return getattr(args, "name", None) or getattr(args, "dataset", "") or ""


def _read(args: argparse.Namespace, dsn: str) -> int:
    if args.command == "list":
        items = ddl.list_catalog(dsn)
        if args.json:
            print(json.dumps([dataclasses.asdict(d) for d in items], sort_keys=True))
        else:
            for ds in items:
                _print_dataset(ds, columns=False)
        return 0
    ds = ddl.get_dataset(dsn, args.dataset)
    if args.json:
        print(json.dumps(dataclasses.asdict(ds), sort_keys=True))
    else:
        _print_dataset(ds, columns=True)
    return 0


async def _import(args: argparse.Namespace, config: KhConfig, email: str) -> dict[str, int]:
    deps = await build_deps(load_settings(), config)
    try:
        return await import_csv(
            deps,
            args.file,
            args.dataset,
            args.audience,
            email,
            args.key_column,
            args.updated_column,
            args.sync_id,
            args.finish,
            args.force,
        )
    finally:
        await close_deps(deps)


def _admin_dsn(settings) -> str:
    file = settings.setup_pg_admin_dsn_file
    if file is None:
        raise _Refused("KH_SETUP_PG_ADMIN_DSN_FILE is required")
    return make_conninfo(file.read_text().strip(), dbname=settings.db_name)


def _bi(args: argparse.Namespace) -> int:
    settings = load_settings()
    if not settings.bi_enabled:
        raise _Refused("bi roles are disabled; set KH_BI_ENABLED=true")
    migrator = settings.dsn("migrator")
    if args.bi_command == "list":
        roles = bi.list_bi_roles(migrator)
        if args.json:
            print(json.dumps(roles, sort_keys=True))
        else:
            for r in roles:
                print(f"{r['role']}\t{r['group']}\t{r['created_at']}")
        return 0
    email = args.by.lower()
    if args.config is None:
        print("dataset: --config or KH_CONFIG_FILE is required")
        return 2
    config = load_config(args.config)
    if email not in config.admins:
        raise _Refused(f"{email} is not an administrator")
    admin = _admin_dsn(settings)
    if args.bi_command == "create":
        if not config.is_active(args.group):
            raise _Refused(f"{args.group} is not an active group")
        role, password = bi.create_bi_role(admin, migrator, args.group, email)
        log.info("dataset bi-role create by=%s role=%s group=%s", email, role, args.group)
    elif args.bi_command == "rotate":
        role, password = args.role, bi.rotate_bi_role(admin, migrator, args.role)
        log.info("dataset bi-role rotate by=%s role=%s", email, role)
    else:
        if not args.yes:
            raise _Refused(f"add --yes to drop {args.role}", 2)
        bi.drop_bi_role(admin, migrator, args.role)
        log.info("dataset bi-role drop by=%s role=%s", email, args.role)
        print(f"dataset: dropped {args.role}")
        return 0
    print(f"role {role}")
    print(f"password {password}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.command == "bi-role":
            return _bi(args)
        if args.command in ("list", "show"):
            return _read(args, load_settings().dsn("migrator"))
        email = args.by.lower()
        if args.command == "delete" and args.dry_run == (args.confirm is not None):
            raise _Refused("give --dry-run or --confirm", 2)
        if args.config is None:
            print("dataset: --config or KH_CONFIG_FILE is required")
            return 2
        config = load_config(args.config)
        if email not in config.admins:
            print(f"dataset: {email} is not an administrator")
            return 1
        if args.command == "delete":
            report = lifecycle.delete_dataset(
                load_settings().dsn("migrator"),
                args.name,
                by=email,
                confirm=args.confirm,
                delete_saved_queries=args.delete_saved_queries,
                max_rows=args.max_rows,
                local_groups={n for n, g in config.groups.items() if g.local_only},
            )
            if args.confirm is not None:
                log.info("dataset delete by=%s dataset=%s", email, args.name)
            print(json.dumps(report.as_dict(), sort_keys=True))
            return 0
        if args.command == "import":
            if args.finish and not args.sync_id:
                raise _Refused("--finish needs --sync-id", 2)
            if args.sync_id and not SYNC_RE.fullmatch(args.sync_id):
                raise _Refused("--sync-id is not valid", 2)
            summary = asyncio.run(_import(args, config, email))
            log.info("dataset import by=%s dataset=%s rows=%d", email, args.dataset, summary["rows"])
            print(json.dumps(summary, sort_keys=True))
            return 0
        done = _mutate(args, config, load_settings().dsn("migrator"))
    except _Refused as exc:
        print(f"dataset: {exc}")
        return exc.code
    except ImportRefused as exc:
        print(f"dataset: {exc}")
        return exc.code
    except KhError as exc:
        print(f"dataset: {exc.text}")
        return 1
    except DatasetError as exc:
        print(f"dataset: {exc}")
        return getattr(exc, "code", 1)
    except psycopg.Error as exc:
        print(f"dataset: database error: {str(exc).splitlines()[0] if str(exc) else type(exc).__name__}")
        return 1
    except ValueError as exc:  # config errors
        print(f"dataset: {exc}")
        return 2
    log.info("dataset %s by=%s dataset=%s", args.command, email, _dataset_of(args))
    print(f"dataset: {done}")
    return 0

