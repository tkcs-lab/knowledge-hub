"""``kh profile set``: write one processing profile into ``kh.yaml`` (plan 163, 3.6; panel operation of p33b).

The panel never edits ``kh.yaml``; it runs this command as a subprocess, like the label, group and person
edits. The command itself holds the guarantees, so none of them rests on an earlier check of the panel:

- only ``processing.profiles.<name>`` can change (the new file is compared with the old one as a model);
- the text is one JSON object without control characters, at most ``MAX_TEXT`` characters, and a profile
  holds only ``extends``, ``recognition`` and ``derivation``, with no key that names an address, a header, a
  path, a command or a switch;
- the converter's resolver, its security filter included, runs on exactly the file that would be written,
  and any error refuses the write. The panel's container has no converter, so the command queues a
  ``validate_profiles`` job with the name, the text and the hash of ``kh.yaml``; the worker of ``kh serve``
  checks the same hash, validates and writes its answer into the payload of the job row, which this command
  reads with the rights of ``kh_indexer``. A timeout, a failed job, another hash or any error refuses;
- ``--dry-run`` prints ``{"digest": ...}`` over the name, the text and the SHA-256 of the file; the write
  needs that digest (``--confirm``) and ``--if-sha256`` is the hash the digest was made for, so a changed
  file or a changed text writes nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import time
from typing import Any

import psycopg
from ruamel.yaml.comments import CommentedMap

from knowledge_hub.admin import apply, yamledit
from knowledge_hub.admin.cli import add_common
from knowledge_hub.config import ConfigError, KhConfig
from knowledge_hub.processing.profile_text import ProfileSetError, parse_profile
from knowledge_hub.settings import Settings, load_settings

DIGEST_VERSION = 1
WAIT_SECONDS = 60.0
POLL_SECONDS = 0.5


def _as_yaml(value: Any) -> Any:
    if isinstance(value, dict):
        out = CommentedMap()
        for k, v in value.items():
            out[k] = _as_yaml(v)
        return out
    if isinstance(value, list):
        return [_as_yaml(v) for v in value]
    return value


def make_edit(name: str, body: dict[str, Any]) -> Any:
    def edit(doc: yamledit.Doc) -> bool:
        processing = doc.data.get("processing")
        if processing is None:
            processing = CommentedMap()
            doc.data["processing"] = processing
        if not isinstance(processing, dict):
            raise ProfileSetError("processing is not a mapping")
        profiles = processing.get("profiles")
        if profiles is None:
            profiles = CommentedMap()
            processing["profiles"] = profiles
        new = _as_yaml(body)
        if profiles.get(name) == new:
            return False
        profiles[name] = new
        return True

    return edit


def only_profile_changed(old: KhConfig, new: KhConfig, name: str) -> bool:
    """True when nothing but ``processing.profiles.<name>`` differs between the two files."""
    a, b = old.model_dump(mode="json"), new.model_dump(mode="json")
    a["processing"]["profiles"].pop(name, None)
    b["processing"]["profiles"].pop(name, None)
    return a == b


def digest_of(name: str, body: dict[str, Any], file_sha256: str) -> str:
    canonical = json.dumps(
        {"version": DIGEST_VERSION, "name": name, "profile": body, "file": file_sha256},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


async def request_validation(
    settings: Settings, name: str, body: dict[str, Any], file_sha256: str
) -> dict[str, Any]:
    """Queue the check of the profile and wait for the answer of the worker; a refusal on anything else."""
    payload = {"profile": name, "text": json.dumps(body, separators=(",", ":")), "file_sha256": file_sha256}
    try:
        async with await psycopg.AsyncConnection.connect(settings.dsn("indexer")) as conn:
            cur = await conn.execute(
                "INSERT INTO kh.index_jobs (kind, payload)"
                " VALUES ('validate_profiles', %s::jsonb) RETURNING id",
                (json.dumps(payload),),
            )
            row = await cur.fetchone()
            assert row is not None
            job_id = row[0]
            await conn.commit()
            deadline = time.monotonic() + WAIT_SECONDS
            while True:
                cur = await conn.execute(
                    "SELECT state, payload -> 'result', last_error FROM kh.index_jobs WHERE id = %s",
                    (job_id,),
                )
                got = await cur.fetchone()
                await conn.commit()
                if got is None:
                    raise ProfileSetError("the validation job disappeared")
                state, result, error = got
                if isinstance(result, dict):
                    return result
                if state == "failed":
                    raise ProfileSetError(f"the validation job failed: {' '.join(str(error).split())[:200]}")
                if time.monotonic() >= deadline:
                    raise ProfileSetError(
                        f"no answer within {WAIT_SECONDS:g} seconds: the processing worker is away or busy;"
                        " nothing was saved"
                    )
                await asyncio.sleep(POLL_SECONDS)
    except (psycopg.Error, OSError) as exc:
        raise ProfileSetError(f"database: {' '.join(str(exc).split())[:200]}") from exc


async def _validated(name: str, body: dict[str, Any], file_sha256: str) -> list[str]:
    """The problems of the worker's answer as lines; empty only for an answer that is ok for this file."""
    answer = await request_validation(load_settings(), name, body, file_sha256)
    problems = answer.get("problems") if isinstance(answer.get("problems"), list) else []
    lines = [
        f"{p.get('path')}: {p.get('code')}: {p.get('message')}" for p in problems if isinstance(p, dict)
    ]
    same = answer.get("profile") == name and answer.get("file_sha256") == file_sha256
    if answer.get("ok") is True and same:
        return lines
    return lines or ["the worker's answer is not for this profile and this file"]


