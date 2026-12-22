"""Who the browser session belongs to, resolved on every request (plan 115, 3.6)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from starlette.requests import Request

from knowledge_hub.config import ConfigError, KhConfig, load_config

if TYPE_CHECKING:
    from knowledge_hub.directory.model import Membership
    from knowledge_hub.web.session import WebContext

SESSION_COOKIE = "__Host-kh_session"
SESSION_PURPOSE = "web-session"
FUTURE_IAT_SECONDS = 60


@dataclass(frozen=True)
class WebUser:
    email: str
    groups: frozenset[str]
    approver_groups: frozenset[str]
    admin: bool
    iat: int
    zone: str = "public"
    withheld: frozenset[str] = frozenset()

    @property
    def sub(self) -> str:
        return f"u:{self.email}"


def approver_groups(
    membership: Membership, config: KhConfig, email: str, zone: str = "public"
) -> frozenset[str]:
    """The groups served in ``zone`` whose effective approvers include a login of ``email``."""
    low = email.lower()
    logins = {login.casefold() for login, e in membership.people.items() if e.lower() == low}
    if not logins:
        return frozenset()
    return frozenset(
        group
        for group, approvers in membership.approvers.items()
        if config.is_served(group, zone) and logins & {a.casefold() for a in approvers}
    )


def fresh_config(web: Any) -> KhConfig:
    """``kh.yaml`` loaded now (the panel's rule for admins); the running config if it cannot be read."""
    path = getattr(web.settings, "config_file", None)
    if path is None:
        return web.config
    try:
        return load_config(path)
    except ConfigError:
        return web.config


def _membership(web: WebContext) -> Membership:
    if web.membership is not None:
        return web.membership.current()
    from knowledge_hub.directory.model import Membership

    return Membership.from_config(web.config)


def is_admin(web: WebContext, email: str) -> bool:
    return email.lower() in fresh_config(web).admins


def user_for(web: WebContext, email: str, iat: int) -> WebUser | None:
    """The person's rights now; None when they hold no group and are not an admin."""
    membership = _membership(web)
    zone = web.settings.trust_zone
    held = membership.audiences_for_email(email, web.config.is_active)
    groups, withheld = web.config.split_served(held, zone)
    admin = is_admin(web, email)
    if not groups and not admin:
        return None
    approvers = approver_groups(membership, web.config, email, zone)
    return WebUser(email, groups, approvers, admin, iat, zone, withheld)


async def resolve_user(request: Request, web: WebContext) -> WebUser | None:
    """The signed-in person with freshly resolved rights, or None (signed out)."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    now = web.now()
    data = web.signer.verify(SESSION_PURPOSE, token, now)
    if data is None:
        return None
    email, iat = data.get("email"), data.get("iat")
    if not isinstance(email, str) or not email or isinstance(iat, bool) or not isinstance(iat, int):
        return None
    if iat > now + FUTURE_IAT_SECONDS:
        return None
    return user_for(web, email.lower(), iat)
