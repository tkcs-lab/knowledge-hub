"""The ``kh`` command line."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import signal
import sys
import threading
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from knowledge_hub.config import KhConfig, load_config
from knowledge_hub.config_watch import EXIT_RESTART, watch
from knowledge_hub.settings import Settings, load_settings
from knowledge_hub.setup.steps import _message

COMMANDS = ("serve", "migrate")
JOB_COMMANDS = ("daily", "requeue-embeddings")

# The shutdown budget (issue #139): open requests get REQUEST_GRACE_SECONDS, then the workers get
# app.DRAIN_SECONDS (60) and the three pools 5 s each. EXIT_DEADLINE_SECONDS is above that sum and below the
# stop_grace_period of the hub services in the compose bundle (100 s).
REQUEST_GRACE_SECONDS = 10
EXIT_DEADLINE_SECONDS = 90


def _leave_now() -> None:
    try:
        print(
            f"kh serve: still running {EXIT_DEADLINE_SECONDS} s after the restart request; "
            f"leaving with code {EXIT_RESTART}",
            file=sys.stderr,
            flush=True,
        )
    finally:
        os._exit(EXIT_RESTART)


def _exit_deadline() -> threading.Timer:
    """A timer, not started, that ends the process even when a thread or a task never finishes."""
    timer = threading.Timer(EXIT_DEADLINE_SECONDS, _leave_now)
    timer.daemon = True
    return timer


async def _serve(
    settings: Settings, config: KhConfig, port: int, on_restart: Callable[[], None] = lambda: None
) -> int:
    import uvicorn

    from knowledge_hub.app import build_app
    from knowledge_hub.deps import build_deps, close_deps
    from knowledge_hub.mcp.audit import configure_audit_logger

    deps = await build_deps(settings, config)
    try:
        app = build_app(settings, deps)
        configure_audit_logger()
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="0.0.0.0",
                port=port,
                log_level="info",
                timeout_graceful_shutdown=REQUEST_GRACE_SECONDS,
            )
        )
        changed: list[bool] = []

        def on_change() -> None:
            server.should_exit = True
            changed.append(True)
            on_restart()

        watcher = None
        if settings.config_file is not None and settings.config_watch_seconds > 0:
            watcher = asyncio.create_task(
                watch(settings.config_file, config, settings.config_watch_seconds, on_change)
            )
        try:
            await server.serve()
        finally:
            if watcher is not None:
                watcher.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await watcher
        return EXIT_RESTART if changed else 0
    finally:
        await close_deps(deps)


def _migrate(settings: Settings) -> int:
    from knowledge_hub.db.migrate import MigrationError, migrate

    try:
        done = migrate(settings.dsn("migrator"))
    except MigrationError as exc:
        print(exc, file=sys.stderr)
        return 1
    for name in done:
        print(f"applied {name}")
    return 0


async def _with_deps(settings: Settings, config: KhConfig, run: Any) -> int:
    from knowledge_hub.deps import build_deps, close_deps

    deps = await build_deps(settings, config)
    try:
        return await run(deps)
    finally:
        await close_deps(deps)


async def _processing_cleanup(deps: Any, dry_run: bool) -> bool:
    """Remove expired processing results and their files (3.12); False when a step of it failed."""
    from knowledge_hub.jobs.daily import purge_processing

    try:
        out = await purge_processing(
            deps.indexer_pool,
            deps.blobs,
            deps.settings.processing_keep_builds,
            deps.settings.processing_keep_days,
            dry_run=dry_run,
        )
    except Exception as exc:
        print(f"processing cleanup: {type(exc).__name__}: {_message(exc)}", flush=True)
        return False
    print(out.line(dry_run))
    return not out.errors


async def _daily(deps: Any, dry_run: bool = False) -> int:
    from knowledge_hub.jobs.daily import (
        purge_dataset_history,
        purge_documents,
        purge_identity,
        purge_records,
        purge_uploads,
        run_daily,
    )
    from knowledge_hub.jobs.usage import purge_usage
    from knowledge_hub.revisions import object_queue

    if dry_run:
        # numbers only: nothing is changed, not even a stale flag
        if deps.blobs is None:
            print("processing cleanup: skipped (no blob store)")
            return 0
        return 0 if await _processing_cleanup(deps, True) else 1
    stale = await run_daily(deps.indexer_pool)
    identity = await purge_identity(deps.indexer_pool)
    usage = await purge_usage(deps.indexer_pool, deps.settings.usage_retention_days)
    history = await purge_dataset_history(deps.indexer_pool, deps.settings.dataset_history_days)
    line = (
        f"stale flags changed: {stale}; identity rows purged: {identity}; usage events purged: {usage}"
        f"; dataset history rows purged: {history}"
    )
    if deps.blobs is None:
        line += "; records purged: skipped (no blob store)"
    else:
        purged, blob_failures = await purge_records(
            deps.indexer_pool, deps.blobs, deps.settings.record_purge_days
        )
        line += f"; records purged: {purged}"
        if blob_failures:
            line += f"; record blobs failed: {blob_failures}"
    print(line)
    if deps.blobs is None:
        print("documents purged: skipped (no blob store)")
        print("uploads purged: skipped (no blob store)")
    else:
        documents, document_failures = await purge_documents(
            deps.indexer_pool, deps.blobs, deps.settings.document_purge_days
        )
        line = f"documents purged: {documents}"
        if document_failures:
            line += f"; document blobs failed: {document_failures}"
        waiting = await object_queue.pending(deps.indexer_pool)
        if waiting:
            line += f"; objects pending deletion: {waiting}"
        print(line)
        expired, consumed, upload_failures = await purge_uploads(deps.indexer_pool, deps.blobs)
        line = f"uploads purged: {expired} expired, {consumed} consumed"
        if upload_failures:
            line += f"; upload blobs failed: {upload_failures}"
        print(line)
    if deps.blobs is None:
        print("processing cleanup: skipped (no blob store)")
        return 0
    return 0 if await _processing_cleanup(deps, False) else 1


async def _daily_every(deps: Any, seconds: float) -> int:
    """Run ``_daily`` every ``seconds`` until SIGTERM or SIGINT; a failed run does not end the loop."""
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        while not stop.is_set():
            try:
                await _daily(deps)
            except Exception as exc:
                print(f"daily: {type(exc).__name__}: {_message(exc)}", flush=True)
            try:
                await asyncio.wait_for(stop.wait(), seconds)
            except TimeoutError:
                pass
    finally:
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)
    return 0


def _every_seconds(value: str) -> int:
    seconds = int(value)
    if not 60 <= seconds <= 604800:
        raise argparse.ArgumentTypeError("must be between 60 and 604800")
    return seconds


async def _requeue_stale_model(deps: Any) -> int:
    from knowledge_hub.jobs.requeue import requeue_stale_model

    records, documents = await requeue_stale_model(deps.indexer_pool, deps.settings.embed_model)
    print(f"queued {records} embed_record jobs, {documents} index_document jobs (stale model)")
    return 0


async def _requeue(deps: Any) -> int:
    from knowledge_hub.jobs.requeue import requeue_embeddings

    print(f"queued {await requeue_embeddings(deps.indexer_pool)} embed_record jobs")
    return 0


def _api(argv: list[str]) -> int:
    """``kh api openapi --which hub|admin --out PATH``: write the OpenAPI document of a route list."""
    parser = argparse.ArgumentParser(prog="kh api")
    sub = parser.add_subparsers(dest="api_command", required=True)
    p = sub.add_parser("openapi", help="write the OpenAPI document of the hub or admin API")
    p.add_argument("--which", choices=("hub", "admin"), required=True)
    p.add_argument("--out", required=True, metavar="PATH")
    args = parser.parse_args(argv)
    import json

    from knowledge_hub.api.contract import ROUTES_ADMIN, ROUTES_HUB
    from knowledge_hub.api.openapi import build_openapi

    hub = args.which == "hub"
    routes, title = (ROUTES_HUB, "Knowledge Hub API") if hub else (ROUTES_ADMIN, "Knowledge Hub admin API")
    doc = build_openapi(routes, title)
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "setup":
        from knowledge_hub.setup.cli import main as setup_main

        return setup_main(argv[1:])
    if argv and argv[0] == "distribution":
        from knowledge_hub.distribution.cli import main as distribution_main

        return distribution_main(argv[1:])
    if argv and argv[0] == "panel":
        from knowledge_hub.panel.cli import main as panel_main

        return panel_main(argv[1:])
    if argv and argv[0] == "api":
        return _api(argv[1:])
    admin_commands = (
        *("label", "group", "person", "repo", "move", "records", "authority", "document"),
        *("reindex", "reprocess", "processing", "renditions", "bench-processing", "eval-search"),
        "enhancement", "candidates", "profile",
    )
    if argv and argv[0] in admin_commands:
        from knowledge_hub.admin.cli import main as admin_main

        return admin_main(argv)
    if argv and argv[0] == "directory":
        from knowledge_hub.directory.cli import main as directory_main

        return directory_main(argv[1:])
    if argv and argv[0] == "dataset":
        from knowledge_hub.datasets.cli import main as dataset_main

        return dataset_main(argv[1:])
    if argv and argv[0] == "audit":
        from knowledge_hub.audit.cli import main as audit_main

        return audit_main(argv[1:])
    if argv and argv[0] == "client":
        from knowledge_hub.admin.client_cmd import main as client_main

        return client_main(argv[1:])
    if argv and argv[0] == "key":
        from knowledge_hub.auth.keys_cli import main as key_main

        return key_main(argv[1:])
    parser = argparse.ArgumentParser(prog="kh")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in COMMANDS:
        p = sub.add_parser(name)
        if name == "serve":
            p.add_argument("--port", type=int, default=8080)
    for name in JOB_COMMANDS:
        p = sub.add_parser(name)
        if name == "daily":
            p.add_argument(
                "--every",
                type=_every_seconds,
                metavar="SECONDS",
                help="repeat every SECONDS (60 to 604800) until SIGTERM",
            )
            p.add_argument(
                "--dry-run",
                action="store_true",
                help="print what the processing cleanup would remove and change nothing",
            )
        if name == "requeue-embeddings":
            p.add_argument(
                "--stale-model",
                action="store_true",
                help="queue records and documents whose chunks were embedded by another model",
            )
    sub.add_parser("setup", help="plan or apply the deployment setup (kh setup --help)")
    sub.add_parser("distribution", help="the product bundle: render, secrets, versions")
    sub.add_parser("panel", help="run the admin panel (kh panel serve)")
    sub.add_parser("client", help="registered OAuth clients of the local instance (kh client --help)")
    sub.add_parser("audit", help="list audit events (kh audit list --help)")
    sub.add_parser("dataset", help="define datasets and their columns (kh dataset --help)")
    args = parser.parse_args(argv)
    if args.command == "daily" and args.dry_run and args.every:
        parser.error("--dry-run cannot be combined with --every")
    try:
        settings = load_settings()
        config = load_config(settings.config_file)
    except (ValidationError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    if args.command == "migrate":
        return _migrate(settings)
    jobs = {
        "daily": _daily,
        "requeue-embeddings": _requeue,
    }
    if args.command in jobs:
        run = jobs[args.command]
        if args.command == "daily" and args.dry_run:
            dry = _daily

            async def run(deps: Any) -> int:
                return await dry(deps, dry_run=True)

        elif args.command == "daily" and args.every:
            seconds = args.every

            async def run(deps: Any) -> int:
                return await _daily_every(deps, seconds)

        if args.command == "requeue-embeddings" and args.stale_model:
            run = _requeue_stale_model

        try:
            return asyncio.run(_with_deps(settings, config, run))
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
    deadline = _exit_deadline()
    try:
        return asyncio.run(_serve(settings, config, args.port, deadline.start))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
    finally:
        deadline.cancel()


if __name__ == "__main__":
    raise SystemExit(main())
