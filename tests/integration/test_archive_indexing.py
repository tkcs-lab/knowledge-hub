"""The ``git_push`` job kind is gone: the database refuses it (migration 0017)."""

from __future__ import annotations

import psycopg
import pytest

DB = "kh_fresh"


def test_git_push_job_is_refused(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(DB), autocommit=True) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("INSERT INTO kh.index_jobs (kind, payload) VALUES ('git_push', '{}')")
