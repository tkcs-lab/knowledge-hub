## ADDED Requirements

### Requirement: Settings for AI consumption
The system SHALL read KH_MCP_MAX_HITS (default 50, 1 to 200), KH_MCP_MAX_BODY_BYTES (default 1048576, 1024 to 4194304), KH_MCP_OPENS_PER_HOUR (default 300, 0 to 100000, 0 is off), KH_MCP_AUDIT_LOG (default true) and KH_READ_PAGE (default true), and SHALL accept in kh.yaml a `clients` list of host names under a group, each a valid lower-case host name that is not a loopback name.

#### Scenario: Defaults
- **WHEN** none of the settings is set
- **THEN** the limits are 50 hits, 1048576 bytes and 300 opens per hour, the audit line is on and the read page is on wherever the browser application is on

#### Scenario: Bad client host
- **WHEN** a group lists a client host with a scheme, a path or spaces
- **THEN** kh.yaml is refused with a message naming the group
