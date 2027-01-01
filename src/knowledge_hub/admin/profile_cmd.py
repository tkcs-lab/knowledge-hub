"""``kh profile set``: write one processing profile into ``kh.yaml`` (plan 163, 3.6; panel operation of p33b).

The panel never edits ``kh.yaml``; it runs this command as a subprocess, like the label, group and person
edits. The command itself holds the guarantees, so none of them rests on an earlier check of the panel:

- only ``processing.profiles.<name>`` can change (the new file is compared with the old one as a model);
- the text is one JSON object without control characters, at most ``MAX_TEXT`` characters, and a profile
  holds only ``extends``, ``recognition`` and ``derivation``, with no key that names an address, a header, a
  path, a command or a switch;
- the converter's resolver, its security filter included, runs on exactly the file that would be written,
  and any error refuses the write; the policy's ceilings and closed fields are the converter's, not ours;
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
from typing import Any

from ruamel.yaml.comments import CommentedMap

from knowledge_hub.admin import apply, yamledit
from knowledge_hub.admin.cli import add_common
from knowledge_hub.admin.processing_cmd import Finding, validate
from knowledge_hub.config import ConfigError, KhConfig
from knowledge_hub.deps import make_stage_client
from knowledge_hub.processing.profiles import PRESET_NAMES, PROFILE_NAME_RE
from knowledge_hub.processing.stage_client import StageRejected, StageUnavailable
from knowledge_hub.settings import load_settings

MAX_TEXT = 16384
MAX_DEPTH = 12
MAX_NODES = 2000
TOP_KEYS = frozenset({"extends", "recognition", "derivation"})
DIGEST_VERSION = 1
# key names that would carry an address, a header, a path, a command or a switch (lower case, exact)
FORBIDDEN_KEYS = frozenset(
    {
        "url", "urls", "uri", "endpoint", "endpoints", "address", "host", "hostname", "base_url", "proxy",
        "header", "headers", "token", "api_key", "apikey", "secret", "password", "authorization",
        "path", "paths", "file", "files", "directory", "dir", "artifacts_path", "model_path",
        "command", "commands", "cmd", "script", "scripts", "exec", "args", "env", "environment",
        "enable_remote_services", "allow_external_plugins",
    }
)


class ProfileSetError(Exception):
    def __init__(self, text: str, code: int = 2) -> None:
        super().__init__(text)
        self.code = code


def _walk(value: Any, path: str, depth: int, count: list[int]) -> None:
    count[0] += 1
    if depth > MAX_DEPTH or count[0] > MAX_NODES:
        raise ProfileSetError("the profile is too deep or too large")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not key or len(key) > 80:
                raise ProfileSetError(f"{path}: a key is not valid")
            if key.lower() in FORBIDDEN_KEYS:
                raise ProfileSetError(f"{path}.{key}: forbidden_by_policy: a profile cannot set this")
            _walk(item, f"{path}.{key}", depth + 1, count)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _walk(item, f"{path}[{i}]", depth + 1, count)
    elif isinstance(value, str):
        if len(value) > 500:
            raise ProfileSetError(f"{path}: a text is longer than 500 characters")
    elif value is not None and not isinstance(value, (bool, int, float)):
        raise ProfileSetError(f"{path}: the value is not valid")


def parse_profile(name: str, text: str) -> dict[str, Any]:
    """The profile of ``text`` or a refusal; the text is not trusted."""
    if not PROFILE_NAME_RE.fullmatch(name):
        raise ProfileSetError("the profile name is 1-40 of a-z, 0-9 and -")
    if name in PRESET_NAMES:
        raise ProfileSetError("the name belongs to a built-in profile")
    if not text or len(text) > MAX_TEXT:
        raise ProfileSetError(f"the profile text is 1 to {MAX_TEXT} characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ProfileSetError("the profile text has a control character; pass compact JSON")

    def refuse_constant(value: str) -> Any:
        raise ValueError(value)

    try:
        body = json.loads(text, parse_constant=refuse_constant)
    except ValueError:
        raise ProfileSetError("the profile text is not valid JSON") from None
    if not isinstance(body, dict) or not body:
        raise ProfileSetError("the profile must be a non-empty JSON object")
    extra = sorted(set(body) - TOP_KEYS)
    if extra:
        raise ProfileSetError(
            f"{name}.{extra[0][:40]}: a profile holds only extends, recognition, derivation"
        )
    _walk(body, name, 0, [0])
    return body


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


async def _validated(config: KhConfig) -> list[Finding]:
    settings = load_settings()
    stages = make_stage_client(settings)
    if stages is None:
        raise ProfileSetError("processing is off: no converter is configured")
    try:
        info = await stages.info()
        return await validate(
            config, stages, formats=list(info.formats), describe_groups=settings.converter_describe_groups_set
        )
    except (StageRejected, StageUnavailable) as exc:
        raise ProfileSetError(f"converter: {getattr(exc, 'code', None) or 'unavailable'}") from exc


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
    errors = [f for f in await _validated(new) if f.severity == "error"]
    if errors:
        for f in errors:
            print(f.line())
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
