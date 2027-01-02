"""``kh processing``: read the profiles and repeat one stage (plan 163, 3.6 and 3.7).

``profiles``, ``catalog``, ``show``, ``validate`` and ``effective`` read ``kh.yaml`` and ask the converter's
resolver (the same one the jobs and the panel use). ``rederive``, ``reassess`` and ``reindex`` queue
``process_revision`` jobs whose payload names the stage to start at (``start``: ``derive``, ``assess`` or
``index``); they never convert. They print the numbers per action first and touch no content: a line holds
counts and a digest, never a title, a path or a text, so the content of a local-only group is not printed.

``backfill`` (``--dry-run``, ``--apply``, ``--revert``) registers the stored native documents of renditions
made before the stages as ``legacy`` recognitions (``processing/backfill.py``); it converts, activates and
assesses nothing and prints numbers only.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg

from knowledge_hub.admin.cli import add_common
from knowledge_hub.config import KhConfig, load_config
from knowledge_hub.db.pool import make_indexer_pool
from knowledge_hub.deps import make_blob_store, make_stage_client
from knowledge_hub.processing import assessment as verdicts
from knowledge_hub.processing import backfill as registration
from knowledge_hub.processing.profiles import DEFAULT_PROFILE, PRESET_NAMES, profile_for
from knowledge_hub.processing.stage_client import StageRejected, StageUnavailable
from knowledge_hub.settings import Settings, load_settings
from knowledge_hub.tools.docs import parse_id

PROG = "processing"
REFERENCE = ("reference-kh16-native", "reference-kh16-granite")
AUTHORED_TYPES = frozenset({"text/plain", "text/markdown"})
UNSUPPORTED = frozenset({"unsupported_combination", "unsupported_content_type"})
DIGEST_VERSION = 1

# restart stage -> (name of the action, what it repeats)
ACTIONS = {
    "rederive": ("derive", "serializer, chunker and tokenizer, from the stored recognition"),
    "reassess": ("assess", "the quality version, from the stored text"),
    "reindex": ("index", "the embedding, from the stored chunks"),
}


class ProcessingError(Exception):
    """A refusal with an exit code; the message is printed as ``processing: <message>``."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


# --- validation ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    path: str
    code: str
    message: str
    severity: str = "error"  # error fails the command, warning is shown only

    def line(self) -> str:
        return f"{self.path}: {self.code}: {self.message}"

    def as_dict(self) -> dict[str, str]:
        return {"path": self.path, "code": self.code, "message": self.message, "severity": self.severity}


def _is_processed(content_type: str) -> bool:
    return content_type not in AUTHORED_TYPES


def profile_uses(config: KhConfig) -> dict[str, list[str]]:
    """Where each profile is named: ``processing.defaults.<type>``, ``policies.<name>.processing`` and
    ``policies.<name>.enhancement.profile``."""
    used: dict[str, list[str]] = {}
    for content_type, name in sorted(config.processing.defaults.items()):
        used.setdefault(name, []).append(f"processing.defaults.{content_type}")
    for policy_name, policy in sorted(config.policies.items()):
        if policy.processing:
            used.setdefault(policy.processing, []).append(f"policies.{policy_name}.processing")
        if policy.enhancement.profile:
            used.setdefault(policy.enhancement.profile, []).append(
                f"policies.{policy_name}.enhancement.profile"
            )
    return used


def _prefixed(profile: str, config: KhConfig, path: str) -> str:
    if profile in config.processing.profiles:
        return f"processing.profiles.{profile}" + (f".{path}" if path else "")
    return f"profile {profile}" + (f".{path}" if path else "")


@dataclass
class _Resolver:
    """The converter's resolver with a memory, so one (profile, type) is asked once."""

    stages: Any
    config: KhConfig
    seen: dict[tuple[str, str], Any] = field(default_factory=dict)

    async def get(self, profile: str, content_type: str) -> Any:
        key = (profile, content_type)
        if key not in self.seen:
            from knowledge_hub.processing import stages as staged

            request = staged.resolve_request(profile, content_type, self.config.processing)
            self.seen[key] = await self.stages.resolve(request)
        return self.seen[key]


