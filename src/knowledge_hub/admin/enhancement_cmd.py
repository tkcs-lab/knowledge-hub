"""``kh enhancement``: request, status and control of the enhancement queue (plan 163, 3.8 and 3.15).

``pause``, ``drain`` and ``resume`` are safe to call from outside. ``drained`` says that Knowledge Hub sends
nothing more; it is no statement that the model server finished, freed anything or may be stopped.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import uuid
from pathlib import Path
from typing import Any

import psycopg

from knowledge_hub.admin.cli import add_common
from knowledge_hub.config import KhConfig, load_config
from knowledge_hub.enhancement import queue
from knowledge_hub.revisions import lifecycle
from knowledge_hub.settings import Settings, load_settings

REFUSALS = {
    "refused_document_not_found": "the document does not exist",
    "refused_document_withdrawn": "the document is withdrawn",
    "refused_policy_off": "the document's policy does not ask for an enhancement (enhancement: off)",
    "admission_off": "admission is off; no new request enters the queue",
}


class EnhancementError(Exception):
    """A refusal to print as ``enhancement: <text>``, with its exit status."""

    def __init__(self, text: str, status: int = 1, code: str | None = None) -> None:
        super().__init__(text)
        self.status = status
        self.code = code


def _load(args: argparse.Namespace) -> tuple[KhConfig, Settings]:
    if args.config is None:
        raise EnhancementError("--config or KH_CONFIG_FILE is required", 2)
    try:
        return load_config(args.config), load_settings()
    except ValueError as exc:
        raise EnhancementError(str(exc), 2) from None


def _admin(config: KhConfig, args: argparse.Namespace) -> str:
    email = args.by.lower()
    if email not in config.admins:
        raise EnhancementError(f"{email} is not an administrator")
    return email


def _row_id(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise argparse.ArgumentTypeError("the enhancement id is a UUID") from None


def _document_id(value: str) -> uuid.UUID:
    try:
        return lifecycle.parse_id(value if value.startswith("doc:") else f"doc:{value}")
    except lifecycle.BadDocumentId:
        raise argparse.ArgumentTypeError("--document is doc:<uuid>") from None


async def _connect(settings: Settings, email: str | None) -> psycopg.AsyncConnection[Any]:
    conn = await psycopg.AsyncConnection.connect(settings.dsn("migrator"))
    if email is not None:
        await conn.execute(
            "SELECT set_config('kh.sub', %s, false), set_config('kh.principal_type', 'admin', false)",
            (f"admin:{email}",),
        )
        await conn.commit()
    return conn


async def do_request(settings: Settings, email: str, document_id: uuid.UUID) -> dict[str, Any]:
    """Ask by hand for the enhancement of the document's current original (modes on_request and automatic)."""
    conn = await _connect(settings, email)
    async with conn:
        cur = await conn.execute(
            "SELECT d.state, d.policy, d.published_revision, p.enhancement, p.enhancement_profile"
            "  FROM kh.documents d LEFT JOIN kh.policies p ON p.name = d.policy WHERE d.id = %s",
            (document_id,),
        )
        doc = await cur.fetchone()
        if doc is None:
            raise EnhancementError("the document does not exist", code="refused_document_not_found")
        state, _policy, published, mode, profile = doc
        if state == "withdrawn":
            raise EnhancementError(REFUSALS["refused_document_withdrawn"], code="refused_document_withdrawn")
        if mode in (None, "off"):
            raise EnhancementError(REFUSALS["refused_policy_off"], code="refused_policy_off")
        cur = await conn.execute(
            "SELECT sha256, content_type FROM kh.document_revisions WHERE document_id = %s"
            "   AND state IN ('published', 'pending', 'changes_requested')"
            " ORDER BY (id = %s) DESC, number DESC LIMIT 1",
            (document_id, published),
        )
        rev = await cur.fetchone()
        if rev is None:
            raise EnhancementError("the document has no current original", code="no_original")
        sha256, content_type = rev
        fingerprint = None
        if profile:
            cur = await conn.execute(
                "SELECT recognition_fingerprint FROM kh.profile_state"
                " WHERE kind = 'profile' AND profile = %s AND content_type = %s",
                (profile, content_type),
            )
            got = await cur.fetchone()
            fingerprint = got[0] if got else None
        if not fingerprint:
            raise EnhancementError(
                f"the profile {profile or '(none)'} has no fingerprint for {content_type}",
                code="profile_not_resolved",
            )
        answer = await queue.request(
            conn, document_id, sha256, fingerprint, origin="manual", requested_by=f"admin:{email}",
            max_queued=settings.enhancement_max_queued,
        )
    if answer["result"] in REFUSALS:
        raise EnhancementError(REFUSALS[answer["result"]], code=answer["result"])
    return answer


async def do_status(settings: Settings) -> dict[str, Any]:
    conn = await _connect(settings, None)
    async with conn:
        return await queue.status(conn, max_attempts=settings.enhancement_max_attempts)


