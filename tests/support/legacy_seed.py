"""Row helpers for the migration tests that run on an older schema (before 0017 dropped the Git columns).

This is the pre-0017 version of ``tests.support.seed.add_doc``: documents carry ``repo``, ``path``,
``body``, ``commit_sha``, ``blob_sha`` and ``tier``.
"""

from __future__ import annotations

import uuid
from datetime import date

import psycopg

from tests.support.seed import _insert


def add_doc(conn: psycopg.Connection, **fields) -> str:
    """Insert a document (defaults fill what ``fields`` leaves out) and return its id."""
    n = uuid.uuid4().hex
    row = dict(
        repo="kb-all", path=f"{n}.md", doc_key=n, audience="all", title="Doc", body="Body",
        review_by=date(2027, 1, 1), commit_sha="c1", blob_sha=f"b-{n}",
    )
    row.update(fields)
    # authority and the legacy tier move together; whichever one the caller gives sets the other
    if "authority" not in row:
        row["authority"] = "authoritative" if row.get("tier", "T0") == "T0" else "reference"
    elif "tier" not in row:
        row["tier"] = {"authoritative": "T0", "reference": "T0a"}.get(row["authority"], "T0a")
    return _insert(conn, "documents", row)
