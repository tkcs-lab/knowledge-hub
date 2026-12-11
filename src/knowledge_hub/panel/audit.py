"""Audit of the panel's operations: one ``admin_op`` event per operation (plan 115, 3.14).

The detail holds argument names, never values.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from contextvars import ContextVar
from typing import Any

log = logging.getLogger(__name__)

ACTION = "admin_op"

# the signed-in administrator of the running in-process operation; the runner sets it, ``run_inproc`` reads it
ACTOR: ContextVar[str | None] = ContextVar("panel_audit_actor", default=None)


async def record_op(
    pool: Any, email: str, op: str, arg_names: Iterable[str], dry_run: bool, exit_code: int | None
) -> None:
    """Store the event as ``u:<email>`` with principal type ``admin``; a failure is logged, not raised."""
    detail = {"args": sorted(arg_names), "dry_run": bool(dry_run), "exit_code": exit_code}
    try:
        if pool is None:
            raise RuntimeError("no database connection")
        async with pool.connection() as conn, conn.transaction():
            await conn.execute(
                "SELECT set_config('kh.sub', %s, true), set_config('kh.principal_type', 'admin', true)",
                (f"u:{email}",),
            )
            await conn.execute(
                "SELECT kh.audit_put(%s, %s, '', %s::jsonb)", (ACTION, op, json.dumps(detail))
            )
    except Exception:
        log.error("panel audit of %s failed", op, exc_info=True)
