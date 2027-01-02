"""May full pages of this document leave the enhancement converter (plan 163, 3.10 and 3.8)?

``route_allowed(document, settings)`` answers with a ``Decision`` whose code is ``ok`` or the first condition
that is not met. It fails closed: anything unknown, missing, expired or mismatched is a refusal, and a refusal
sends nothing. The checks, in order:

1. ``local_instance``: the local instance never enhances (its process has no enhancement route).
2. ``enhancement_disabled``: no enhancement converter is configured, the route file
   (``KH_ENHANCEMENT_ROUTE_FILE``) is missing or wrong, or the document's policy does not ask for an
   enhancement in ``kh.yaml`` *and* in the database (both must ask).
3. ``upstream_unprotected`` (every group): the route file has no key; the endpoint is not ``https`` with a
   pinned authority, nor ``http`` to ``host.docker.internal``, ``127.0.0.1`` or ``::1`` with ``same_host``;
   with a router, no second hop is named or it is not ``https``.
4. For a local-only document (marked in ``kh.yaml`` **or** in the database, the stricter wins):
   ``route_not_confidential`` when the route is not confidential, the endpoint is not listed by exact address
   in ``confidential_endpoints``, or a router has no ``router_local_only`` attestation; ``group_not_enabled``
   when the group is not in ``converter.enhancement.groups``.
5. ``upstream_unprotected``: the readiness answer reports a failed security condition of the route now
   (``route_failed``: a second hop that fails its check, a changed or forbidden address, an unverified
   certificate, or an answer that is not understood). An earlier passed probe never outweighs it.
6. ``probe_invalid``: no stored probe, a probe that did not pass, whose route hash differs from the hash of
   the loaded route file, that is older than 30 days (or dated in the future), or whose configuration hash
   differs from the one ``/v2/ready`` reports now.
   ``runtime_unavailable``: the stored probe is valid but no configuration hash is known now, because the
   readiness answer did not come or came without one while reporting only that the runtime is away.
7. ``upstream_unprotected`` (with a router): the stored probe holds no passed check of the second hop for the
   very address the route file names.

Four things are kept apart (fix-6, IR03): **operational availability** (``ready``: the runtime answers now;
it decides when a run is claimed and whether a failed page waits, never an authorization), a **valid
protected route** (the route file, the stored probe and no failed security condition now), the
**configuration identity** (the gate's configuration hash, which the gate computes before it contacts the
runtime, so a busy or offline runtime still reports it) and the **document authorization** (zone, group,
policy; steps 1 to 4). ``classify`` turns one readiness answer into the first three.

The stored probe (``kh.enhancement_control.probe``, written by ``kh.enhancement_probe_put``) has the shape
``{"passed": true, "code": "ok", "configuration_hash": <hex>, "route_hash": <hex>, "checked_at": <ISO time>,
"upstream": {"passed": true, "code": "ok", "endpoint": <the route file's upstream>}}``; ``upstream`` only
with a router.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from knowledge_hub.docvlm_gate.settings import SAME_HOST_NAMES
from knowledge_hub.processing.config import RouteConditions, RouteError
from knowledge_hub.processing.stage_client import StageBusy, StageUnavailable

log = logging.getLogger(__name__)

OK = "ok"
ENHANCEMENT_DISABLED = "enhancement_disabled"
ROUTE_NOT_CONFIDENTIAL = "route_not_confidential"
GROUP_NOT_ENABLED = "group_not_enabled"
PROBE_INVALID = "probe_invalid"
UPSTREAM_UNPROTECTED = "upstream_unprotected"
LOCAL_INSTANCE = "local_instance"
RUNTIME_UNAVAILABLE = "runtime_unavailable"
CODES = (
    OK, ENHANCEMENT_DISABLED, ROUTE_NOT_CONFIDENTIAL, GROUP_NOT_ENABLED, PROBE_INVALID, UPSTREAM_UNPROTECTED,
    LOCAL_INSTANCE, RUNTIME_UNAVAILABLE,
)

# Readiness reasons (the gate's, relayed by the converter) that say only that the runtime does not answer
# now: the route is not reported broken. Every other reason of a not-ready answer, known or not, is a failed
# security condition of the route (fail closed): ``upstream_<code>`` of the second hop but ``unreachable``,
# ``tls``, ``forbidden_destination``, ``address_changed``, ``address_ambiguous``, ``model_mismatch``,
# ``gate_token``, ``gate_status``, ``gate_answer`` and anything new.
AVAILABILITY_REASONS = frozenset({
    "unreachable", "timeout", "upstream_status", "model_missing", "bad_response", "cut",
    "upstream_unreachable", "gate_unreachable",
})

PROBE_MAX_AGE = dt.timedelta(days=30)
# a probe dated later than this is no valid probe (clock skew between the host of khctl and the hub)
PROBE_FUTURE_SKEW = dt.timedelta(minutes=5)
ASKING_MODES = frozenset({"on_request", "automatic"})


@dataclass(frozen=True)
class Decision:
    code: str

    @property
    def ok(self) -> bool:
        return self.code == OK


@dataclass(frozen=True)
class RouteDocument:
    """What the decision reads of one document: its group, both zone marks and both policy modes."""

    audience: str
    local_only_config: bool  # ``groups.<g>.local_only`` in kh.yaml
    local_only_database: bool  # ``kh.groups.local_only``
    mode_config: str | None  # ``policies.<p>.enhancement.mode`` in kh.yaml; None: no such policy
    mode_database: str | None  # ``kh.policies.enhancement``; None: no such row

    @property
    def local_only(self) -> bool:
        return self.local_only_config or self.local_only_database


@dataclass(frozen=True)
class RouteSettings:
    """What the decision reads of the deployment and of this moment."""

    trust_zone: str
    enhancement_configured: bool  # an enhancement converter (address and token) is configured
    route: RouteConditions | None  # None: the route file is missing or wrong
    probe: Mapping[str, Any] | None  # the stored probe result; None: none stored
    current_hash: str | None  # what the enhancement converter's /v2/ready reports now
    now: dt.datetime
    route_failed: bool = False  # /v2/ready reports a failed security condition of the route now
    available: bool = False  # /v2/ready said ready (with or without a hash); False: away or no answer


@dataclass(frozen=True)
class RouteNow:
    """One readiness answer, taken apart (see the module's text)."""

    available: bool  # the runtime answers now
    route_failed: bool  # a security condition failed now, or the answer is not understood
    configuration_hash: str | None  # the identity; never taken from an answer whose route failed


UNANSWERED = RouteNow(available=False, route_failed=False, configuration_hash=None)


def classify(ready: Any) -> RouteNow:
    """Take a ``ReadyV2`` (``ready``, ``reason``, ``configuration_hash``) apart. ``ready: true`` is available
    with its hash; a reason of ``AVAILABILITY_REASONS`` is away, with the hash if one came; anything else is a
    failed route without a hash."""
    digest = getattr(ready, "configuration_hash", None)
    digest = digest if isinstance(digest, str) and digest else None
    if getattr(ready, "ready", None) is True:
        return RouteNow(available=True, route_failed=False, configuration_hash=digest)
    if getattr(ready, "reason", None) in AVAILABILITY_REASONS:
        return RouteNow(available=False, route_failed=False, configuration_hash=digest)
    return RouteNow(available=False, route_failed=True, configuration_hash=None)


def _endpoint_protected(route: RouteConditions) -> bool:
    try:
        parts = urlsplit(route.endpoint)
    except ValueError:
        return False
    host = parts.hostname or ""
    if not host:
        return False
    if parts.scheme == "https":
        return route.tls_pinned_ca
    if parts.scheme == "http":
        return route.same_host and host in SAME_HOST_NAMES
    return False


def _https(url: str | None) -> bool:
    if not url:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and bool(parts.hostname)


def _probe_time(value: Any) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        when = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    if when.tzinfo is None:
        return None  # a time without a zone cannot be compared safely
    return when


def _probe_valid(probe: Mapping[str, Any] | None, route: RouteConditions, now: dt.datetime) -> bool:
    """The stored probe on its own: passed, for this route file, not too old; its hash is compared apart."""
    if not isinstance(probe, Mapping) or probe.get("passed") is not True or probe.get("code") != OK:
        return False
    stored = probe.get("configuration_hash")
    if not isinstance(stored, str) or not stored:
        return False
    if probe.get("route_hash") != route.route_hash:
        return False
    checked = _probe_time(probe.get("checked_at"))
    if checked is None:
        return False
    return now - PROBE_MAX_AGE <= checked <= now + PROBE_FUTURE_SKEW


def _second_hop_checked(probe: Mapping[str, Any] | None, route: RouteConditions) -> bool:
    upstream = probe.get("upstream") if isinstance(probe, Mapping) else None
    return (
        isinstance(upstream, Mapping)
        and upstream.get("passed") is True
        and upstream.get("code") == OK
        and route.upstream is not None
        and upstream.get("endpoint") == route.upstream
    )


def route_allowed(document: RouteDocument, settings: RouteSettings, *, check_probe: bool = True) -> Decision:
    """The decision of 3.10 for one document. ``check_probe=False`` stops before the probe (steps 5 and 6),
    so a caller can refuse without asking the converter anything."""
    if settings.trust_zone != "public":
        return Decision(LOCAL_INSTANCE)
    route = settings.route
    if (
        not settings.enhancement_configured
        or route is None
        or document.mode_config not in ASKING_MODES
        or document.mode_database not in ASKING_MODES
    ):
        return Decision(ENHANCEMENT_DISABLED)
    routed = route.router != "none"
    if not route.key or not _endpoint_protected(route) or (routed and not _https(route.upstream)):
        return Decision(UPSTREAM_UNPROTECTED)
    if document.local_only:
        if (
            not route.confidential
            or route.endpoint not in route.confidential_endpoints
            or (routed and not route.router_local_only)
        ):
            return Decision(ROUTE_NOT_CONFIDENTIAL)
        if document.audience not in route.groups:
            return Decision(GROUP_NOT_ENABLED)
    if not check_probe:
        return Decision(OK)
    if settings.route_failed:
        return Decision(UPSTREAM_UNPROTECTED)
    probe = settings.probe
    if not _probe_valid(probe, route, settings.now):
        return Decision(PROBE_INVALID)
    if settings.current_hash is None:
        # only a runtime that is away (or an answer that did not come) waits; a converter that answers
        # ready without an identity (no gate route, no hash) has no valid probe
        return Decision(PROBE_INVALID if settings.available else RUNTIME_UNAVAILABLE)
    if probe["configuration_hash"] != settings.current_hash:  # type: ignore[index]
        return Decision(PROBE_INVALID)
    if routed and not _second_hop_checked(settings.probe, route):
        return Decision(UPSTREAM_UNPROTECTED)
    return Decision(OK)


# --- wiring: what the worker passes on, and the decision from the database --------------------------------


def load_route(path: Path | str | None) -> RouteConditions | None:
    """The route file, or None when it is missing or wrong (every condition then counts as unmet)."""
    if path is None or str(path) == "":
        return None
    try:
        return RouteConditions.load(path)
    except RouteError as exc:
        log.warning("enhancement route refused: %s", exc)
        return None


@dataclass(frozen=True)
class RouteContext:
    """The enhancement converter's client and the route conditions, as the worker passes them on."""

    client: Any = None  # a StageClient of the enhancement converter; None: not configured
    route: RouteConditions | None = None
    trust_zone: str = "public"
    max_queued: int = 10000


_DOCUMENT = """
SELECT d.audience, d.policy, coalesce(g.local_only, false), p.enhancement
  FROM kh.documents d
  LEFT JOIN kh.groups g ON g.name = d.audience
  LEFT JOIN kh.policies p ON p.name = d.policy
 WHERE d.id = %s
"""


async def current_route(client: Any) -> RouteNow:
    """Ask ``/v2/ready`` once and ``classify`` the answer. No answer (a connection error, a timeout, a 5xx:
    ``StageUnavailable``) is ``UNANSWERED``: no hash, nothing reported broken. Any other failure (a refusal, a
    wrong answer) is not understood and counts as a failed route."""
    try:
        ready = await client.ready()
    except StageUnavailable as exc:
        if exc.code == "unauthorized":  # the hub's own token is missing: a configuration error, not away
            log.warning("enhancement converter readiness refused: unauthorized")
            return RouteNow(available=False, route_failed=True, configuration_hash=None)
        log.warning("enhancement converter readiness unknown: %s", exc)
        return UNANSWERED
    except StageBusy:
        log.warning("enhancement converter readiness unknown: busy")
        return UNANSWERED
    except Exception as exc:
        log.warning("enhancement converter readiness refused: %s", type(exc).__name__)
        return RouteNow(available=False, route_failed=True, configuration_hash=None)
    return classify(ready)


async def decide(
    pool: Any,
    context: RouteContext,
    document_id: str,
    *,
    local_groups: frozenset[str] = frozenset(),
    policies: Mapping[str, Any] | None = None,
    now: dt.datetime | None = None,
    adjust: Callable[[RouteNow], RouteNow] | None = None,
) -> Decision:
    """Read the document and the stored probe, and decide. ``/v2/ready`` is asked only when every condition
    before the probe holds, so a refused route makes no request at all. A database error propagates: the
    caller sends nothing. ``adjust`` lets a run in flight keep the identity it confirmed when one readiness
    answer is missed (``EnhancementLane``); it never turns a failed route into a valid one."""
    async with pool.connection() as conn:
        cur = await conn.execute(_DOCUMENT, (document_id,))
        row = await cur.fetchone()
        cur = await conn.execute("SELECT probe FROM kh.enhancement_control")
        control = await cur.fetchone()
    if row is None:
        return Decision(ENHANCEMENT_DISABLED)
    audience, policy, local_db, mode_db = row
    policy_config = (policies or {}).get(policy)
    enhancement = getattr(policy_config, "enhancement", None)
    document = RouteDocument(
        audience=audience,
        local_only_config=audience in local_groups,
        local_only_database=bool(local_db),
        mode_config=getattr(enhancement, "mode", None),
        mode_database=mode_db,
    )
    settings = RouteSettings(
        trust_zone=context.trust_zone,
        enhancement_configured=context.client is not None,
        route=context.route,
        probe=control[0] if control is not None else None,
        current_hash=None,
        now=now or dt.datetime.now(dt.UTC),
    )
    first = route_allowed(document, settings, check_probe=False)
    if not first.ok:
        return first
    current = await current_route(context.client)
    if adjust is not None and not current.route_failed:
        current = adjust(current)
    return route_allowed(
        document,
        replace(settings, current_hash=None if current.route_failed else current.configuration_hash,
                route_failed=current.route_failed, available=current.available),
    )
