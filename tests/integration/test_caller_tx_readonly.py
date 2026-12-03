"""``caller_tx(read_only=True)`` refuses writes; the default still writes (plan 3.2, p5)."""

from __future__ import annotations

import pytest
from psycopg import errors

from knowledge_hub.db.caller_tx import caller_tx
from tests.support.datasets import make_dataset
from tests.support.principals import wf_all

pytestmark = pytest.mark.integration

INSERT = "INSERT INTO kh_data.deals (_key, _audience, _source_updated_at) VALUES ('k1', 'all', now())"


@pytest.fixture
def deals(seeded_db, fresh_db):
    return make_dataset(fresh_db)


async def test_read_only_tx_refuses_insert(app_pool, deals):
    async with caller_tx(app_pool, wf_all, read_only=True) as conn:
        assert (await (await conn.execute("SELECT 1")).fetchone()) == (1,)
        with pytest.raises(errors.ReadOnlySqlTransaction):
            await conn.execute(INSERT)


async def test_default_tx_still_writes(app_pool, deals):
    async with caller_tx(app_pool, wf_all) as conn:
        await conn.execute(INSERT)
    async with caller_tx(app_pool, wf_all, read_only=True) as conn:
        row = await (await conn.execute("SELECT count(*) FROM kh_data.deals")).fetchone()
    assert row == (1,)