async def validate(
    config: KhConfig, stages: Any, *, formats: list[str], describe_groups: frozenset[str] = frozenset()
) -> list[Finding]:
    """Every problem of the processing block and of the policies' processing keys.

    ``stages`` is the converter's stage client (its resolver decides option names, kinds, ceilings and
    availability); the rules of 3.6 and 3.8 that the hub owns are checked here. Errors make ``kh processing
    validate`` exit 1; warnings are printed and do not."""
    out: list[Finding] = []
    resolver = _Resolver(stages, config)
    used = profile_uses(config)
    seen: set[tuple[str, str, str]] = set()

    def add(finding: Finding) -> None:
        key = (finding.path, finding.code, finding.message)
        if key not in seen:
            seen.add(key)
            out.append(finding)

    # 1. the administrator's profiles against the resolver, for every content type the converter takes
    for name, body in sorted(config.processing.profiles.items()):
        declared = set((body.get("recognition") or {}).keys()) if isinstance(body, dict) else set()
        prefix = "processing.defaults."
        named_types = {p[len(prefix):] for p in used.get(name, []) if p.startswith(prefix)}
        for content_type in sorted(set(formats) | declared):
            answer = await resolver.get(name, content_type)
            for problem in answer.errors:
                if problem.code in UNSUPPORTED and content_type not in declared | named_types:
                    continue  # a format the profile was never meant for
                add(Finding(_prefixed(name, config, problem.path), problem.code, problem.message))
    # 2. a default or policy profile that sends pages, or that does not resolve
    for content_type, name in sorted(config.processing.defaults.items()):
        answer = await resolver.get(name, content_type)
        where = f"processing.defaults.{content_type}"
        if answer.ok and answer.sends_pages:
            add(Finding(where, "sends_pages_needs_enhancement",
                        f"profile {name} sends pages; it can only be the profile of an enhancement"))
        elif not answer.ok and name not in config.processing.profiles:
            for problem in answer.errors:
                add(Finding(where, problem.code, problem.message))
    for policy_name, policy in sorted(config.policies.items()):
        await _policy(config, policy_name, policy, resolver, describe_groups, add)
    return out


async def _policy(config: KhConfig, name: str, policy: Any, resolver: _Resolver,
                  describe_groups: frozenset[str], add: Any) -> None:
    where = f"policies.{name}"
    types = [t for t in policy.content_types if _is_processed(t)]
    enhancement = policy.enhancement
    for content_type in types:
        profile = profile_for(content_type, policy, config.processing)
        if policy.processing is not None:
            answer = await resolver.get(profile, content_type)
            if answer.ok and answer.sends_pages:
                add(Finding(f"{where}.processing", "sends_pages_needs_enhancement",
                            f"profile {profile} sends pages; use it as enhancement.profile"))
            elif not answer.ok and profile not in config.processing.profiles:
                for problem in answer.errors:
                    add(Finding(f"{where}.processing", problem.code, problem.message))
        group = config.groups.get(policy.group)
        local = bool(group and group.local_only)
        if profile != DEFAULT_PROFILE and policy.group in describe_groups and not local:
            add(Finding(where, "picture_descriptions_not_available",
                        f"group {policy.group} gets picture descriptions, which exist only with"
                        f" {DEFAULT_PROFILE}; the policy selects {profile} for {content_type}",
                        "warning"))
    if enhancement.mode != "off":
        held = enhancement.provisional != "allow"
        if enhancement.mode == "on_request" and held:
            add(Finding(f"{where}.enhancement", "on_request_holds",
                        "without provisional: allow a text waits until somebody asks for its enhancement",
                        "warning"))
        if held and policy.override_approvers is None:
            add(Finding(where, "no_way_back_to_native",
                        "with a required enhancement only an override can return to the native text, and no"
                        " override_approvers group is named", "warning"))
        if held and enhancement.profile:
            for content_type in types:
                answer = await resolver.get(enhancement.profile, content_type)
                if not answer.ok and any(p.code in UNSUPPORTED for p in answer.errors):
                    add(Finding(f"{where}.enhancement.profile", "enhancement_not_available",
                                f"profile {enhancement.profile} does not take {content_type}; its texts stay"
                                " held", "warning"))
    if policy.verification == "required" and AUTHORED_TYPES & set(policy.content_types):
        add(Finding(f"{where}.verification", "verification_not_for_authored_text",
                    "authored Markdown and plain text follow publish and on_update, not verification",
                    "warning"))


