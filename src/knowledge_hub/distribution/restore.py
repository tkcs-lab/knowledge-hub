"""``kh distribution verify``, ``restore-prepare`` and ``restore-objects`` (plan 112, 3.10)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from knowledge_hub.config import KhConfig
from knowledge_hub.distribution.backup import (
    BI_ROLE_PATTERN,
    KIND,
    ObjectStore,
    migration_name,
    newest_shipped_migration,
    sha256_file,
)
from knowledge_hub.settings import Settings
from knowledge_hub.setup.postgres import PostgresStep


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def _manifest(dir: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("kind") != KIND:
        return None
    if not isinstance(data.get("members"), dict):
        return None
    return data


def _inside(dir: Path, member: str) -> Path | None:
    path = (dir / member).resolve()
    return path if path.is_relative_to(dir.resolve()) else None


def verify(dir: Path) -> int:
    """Manifest kind, every checksum, and a migration head the release knows."""
    manifest = _manifest(dir)
    if manifest is None:
        return _fail("restore: not a knowledge-hub backup")
    members = manifest["members"]
    required = {"db.dump", "objects.json", "config/kh.yaml"}
    try:
        listing = (dir / "objects.json").read_text(encoding="utf-8") if "objects.json" in members else "[]"
        entries = json.loads(listing)
        required |= {str(entry["file"]) for entry in entries}
    except (OSError, ValueError, TypeError, KeyError):
        return _fail("restore: not a knowledge-hub backup")
    for member in sorted(required - set(members)):
        return _fail(f"restore: the manifest does not list {member}")
    for member, digest in members.items():
        path = _inside(dir, str(member))
        if path is None or not path.is_file() or sha256_file(path) != digest:
            return _fail(f"restore: checksum mismatch for {member}")
    head = migration_name(str(manifest.get("migration_head", "")))
    newest = newest_shipped_migration()
    if head > newest:
        return _fail(
            f"restore: the backup holds migration {head}, newer than this release ({newest}); "
            f"install product {manifest.get('product_version')} or newer first"
        )
    print("verify: ok")
    return 0


def prepare(dir: Path, settings: Settings, config: KhConfig, superuser_dsn: str) -> int:
    """Drop the database, recreate roles and an empty database, recreate BI roles without login."""
    manifest = _manifest(dir)
    if manifest is None:
        return _fail("restore: not a knowledge-hub backup")
    bi_roles = [str(r) for r in manifest.get("bi_roles", [])]
    if not all(BI_ROLE_PATTERN.match(r) for r in bi_roles):
        return _fail("restore: the manifest holds an invalid bi role name")
    with psycopg.connect(superuser_dsn, autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(settings.db_name))
        )
    asyncio.run(PostgresStep(config, settings, superuser_dsn).apply_server(create_extension=False))
    with psycopg.connect(superuser_dsn, autocommit=True) as conn:
        for role in bi_roles:
            if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                continue
            conn.execute(
                sql.SQL("CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS").format(sql.Identifier(role))
            )
            print(
                f"restore: bi role {role} recreated without login; recreate the login with kh dataset bi-role"
            )
    return 0


def restore_objects(dir: Path, store: ObjectStore) -> int:
    """Put every object of ``objects.json`` back under its key, checking its sha256 first."""
    try:
        entries = json.loads((dir / "objects.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _fail("restore: not a knowledge-hub backup")
    for entry in entries:
        path = _inside(dir, str(entry["file"]))
        if path is None or not path.is_file() or sha256_file(path) != entry["sha256"]:
            return _fail(f"restore: checksum mismatch for {entry['file']}")
    for entry in entries:
        store.put(entry["key"], (dir / entry["file"]).read_bytes(), entry["content_type"])
    print(f"restore: {len(entries)} objects")
    return 0
