"""The consolidated status of the product: one line per check (plan 112, 3.12)."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

import httpx
import psycopg
import psycopg.conninfo

from knowledge_hub.config import KhConfig
from knowledge_hub.db import migrate
from knowledge_hub.distribution import versions
from knowledge_hub.distribution.garage import GarageBootstrap
from knowledge_hub.settings import Settings
from knowledge_hub.setup.cli import STEP_NAMES, build_steps
from knowledge_hub.setup.steps import DRIFT, _message

HTTP_TIMEOUT = 5.0
MESSAGE_CHARS = 200
HUB_URL = "http://knowledge-hub:8080"
PANEL_URL = "http://knowledge-hub-panel:8081"
LOCAL_URL = "http://knowledge-hub-local:8080"
INTERFACES = ("web", "read", "mcp")
CORE_SERVICES = ("postgres", "garage", "knowledge-hub", "knowledge-hub-jobs")
KH_SERVICES = (
    "knowledge-hub",
    "knowledge-hub-panel",
    "knowledge-hub-directory",
    "knowledge-hub-jobs",
    "knowledge-hub-local",
    "kh-vlm-gate",
)

Check = dict[str, str]
CheckFn = Callable[[], Awaitable[Check]]


def _interfaces(raw: str | None) -> dict[str, str]:
    """``web=on,read=off,mcp=on`` (``KH_DISTRIBUTION_INTERFACES``) as a mapping."""
    out: dict[str, str] = {}
    for part in (raw or "").split(","):
        key, _, value = part.partition("=")
        if key in INTERFACES:
            out[key] = value
    return out


def _describe(values: Mapping[str, str | None]) -> str:
    return " ".join(f"{k}={values.get(k) or '?'}" for k in INTERFACES)


def _check(id_: str, status: str, detail: str = "") -> Check:
    return {"id": id_, "status": status, "detail": detail}


def _failure(id_: str, exc: BaseException) -> Check:
    return _check(id_, "fail", f"{type(exc).__name__}: {_message(exc)[:MESSAGE_CHARS]}")


async def run_checks(checks: Sequence[tuple[str, CheckFn]]) -> list[Check]:
    """Run the checks in order; an exception becomes ``fail`` with a redacted detail."""
    out: list[Check] = []
    for id_, fn in checks:
        try:
            out.append(await fn())
        except Exception as exc:
            out.append(_failure(id_, exc))
    return out


def parse_ps(text: str) -> list[dict[str, Any]]:
    """``docker compose ps --format json``: one object per line, or one list."""
    text = text.strip()
    if not text:
        return []
    if text.startswith("["):
        data = json.loads(text)
        return [d for d in data if isinstance(d, dict)]
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def expected_services(config: KhConfig, env: Mapping[str, str]) -> list[str]:
    names = list(CORE_SERVICES)
    if env.get("KH_DISTRIBUTION_EMBEDDING", "managed") == "managed":
        names.insert(2, "ollama")
    if env.get("KH_DISTRIBUTION_PANEL") == "true":
        names.append("knowledge-hub-panel")
    if env.get("KH_DISTRIBUTION_LOCAL") == "true":
        names.append("knowledge-hub-local")
    if config.directory.provider != "none":
        names.append("knowledge-hub-directory")
    if env.get("KH_DISTRIBUTION_CONVERTER") == "true":
        names.append("kh-convert")
    if env.get("KH_DISTRIBUTION_VLM_GATE") == "true":
        names.append("kh-vlm-gate")
    return names


# what `khctl` got from `kh enhancement check --state` inside the hub (KH_ENHANCEMENT_STATE); a check that did
# not run, or any other value, is no pass
ENHANCEMENT_STATES = ("ready", "waiting", "probe needed", "off")


def parse_enhancement_state(raw: str | None) -> Check:
    """``enhancement: ready|waiting|probe needed|off`` (plan 163, 3.10). Only ``ready`` and ``off`` are ok:
    a route that waits or needs its probe refuses pages, which is no failure of the product but is no pass."""
    state = "off" if raw is None else raw.strip()
    if state in ("ready", "off"):
        return _check("enhancement", "ok", state)
    if state in ENHANCEMENT_STATES:
        return _check("enhancement", "warn", state)
    return _check("enhancement", "warn", "unknown")


EMBED_RESULT_CHARS = 300
_NO_RESULT = "no result from the embedding check"
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def parse_embed_result(raw: str | None) -> Check:
    """The embedding-external check from ``KH_EMBED_CHECK_RESULT`` (untrusted: it comes from a LAN host)."""
    fail = _check("embedding-external", "fail", _NO_RESULT)
    if not raw:
        return fail
    try:
        data = json.loads(raw)
    except ValueError:
        return fail
    if (
        not isinstance(data, dict)
        or set(data) != {"id", "status", "detail"}
        or data["status"] not in ("ok", "fail")
        or not isinstance(data["detail"], str)
    ):
        return fail
    detail = _CONTROL.sub("", data["detail"])[:EMBED_RESULT_CHARS]
    return _check("embedding-external", data["status"], detail)


def superuser_dsn(settings: Settings, password: str, dbname: str | None = None) -> str:
    """The superuser DSN, built in memory; no file ever holds it."""
    return psycopg.conninfo.make_conninfo(
        host=settings.db_host,
        port=settings.db_port,
        user="postgres",
        dbname=dbname or settings.db_name,
        password=password,
    )


async def _database(dsn: str) -> Check:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True, connect_timeout=5) as conn:
        cur = await conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
        if await cur.fetchone() is None:
            return _check("database", "fail", "extension vector is missing")
    return _check("database", "ok")


async def _stale_chunks(dsn: str, model: str) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True, connect_timeout=5) as conn:
        cur = await conn.execute(
            "SELECT count(*) FROM kh.chunks"
            " WHERE embedding IS NOT NULL AND embedding_model IS DISTINCT FROM %s",
            (model,),
        )
        row = await cur.fetchone()
    return int(row[0]) if row else 0


async def run_status(
    settings: Settings,
    config: KhConfig,
    ps_json: str,
    http: httpx.AsyncClient | None = None,
    *,
    env: Mapping[str, str] | None = None,
    garage: GarageBootstrap | None = None,
    superuser_password: str | None = None,
    steps: Mapping[str, Callable[[], Any]] | None = None,
    pending: Callable[[str], list[str]] | None = None,
    database: Callable[[], Awaitable[Check]] | None = None,
    models: Callable[[], Awaitable[int]] | None = None,
) -> list[Check]:
    """The checks of plan 3.12, in order. The keyword arguments are test seams."""
    env = os.environ if env is None else env
    own_http = http is None
    client = http or httpx.AsyncClient(timeout=HTTP_TIMEOUT)
    pending_fn = pending or migrate.pending
    external = env.get("KH_DISTRIBUTION_EMBEDDING", "managed") == "external"

    async def containers() -> Check:
        rows = parse_ps(ps_json)
        by_service = {str(r.get("Service", "")): r for r in rows}
        bad: list[str] = []
        for name in expected_services(config, env):
            row = by_service.get(name)
            if row is None:
                bad.append(f"{name} missing")
                continue
            state = str(row.get("State", ""))
            health = str(row.get("Health", ""))
            if state != "running":
                bad.append(f"{name} {state or 'unknown'}")
            elif health not in ("", "healthy"):
                bad.append(f"{name} {health}")
        if bad:
            return _check("containers", "fail", ", ".join(bad))
        return _check("containers", "ok")

    async def images() -> Check:
        wanted = env.get("KH_DISTRIBUTION_IMAGE", "")
        bad = [
            f"{r.get('Service')} runs {r.get('Image')}"
            for r in parse_ps(ps_json)
            if r.get("Service") in KH_SERVICES and r.get("State") == "running" and r.get("Image") != wanted
        ]
        if bad:
            return _check("images", "fail", ", ".join(bad))
        return _check("images", "ok", wanted)

    async def db() -> Check:
        if database is not None:
            return await database()
        return await _database(superuser_dsn(settings, superuser_password or ""))

    async def migrations() -> Check:
        names = await asyncio.to_thread(pending_fn, settings.dsn("migrator"))
        if names:
            return _check("migrations", "fail", f"{len(names)} pending")
        return _check("migrations", "ok")

    async def setup() -> Check:
        builders = steps if steps is not None else build_steps(settings, config, False)
        drift: list[str] = []
        for name in STEP_NAMES:
            if name == "ollama" and external:
                continue
            step = builders[name]()
            for change in await step.plan():
                if change.prefix in DRIFT:
                    drift.append(f"{name}: {change.render()}")
        if drift:
            return _check("setup", "fail", "; ".join(drift[:3]))
        return _check("setup", "ok")

    async def embedding() -> Check:
        url = (settings.ollama_url or "").rstrip("/")
        response = await client.post(
            f"{url}/api/embed", json={"model": settings.embed_model, "input": "status"}
        )
        response.raise_for_status()
        vectors = response.json().get("embeddings") or []
        n = len(vectors[0]) if len(vectors) == 1 else 0
        if n != versions.EMBED_DIM:
            return _check(
                "embedding",
                "fail",
                f"model {settings.embed_model} answers {n} dimensions, expected {versions.EMBED_DIM}",
            )
        return _check("embedding", "ok", settings.embed_model)

    async def embedding_external() -> Check:
        return parse_embed_result(env.get("KH_EMBED_CHECK_RESULT"))

    async def embedding_models() -> Check:
        if models is not None:
            n = await models()
        else:
            n = await _stale_chunks(
                superuser_dsn(settings, superuser_password or ""), settings.embed_model
            )
        if n == 0:
            return _check("embedding-models", "ok", settings.embed_model)
        return _check(
            "embedding-models",
            "warn",
            f"{n} chunks were embedded with another model; run \"kh requeue-embeddings --stale-model\"",
        )

    async def garage_check() -> Check:
        if garage is None:
            return _check("garage", "fail", "no Garage admin settings")
        lines = await garage.plan()
        if lines:
            return _check("garage", "fail", "; ".join(c.render() for c in lines[:3]))
        health = await garage.health()
        if health != "healthy":
            return _check("garage", "fail", f"cluster is {health}")
        return _check("garage", "ok")

    async def _healthz(id_: str, url: str) -> Check:
        response = await client.get(f"{url}/healthz")
        if response.status_code != 200 or response.text.strip() != "ok":
            return _check(id_, "fail", f"healthz answered {response.status_code}")
        return _check(id_, "ok")

    async def hub() -> Check:
        return await _healthz("hub", HUB_URL)

    async def panel() -> Check:
        if env.get("KH_DISTRIBUTION_PANEL") != "true":
            return _check("panel", "ok", "disabled")
        return await _healthz("panel", PANEL_URL)

    async def _running(url: str) -> dict[str, str] | None:
        """The ``web``, ``read``, ``mcp`` entries of ``/readyz`` (any HTTP status), or ``None``."""
        try:
            response = await client.get(f"{url}/readyz")
            checks = response.json().get("checks")
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        if not isinstance(checks, dict):
            return None
        return {k: str(checks.get(k)) for k in INTERFACES}

    async def capabilities() -> Check:
        instances = [("hub", HUB_URL, env.get("KH_DISTRIBUTION_INTERFACES"))]
        if env.get("KH_DISTRIBUTION_LOCAL") == "true":
            instances.append(("local_hub", LOCAL_URL, env.get("KH_DISTRIBUTION_LOCAL_INTERFACES")))
        failures: list[str] = []
        warnings: list[str] = []
        summary: list[str] = []
        for name, url, raw in instances:
            configured = _interfaces(raw)
            running = await _running(url)
            if running is None:
                failures.append(f"{name} does not answer /readyz")
                continue
            if running != configured:
                failures.append(
                    f"{name} runs {_describe(running)}, configured {_describe(configured)}"
                )
                continue
            if configured.get("mcp") == "off":
                warnings.append(f"MCP is off on {name}: workflows write through /mcp")
            summary.append(f"{name}: {_describe(configured)}")
        if failures:
            return _check("capabilities", "fail", "; ".join(failures))
        if warnings:
            return _check("capabilities", "warn", "; ".join(warnings))
        return _check("capabilities", "ok", "; ".join(summary))

    async def enhancement() -> Check:
        return parse_enhancement_state(env.get("KH_ENHANCEMENT_STATE"))

    async def exposure() -> Check:
        if env.get("KH_DISTRIBUTION_PUBLIC_BIND") == "true":
            return _check("exposure", "warn", "ports are published on a non-loopback address")
        return _check("exposure", "ok")

    checks: list[tuple[str, CheckFn]] = [
        ("containers", containers),
        ("images", images),
        ("database", db),
        ("migrations", migrations),
        ("setup", setup),
        ("embedding-external", embedding_external) if external else ("embedding", embedding),
        ("embedding-models", embedding_models),
        ("garage", garage_check),
        ("hub", hub),
        ("panel", panel),
        ("capabilities", capabilities),
        ("enhancement", enhancement),
        ("exposure", exposure),
    ]
    try:
        return await run_checks(checks)
    finally:
        if own_http:
            await client.aclose()


def render_text(checks: Sequence[Check]) -> str:
    lines = []
    for c in checks:
        detail = f": {c['detail']}" if c["detail"] else ""
        lines.append(f"{c['status']} {c['id']}{detail}")
    return "\n".join(lines)


def render_json(checks: Sequence[Check]) -> str:
    return json.dumps({"product_version": versions.PRODUCT, "checks": list(checks)}, indent=1)


def exit_code(checks: Sequence[Check]) -> int:
    return 1 if any(c["status"] == "fail" for c in checks) else 0
