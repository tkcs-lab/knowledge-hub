## ADDED Requirements

### Requirement: Tokens remember the redirect host
The system SHALL store, with each access and refresh token, the lower-case host of the redirect URI the authorization code was issued for, SHALL carry it unchanged through every refresh, and SHALL leave it empty for tokens issued before the change.

#### Scenario: Host is stored
- **WHEN** a code issued for https://owui.example/oauth/clients/mcp:kh/callback is exchanged
- **THEN** the access and refresh tokens carry the host owui.example

#### Scenario: Refresh keeps the host
- **WHEN** a refresh token is used
- **THEN** the new tokens carry the same host
