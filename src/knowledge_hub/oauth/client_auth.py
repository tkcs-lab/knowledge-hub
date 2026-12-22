"""Client authentication of the local instance's ``/token`` and ``/revoke`` (plan 128, 3.5).

A registered client holds a secret of 256 random bits; the database keeps only its SHA-256. The secret
is presented as ``client_secret`` in the form (``client_secret_post``) and compared in constant time.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.shared.auth import OAuthClientInformationFull
from starlette.requests import Request


class HashedSecretAuthenticator(ClientAuthenticator):
    """``provider`` answers ``get_client`` and ``client_secret_digest`` (hex SHA-256 or ``None``)."""

    def __init__(self, provider: Any) -> None:
        super().__init__(provider)

    async def authenticate_request(self, request: Request) -> OAuthClientInformationFull:
        form = await request.form()
        client_id = form.get("client_id")
        if not isinstance(client_id, str) or not client_id:
            raise AuthenticationError("Missing client_id")
        client = await self.provider.get_client(client_id)
        if client is None or client.token_endpoint_auth_method != "client_secret_post":
            raise AuthenticationError("Invalid client_id")
        presented = form.get("client_secret")
        if not isinstance(presented, str) or not presented:
            raise AuthenticationError("Client secret is required")
        digest = await self.provider.client_secret_digest(client_id)
        if not digest:
            raise AuthenticationError("Client has no secret")
        actual = hashlib.sha256(presented.encode()).hexdigest()
        if not hmac.compare_digest(actual.encode(), digest.lower().encode()):
            raise AuthenticationError("Invalid client_secret")
        return client
