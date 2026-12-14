## ADDED Requirements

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
