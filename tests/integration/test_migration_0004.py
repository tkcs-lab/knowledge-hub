"""Migration 0004 (tier T0a): what survives the removal of tier in 0017 (plan 109, 3.4)."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from tests.support.seed import add_usage

pytestmark = pytest.mark.integration

DB = "kh_fresh"


@pytest.fixture
def admin(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(DB), autocommit=True) as conn:
        conn.execute("INSERT INTO kh.groups (name) VALUES ('all')")
        yield conn


def test_usage_event_takes_any_authority_name_after_0014(admin):
    # 0004 widened the tier CHECK to T0a; 0014 dropped it and renamed the column to min_authority.
    add_usage(admin, id=str(uuid.uuid4()), min_authority="reference")