# --- the read commands --------------------------------------------------------------------------------


def _load(args: argparse.Namespace) -> tuple[Settings, KhConfig]:
    try:
        return load_settings(), load_config(args.config)
    except ValueError as exc:  # ConfigError and pydantic's ValidationError are ValueErrors
        raise ProcessingError(str(exc)) from exc


def _stage_client(settings: Settings) -> Any:
    client = make_stage_client(settings)
    if client is None:
        raise ProcessingError("processing is off: no converter is configured")
    return client


def _converter_error(exc: Exception) -> ProcessingError:
    code = getattr(exc, "code", None) or "unavailable"
    return ProcessingError(f"converter: {code}")


def _emit(args: argparse.Namespace, value: Any, lines: list[str]) -> None:
    if args.json:
        print(json.dumps(value, sort_keys=True))
    else:
        for line in lines:
            print(line)


def profile_rows(config: KhConfig) -> list[dict[str, Any]]:
    used = profile_uses(config)
    rows = []
    for name in (*PRESET_NAMES, *sorted(config.processing.profiles)):
        kind = "reference" if name in REFERENCE else "built-in" if name in PRESET_NAMES else "administrator"
        rows.append({"name": name, "kind": kind, "used_by": used.get(name, [])})
    return rows


def _profiles(args: argparse.Namespace) -> int:
    _, config = _load(args)
    rows = profile_rows(config)
    lines = []
    for row in rows:
        note = "  (reference, not a recommendation)" if row["kind"] == "reference" else ""
        uses = ", ".join(row["used_by"]) or "unused"
        lines.append(f"{row['name']}  {row['kind']}  {uses}{note}")
    _emit(args, {"profiles": rows}, lines)
    return 0


def show(config: KhConfig, name: str) -> dict[str, Any]:
    if name in config.processing.profiles:
        kind, body = "administrator", config.processing.profiles[name]
    elif name in PRESET_NAMES:
        kind, body = "reference" if name in REFERENCE else "built-in", None
    else:
        raise ProcessingError(f"unknown profile {name!r}", 1)
    return {"name": name, "kind": kind, "definition": body, "used_by": profile_uses(config).get(name, [])}


def _show(args: argparse.Namespace) -> int:
    _, config = _load(args)
    info = show(config, args.name)
    lines = [f"{info['name']}: {info['kind']}"]
    if info["kind"] == "reference":
        lines.append("reference, not a recommendation: it repeats an experiment and is no default anywhere")
    if info["definition"] is None:
        lines.append("the converter owns the definition; see `kh processing effective`")
    else:
        lines += json.dumps(info["definition"], indent=2, sort_keys=True).splitlines()
    lines.append("used by: " + (", ".join(info["used_by"]) or "nothing"))
    _emit(args, info, lines)
    return 0


