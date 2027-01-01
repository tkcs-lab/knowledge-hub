"""``kh distribution``: the commands run inside the release image (plan 112, 3.8)."""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import sys
import tarfile
from importlib import resources
from pathlib import Path

from knowledge_hub.distribution import versions
from knowledge_hub.distribution.secrets import KINDS, generate

WRAPPER = """#!/bin/sh
# Knowledge Hub host command; the release in use is the target of current/.
# Before the first setup there is no current/: run the unpacked release, which creates it.
d="$(dirname "$(readlink -f "$0")")"
export KHCTL_HOME="${KHCTL_HOME:-$d}"
if [ ! -e "$d/current" ] && [ ! -L "$d/current" ]; then
  for r in "$d"/releases/*/; do exec "${r}khctl" "$@"; done
fi
exec "$d/current/khctl" "$@"
"""

# (member name relative to releases/<version>/, bundle file, mode); khctl is added by a later phase.
_RELEASE_FILES = (
    ("compose.yaml", "compose.yaml", 0o644),
    ("khctl", "khctl", 0o755),
    ("deployment.example.yaml", "deployment.example.yaml", 0o644),
    ("kh.example.yaml", "kh.example.yaml", 0o644),
)


def _add(tar: tarfile.TarFile, name: str, data: bytes, mode: int) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = mode
    info.mtime = 0
    info.uname = info.gname = "root"
    tar.addfile(info, io.BytesIO(data))


def export_tar(out) -> None:
    """Write the install layout of plan 112, 3.2 as an uncompressed tar."""
    bundle = resources.files("knowledge_hub.distribution") / "bundle"
    prefix = f"releases/{versions.PRODUCT}/"
    with tarfile.open(fileobj=out, mode="w|", format=tarfile.GNU_FORMAT) as tar:
        _add(tar, "khctl", WRAPPER.encode(), 0o755)
        for member, filename, mode in _RELEASE_FILES:
            source = bundle / filename
            if not source.is_file():
                continue
            _add(tar, prefix + member, source.read_bytes(), mode)
        listing = json.dumps(versions.as_dict(), indent=1, sort_keys=True) + "\n"
        _add(tar, prefix + "VERSIONS.json", listing.encode(), 0o644)


def _export(_args: argparse.Namespace) -> int:
    export_tar(sys.stdout.buffer)
    sys.stdout.buffer.flush()
    return 0


def _render(args: argparse.Namespace) -> int:
    from knowledge_hub.distribution.render import render_tar

    return render_tar(sys.stdin.buffer, sys.stdout.buffer, image_override=args.image)


def _gen_secret(args: argparse.Namespace) -> int:
    try:
        value = generate(args.kind)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    print(value)
    return 0


def _version(_args: argparse.Namespace) -> int:
    print(json.dumps(versions.as_dict(), indent=1, sort_keys=True))
    return 0


class _NotSet(Exception):
    """A setting of ``kh-init`` is missing or its file cannot be read."""


def _env_file(name: str) -> str:
    """Read the secret file named by the environment variable ``name`` (the variable holds a path)."""
    path = os.environ.get(name)
    if not path:
        raise _NotSet(f"{name} is not set")
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise _NotSet(f"{name}: the file cannot be read") from exc


def _settings_config():
    from knowledge_hub.config import load_config
    from knowledge_hub.settings import load_settings

    settings = load_settings()
    return settings, load_config(settings.config_file)


def _garage(settings):
    from knowledge_hub.distribution.garage import GarageBootstrap

    url = os.environ.get("KH_DISTRIBUTION_GARAGE_ADMIN_URL")
    if not url:
        raise _NotSet("KH_DISTRIBUTION_GARAGE_ADMIN_URL is not set")
    token = _env_file("KH_DISTRIBUTION_GARAGE_ADMIN_TOKEN_FILE")
    key_id = _file(settings.s3_access_key_file, "KH_S3_ACCESS_KEY_FILE")
    secret = _file(settings.s3_secret_key_file, "KH_S3_SECRET_KEY_FILE")
    return GarageBootstrap(url, token, key_id, secret, bucket=settings.s3_bucket or versions.BUCKET)


def _file(path: Path | None, name: str) -> str:
    if path is None:
        raise _NotSet(f"{name} is not set")
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise _NotSet(f"{name}: the file cannot be read") from exc


