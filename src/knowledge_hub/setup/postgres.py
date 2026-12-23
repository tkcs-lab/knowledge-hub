"""The postgres step: roles, database, extension, migrations and groups (plan 3.7 step 1)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from knowledge_hub.config import KhConfig
from knowledge_hub.datasets.ddl import ZONE_PROBLEMS_SQL
from knowledge_hub.db.migrate import migrate, pending
from knowledge_hub.settings import Settings
from knowledge_hub.setup.steps import Change

ROLES = ("migrator", "app", "indexer", "review")
EXTENSION = "vector"
BI_ROLE = "kh_bi"


class PostgresStep:
    name = "postgres"

    def __init__(
        self,
        config: KhConfig,
        settings: Settings,
        admin_dsn: str | None,
        declassify: Iterable[str] = (),
    ) -> None:
        self._config = config
        self._declassify = frozenset(declassify)
        self._settings = settings
        self._admin = admin_dsn

    # -- helpers -----------------------------------------------------------------

    def _password(self, role: str) -> str | None:
        file: Path | None = getattr(self._settings, f"db_{role}_password_file")
        return file.read_text().strip() if file is not None else None

    def _db_dsn(self, dsn: str) -> str:
        return make_conninfo(dsn, dbname=self._settings.db_name)

    async def _connect(self, dsn: str) -> psycopg.AsyncConnection:
        return await psycopg.AsyncConnection.connect(dsn, autocommit=True)

    async def _server_state(
        self, conn: psycopg.AsyncConnection
    ) -> tuple[dict[str, tuple[bool, bool]], str | None]:
        cur = await conn.execute(
            "SELECT rolname, rolcanlogin AND NOT rolsuper AND NOT rolbypassrls "
            "FROM pg_roles WHERE rolname = ANY (%s)",
            ([f"kh_{r}" for r in ROLES],),
        )
        roles = {name: (True, bool(ok)) for name, ok in await cur.fetchall()}
        cur = await conn.execute(
            "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s",
            (self._settings.db_name,),
        )
        row = await cur.fetchone()
        return roles, (row[0] if row else None)

    async def _has_bi_role(self, conn: psycopg.AsyncConnection) -> bool:
        cur = await conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (BI_ROLE,))
        return await cur.fetchone() is not None

    async def _bi_logins(self, conn: psycopg.AsyncConnection) -> list[str]:
        cur = await conn.execute(
            "SELECT rolname FROM pg_roles WHERE rolname ~ '^kh_bi_[a-z2-7]{10}$' ORDER BY rolname"
        )
        return [r[0] for r in await cur.fetchall()]

    async def _bi_lines(self, names: list[str]) -> list[Change]:
        """``i`` for a mapped BI login, ``!`` for one without a mapping (not blocking)."""
        try:
            async with await self._connect(self._settings.dsn("migrator")) as conn:
                cur = await conn.execute("SELECT role_name, audience FROM kh.bi_roles")
                mapped = {r: g for r, g in await cur.fetchall()}
        except psycopg.Error:  # no database yet, or the table arrives with migration 0007
            return []
        return [
            Change("i", f"bi role {n} for {mapped[n]}")
            if n in mapped
            else Change("!", f"bi role {n} has no mapping")
            for n in names
        ]

    async def _has_extension(self, dsn: str) -> bool:
        async with await self._connect(self._db_dsn(dsn)) as conn:
            cur = await conn.execute("SELECT 1 FROM pg_extension WHERE extname = %s", (EXTENSION,))
            return await cur.fetchone() is not None

    # -- plan / apply ------------------------------------------------------------

    async def plan(self) -> list[Change]:
        out, ready = await self._server_changes()
        if ready:
            out += await self._database_changes(prune=None)
        return out

    async def _server_changes(self) -> tuple[list[Change], bool]:
        """Role, database and extension lines; ``ready`` is true when the database is usable."""
        db = self._settings.db_name
        refuse = self._admin is None
        mark = "!" if refuse else "+"
        out: list[Change] = []
        if refuse:
            try:
                conn = await self._connect(make_conninfo(self._settings.dsn("migrator"), dbname="postgres"))
            except psycopg.OperationalError:
                return [
                    Change("!", "role kh_migrator: cannot connect without an admin DSN"),
                    Change("!", f"database {db}: cannot be checked"),
                    Change("!", f"extension {EXTENSION}: cannot be checked"),
                ], False
            probe = self._settings.dsn("migrator")
        else:
            conn = await self._connect(self._admin)  # type: ignore[arg-type]
            probe = self._admin  # type: ignore[assignment]
        async with conn:
            roles, owner = await self._server_state(conn)
            has_bi = await self._has_bi_role(conn)
            bi_names = await self._bi_logins(conn)
        for role in ROLES:
            name = f"kh_{role}"
            if name not in roles:
                out.append(Change(mark, f"role {name}"))  # type: ignore[arg-type]
            elif not roles[name][1]:
                out.append(Change("!" if refuse else "~", f"role {name}: attributes"))
        if not has_bi:
            out.append(Change("+", f"role {BI_ROLE}"))
        if owner is None:
            out.append(Change(mark, f"database {db}"))  # type: ignore[arg-type]
        elif owner != "kh_migrator":
            out.append(Change("!" if refuse else "~", f"database {db}: owner is {owner}"))
        if owner is None:
            out.append(Change(mark, f"extension {EXTENSION}"))  # type: ignore[arg-type]
        elif not await self._has_extension(probe):
            out.append(Change(mark, f"extension {EXTENSION}"))  # type: ignore[arg-type]
        ready = not refuse_blocks(out)
        if ready and bi_names and owner is not None:
            out += await self._bi_lines(bi_names)
        return out, ready

    async def _database_changes(self, prune: bool | None) -> list[Change]:
        """Pending migrations and group sync; ``prune`` None means plan only."""
        dsn = self._settings.dsn("migrator")
        out: list[Change] = []
        try:
            names = await asyncio.to_thread(pending, dsn)
        except psycopg.OperationalError:
            names = [n for n, _ in _shipped()]
        if prune is not None and names:
            await asyncio.to_thread(migrate, dsn)
        out += [Change("+", f"migration {n}") for n in names]
        out += await self._groups(dsn, prune)
        return out

    async def _groups(self, dsn: str, prune: bool | None) -> list[Change]:
        out: list[Change] = []
        try:
            conn = await self._connect(dsn)
        except psycopg.OperationalError:
            conn = None
        if conn is None:
            return self._new_groups()
        async with conn:
            cur = await conn.execute("SELECT to_regclass('kh.groups') IS NOT NULL")
            row = await cur.fetchone()
            existing: dict[str, bool] = {}
            has_flag = False
            if not (row and row[0]):  # before migration 0001: plan only
                return self._new_groups()
            cur = await conn.execute(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns"
                " WHERE table_schema = 'kh' AND table_name = 'groups' AND column_name = 'local_only')"
            )
            row = await cur.fetchone()
            has_flag = bool(row and row[0])
            flag_sql = "local_only" if has_flag else "false"
            query = sql.SQL("SELECT name, {} FROM kh.groups").format(sql.SQL(flag_sql))
            cur = await conn.execute(query)
            existing = {n: bool(flag) for n, flag in await cur.fetchall()}
            out += await self._sync_flags(conn, existing, has_flag, write=prune is not None)
            for name in existing:
                if name in self._config.groups:
                    continue
                if prune:
                    out.append(await self._remove_group(conn, name))
                else:
                    out.append(Change("?", f"unmanaged group {name}"))
        return out

    def _new_groups(self) -> list[Change]:
        return [
            Change("+", f"group {n}" + (" (local-only)" if g.local_only else ""))
            for n, g in self._config.groups.items()
        ]

    async def _sync_flags(
        self, conn: psycopg.AsyncConnection, existing: dict[str, bool], has_flag: bool, *, write: bool
    ) -> list[Change]:
        """Add groups and write ``local_only`` in one transaction (plan 3.4).

        Marking that would leave a mixed dataset or a ref from a non-local to a local-only dataset
        rolls everything back and reports ``!``. A flag true in the database and false in the
        configuration stays true until the group is named in ``--declassify``. Without a write
        (plan) the same statements run and roll back, so the plan shows what apply would refuse.
        """
        out: list[Change] = []
        stays: list[Change] = []
        async with conn.transaction(force_rollback=not write):
            for name, group in self._config.groups.items():
                wanted = group.local_only
                suffix = " (local-only)" if wanted else ""
                if name not in existing:
                    out.append(Change("+", f"group {name}{suffix}"))
                    if has_flag:
                        await conn.execute(
                            "INSERT INTO kh.groups (name, local_only) VALUES (%s, %s)", (name, wanted)
                        )
                    else:
                        await conn.execute("INSERT INTO kh.groups (name) VALUES (%s)", (name,))
                    continue
                current = existing[name]
                if wanted and not current:
                    out.append(Change("~", f"group {name}: local-only"))
                elif current and not wanted and name in self._declassify:
                    out.append(Change("~", f"group {name}: no longer local-only"))
                elif current and not wanted:
                    stays.append(
                        Change("!", f"group {name} stays local-only: run khctl setup --declassify {name}")
                    )
                    continue
                else:
                    continue
                if has_flag:
                    await conn.execute(
                        "UPDATE kh.groups SET local_only = %s WHERE name = %s", (wanted, name)
                    )
            if has_flag:
                cur = await conn.execute(ZONE_PROBLEMS_SQL)
                problems = [Change("!", f"group zone: {text}") for _d, _o, text in await cur.fetchall()]
                if problems:
                    out = []  # nothing of this transaction is applied
                    stays = [*problems, *stays]
                    raise psycopg.Rollback()
        return out + stays

    async def sync_groups(self, *, write: bool) -> list[Change]:
        """Add the configured groups only: no roles, database or migrations."""
        return await self._groups(self._settings.dsn("migrator"), False if write else None)

    async def remove_group(self, name: str, *, write: bool) -> Change:
        """Remove one group; records still using it refuse, ``write`` False only reports."""
        async with await self._connect(self._settings.dsn("migrator")) as conn:
            cur = await conn.execute("SELECT 1 FROM kh.groups WHERE name = %s", (name,))
            row = await cur.fetchone()
            if row is None:
                return Change("i", f"group {name}: not in the database")
            return await self._remove_group(conn, name, write=write, moves=True)

    async def group_usage(self, name: str) -> tuple[int, int]:
        """Documents and records whose audience is the group."""
        async with await self._connect(self._settings.dsn("migrator")) as conn:
            cur = await conn.execute(
                "SELECT (SELECT count(*) FROM kh.documents WHERE audience = %(n)s),"
                " (SELECT count(*) FROM kh.records WHERE audience = %(n)s)",
                {"n": name},
            )
            row = await cur.fetchone()
            return (int(row[0]), int(row[1])) if row else (0, 0)

    @staticmethod
    async def _dataset_references(conn: psycopg.AsyncConnection, name: str) -> str:
        """What of the datasets feature still points at the group (they all reference ``kh.groups``)."""
        counts: list[tuple[str, int]] = []
        for label, table in (
            ("saved queries", "saved_queries"),
            ("dataset syncs", "dataset_syncs"),
            ("BI roles", "bi_roles"),
        ):
            query = sql.SQL("SELECT count(*) FROM kh.{} WHERE audience = %s").format(sql.Identifier(table))
            cur = await conn.execute(query, (name,))
            row = await cur.fetchone()
            counts.append((label, int(row[0]) if row else 0))
        rows = 0
        cur = await conn.execute("SELECT name FROM kh.datasets")
        for (dataset,) in await cur.fetchall():
            query = sql.SQL("SELECT count(*) FROM {} WHERE _audience = %s").format(
                sql.Identifier("kh_data", dataset)
            )
            cur = await conn.execute(query, (name,))
            row = await cur.fetchone()
            rows += int(row[0]) if row else 0
        counts.append(("dataset rows", rows))
        return ", ".join(f"{n} {label}" for label, n in counts if n)

    async def _remove_group(
        self, conn: psycopg.AsyncConnection, name: str, *, write: bool = True, moves: bool = False
    ) -> Change:
        cur = await conn.execute("SELECT count(*) FROM kh.records WHERE audience = %s", (name,))
        row = await cur.fetchone()
        records = int(row[0]) if row else 0
        if records:
            return Change("!", f"group {name}: still has {records} records")
        used = await self._dataset_references(conn, name)
        if used:
            return Change("!", f"group {name}: still used by {used}")
        if not write:
            return Change("-", f"group {name}")
        async with conn.transaction():
            await conn.execute("DELETE FROM kh.documents WHERE audience = %s", (name,))
            if moves:  # only ``kh group remove``; ``setup apply --prune`` leaves them alone
                await conn.execute("DELETE FROM kh.record_moves WHERE audience = %s", (name,))
                await conn.execute("DELETE FROM kh.document_moves WHERE audience = %s", (name,))
            await conn.execute("DELETE FROM kh.groups WHERE name = %s", (name,))
        return Change("-", f"group {name}")

    async def apply(self, prune: bool) -> list[Change]:
        out, ready = await self._server_changes()
        if self._admin is not None:
            await self.apply_server()
        if ready:
            out += await self._database_changes(prune=prune)
        return out

    async def apply_server(self, *, create_extension: bool = True) -> None:
        """Roles, database and (unless ``create_extension`` is false) the extension; needs the admin DSN."""
        db = self._settings.db_name
        async with await self._connect(self._admin) as conn:  # type: ignore[arg-type]
            roles, owner = await self._server_state(conn)
            if not await self._has_bi_role(conn):
                await conn.execute(
                    sql.SQL("CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS").format(sql.Identifier(BI_ROLE))
                )
            for role in ROLES:
                name = f"kh_{role}"
                verb = "ALTER" if name in roles else "CREATE"
                stmt = sql.SQL(f"{verb} ROLE {{}} LOGIN NOSUPERUSER NOBYPASSRLS").format(sql.Identifier(name))
                password = self._password(role)
                if password is not None:
                    stmt = stmt + sql.SQL(" PASSWORD {}").format(sql.Literal(password))
                await conn.execute(stmt)
            if owner is None:
                await conn.execute(sql.SQL("CREATE DATABASE {} OWNER kh_migrator").format(sql.Identifier(db)))
            elif owner != "kh_migrator":
                await conn.execute(
                    sql.SQL("ALTER DATABASE {} OWNER TO kh_migrator").format(sql.Identifier(db))
                )
        if not create_extension:
            return
        async with await self._connect(self._db_dsn(self._admin)) as conn:  # type: ignore[arg-type]
            await conn.execute(sql.SQL("CREATE EXTENSION IF NOT EXISTS {}").format(sql.Identifier(EXTENSION)))


def refuse_blocks(changes: list[Change]) -> bool:
    """True when a ``!`` line means the database cannot be used yet."""
    return any(c.prefix == "!" and not c.text.startswith("bi role") for c in changes)


def _shipped() -> list[tuple[str, str]]:
    from knowledge_hub.db.migrate import _migration_files

    return _migration_files()
