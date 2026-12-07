"""Connection pools for the request path (``kh_app``) and the indexer (``kh_indexer``)."""

from __future__ import annotations

from typing import Literal

from pgvector.psycopg import register_vector_async
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from knowledge_hub.settings import Settings


async def _configure(conn: AsyncConnection) -> None:
    await register_vector_async(conn)
    # The adapter lookup above runs a query; end that implicit transaction before the
    # connection goes back to the pool.
    await conn.commit()


def _make_pool(
    settings: Settings, role: Literal["app", "indexer", "review"], max_size: int = 10
) -> AsyncConnectionPool:
    """Return a pool that is not open yet: the caller awaits ``pool.open()`` (and ``close()``)."""
    return AsyncConnectionPool(
        settings.dsn(role),
        min_size=1,
        max_size=max_size,
        open=False,
        configure=_configure,
        name=f"kh_{role}",
    )


def make_app_pool(settings: Settings) -> AsyncConnectionPool:
    return _make_pool(settings, "app")


def make_indexer_pool(settings: Settings) -> AsyncConnectionPool:
    return _make_pool(settings, "indexer")


def make_review_pool(settings: Settings) -> AsyncConnectionPool | None:
    """The ``kh_review`` pool (max 4), or None while the review page is off."""
    if not settings.review_enabled:
        return None
    return _make_pool(settings, "review", max_size=4)