async def _catalog(args: argparse.Namespace) -> int:
    settings, _ = _load(args)
    stages = _stage_client(settings)
    try:
        document = await stages.catalog()
        info = await stages.info()
    except (StageRejected, StageUnavailable) as exc:
        raise _converter_error(exc) from exc
    summary = {
        "catalog_hash": info.catalog_hash,
        "versions": document.get("versions", {}),
        "content_types": {
            mime: {p: bool(v.get("available")) for p, v in sorted((body.get("pipelines") or {}).items())}
            for mime, body in sorted((document.get("content_types") or {}).items())
        },
        "closed_fields": len(document.get("closed") or {}),
    }
    lines = [f"catalog {summary['catalog_hash']}"]
    for mime, pipelines in summary["content_types"].items():
        shown = (f"{p}{'' if ok else ' (not available)'}" for p, ok in pipelines.items())
        lines.append(f"{mime}: " + ", ".join(shown))
    lines.append(f"closed fields: {summary['closed_fields']}")
    _emit(args, {**summary, "catalog": document} if args.json else summary, lines)
    return 0


def effective_checks(content_type: str, effective: Any) -> dict[str, Any]:
    """The check set of the current quality version for what the profile resolved to (3.18): the checks that
    apply, and those that do not with the property of the format that they lack. The pipeline is read from
    the effective configuration as the assessment reads it."""
    pipeline = verdicts.pipeline_of(content_type, effective if isinstance(effective, dict) else None)
    return {
        "quality_version": verdicts.QUALITY_VERSION,
        "pipeline": pipeline,
        "applicable": list(verdicts.applicable_checks(content_type, pipeline)),
        "not_applicable": dict(verdicts.not_applicable_checks(content_type, pipeline)),
    }


async def _effective(args: argparse.Namespace) -> int:
    settings, config = _load(args)
    stages = _stage_client(settings)
    from knowledge_hub.processing import stages as staged

    try:
        answer = await stages.resolve(staged.resolve_request(args.name, args.type, config.processing))
    except (StageRejected, StageUnavailable) as exc:
        raise _converter_error(exc) from exc
    if not answer.ok:
        problems = [
            Finding(_prefixed(args.name, config, p.path), p.code, p.message).as_dict() for p in answer.errors
        ]
        texts = [f"{p['path']}: {p['code']}: {p['message']}" for p in problems]
        _emit(args, {"ok": False, "problems": problems}, texts)
        return 1
    checks = effective_checks(args.type, answer.effective)
    result = {
        "ok": True,
        "profile": args.name,
        "content_type": args.type,
        "sends_pages": answer.sends_pages,
        "recognition_fingerprint": staged._fingerprint("recognition", answer.recognition_input),
        "derived_fingerprint": staged._fingerprint("derived", answer.derived_input),
        "effective": answer.effective,
        "operational": answer.operational,
        "checks": checks,
    }
    lines = [
        f"{args.name} for {args.type}",
        f"recognition fingerprint {result['recognition_fingerprint']}",
        f"derived fingerprint {result['derived_fingerprint']}",
        "sends pages: " + ("yes" if answer.sends_pages else "no"),
        f"checks of quality version {checks['quality_version']} ({checks['pipeline']}):",
        "  applicable: " + ", ".join(checks["applicable"]),
        "  not applicable: "
        + (", ".join(f"{c} ({r})" for c, r in checks["not_applicable"].items()) or "none"),
        *json.dumps(answer.effective, indent=2, sort_keys=True).splitlines(),
    ]
    _emit(args, result, lines)
    return 0


async def _validate(args: argparse.Namespace) -> int:
    try:
        settings = load_settings()
    except ValueError as exc:
        raise ProcessingError(str(exc)) from exc
    source = args.file or args.config
    if source is None:
        raise ProcessingError("--config, a file or KH_CONFIG_FILE is required")
    try:
        config = load_config(source)
    except ValueError as exc:
        # a file the hub's own model refuses is a finding with its text, not a crash
        findings = [Finding("kh.yaml", "config_invalid", " ".join(str(exc).split()))]
        _emit(args, {"ok": False, "problems": [f.as_dict() for f in findings]}, [f.line() for f in findings])
        return 1
    stages = _stage_client(settings)
    try:
        info = await stages.info()
        found = await validate(
            config, stages, formats=list(info.formats), describe_groups=settings.converter_describe_groups_set
        )
    except (StageRejected, StageUnavailable) as exc:
        raise _converter_error(exc) from exc
    errors = [f for f in found if f.severity == "error"]
    _emit(args, {"ok": not errors, "problems": [f.as_dict() for f in found]}, [f.line() for f in found])
    return 1 if errors else 0


