"""Move a record or a document between groups: the core of kh move (plan 69)."""

import logging
from typing import Any

import psycopg

from knowledge_hub.mcp import errors
from knowledge_hub.mcp.errors import KhError, ToolCall, kh_error
from knowledge_hub.tools.docs import parse_id

log = logging.getLogger("knowledge_hub.tools")

NOT_HELD_SQLSTATE = "P0K08"
WRONG_GROUP_SQLSTATE = "P0K09"
LINKED_SQLSTATE = "P0K0A"
DATASET_SQLSTATE = "P0K0C"
REMOVED_SQLSTATE = "P0K12"

MOVE_WITHDRAWN = "the document was withdrawn and cannot be moved"


async def _move_record(
    call: ToolCall, key: str, from_group: str, to_group: str, declassify: bool = False
) -> dict[str, Any]:
    try:
        async with call.conn.transaction():  # a savepoint: the function's refusal must not abort the call
            async with call.conn.cursor() as cur:
                await cur.execute("SELECT kh.move_record(%s, %s, %s)", (key, from_group, to_group))
                row = await cur.fetchone()
                if row is not None and row[0] is not None:
                    await cur.execute(
                        "SELECT kh.audit_put('moved', %s, NULL,"
                        " jsonb_build_object('from', %s::text, 'to', %s::text)"
                        " || CASE WHEN %s THEN jsonb_build_object('declassify', true) ELSE '{}'::jsonb END)",
                        (f"rec:{key}", from_group, to_group, declassify),
                    )
                    await cur.execute("SELECT authority FROM kh.records WHERE id = %s", (key,))
                    authority = (await cur.fetchone())[0]
    except psycopg.errors.UniqueViolation:
        raise kh_error("move_conflict", errors.MOVE_CONFLICT) from None
    except psycopg.errors.ForeignKeyViolation:
        raise kh_error("audience_not_held", errors.AUDIENCE_NOT_HELD) from None
    except psycopg.errors.Error as exc:
        if exc.sqlstate == NOT_HELD_SQLSTATE:
            raise kh_error("audience_not_held", errors.AUDIENCE_NOT_HELD) from None
        if exc.sqlstate == WRONG_GROUP_SQLSTATE:
            raise kh_error("move_wrong_group", errors.MOVE_WRONG_GROUP) from None
        if exc.sqlstate == LINKED_SQLSTATE:
            raise kh_error("move_linked", errors.MOVE_LINKED) from None
        if exc.sqlstate == DATASET_SQLSTATE:
            raise kh_error("dataset_record", errors.DATASET_RECORD) from None
        if exc.sqlstate == REMOVED_SQLSTATE:
            raise kh_error("move_removed", errors.MOVE_REMOVED) from None
        raise
    if row is None or row[0] is None:
        raise kh_error("not_found", errors.NOT_FOUND)
    rid = f"rec:{key}"
    _log(call.caller.sub, rid, from_group, to_group)
    return {
        "authority": authority,
        "id": rid,
        "from_group": from_group,
        "to_group": to_group,
        "moved": True,
    }


async def _move_document(call: ToolCall, key: str, from_group: str, to_group: str) -> dict[str, Any]:
    """Move a document through ``kh.move_document``, which runs for ``kh_migrator`` (plan 109, 3.6).

    The marks of ``kh.yaml`` and of ``kh.groups`` both count (plan 128, 3.4): the function gets the result,
    because a mark that is not applied yet is not in the database. The function deletes every index build of
    the document, cancels its open enhancements and queues a build for the new group (plan 163, 3.7); the
    relabelled chunks serve search until that build is active.
    """
    caller = call.caller
    to_local = await _is_local_only(call, to_group)
    from_local = await _is_local_only(call, from_group)
    dsn = call.deps.settings.dsn("migrator")
    try:
        async with await psycopg.AsyncConnection.connect(dsn) as conn, conn.transaction():
            await conn.execute(
                "SELECT set_config('kh.sub', %s, true), set_config('kh.principal_type', %s, true)",
                (caller.sub, caller.principal_type),
            )
            cur = await conn.execute(
                "SELECT kh.move_document(%s, %s, %s, %s, %s)",
                (key, from_group, to_group, to_local, from_local and not to_local),
            )
            row = await cur.fetchone()
            if row is None or row[0] is None:
                raise kh_error("not_found", errors.NOT_FOUND)
            cur = await conn.execute("SELECT authority FROM kh.documents WHERE id = %s", (key,))
            authority = (await cur.fetchone())[0]
    except psycopg.errors.UniqueViolation:
        raise kh_error("move_conflict", errors.MOVE_CONFLICT) from None
    except psycopg.errors.ForeignKeyViolation:
        raise kh_error("audience_not_held", errors.AUDIENCE_NOT_HELD) from None
    except psycopg.errors.Error as exc:
        if exc.sqlstate == WRONG_GROUP_SQLSTATE:
            raise kh_error("move_wrong_group", errors.MOVE_WRONG_GROUP) from None
        if exc.sqlstate == LINKED_SQLSTATE:
            raise kh_error("move_linked", errors.MOVE_LINKED) from None
        if exc.sqlstate == REMOVED_SQLSTATE:
            raise kh_error("move_removed", MOVE_WITHDRAWN) from None
        raise
    doc_id = f"doc:{key}"
    _log(caller.sub, doc_id, from_group, to_group)
    return {
        "authority": authority,
        "id": doc_id,
        "from_group": from_group,
        "to_group": to_group,
        "moved": True,
    }


def _log(sub: str, item: str, from_group: str, to_group: str) -> None:
    log.info("move_item sub=%s id=%s from=%s to=%s", sub, item, from_group, to_group)


async def _is_local_only(call: ToolCall, group: str) -> bool:
    """The group is local-only in ``kh.yaml`` or in ``kh.groups`` (plan 128, 3.4)."""
    group_config = call.deps.config.groups.get(group)
    if group_config is not None and group_config.local_only:
        return True
    async with call.conn.cursor() as cur:
        await cur.execute("SELECT local_only FROM kh.groups WHERE name = %s", (group,))
        row = await cur.fetchone()
    return row is not None and bool(row[0])


async def move_item(
    call: ToolCall, id: str, from_group: str, to_group: str, declassify: bool = False
) -> dict[str, Any]:
    caller, deps = call.caller, call.deps
    if from_group == to_group:
        raise kh_error("bad_arg", errors.BAD_ARG, name="to_group")
    for group in (from_group, to_group):
        if group not in caller.audiences or not deps.config.is_active(group):
            raise kh_error("audience_not_held", errors.AUDIENCE_NOT_HELD)
    parsed = parse_id(id)
    if parsed is None:
        raise kh_error("bad_id", errors.BAD_ID)
    if not declassify and await _is_local_only(call, from_group) and not await _is_local_only(call, to_group):
        raise KhError("declassify_needed", f"{from_group} is local-only; add --declassify")
    if parsed[0] == "rec":
        return await _move_record(call, str(parsed[1]), from_group, to_group, declassify)
    return await _move_document(call, str(parsed[1]), from_group, to_group)

