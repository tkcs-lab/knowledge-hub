# oauth-server Specification

## Purpose
The hub acts as an OAuth authorization server so Claude connectors can reach /mcp on behalf of a signed-in person. It delegates sign-in to an upstream OpenID Connect provider, checks the identity against group membership, asks the person for consent, and issues short-lived access tokens with rotating refresh tokens. A public-host guard keeps everything else off the public name.

## Requirements

### Requirement: Discovery metadata
The system SHALL serve authorization-server metadata at /.well-known/oauth-authorization-server and protected-resource metadata at /.well-known/oauth-protected-resource/mcp when OAuth is on, advertising the scopes kh:read and kh:write and the "none" client authentication method for token and revocation endpoints in the public zone and client_secret_post in the local zone.

#### Scenario: Metadata fetch
- **WHEN** a client requests the authorization-server metadata path
- **THEN** the response lists the authorize, token, register and revoke endpoints and token_endpoint_auth_methods_supported of none in the public zone

### Requirement: Dynamic client registration
The system SHALL accept registration at /register only when KH_OAUTH_DCR is enabled, only with at least one redirect URI that passes the allowlist, authentication method none, grant types exactly authorization_code and refresh_token, and while fewer than the configured maximum of clients exist.

#### Scenario: Disallowed redirect
- **WHEN** a registration names a redirect URI outside the allowlist
- **THEN** it is refused with invalid_redirect_uri

#### Scenario: Too many clients
- **WHEN** the number of registered clients is at the configured maximum
- **THEN** registration is refused with "too many registered clients"

#### Scenario: Registration off
- **WHEN** KH_OAUTH_DCR is false
- **THEN** no /register route exists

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

### Requirement: Upstream ID-token verification
The system SHALL accept a sign-in only when the upstream ID token is signed with RS256 or ES256 by a key in the issuer's published key set, matches issuer, audience, nonce and authorized party, has exp, iat and sub, and carries a verified, ASCII e-mail whose domain is in KH_OIDC_ALLOWED_DOMAINS (and whose hosted-domain claim is in KH_OIDC_HOSTED_DOMAINS when those are set).

#### Scenario: Nonce mismatch
- **WHEN** the ID token's nonce differs from the one stored for the request
- **THEN** the sign-in is refused and the client is redirected with access_denied

#### Scenario: Unverified e-mail
- **WHEN** email_verified is not true
- **THEN** the sign-in is refused

#### Scenario: Domain not allowed
- **WHEN** the e-mail domain is not in the allowed list
- **THEN** the sign-in is refused

### Requirement: Upstream endpoint safety
The system SHALL fetch discovery and key-set documents only over https (http only when explicitly allowed for development), only from the issuer's host (plus Google's own hosts for a Google issuer), without following redirects, with a 10 second timeout and a 1 MiB response cap, and SHALL refuse a discovery document whose issuer differs from the configured one.

#### Scenario: Foreign endpoint host
- **WHEN** the discovery document names a token endpoint on another host
- **THEN** discovery fails and no sign-in proceeds

### Requirement: Callback and group check
The system SHALL handle /oauth/callback by consuming the single-use state, and redirect to the client with access_denied when the upstream returned an error or no code, the code exchange or token check fails, the redirect URI is no longer allowed (400 invalid request instead), or the person's e-mail belongs to no active group.

#### Scenario: Unknown state
- **WHEN** the callback has a missing or unknown state
- **THEN** the response is 400 "invalid request"

#### Scenario: No group
- **WHEN** the verified e-mail belongs to no active group
- **THEN** the client is redirected with access_denied

### Requirement: Consent page
The system SHALL show a consent page for first-time person and client pairs, carrying a CSRF value, HTML-escaping every shown value, and sending headers that forbid framing, caching and referrers; a person who already consented to the client skips the page.

#### Scenario: Consent allow
- **WHEN** the person posts decision allow with the matching CSRF value and the ticket cookie
- **THEN** consent is recorded and the browser is redirected to the client with a one-time code

#### Scenario: Deny or bad CSRF
- **WHEN** the decision is deny, or the CSRF value does not match, or the ticket was used
- **THEN** deny redirects with access_denied; the other cases answer 400 "invalid request" and clear the cookie

#### Scenario: Large post
- **WHEN** the consent post body exceeds 16 KiB
- **THEN** the response is 413