# --- repeating one stage ------------------------------------------------------------------------------

_SELECT = """
SELECT d.id, d.policy, r.id, r.content_type,
       EXISTS (SELECT 1 FROM kh.recognitions x
                WHERE x.document_id = d.id AND x.sha256 = r.sha256 AND x.state = 'succeeded'),
       EXISTS (SELECT 1 FROM kh.renditions n
                WHERE n.document_id = d.id AND n.sha256 = r.sha256 AND n.state IN ('passed', 'degraded')),
       EXISTS (SELECT 1 FROM kh.renditions a
                WHERE a.id = d.active_rendition AND a.state IN ('passed', 'degraded')),
       EXISTS (SELECT 1 FROM kh.index_jobs j
                WHERE j.kind = 'process_revision' AND j.state = 'queued'
                  AND j.payload ->> 'revision_id' = r.id::text AND j.payload ->> 'start' = %(start)s)
  FROM kh.documents d JOIN kh.document_revisions r ON r.id = d.published_revision
 WHERE d.state = 'published' AND kh.is_processed_type(r.content_type)
   AND (%(doc)s::uuid IS NULL OR d.id = %(doc)s::uuid)
   AND (%(group)s::text IS NULL OR d.audience = %(group)s::text)
 ORDER BY d.id
"""


@dataclass
class Plan:
    action: str
    start: str
    selected: int = 0
    revisions: list[tuple[str, str]] = field(default_factory=list)  # (document id, revision id)
    skipped: dict[str, int] = field(default_factory=dict)

    @property
    def digest(self) -> str:
        items = sorted(d for d, _ in self.revisions)
        body = {"version": DIGEST_VERSION, "operation": self.action, "items": items}
        text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(text.encode()).hexdigest()

    def numbers(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "start": self.start,
            "selected": self.selected,
            "to_queue": len(self.revisions),
            "skipped": dict(sorted(self.skipped.items())),
        }


def plan_rows(action: str, rows: list[tuple[Any, ...]], config: KhConfig, limit: int | None) -> Plan:
    """Decide per document what the action does. A row is ``(document, policy, revision, content type,
    has recognition, has text, has active text, job waiting)``."""
    start = ACTIONS[action][0]
    plan = Plan(action, start)
    for doc, policy, revision, content_type, recognition, text, active, waiting in rows:
        plan.selected += 1
        reason = None
        profile = profile_for(content_type, config.policies.get(policy), config.processing)
        if action != "reindex" and profile == DEFAULT_PROFILE:
            reason = "legacy_v1"
        elif action == "rederive" and not recognition:
            reason = "no_recognition"
        elif action == "reassess" and not text:
            reason = "no_text"
        elif action == "reindex" and not active:
            reason = "no_active_text"
        elif waiting:
            reason = "already_queued"
        elif limit is not None and len(plan.revisions) >= limit:
            reason = "over_limit"
        if reason is not None:
            plan.skipped[reason] = plan.skipped.get(reason, 0) + 1
        else:
            plan.revisions.append((str(doc), str(revision)))
    return plan


def _selection(args: argparse.Namespace) -> tuple[uuid.UUID | None, str | None]:
    if sum([args.all, args.document is not None, args.group is not None]) != 1:
        raise ProcessingError("give exactly one of --all, --document or --group")
    if args.limit is not None and args.limit < 1:
        raise ProcessingError("--limit must be at least 1")
    if args.document is not None:
        parsed = parse_id(args.document)
        if parsed is None or parsed[0] != "doc":
            raise ProcessingError("--document needs doc:<uuid>")
        return parsed[1], None
    return None, args.group


