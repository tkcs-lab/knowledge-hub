"""``kh distribution backup``: objects, configuration and the manifest of a full backup (plan 112, 3.9)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import psycopg

from knowledge_hub.distribution import versions
from knowledge_hub.settings import Settings

KIND = "knowledge-hub-backup"
FORMAT = 1
CHUNK = 1 << 20

# (table for the message, query); the queries are those of plan 3.9 step 4.
# A dataset mirror record (dataset_row <> '') keeps its text in excerpt; its blob key is empty (0007).
# The upgrade bridge of khctl runs these against the 0.11.0 and 0.12.0 schema (issue 136).
REFERENCE_QUERIES = (
    ("kh.records", "SELECT blob_key FROM kh.records WHERE NOT (blob_key = '' AND dataset_row <> '')"),
    ("kh.document_revisions", "SELECT blob_key FROM kh.document_revisions"),
    (
        "kh.uploads",
        "SELECT blob_key FROM kh.uploads WHERE consumed_at IS NULL AND expires_at > now()",
    ),
    (
        "kh.renditions",
        "SELECT jsonb_path_query(artifacts, 'strict $.**.key') #>> '{}' FROM kh.renditions",
    ),
    (
        "kh.recognitions",
        "SELECT jsonb_path_query(artifacts, 'strict $.**.key') #>> '{}' FROM kh.recognitions",
    ),
)
# Tables of a newer schema (plan 163, 0032): the upgrade bridge runs the queries above against the 0.11.0 and
# 0.12.0 schema, where such a table does not exist yet and holds no object.
NEWER_TABLES = frozenset({"kh.recognitions"})
BI_ROLES_QUERY = "SELECT rolname FROM pg_roles WHERE rolname ~ '^kh_bi_[a-z2-7]{10}$' ORDER BY rolname"
HEAD_QUERY = "SELECT max(name) FROM kh.schema_migrations"
BI_ROLE_PATTERN = re.compile(r"^kh_bi_[a-z2-7]{10}$")


class ObjectStore(Protocol):
    """The bucket of the hub; the key, bytes and content type of every object."""

    def list_keys(self) -> list[str]: ...

    def get(self, key: str) -> tuple[bytes, str]: ...

    def put(self, key: str, data: bytes, content_type: str) -> None: ...


class Boto3Store:
    """``ObjectStore`` over a boto3 S3 client and one bucket."""

    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    def list_keys(self) -> list[str]:
        keys: list[str] = []
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self._bucket}
            if token:
                kwargs["ContinuationToken"] = token
            page = self._client.list_objects_v2(**kwargs)
            keys.extend(item["Key"] for item in page.get("Contents", []))
            if not page.get("IsTruncated"):
                return keys
            token = page["NextContinuationToken"]

    def get(self, key: str) -> tuple[bytes, str]:
        response = self._client.get_object(Bucket=self._bucket, Key=key)
        return response["Body"].read(), str(response.get("ContentType") or "application/octet-stream")

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self._client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def migration_name(name: str) -> str:
    """A migration name without its trailing ``.sql``."""
    return name.removesuffix(".sql")


def newest_shipped_migration() -> str:
    from knowledge_hub.db.migrate import _migration_files

    return migration_name(_migration_files()[-1][0])


def _copy_objects(store: ObjectStore, root: Path) -> list[dict[str, Any]]:
    out_dir = root / "objects"
    out_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for index, key in enumerate(store.list_keys(), start=1):
        data, content_type = store.get(key)
        file = f"objects/{index:06d}"
        (root / file).write_bytes(data)
        entries.append(
            {
                "key": key,
                "file": file,
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
                "content_type": content_type,
            }
        )
    return entries


def _exists(conn: Any, table: str) -> bool:
    rows = conn.execute("SELECT to_regclass(%s)", (table,)).fetchall()
    return bool(rows) and rows[0][0] is not None


def _missing_reference(conn: Any, keys: set[str]) -> str | None:
    for table, query in REFERENCE_QUERIES:
        if table in NEWER_TABLES and not _exists(conn, table):
            continue
        for (key,) in conn.execute(query).fetchall():
            if key == "":
                return f"backup: {table} holds a row with an empty object key"
            if key is not None and key not in keys:
                return f"backup: object {key} referenced by {table} is missing"
    return None


def _source_release(path: Path) -> dict[str, Any]:
    """The VERSIONS.json of the release that is backed up; ``ValueError`` when it is not one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or not re.fullmatch(r"\d+\.\d+\.\d+", str(data.get("product", ""))):
        raise ValueError(f"backup: {path.name} is not a release description")
    return data


def backup(
    dir: Path,
    settings: Settings,
    superuser_dsn: str,
    store: ObjectStore,
    *,
    source_versions: Path | None = None,
    connect: Callable[..., Any] = psycopg.connect,
) -> int:
    """Complete the work directory ``dir`` (which holds ``db.dump``) and write ``manifest.json``.

    ``source_versions`` is the VERSIONS.json (inside ``dir``) of the installed release when another
    release runs this step (issue 136): the manifest then names the installed release and, as ``written_by``,
    this one.
    """
    components = versions.as_dict()
    if source_versions is not None:
        if source_versions.is_symlink() or not source_versions.resolve().is_relative_to(dir.resolve()):
            print("backup: --source-versions must name a file inside --dir", file=sys.stderr)
            return 1
        try:
            components = _source_release(source_versions)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
    dump = dir / "db.dump"
    if not dump.is_file():
        print("backup: db.dump is missing from the work directory", file=sys.stderr)
        return 1
    entries = _copy_objects(store, dir)
    (dir / "objects.json").write_text(json.dumps(entries, indent=1) + "\n", encoding="utf-8")
    (dir / "config").mkdir(exist_ok=True)
    shutil.copyfile(settings.config_file, dir / "config" / "kh.yaml")
    with connect(superuser_dsn, autocommit=True) as conn:
        problem = _missing_reference(conn, {e["key"] for e in entries})
        if problem:
            print(problem, file=sys.stderr)
            return 1
        head = conn.execute(HEAD_QUERY).fetchall()
        bi_roles = [r[0] for r in conn.execute(BI_ROLES_QUERY).fetchall()]
    if not head or head[0][0] is None:
        print("backup: kh.schema_migrations is empty", file=sys.stderr)
        return 1
    members = ["db.dump", "objects.json", "config/kh.yaml", *(e["file"] for e in entries)]
    if source_versions is not None:
        members.append(str(source_versions.resolve().relative_to(dir.resolve())))
    manifest = {
        "kind": KIND,
        "format": FORMAT,
        "product_version": components["product"],
        "migration_head": migration_name(str(head[0][0])),
        "components": components,
        "written_by": versions.PRODUCT,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "bi_roles": bi_roles,
        "objects": len(entries),
        "members": {m: sha256_file(dir / m) for m in members},
    }
    (dir / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(f"backup: {len(entries)} objects, {len(bi_roles)} bi roles")
    return 0
