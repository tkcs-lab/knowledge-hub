"""Deleting a dataset: one transaction for the table, the catalog and the mirrored records (plan 157, 3.6)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import errors, sql

from knowledge_hub.datasets import ddl
from knowledge_hub.datasets.model import DatasetError

OPERATION = "dataset.delete"
MAX_QUERY_NAMES = 20
BUSY = "another operation is using this dataset; try again"


class DeleteRefused(DatasetError):
    """A refusal with the exit code the command answers."""

    def __init__(self, text: str, code: int = 1) -> None:
        super().__init__(text)
        self.code = code


@dataclass(frozen=True)
class Report:
    digest: str
    dry_run: bool
    dataset: str
    blockers: list[str]
    warnings: list[str]
    counts: dict[str, int]
    groups: list[str]
    saved_queries: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "digest": self.digest,
            "operation": OPERATION,
            "dry_run": self.dry_run,
            "dataset": self.dataset,
            "blockers": self.blockers,
            "warnings": self.warnings,
            "counts": self.counts,
            "groups": self.groups,
            "saved_queries": self.saved_queries,
        }


def _scalar(conn: psycopg.Connection, query: str | sql.Composable, params: tuple = ()) -> Any:
    row = conn.execute(query, params).fetchone()
    return row[0] if row else None


def _mirror(name: str) -> str:
    return f"dataset:{name}"


def _gather(
    conn: psycopg.Connection,
    name: str,
    *,
    apply: bool,
    delete_saved_queries: bool,
    max_rows: int | None,
    local_groups: Collection[str],
) -> tuple[Report, dict[str, Any]]:
    """The reads of a preview and of an apply; ``apply`` locks the catalog row."""
    row = conn.execute(
        "SELECT audiences, history FROM kh.datasets WHERE name = %s" + (" FOR UPDATE" if apply else ""),
        (name,),
    ).fetchone()
    if row is None:
        raise DeleteRefused(f"unknown dataset {name}")
    audiences, history = list(row[0]), bool(row[1])
    t = sql.Identifier("kh_data", name)
    rows = int(_scalar(conn, sql.SQL("SELECT count(*) FROM {t}").format(t=t)))
    last = _scalar(conn, sql.SQL("SELECT max(_updated_at) FROM {t}").format(t=t))
    history_rows = (
        int(_scalar(conn, sql.SQL("SELECT count(*) FROM {h}").format(h=ddl._twin(name)))) if history else 0
    )
    src = _mirror(name)
    records = int(_scalar(conn, "SELECT count(*) FROM kh.records WHERE source = %s", (src,)))
    chunks = int(
        _scalar(
            conn,
            "SELECT count(*) FROM kh.chunks WHERE record_id IN (SELECT id FROM kh.records WHERE source = %s)",
            (src,),
        )
    )
    jobs = int(
        _scalar(
            conn,
            "SELECT count(*) FROM kh.index_jobs WHERE"
            " (kind = 'embed_record' AND payload ->> 'id' IN"
            "   (SELECT id::text FROM kh.records WHERE source = %s))"
            " OR (kind = 'dataset_refresh' AND payload ->> 'dataset' = %s)",
            (src, name),
        )
    )
    syncs = int(_scalar(conn, "SELECT count(*) FROM kh.dataset_syncs WHERE dataset = %s", (name,)))
    unfinished = int(
        _scalar(
            conn,
            "SELECT count(*) FROM kh.dataset_syncs WHERE dataset = %s AND finished_at IS NULL",
            (name,),
        )
    )
    columns = int(_scalar(conn, "SELECT count(*) FROM kh.columns WHERE dataset = %s", (name,)))
    queries = [
        (g, n)
        for g, n in conn.execute(
            "SELECT audience, name FROM kh.saved_queries WHERE dataset = %s ORDER BY audience, name", (name,)
        ).fetchall()
    ]
    bi_roles = int(_scalar(conn, "SELECT count(*) FROM kh.bi_roles WHERE audience = ANY(%s)", (audiences,)))
    counts = {
        "rows": rows,
        "history_rows": history_rows,
        "records": records,
        "chunks": chunks,
        "jobs": jobs,
        "syncs": syncs,
        "columns": columns,
        "saved_queries": len(queries),
        "bi_roles": bi_roles,
    }
    blockers = [
        f"column {d}.{c} references this dataset"
        for d, c in conn.execute(
            "SELECT dataset, name FROM kh.columns WHERE ref_dataset = %s AND dataset <> %s"
            " ORDER BY dataset, name",
            (name, name),
        ).fetchall()
    ]
    if queries and not delete_saved_queries:
        blockers.append(
            f"{len(queries)} saved queries use this dataset; pass --delete-saved-queries to delete them"
        )
    if conn.execute(
        "SELECT 1 FROM kh.index_jobs WHERE kind = 'dataset_refresh' AND payload ->> 'dataset' = %s"
        " AND state = 'running' AND lease_until > now() LIMIT 1",
        (name,),
    ).fetchone():
        blockers.append("a refresh of this dataset is running; try again")
    if max_rows is not None and rows + history_rows > max_rows:
        blockers.append(
            f"{rows + history_rows} rows are more than the limit of {max_rows};"
            " run kh dataset delete on the host"
        )
    shown = [f"{g}/{'(local only)' if g in local_groups else n}" for g, n in queries]
    if len(shown) > MAX_QUERY_NAMES:
        shown = [*shown[:MAX_QUERY_NAMES], f"and {len(shown) - MAX_QUERY_NAMES} more"]
    warnings = ["a sync is not finished; stop the feed first"] if unfinished else []
    stable = {k: v for k, v in counts.items() if k not in ("chunks", "jobs")}
    digest = hashlib.sha256(
        json.dumps(
            {
                "operation": OPERATION,
                "dataset": name,
                "delete_saved_queries": delete_saved_queries,
                "counts": stable,
                "updated": last.isoformat() if last else None,
                "saved_queries": [f"{g}/{n}" for g, n in queries],
                "blockers": blockers,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    report = Report(digest, not apply, name, blockers, warnings, counts, audiences, shown)
    return report, {"counts": counts}


def _remove(conn: psycopg.Connection, name: str, counts: dict[str, int]) -> None:
    src = _mirror(name)
    conn.execute(
        "DELETE FROM kh.index_jobs WHERE (kind = 'embed_record' AND payload ->> 'id' IN"
        "   (SELECT id::text FROM kh.records WHERE source = %s))"
        " OR (kind = 'dataset_refresh' AND payload ->> 'dataset' = %s"
        "   AND NOT (state = 'running' AND lease_until > now()))",
        (src, name),
    )
    conn.execute(
        "UPDATE kh.records SET replaced_by = '' WHERE replaced_by = ANY"
        " (ARRAY(SELECT 'rec:' || id::text FROM kh.records WHERE source = %s))",
        (src,),
    )
    conn.execute("DELETE FROM kh.records WHERE source = %s", (src,))
    conn.execute("DELETE FROM kh.dataset_syncs WHERE dataset = %s", (name,))
    conn.execute("DELETE FROM kh.saved_queries WHERE dataset = %s", (name,))
    conn.execute("DELETE FROM kh.columns WHERE dataset = %s", (name,))
    ddl._drop_history(conn, name)
    conn.execute(sql.SQL("DROP TABLE {t}").format(t=sql.Identifier("kh_data", name)))
    conn.execute("DELETE FROM kh.datasets WHERE name = %s", (name,))
    conn.execute(
        "SELECT kh.audit_put('dataset_deleted', %s, NULL, %s::jsonb)",
        (f"dataset:{name}", json.dumps(counts)),
    )


def delete_dataset(
    dsn: str,
    name: str,
    *,
    by: str,
    confirm: str | None,
    delete_saved_queries: bool = False,
    max_rows: int | None = None,
    local_groups: Collection[str] = (),
) -> Report:
    """Preview (``confirm`` is None) or delete the dataset ``name``."""
    apply = confirm is not None
    kwargs = {
        "delete_saved_queries": delete_saved_queries,
        "max_rows": max_rows,
        "local_groups": local_groups,
    }
    try:
        with ddl._connect(dsn) as conn:
            if not apply:
                conn.read_only = True
            ddl._begin(conn)
            conn.execute(
                "SELECT set_config('kh.sub', %s, true), set_config('kh.principal_type', 'admin', true)",
                (f"admin:{by}",),
            )
            if apply:
                if conn.execute("SELECT 1 FROM kh.datasets WHERE name = %s", (name,)).fetchone() is None:
                    raise DeleteRefused(f"unknown dataset {name}")
                conn.execute(
                    sql.SQL("LOCK TABLE {t} IN ACCESS EXCLUSIVE MODE").format(
                        t=sql.Identifier("kh_data", name)
                    )
                )
            report, extra = _gather(conn, name, apply=apply, **kwargs)
            if apply:
                if confirm != report.digest:
                    raise DeleteRefused("the dataset changed since the preview; preview again", 2)
                if report.blockers:
                    raise DeleteRefused(report.blockers[0])
                _remove(conn, name, extra["counts"])
            return report
    except (errors.LockNotAvailable, errors.DeadlockDetected) as exc:
        raise DeleteRefused(BUSY) from exc
    except errors.UndefinedTable as exc:
        raise DeleteRefused(f"unknown dataset {name}") from exc