async def repeat(settings: Settings, config: KhConfig, action: str, *, doc: uuid.UUID | None,
                 group: str | None, limit: int | None, dry_run: bool, confirm: str | None,
                 needs_confirm: bool) -> tuple[Plan, int]:
    """Plan (and, unless ``dry_run``, queue) one action. Returns the plan and the number queued.

    With ``needs_confirm`` (``--all``) the queueing needs the digest of the dry run and is refused when the
    selection changed since."""
    start = ACTIONS[action][0]
    params = {"doc": None if doc is None else str(doc), "group": group, "start": start}
    async with await psycopg.AsyncConnection.connect(settings.dsn("indexer")) as conn, conn.transaction():
        if group is not None:
            cur = await conn.execute("SELECT 1 FROM kh.groups WHERE name = %s", (group,))
            if await cur.fetchone() is None:
                raise ProcessingError(f"unknown group {group}", 1)
        cur = await conn.execute(_SELECT, params)
        plan = plan_rows(action, await cur.fetchall(), config, limit)
        if dry_run:
            return plan, 0
        if needs_confirm and not hmac.compare_digest(plan.digest, confirm or ""):
            raise ProcessingError(
                "the selection changed since the dry run, or --confirm is wrong; run --dry-run again"
            )
        for _doc, revision in plan.revisions:
            payload = json.dumps({"revision_id": revision, "start": start})
            await conn.execute(
                "INSERT INTO kh.index_jobs (kind, payload) VALUES ('process_revision', %s::jsonb)", (payload,)
            )
        return plan, len(plan.revisions)


def _repeat(action: str):
    async def run(args: argparse.Namespace) -> int:
        settings, config = _load(args)
        doc, group = _selection(args)
        if args.all and not args.dry_run and args.confirm is None:
            raise ProcessingError("--all needs --dry-run first, then --confirm with the digest it printed")
        try:
            plan, queued = await repeat(settings, config, action, doc=doc, group=group, limit=args.limit,
                                        dry_run=args.dry_run, confirm=args.confirm, needs_confirm=args.all)
        except (psycopg.Error, OSError) as exc:
            raise ProcessingError(" ".join(str(exc).split())) from exc
        numbers = plan.numbers()
        if args.dry_run and args.all:
            numbers["digest"] = plan.digest
        numbers["would_queue" if args.dry_run else "queued"] = len(plan.revisions) if args.dry_run else queued
        skipped = ", ".join(f"{k} {v}" for k, v in numbers["skipped"].items())
        lines = [
            f"{action}: {ACTIONS[action][1]}; nothing is converted",
            f"selected {numbers['selected']}, to queue {numbers['to_queue']}"
            + (f", skipped {sum(numbers['skipped'].values())} ({skipped})" if skipped else ""),
        ]
        if "digest" in numbers:
            lines.append(f"digest {numbers['digest']}")
        lines.append(f"queued {queued}" if not args.dry_run else f"would queue {len(plan.revisions)}")
        _emit(args, numbers, lines)
        return 0

    return run


# --- backfill -----------------------------------------------------------------------------------------


def _skipped(numbers: dict[str, Any]) -> str:
    skipped = numbers["skipped"]
    if not skipped:
        return ""
    return f", skipped {sum(skipped.values())} ({', '.join(f'{k} {v}' for k, v in skipped.items())})"