### Requirement: Authorization codes and token issue
The system SHALL issue authorization codes valid for 60 seconds and usable once, bound to the client, and on exchange return an opaque kha_ access token (default 3600 seconds) and a khr_ refresh token, storing only their hashes.

#### Scenario: Code reuse
- **WHEN** an authorization code is presented a second time
- **THEN** it is not accepted

#### Scenario: Other client
- **WHEN** a code is presented by a client it was not issued to
- **THEN** it is not accepted

### Requirement: Refresh rotation and token families
The system SHALL rotate the refresh token on each use within a family, tolerate a 10 second grace repeat, revoke the whole family when an already-used refresh token is presented outside the grace period, and revoke the family when the person has no active group or the family is older than the refresh lifetime (default 30 days).

#### Scenario: Replay
- **WHEN** a used refresh token is replayed after the grace period
- **THEN** the exchange fails with invalid_grant and the family's tokens stop working

#### Scenario: Lost membership
- **WHEN** a refresh is attempted for a person who is in no active group
- **THEN** it fails with invalid_grant

### Requirement: Revocation
The system SHALL revoke an access or refresh token presented at /revoke.

#### Scenario: Revoked access token
- **WHEN** a token is revoked
- **THEN** later /mcp calls with it are refused

### Requirement: OAuth endpoint rate limits
The system SHALL answer 429 "too many requests" with a Retry-After header when /register exceeds its per-minute limit, or /authorize, /oauth/callback and /oauth/consent together exceed theirs.

#### Scenario: Register flood
- **WHEN** registrations exceed the configured per-minute limit
- **THEN** the response is 429 with Retry-After

### Requirement: Public host guard
The system SHALL, when a public URL is set, answer 404 with an empty body on the public host (compared case-insensitively, ignoring port and trailing dot, and also when the Host header is missing or empty) for every path except /mcp, /authorize, /token, /register, /revoke, /.well-known/ and /oauth/ paths without ".." segments.

#### Scenario: Private path on public host
- **WHEN** a request for /healthz arrives with the public host name
- **THEN** the response is 404

#### Scenario: Public path
- **WHEN** a request for /oauth/callback arrives with the public host name
- **THEN** it reaches the application

### Requirement: Startup configuration rules
The system SHALL refuse to start when only some of the public URL and OIDC settings are given, when KH_OIDC_ALLOWED_DOMAINS is empty with OAuth on, when a Google issuer has no hosted domain, or when a development identity is set with OAuth on.

#### Scenario: Partial OIDC settings
- **WHEN** KH_PUBLIC_URL is set without the OIDC issuer, client id and secret file
- **THEN** startup fails with "KH_OIDC_* and KH_PUBLIC_URL must be set together"

### Requirement: Tokens remember the redirect host
The system SHALL store, with each access and refresh token, the lower-case host of the redirect URI the authorization code was issued for, SHALL carry it unchanged through every refresh, and SHALL leave it empty for tokens issued before the change.

#### Scenario: Host is stored
- **WHEN** a code issued for https://owui.example/oauth/clients/mcp:kh/callback is exchanged
- **THEN** the access and refresh tokens carry the host owui.example

#### Scenario: Refresh keeps the host
- **WHEN** a refresh token is used
- **THEN** the new tokens carry the same host

### Requirement: Deployment configures redirect URIs and scopes
The system SHALL let the deployment configuration add exact https redirect URIs to the allowlist without removing the defaults, SHALL refuse a redirect URI that is not https or carries a query, fragment or userinfo, and SHALL let it limit the scopes the server offers, issues and advertises to a subset of kh:read and kh:write, so that a deployment can make every OAuth client read-only.

#### Scenario: Extra redirect URI allowed
- **WHEN** the deployment lists an https redirect URI and a client registers with exactly that URI
- **THEN** the registration succeeds

#### Scenario: Defaults stay
- **WHEN** the deployment lists an extra redirect URI
- **THEN** the default claude.ai and loopback entries still match

#### Scenario: Unsafe redirect URI refused
- **WHEN** the deployment lists a redirect URI with http, a query, a fragment or userinfo
- **THEN** the configuration check fails and names the entry

#### Scenario: Read-only deployment
- **WHEN** the deployment limits the scopes to kh:read
- **THEN** metadata and registration offer only kh:read, and a token issued to any client carries only the read tools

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
