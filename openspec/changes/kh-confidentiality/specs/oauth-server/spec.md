## MODIFIED Requirements

### Requirement: Discovery metadata
The system SHALL serve authorization-server metadata at /.well-known/oauth-authorization-server and protected-resource metadata at /.well-known/oauth-protected-resource/mcp when OAuth is on, advertising the scopes kh:read and kh:write and the "none" client authentication method for token and revocation endpoints in the public zone and client_secret_post in the local zone.

#### Scenario: Metadata fetch
- **WHEN** a client requests the authorization-server metadata path
- **THEN** the response lists the authorize, token, register and revoke endpoints and token_endpoint_auth_methods_supported of none in the public zone

### Requirement: Redirect allowlist
The system SHALL, for dynamically registered clients, match redirect URIs against KH_OAUTH_REDIRECT_ALLOWLIST: an https entry matches only the identical URI without userinfo, query or fragment, and a loopback entry (http on localhost or 127.0.0.1) matches http URIs with that exact host on any port and path; anything unparsable, with userinfo, a fragment or whitespace is refused.

#### Scenario: Loopback any port
- **WHEN** the allowlist has a loopback entry and the URI is http on that host with an arbitrary port
- **THEN** it is allowed

#### Scenario: Lookalike host
- **WHEN** the URI has userinfo or a different host that merely starts with the loopback name
- **THEN** it is refused

### Requirement: Authorize request
The system SHALL, on /authorize, refuse a redirect URI outside the allowlist (for a registered client: other than its registered URI) and a resource parameter that is not the hub's MCP resource (invalid_target), default the scopes to the configured ones (kh:read only in the local zone), and redirect the browser to the upstream provider with PKCE (S256), a state and a nonce, keeping the pending request for 10 minutes.

#### Scenario: Wrong resource
- **WHEN** an authorize request names another resource
- **THEN** it is refused with invalid_target

#### Scenario: Upstream redirect
- **WHEN** a valid authorize request is made
- **THEN** the browser is sent to the upstream authorization endpoint asking for the openid and email scopes with code_challenge_method S256

## ADDED Requirements

### Requirement: Registered confidential clients
The system SHALL accept at the local instance only clients an administrator registered, authenticated at /token and /revoke by a secret of which only a SHA-256 hash is stored, with PKCE S256, the exact registered redirect URI and the resource check; a client and its tokens SHALL be valid only in the client's zone, and registered clients SHALL not be purged or counted against the client limit.

#### Scenario: Registered client signs in
- **WHEN** a registered client completes sign-in, code exchange and refresh with its secret
- **THEN** it receives tokens

#### Scenario: Wrong secret
- **WHEN** the secret is missing or wrong
- **THEN** the answer is 401 invalid_client

#### Scenario: Clients do not cross zones
- **WHEN** a dynamically registered client is used at the local instance, or a registered one at the public instance
- **THEN** it is unknown

#### Scenario: Token from the other zone
- **WHEN** a token issued by the public instance is presented to the local one
- **THEN** it is refused

#### Scenario: Registered client is not purged
- **WHEN** the daily purge runs
- **THEN** registered clients remain