async def _backfill(args: argparse.Namespace) -> int:
    if args.limit is not None and args.limit < 1:
        raise ProcessingError("--limit must be at least 1")
    if args.limit is not None and not args.apply:
        raise ProcessingError("--limit goes with --apply")
    settings, _config = _load(args)
    blobs = None
    if args.apply:
        blobs = make_blob_store(settings)
        if blobs is None:
            raise ProcessingError("no blob store configured")
    pool = make_indexer_pool(settings)
    try:
        await pool.open(wait=True)
        before = await registration.plan(pool)
        lines = [
            "backfill: registers the stored native documents of earlier conversions as legacy recognitions;"
            " nothing is converted, activated or assessed",
        ]
        numbers: dict[str, Any] = {"plan": before.numbers()}
        if not args.revert:
            shown = before.numbers()
            lines.append(
                f"old results {shown['old_results']}, to register {shown['to_register']}, "
                f"registered {shown['registered']}{_skipped(shown)}"
            )
        if args.dry_run:
            numbers["would_register"] = before.to_register
            lines.append(f"would register {before.to_register}")
        elif args.apply:
            done = await registration.apply(pool, blobs, limit=args.limit)
            numbers["result"] = done.numbers()
            unreadable = done.skipped.get("unreadable", 0)
            tail = f", unreadable {unreadable}" if unreadable else ""
            lines.append(f"registered {done.registered}{tail}")
        else:
            back = await registration.revert(pool)
            numbers["result"] = back.numbers()
            lines.append(f"removed {back.removed}" + (f", kept {back.kept} (in use)" if back.kept else ""))
    except (psycopg.Error, OSError, RuntimeError) as exc:
        raise ProcessingError(" ".join(str(exc).split())) from exc
    finally:
        await pool.close()
    _emit(args, numbers, lines)
    return 0


# --- registration -------------------------------------------------------------------------------------


def _main(handler: Any):
    def call(args: argparse.Namespace) -> int:
        try:
            result = handler(args)
            return int(asyncio.run(result) if asyncio.iscoroutine(result) else result)
        except ProcessingError as exc:
            print(f"{PROG}: {exc}")
            return exc.code

    return call


def register(sub: Any) -> None:
    top = sub.add_parser(PROG, help="profiles of document processing, and repeating one stage")
    inner = top.add_subparsers(dest="processing_command", required=True)

    def leaf(name: str, handler: Any, help_text: str) -> argparse.ArgumentParser:
        parser = inner.add_parser(name, help=help_text)
        add_common(parser, mutating=False)
        parser.set_defaults(func=_main(handler))
        return parser

    leaf("profiles", _profiles, "list the built-in and the administrator's profiles")
    leaf("catalog", _catalog, "the converter's catalogue of options")
    leaf("show", _show, "one profile as written").add_argument("name")
    effective = leaf("effective", _effective, "the resolved configuration of a profile for a content type")
    effective.add_argument("name")
    effective.add_argument("--type", required=True, help="content type, e.g. application/pdf")
    validate_parser = leaf("validate", _validate, "check a kh.yaml against the converter; exit 1 on errors")
    validate_parser.add_argument("file", nargs="?", default=None, help="kh.yaml (default: --config)")
    for action, (_, what) in ACTIONS.items():
        parser = leaf(action, _repeat(action), f"queue {what}")
        parser.add_argument("--all", action="store_true", help="every published converted document")
        parser.add_argument("--document", help="one document, doc:<uuid>")
        parser.add_argument("--group", help="the documents of one group")
        parser.add_argument("--dry-run", action="store_true", help="print the numbers, queue nothing")
        parser.add_argument("--limit", type=int, default=None, help="queue at most N documents")
        parser.add_argument("--confirm", metavar="DIGEST", help="the digest of the dry run; --all needs it")
    backfill = leaf("backfill", _backfill, "register stored native documents of old results as recognitions")
    mode = backfill.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="print the numbers, change nothing")
    mode.add_argument("--apply", action="store_true", help="register, in batches; repeat to continue")
    mode.add_argument("--revert", action="store_true", help="remove the rows this command wrote")
    backfill.add_argument("--limit", type=int, default=None, help="with --apply: register about N, then stop")
