"""The governance step: categories, policies, digest and approvers follow the config (plan 109, 3.3, 3.11)."""

from __future__ import annotations

import time
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from knowledge_hub.config import KhConfig, governance_digest
from knowledge_hub.directory import store as directory_store
from knowledge_hub.directory.model import GroupFetch
from knowledge_hub.policy.approvers import effective_approvers, usable_snapshot
from knowledge_hub.setup.steps import Change

POLICY_COLUMNS = (
    "audience", "kind", "sources", "scope", "content_types", "authority", "max_authority", "labels",
    "operations", "publish", "on_update", "reduced_authority", "on_source_delete", "approver_group",
    "processing", "enhancement", "enhancement_profile", "provisional", "verification", "override_approvers",
    "promotion", "auto_requires",
)


class GovernanceError(Exception):
    """A change the database refuses; the runner prints it as ``setup: governance: <message>``."""


class GovernanceStep:
    name = "governance"

    def __init__(self, config: KhConfig, migrator_dsn: str) -> None:
        self._config = config
        self._dsn = migrator_dsn

    # --- wanted state (from KhConfig) -------------------------------------------------

    def _wanted_authority(self) -> dict[str, tuple[int, float, str]]:
        return {n: (c.rank, c.weight, c.description) for n, c in self._config.authority.items()}

    def _wanted_policies(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for name, p in self._config.policies.items():
            row: dict[str, Any] = {
                "audience": p.group, "kind": p.kind, "sources": list(p.sources), "scope": list(p.scope),
                "content_types": list(p.content_types), "authority": p.authority,
                "max_authority": p.max_authority, "labels": list(p.labels),
                "operations": list(p.operations), "publish": p.publish, "on_update": p.on_update,
                "reduced_authority": p.reduced_authority, "on_source_delete": p.on_source_delete,
                "approver_group": p.approvers, "processing": p.processing,
                "enhancement": p.enhancement.mode, "enhancement_profile": p.enhancement.profile,
                "provisional": p.enhancement.provisional, "verification": p.verification,
                "override_approvers": p.override_approvers, "promotion": p.enhancement.promotion,
                "auto_requires": list(p.enhancement.auto_requires),
            }
            out[name] = row
        return out

    def _wanted_approvers(self, fetched: dict[str, GroupFetch] | None) -> set[tuple[str, str]]:
        """Static approvers plus the directory's, from the stored snapshot (none when missing or stale)."""
        return {(a, e) for a, emails in effective_approvers(self._config, fetched).items() for e in emails}

    # --- stored state -----------------------------------------------------------------

    async def _stored(self, conn: psycopg.AsyncConnection) -> dict[str, Any]:
        cur = await conn.execute("SELECT to_regclass('kh.governance_state') IS NOT NULL")
        row = await cur.fetchone()
        if not row or not row[0]:
            return {"authority": {}, "policies": {}, "digest": None, "approvers": set(), "fetched": None}
        cur = await conn.execute("SELECT name, rank, weight, description FROM kh.authority")
        authority = {n: (r, w, d) for n, r, w, d in await cur.fetchall()}
        cols = ", ".join(POLICY_COLUMNS)
        cur = await conn.execute(f"SELECT name, {cols} FROM kh.policies")  # noqa: S608 (constants)
        policies = {r[0]: dict(zip(POLICY_COLUMNS, r[1:], strict=True)) for r in await cur.fetchall()}
        cur = await conn.execute("SELECT config_digest FROM kh.governance_state WHERE id = 1")
        drow = await cur.fetchone()
        cur = await conn.execute("SELECT audience, email FROM kh.approvers")
        approvers = {(a, e) for a, e in await cur.fetchall()}
        return {"authority": authority, "policies": policies, "digest": drow[0] if drow else None,
                "approvers": approvers, "fetched": await self._fetched(conn)}

    async def _fetched(self, conn: psycopg.AsyncConnection) -> dict[str, GroupFetch] | None:
        if self._config.directory.provider == "none":
            return None
        try:
            async with conn.transaction():
                snap = await directory_store.load_snapshot(conn)
        except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedFunction):
            return None
        return usable_snapshot(self._config, snap, time.time())

    def _diff(self, stored: dict[str, Any]) -> list[Change]:
        out: list[Change] = []
        want_auth = self._wanted_authority()
        for name, value in want_auth.items():
            if name not in stored["authority"]:
                out.append(Change("+", f"governance: authority {name}"))
            elif stored["authority"][name] != value:
                out.append(Change("~", f"governance: authority {name}"))
        for name in stored["authority"]:
            if name not in want_auth:
                out.append(Change("-", f"governance: authority {name}"))
        want_pol = self._wanted_policies()
        for name, row in want_pol.items():
            if name not in stored["policies"]:
                out.append(Change("+", f"governance: policy {name}"))
            elif stored["policies"][name] != row:
                out.append(Change("~", f"governance: policy {name}"))
        for name in stored["policies"]:
            if name not in want_pol:
                out.append(Change("-", f"governance: policy {name}"))
        digest = governance_digest(self._config)
        if stored["digest"] is None:
            out.append(Change("+", "governance: digest"))
        elif stored["digest"] != digest:
            out.append(Change("~", "governance: digest"))
        want_app = self._wanted_approvers(stored["fetched"])
        for audience, email in sorted(want_app - stored["approvers"]):
            out.append(Change("+", f"governance: approver {audience} {email}"))
        for audience, email in sorted(stored["approvers"] - want_app):
            out.append(Change("-", f"governance: approver {audience} {email}"))
        return out

    async def plan(self) -> list[Change]:
        async with await psycopg.AsyncConnection.connect(self._dsn, autocommit=True) as conn:
            return self._diff(await self._stored(conn))

    async def apply(self, prune: bool) -> list[Change]:
        async with await psycopg.AsyncConnection.connect(self._dsn) as conn:
            stored = await self._stored(conn)
            changes = self._diff(stored)
            if not changes:
                return []
            await self._write(conn, stored["fetched"])
            await conn.commit()
        return changes

    async def _write(self, conn: psycopg.AsyncConnection, fetched: dict[str, GroupFetch] | None) -> None:
        """Upsert and delete in one transaction: categories, policies, digest, approvers."""
        want_auth = self._wanted_authority()
        # Ranks are unique: park every stored rank below zero first so a swap cannot collide.
        await conn.execute("UPDATE kh.authority SET rank = -rank - 1000")
        for name, (rank, weight, description) in want_auth.items():
            await conn.execute(
                "INSERT INTO kh.authority (name, rank, weight, description) VALUES (%s, %s, %s, %s)"
                " ON CONFLICT (name) DO UPDATE SET rank = EXCLUDED.rank, weight = EXCLUDED.weight,"
                " description = EXCLUDED.description",
                (name, rank, weight, description),
            )
        want_pol = self._wanted_policies()
        cols = ", ".join(POLICY_COLUMNS)
        marks = ", ".join(["%s"] * (len(POLICY_COLUMNS) + 1))
        sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in POLICY_COLUMNS)
        for name, row in want_pol.items():
            await conn.execute(
                f"INSERT INTO kh.policies (name, {cols}) VALUES ({marks})"  # noqa: S608 (constants)
                f" ON CONFLICT (name) DO UPDATE SET {sets}",
                (name, *(row[c] for c in POLICY_COLUMNS)),
            )
        # A key whose policy vanishes loses it (ON DELETE SET NULL) and leaves nothing pending (plan 3.11).
        cur = await conn.execute(
            "SELECT id FROM kh.api_keys WHERE policy IS NOT NULL AND policy <> ALL (%s)", (list(want_pol),)
        )
        orphaned = [r[0] for r in await cur.fetchall()]
        await conn.execute("DELETE FROM kh.policies WHERE name <> ALL (%s)", (list(want_pol),))
        for key_id in orphaned:
            await conn.execute("SELECT kh.retire_pending(%s)", (f"key:{key_id}",))
        cur = await conn.execute("SELECT name FROM kh.authority WHERE name <> ALL (%s)", (list(want_auth),))
        for (name,) in await cur.fetchall():
            try:
                async with conn.transaction():
                    await conn.execute("DELETE FROM kh.authority WHERE name = %s", (name,))
            except psycopg.errors.ForeignKeyViolation:
                raise GovernanceError(f"authority {name} is in use") from None
        await conn.execute(
            "INSERT INTO kh.governance_state (id, config_digest, applied_at) VALUES (1, %s, now())"
            " ON CONFLICT (id) DO UPDATE SET config_digest = EXCLUDED.config_digest,"
            " applied_at = EXCLUDED.applied_at",
            (governance_digest(self._config),),
        )
        rows = [{"audience": a, "email": e} for a, e in sorted(self._wanted_approvers(fetched))]
        await conn.execute("SELECT kh.approvers_put(%s)", (Jsonb(rows),))