def _init_failure(exc: Exception) -> int:
    from knowledge_hub.setup.steps import _message

    print(f"distribution: {_message(exc)}", file=sys.stderr)
    return 2


def _bootstrap(_args: argparse.Namespace) -> int:
    from pydantic import ValidationError

    from knowledge_hub.setup.steps import run

    try:
        settings, _config = _settings_config()
        step = _garage(settings)
    except (_NotSet, ValidationError, ValueError, OSError) as exc:
        return _init_failure(exc)
    return asyncio.run(run([step], "apply"))


def _setup(args: argparse.Namespace) -> int:
    from pydantic import ValidationError

    from knowledge_hub.distribution.status import superuser_dsn
    from knowledge_hub.setup.cli import STEP_NAMES, build_steps
    from knowledge_hub.setup.steps import run

    try:
        settings, config = _settings_config()
        dsn = superuser_dsn(
            settings,
            _env_file("KH_DISTRIBUTION_SUPERUSER_PASSWORD_FILE"),
            dbname="postgres",
        )
        builders = build_steps(
            settings, config, create_bucket=False, admin_dsn=dsn, declassify=args.declassify
        )
        external = os.environ.get("KH_DISTRIBUTION_EMBEDDING") == "external"
        if external and args.only == "ollama":
            raise _NotSet("the ollama step is not run with embedding.mode external; use khctl status")
        names = [args.only] if args.only else [n for n in STEP_NAMES if not (external and n == "ollama")]
        steps = [builders[name]() for name in names]
    except (_NotSet, ValidationError, ValueError, OSError) as exc:
        return _init_failure(exc)
    return asyncio.run(run(steps, "apply"))


def _status(args: argparse.Namespace) -> int:
    from pydantic import ValidationError

    from knowledge_hub.distribution import status

    try:
        settings, config = _settings_config()
        password = _env_file("KH_DISTRIBUTION_SUPERUSER_PASSWORD_FILE")
        garage = _garage(settings)
    except (_NotSet, ValidationError, ValueError, OSError) as exc:
        return _init_failure(exc)
    checks = asyncio.run(
        status.run_status(
            settings,
            config,
            sys.stdin.read(),
            garage=garage,
            superuser_password=password,
        )
    )
    print(status.render_json(checks) if args.json else status.render_text(checks))
    return status.exit_code(checks)


def _embed_check(args: argparse.Namespace) -> int:
    from knowledge_hub.distribution import embedcheck

    url = os.environ.get("KH_OLLAMA_URL")
    model = os.environ.get("KH_EMBED_MODEL")
    for name, value in (("KH_OLLAMA_URL", url), ("KH_EMBED_MODEL", model)):
        if not value:
            return _init_failure(_NotSet(f"{name} is not set"))
    if args.pull and os.environ.get("KH_OLLAMA_PULL") != "true":
        return _init_failure(_NotSet("--pull needs KH_OLLAMA_PULL=true"))
    result = asyncio.run(
        embedcheck.check(
            url,
            model,
            versions.EMBED_DIM,
            pull=args.pull,
            digest=os.environ.get("KH_EMBED_MODEL_DIGEST") or None,
        )
    )
    if args.json:
        print(json.dumps(result))
    else:
        print(f"{result['status']} {result['id']}: {result['detail']}")
    return 0 if result["status"] == "ok" else 1


def _vlm_gate(_args: argparse.Namespace) -> int:
    from knowledge_hub.vlm_gate.server import serve

    return serve()


def _store(settings):
    import boto3
    from botocore.config import Config

    from knowledge_hub.distribution.backup import Boto3Store

    if not (settings.s3_endpoint and settings.s3_bucket):
        raise _NotSet("KH_S3_ENDPOINT and KH_S3_BUCKET are required")
    client = boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=_file(settings.s3_access_key_file, "KH_S3_ACCESS_KEY_FILE"),
        aws_secret_access_key=_file(settings.s3_secret_key_file, "KH_S3_SECRET_KEY_FILE"),
        region_name=settings.s3_region,
        config=Config(s3={"addressing_style": "path"}, signature_version="s3v4"),
    )
    return Boto3Store(client, settings.s3_bucket)


