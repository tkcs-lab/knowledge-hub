## MODIFIED Requirements

### Requirement: OAuth access tokens as callers
The system SHALL accept access tokens that start with kha_ when OAuth is on, require the token's resource to equal the hub's MCP resource (otherwise 401 with code bearer_resource), give the caller the audiences its e-mail holds in the current membership at each call, narrowed by the client limit of each group, and carry the client id of the token on the caller.

#### Scenario: Wrong resource
- **WHEN** an access token was issued for a different resource
- **THEN** the response is 401 and the rejection is counted as bearer_resource

#### Scenario: Membership changes
- **WHEN** a user loses group membership between two calls with the same token
- **THEN** the second call sees the reduced audiences

## ADDED Requirements

### Requirement: Request correlation
The system SHALL give every request to /mcp a request id, taking a well-formed inbound X-Request-ID (8 to 64 characters of letters, digits, dot, underscore and hyphen) or making one, return it in the X-Request-ID response header, and put it in the audit line and in the log line of a refused request.

#### Scenario: Inbound id kept
- **WHEN** a request carries X-Request-ID abc12345
- **THEN** the response carries the same header value

#### Scenario: Malformed id replaced
- **WHEN** the inbound id has other characters or is too long
- **THEN** a new id is made and the inbound value is never logged

### Requirement: One audit line per tool call
The system SHALL write one structured JSON log line per tool call (success, error, rate limit, budget and refused tool alike) with the time, request id, a keyed hash of the caller, the principal type, the client id, the tool, the outcome, the duration and the ids and count of the items returned, and SHALL NOT write query text, titles, bodies or snippets; the hash key SHALL differ from the key of the usage log, and KH_MCP_AUDIT_LOG false switches the line off.

#### Scenario: Search is audited without its query
- **WHEN** a person searches
- **THEN** the line names the tool, the outcome, the ids returned and the count, and holds no query text

#### Scenario: Refused tool is audited
- **WHEN** a credential calls a tool outside its allowlist
- **THEN** a line with outcome denied is written

### Requirement: Tool metrics by outcome and latency
The system SHALL count tool calls by tool and by the outcomes ok, error, internal, rate_limited, denied and budget, and SHALL publish tool latency as histogram buckets with the sum and count.

#### Scenario: Denied is counted
- **WHEN** a credential calls a tool outside its allowlist
- **THEN** the denied counter of that tool rises by one

#### Scenario: Latency buckets
- **WHEN** a tool call takes 0.3 seconds
- **THEN** the buckets from 0.5 seconds upward and the total count include it
