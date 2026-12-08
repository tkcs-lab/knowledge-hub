"""``kh distribution``: the commands run inside the release image (plan 112, 3.8)."""

from __future__ import annotations

import argparse
import io
import json
import sys
import tarfile
from importlib import resources

from knowledge_hub.distribution import versions
from knowledge_hub.distribution.secrets import KINDS, generate

WRAPPER = """#!/bin/sh
# Knowledge Hub host command; the release in use is the target of current/.
exec "$(dirname "$0")/current/khctl" "$@"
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
    sub.add_parser("version", help="print the component versions as JSON").set_defaults(func=_version)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    return int(args.func(args))