def _backup(args: argparse.Namespace) -> int:
    from pydantic import ValidationError

    from knowledge_hub.distribution import backup
    from knowledge_hub.distribution.status import superuser_dsn

    try:
        settings, _config = _settings_config()
        dsn = superuser_dsn(settings, _env_file("KH_DISTRIBUTION_SUPERUSER_PASSWORD_FILE"))
        store = _store(settings)
    except (_NotSet, ValidationError, ValueError, OSError) as exc:
        return _init_failure(exc)
    source = Path(args.source_versions) if args.source_versions else None
    return backup.backup(Path(args.dir), settings, dsn, store, source_versions=source)


def _verify(args: argparse.Namespace) -> int:
    from knowledge_hub.distribution import restore

    return restore.verify(Path(args.dir))


def _restore_prepare(args: argparse.Namespace) -> int:
    from pydantic import ValidationError

    from knowledge_hub.distribution import restore
    from knowledge_hub.distribution.status import superuser_dsn

    try:
        settings, config = _settings_config()
        dsn = superuser_dsn(
            settings, _env_file("KH_DISTRIBUTION_SUPERUSER_PASSWORD_FILE"), dbname="postgres"
        )
    except (_NotSet, ValidationError, ValueError, OSError) as exc:
        return _init_failure(exc)
    return restore.prepare(Path(args.dir), settings, config, dsn)


def _restore_objects(args: argparse.Namespace) -> int:
    from pydantic import ValidationError

    from knowledge_hub.distribution import restore
    from knowledge_hub.distribution.status import superuser_dsn

    try:
        settings, _config = _settings_config()
        store = _store(settings)
        dsn = superuser_dsn(settings, _env_file("KH_DISTRIBUTION_SUPERUSER_PASSWORD_FILE"))
    except (_NotSet, ValidationError, ValueError, OSError) as exc:
        return _init_failure(exc)
    return restore.restore_objects(Path(args.dir), store, dsn)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="kh distribution")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("export", help="write the install layout as a tar to stdout").set_defaults(func=_export)
    p = sub.add_parser(
        "render", help="render generated/ from a tar of deployment.yaml and config/kh.yaml on stdin"
    )
    p.add_argument(
        "--image", default=None, help="hub image reference replacing the pinned one (CI and tests)"
    )
    p.set_defaults(func=_render)
    p = sub.add_parser("gen-secret", help="print a new secret of the given kind")
    p.add_argument("kind", help="one of " + ", ".join(KINDS))
    p.set_defaults(func=_gen_secret)
    sub.add_parser("bootstrap", help="create the Garage layout, key and bucket").set_defaults(func=_bootstrap)
    p = sub.add_parser("setup", help="run the kh setup steps as the PostgreSQL superuser")
    p.add_argument("--only", choices=("postgres", "labels", "governance", "ollama", "s3"))
    p.add_argument(
        "--declassify",
        action="append",
        default=[],
        metavar="GROUP",
        help="let a group stop being local-only in the database (repeatable)",
    )
    p.set_defaults(func=_setup)
    p = sub.add_parser("status", help="check the whole stack; `compose ps --format json` on stdin")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=_status)
    p = sub.add_parser("embed-check", help="check the external embedding service")
    p.add_argument("--json", action="store_true", help="print the result as JSON on one line")
    p.add_argument("--pull", action="store_true", help="pull the model when it is missing")
    p.set_defaults(func=_embed_check)
    sub.add_parser("vlm-gate", help="run the picture description gate").set_defaults(func=_vlm_gate)
    for name, func, text in (
        ("backup", _backup, "copy the objects and write the manifest of a backup work directory"),
        ("verify", _verify, "check the manifest and checksums of an extracted backup"),
        ("restore-prepare", _restore_prepare, "recreate roles and an empty database"),
        ("restore-objects", _restore_objects, "put the objects of an extracted backup back"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("--dir", required=True, help="the work directory (/work/<stamp>)")
        if name == "backup":
            p.add_argument(
                "--source-versions",
                metavar="FILE",
                help="VERSIONS.json (inside --dir) of the installed release, when another release runs this",
            )
        p.set_defaults(func=func)
    sub.add_parser("version", help="print the component versions as JSON").set_defaults(func=_version)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    return int(args.func(args))