async def _set(args: argparse.Namespace) -> int:
    if args.config is None:
        raise ProfileSetError("no config file: pass --config or set KH_CONFIG_FILE")
    body = parse_profile(args.name, args.text)
    if args.no_apply:
        raise ProfileSetError("--no-apply is not available for a profile")
    try:
        doc = yamledit.load(args.config)
        old = yamledit.validate(doc.text)
    except ConfigError as exc:
        raise ProfileSetError(str(exc)) from exc
    if args.by.lower() not in old.admins:
        raise ProfileSetError(f"{args.by.lower()} is not an administrator")
    file_sha = apply.text_sha256(doc.text)
    if args.if_sha256 is not None and args.if_sha256 != file_sha:
        raise ProfileSetError("kh.yaml changed since the preview; preview again")
    edit = make_edit(args.name, body)
    probe = yamledit.Doc(data=yamledit.load(args.config).data, text=doc.text)
    if not edit(probe):
        print("nothing to change")
        return 0
    new_text = yamledit.render(probe)
    try:
        new = yamledit.validate(new_text)
    except ConfigError as exc:
        raise ProfileSetError(str(exc)) from exc
    if not only_profile_changed(old, new, args.name):
        raise ProfileSetError("the edit would change more than the profile")
    problems = await _validated(args.name, body, file_sha)
    if problems:
        for line in problems:
            print(line)
        print("profile: not saved: the converter found problems")
        return 1
    digest = digest_of(args.name, body, file_sha)
    if args.dry_run:
        print(json.dumps({"digest": digest}))
    elif args.confirm is None or not hmac.compare_digest(args.confirm, digest):
        raise ProfileSetError(
            "the text or kh.yaml changed since the preview, or --confirm is wrong; preview again"
        )
    return await apply.execute(
        args.config, edit, dry_run=args.dry_run, no_apply=True, if_sha256=file_sha
    )


def _main(args: argparse.Namespace) -> int:
    try:
        return asyncio.run(_set(args))
    except ProfileSetError as exc:
        print(f"profile: {exc}")
        return exc.code
    except ValueError as exc:  # settings
        print(f"profile: {' '.join(str(exc).split())}")
        return 2


def register(sub: Any) -> None:
    top = sub.add_parser("profile", help="write one processing profile into kh.yaml")
    inner = top.add_subparsers(dest="profile_command", required=True)
    parser = inner.add_parser(
        "set", help="validate and write processing.profiles.<name>; nothing else changes"
    )
    add_common(parser, mutating=True)
    parser.add_argument("--by", required=True, help="email of the administrator")
    parser.add_argument("--confirm", metavar="DIGEST", help="the digest of the dry run; a write needs it")
    parser.add_argument("name")
    parser.add_argument("text", help="the profile as compact JSON")
    parser.set_defaults(func=_main)
