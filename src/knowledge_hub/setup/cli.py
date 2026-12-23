"""``kh setup plan|apply``: build the steps of plan 3.7 and run them."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from pydantic import ValidationError

from knowledge_hub.config import KhConfig, load_config
from knowledge_hub.settings import Settings, load_settings
from knowledge_hub.setup.steps import Step, run

STEP_NAMES = ("postgres", "labels", "governance", "ollama", "s3")


class NotSet(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


def _read(path: Path | None, name: str, *, required: bool) -> str | None:
    if path is None:
        if required:
            raise NotSet(name)
        return None
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        raise NotSet(name) from exc


def build_steps(
    settings: Settings,
    config: KhConfig,
    create_bucket: bool,
    admin_dsn: str | None = None,
    declassify: Sequence[str] = (),
) -> dict[str, Callable[[], Step]]:
    """The step builders; ``admin_dsn`` (kh-init only) replaces the admin DSN file of the settings."""

    def postgres() -> Step:
        from knowledge_hub.setup.postgres import PostgresStep

        dsn = admin_dsn
        if dsn is None:
            dsn = _read(settings.setup_pg_admin_dsn_file, "KH_SETUP_PG_ADMIN_DSN_FILE", required=False)
        return PostgresStep(config, settings, dsn, declassify)

    def labels() -> Step:
        from knowledge_hub.setup.labels import LabelsStep

        return LabelsStep(config, settings.dsn("migrator"))

    def governance() -> Step:
        from knowledge_hub.setup.governance import GovernanceStep

        return GovernanceStep(config, settings.dsn("migrator"))

    def ollama() -> Step:
        from knowledge_hub.setup.ollama import OllamaStep

        if not settings.ollama_url:
            raise NotSet("KH_OLLAMA_URL")
        return OllamaStep(settings)

    def s3() -> Step:
        from knowledge_hub.setup.s3 import S3Step

        return S3Step(settings, create_bucket=create_bucket)

    return {"postgres": postgres, "labels": labels, "governance": governance, "ollama": ollama, "s3": s3}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kh setup", description="Plan or apply the deployment setup.")
    parser.add_argument("mode", choices=("plan", "apply"))
    parser.add_argument("--config", required=True, type=Path, help="the kh.yaml file")
    parser.add_argument("--only", choices=STEP_NAMES, help="run one step only")
    parser.add_argument("--prune", action="store_true", help="remove objects the config no longer lists")
    parser.add_argument(
        "--declassify",
        action="append",
        default=[],
        metavar="GROUP",
        help="apply: let a group stop being local-only in the database (repeatable)",
    )
    parser.add_argument("--create-bucket", action="store_true", help="apply: create a missing S3 bucket")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = load_settings()
        config = load_config(args.config)
    except (ValidationError, ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 2
    builders = build_steps(settings, config, args.create_bucket, declassify=args.declassify)
    names = [args.only] if args.only else list(STEP_NAMES)
    try:
        steps = [builders[name]() for name in names]
    except NotSet as exc:
        print(f"setup: {exc.name} is not set")
        return 2
    except ValueError as exc:
        print(f"setup: {exc}")
        return 2
    except OSError:
        print("setup: a credential file cannot be read")
        return 2
    return asyncio.run(run(steps, args.mode, args.prune))