async def do_control(
    settings: Settings, email: str, action: str, target: uuid.UUID | None = None, note: str = ""
) -> dict[str, Any]:
    conn = await _connect(settings, email)
    async with conn, conn.transaction():
        cur = await conn.execute(
            "SELECT kh.enhancement_control_set(%s, %s, %s, %s)", (action, target, f"admin:{email}", note)
        )
        row = await cur.fetchone()
    assert row is not None
    answer = dict(row[0])
    if not answer["ok"]:
        raise EnhancementError(f"{action} refused: {answer['code']}", code=answer["code"])
    return answer


def render_status(st: dict[str, Any]) -> str:
    """The four statements of 3.8 apart, then the counts and the fixed sentence about the model server."""
    un = st["unconfirmed"]
    lines = [
        f"admission: {st['admission']}",
        f"paused: {str(st['paused']).lower()}",
        f"draining: {str(st['draining']).lower()}",
        f"drained: {str(st['drained']).lower()}",
        f"converter_child: {st['converter_child']}",
        f"upstream_unconfirmed: {un['runs']}" + (f" (last {un['last']})" if un["last"] else ""),
        f"waiting: {st['waiting']}",
        f"running: {st['running']}",
        f"oldest_wait_seconds: {st['oldest_wait_seconds']}",
        f"not_queued: {st['not_queued']}",
    ]
    if un["acknowledged_at"]:
        lines.append(f"upstream_acknowledged: {un['acknowledged_at']} by {un['acknowledged_by']}")
    for item in un["items"]:
        lines.append(f"  unconfirmed {item['id']} {item['document_id']} {item['state']} {item['at']}")
    lines.append(st["sentence"])
    return "\n".join(lines)


def _emit(args: argparse.Namespace, out: dict[str, Any], text: str) -> None:
    print(json.dumps(out) if args.json else text)


async def _request(args: argparse.Namespace) -> int:
    config, settings = _load(args)
    email = _admin(config, args)
    try:
        out = await do_request(settings, email, args.document)
    except EnhancementError as exc:
        if args.json and exc.code is not None:
            print(json.dumps({"result": exc.code, "error": str(exc)}))
            return exc.status
        raise
    _emit(args, out, f"enhancement: {out['result']} {out.get('id', '')} ({out.get('state', '')})".rstrip())
    return 0


async def _status(args: argparse.Namespace) -> int:
    _config, settings = _load(args)
    st = await do_status(settings)
    _emit(args, st, render_status(st))
    return 0


def _control(action: str, *, target: bool = False, needs_note: bool = False) -> Any:
    async def run(args: argparse.Namespace) -> int:
        config, settings = _load(args)
        email = _admin(config, args)
        name = action
        if action == "admission":
            name = f"admission_{args.state}"
        out = await do_control(
            settings, email, name.replace("-", "_"), getattr(args, "id", None) if target else None,
            getattr(args, "note", "") if needs_note else "",
        )
        _emit(args, out, f"enhancement: {out['code']}")
        return 0

    return run


def _run(coro: Any) -> int:
    try:
        return asyncio.run(coro)
    except EnhancementError as exc:
        print(f"enhancement: {exc}")
        return exc.status
    except (psycopg.Error, OSError) as exc:
        print(f"enhancement: {' '.join(str(exc).split())}")
        return 2


def _by(parser: argparse.ArgumentParser) -> None:
    env = os.environ.get("KH_CONFIG_FILE")
    parser.add_argument("--by", required=True, help="email of the administrator")
    parser.add_argument("--config", type=Path, default=Path(env) if env else None, help="path of kh.yaml")
    parser.add_argument("--json", action="store_true")


def register(sub: Any) -> None:
    parser = sub.add_parser("enhancement", help="request, inspect and control the enhancement queue")
    actions = parser.add_subparsers(dest="enhancement_action", required=True)

    p = actions.add_parser("request", help="ask for the enhancement of a document (on_request and automatic)")
    p.add_argument("--document", required=True, type=_document_id, help="doc:<uuid>")
    _by(p)
    p.set_defaults(func=lambda args: _run(_request(args)))

    p = actions.add_parser("status", help="admission, drained, converter child and unconfirmed upstream runs")
    add_common(p, mutating=False)
    p.set_defaults(func=lambda args: _run(_status(args)))

    p = actions.add_parser("admission", help="let new requests in (on) or keep them out (off)")
    p.add_argument("state", choices=["on", "off"])
    _by(p)
    p.set_defaults(func=lambda args: _run(_control("admission")(args)))

    for name, text in (
        ("pause", "claim nothing; a running row goes on"),
        ("drain", "claim nothing and let the running row finish"),
        ("resume", "end pause and drain"),
    ):
        p = actions.add_parser(name, help=text)
        _by(p)
        p.set_defaults(func=lambda args, name=name: _run(_control(name)(args)))

    for name, text in (("cancel", "cancel a row; a running one ends through its worker"),
                       ("retry", "queue a failed or cancelled row again")):
        p = actions.add_parser(name, help=text)
        p.add_argument("id", type=_row_id, help="the enhancement id")
        _by(p)
        p.set_defaults(func=lambda args, name=name: _run(_control(name, target=True)(args)))

    p = actions.add_parser(
        "acknowledge-upstream", help="note that you looked at the model server (a statement, no measurement)"
    )
    p.add_argument("--note", default="", help="what you saw")
    _by(p)
    p.set_defaults(func=lambda args: _run(_control("acknowledge-upstream", needs_note=True)(args)))
