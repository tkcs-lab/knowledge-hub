## ADDED Requirements

### Requirement: Interfaces are switched separately
The system SHALL read KH_WEB_APP (default false), KH_READ_PAGE (default false) and KH_MCP (default true), SHALL serve each of the browser application with its REST API, the read page and the MCP endpoint only where its switch is on, and SHALL answer 404 on every path of an interface that is off, except the redirect of a document link to an enabled read page. Original uploads, health, readiness, metrics and the background workers SHALL NOT depend on a switch.

#### Scenario: Read page without the application
- **WHEN** KH_READ_PAGE is on and KH_WEB_APP is off
- **THEN** a person signs in and reads a cited document, and the application's pages, its sign-in and every /api/v1 path answer 404

#### Scenario: MCP endpoint off
- **WHEN** KH_MCP is off
- **THEN** /mcp and the authorization server's metadata, registration, authorization and token paths answer 404, and an enabled browser application still signs people in

#### Scenario: Background work with every interface off
- **WHEN** all three switches are off
- **THEN** the process starts, answers its health check and still processes indexing jobs

### Requirement: Invalid interface settings stop the start
The system SHALL refuse to start when KH_WEB_APP or KH_READ_PAGE is on without the OAuth settings or KH_SESSION_KEY_FILE, when KH_SESSION_KEY_FILE is set while KH_WEB_APP is not set at all or both switches are off, and when KH_PORTAL_URL is not an https URL without a path, equals KH_PUBLIC_URL or is set in the local zone.

#### Scenario: Session key without an interface
- **WHEN** KH_SESSION_KEY_FILE is set and neither KH_WEB_APP nor KH_READ_PAGE is on
- **THEN** kh serve fails at start and names the switches

#### Scenario: Session key without the application switch
- **WHEN** KH_SESSION_KEY_FILE is set and KH_WEB_APP is unset
- **THEN** kh serve fails at start, so an older environment does not lose its application silently

#### Scenario: Interface without its settings
- **WHEN** KH_READ_PAGE is on and the OAuth settings or KH_SESSION_KEY_FILE are missing
- **THEN** kh serve fails at start and names the missing setting

#### Scenario: Portal address in the local zone
- **WHEN** a local-zone process has KH_PORTAL_URL set
- **THEN** kh serve fails at start

## MODIFIED Requirements

### Requirement: Browser session settings
The system SHALL turn the browser application's sign-in on only when KH_WEB_APP is true and KH_PUBLIC_URL, the KH_OIDC_ settings and KH_SESSION_KEY_FILE are set, SHALL require the session key file to hold at least 32 bytes, and SHALL accept KH_SESSION_MINUTES from 15 to 720 with default 480.

#### Scenario: Short session key
- **WHEN** KH_SESSION_KEY_FILE holds 16 bytes
- **THEN** kh serve fails at start with "KH_SESSION_KEY_FILE must hold at least 32 bytes"

### Requirement: Settings for AI consumption
The system SHALL read KH_MCP_MAX_HITS (default 50, 1 to 200), KH_MCP_MAX_BODY_BYTES (default 1048576, 1024 to 4194304), KH_MCP_OPENS_PER_HOUR (default 300, 0 to 100000, 0 is off), and KH_MCP_AUDIT_LOG (default true), and SHALL accept in kh.yaml a `clients` list of host names under a group, each a valid lower-case host name that is not a loopback name.

#### Scenario: Defaults
- **WHEN** none of the settings is set
- **THEN** the limits are 50 hits, 1048576 bytes and 300 opens per hour, and the audit line is on

#### Scenario: Bad client host
- **WHEN** a group lists a client host with a scheme, a path or spaces
- **THEN** kh.yaml is refused with a message naming the group
