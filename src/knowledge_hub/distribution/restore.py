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
    _exists,
    _missing_reference,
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


# What a restored database must hold for converted documents (plan 163, 3.12); each query answers the ids of
# the documents that break the rule. A document published before the upgrade has chunks and no build, and a
# moved one has a queued build, so neither is a fault.
CONSISTENCY = (
    (
        "more than one active build",
        "SELECT document_id FROM kh.index_builds WHERE state = 'active'"
        " GROUP BY document_id HAVING count(*) > 1",
    ),
    (
        "an active build that is not of the active rendition",
        "SELECT b.document_id FROM kh.index_builds b JOIN kh.documents d ON d.id = b.document_id"
        " WHERE b.state = 'active' AND d.active_rendition IS DISTINCT FROM b.rendition_id",
    ),
    (
        "a published document with neither an active build, chunks nor a queued build_index job",
        "SELECT d.id FROM kh.documents d"
        " WHERE d.state = 'published' AND d.active_rendition IS NOT NULL"
        "   AND NOT EXISTS (SELECT 1 FROM kh.index_builds b"
        "                    WHERE b.document_id = d.id AND b.state = 'active')"
        "   AND NOT EXISTS (SELECT 1 FROM kh.chunks c WHERE c.document_id = d.id)"
        "   AND NOT EXISTS (SELECT 1 FROM kh.index_jobs j WHERE j.state IN ('queued', 'running')"
        "        AND ((j.kind = 'build_index' AND j.payload ->> 'document_id' = d.id::text)"
        "          OR (j.kind = 'index_document'"
        "              AND j.payload ->> 'revision_id' = d.published_revision::text)))",
    ),
)


def check_database(conn: Any, store: ObjectStore | None = None) -> list[str]:
    """The faults of a restored database: the rules of ``CONSISTENCY`` and, with a ``store``, an object that a
    row names and the store lacks (an interrupted restore). Empty when it is sound; a database of an older
    schema has no builds and gives nothing to check."""
    problems: list[str] = []
    if _exists(conn, "kh.index_builds"):
        for message, query in CONSISTENCY:
            problems += [f"restore: {message}: document {row[0]}" for row in conn.execute(query).fetchall()]
    if store is not None:
        missing = _missing_reference(conn, set(store.list_keys()))
        if missing:
            problems.append(missing.replace("backup:", "restore:", 1))
    return problems


def restore_objects(dir: Path, store: ObjectStore, dsn: str | None = None) -> int:
    """Put every object of ``objects.json`` back under its key, checking its sha256 first.

    With ``dsn`` (the restored database) the rows are then checked: every object that a row names is in the
    store, and the builds and pointers of converted documents agree. A fault is printed and answers 1, so an
    interrupted restore is never taken for a finished one; running the step again completes it."""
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
    if dsn is not None:
        with psycopg.connect(dsn, autocommit=True) as conn:
            problems = check_database(conn, store)
        for problem in problems:
            print(problem, file=sys.stderr)
        if problems:
            return 1
        print("restore: rows and objects agree")
    return 0
