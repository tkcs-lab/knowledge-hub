"""``kh distribution``: the commands run inside the release image (plan 112, 3.8)."""

from __future__ import annotations

import argparse
import json
import sys

from knowledge_hub.distribution import versions
from knowledge_hub.distribution.secrets import KINDS, generate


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
