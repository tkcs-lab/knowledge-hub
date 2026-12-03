"""The signed-in person for the user routes: groups held, approver groups, a Caller (plan 107, 3.2)."""

from __future__ import annotations

from dataclasses import dataclass

from starlette.requests import Request
from starlette.responses import JSONResponse

from knowledge_hub.auth.claims import Caller
from knowledge_hub.config import ConfigError, KhConfig
from knowledge_hub.directory.model import Membership
from knowledge_hub.panel.context import PanelContext
from knowledge_hub.panel.gate import Person
from knowledge_hub.panel.membership import approver_groups, groups_of


@dataclass(frozen=True)
class PersonView:
    person: Person
    config: KhConfig
    membership: Membership
    held: frozenset[str]
    approver_groups: frozenset[str]
    caller: Caller


async def load_person_view(request: Request, ctx: PanelContext) -> PersonView | JSONResponse:
    person: Person = request.state.person
    try:
        config = ctx.load_config()
    except ConfigError as exc:
        return JSONResponse({"error": "config_invalid", "detail": str(exc)}, status_code=503)
    membership = await ctx.membership.view(config)
    held = groups_of(membership, config, person.email)
    caller = Caller(
        sub=f"u:{person.email}",
        principal_type="claude_client",
        email=person.email,
        audiences=held,
        token_id=None,
    )
    return PersonView(
        person=person,
        config=config,
        membership=membership,
        held=held,
        approver_groups=approver_groups(membership, config, person.email),
        caller=caller,
    )
