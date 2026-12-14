# caller-authentication Specification

## Purpose
Every call to the /mcp endpoint must come from a verified caller. This area covers bearer credentials (hub keys for workflows and OAuth access tokens for Claude clients), the development identity and its refusal in production, per-credential tool allowlists, the per-caller rate limit, the fixed error texts returned by tools, and the `kh key` command that manages hub keys.

## Requirements

### Requirement: Bearer credential required on /mcp
The system SHALL answer 401 on the /mcp path when the request carries no Authorization header and no development identity is configured, and 401 with the code bearer_unknown when the header is not a well-formed bearer credential or the token is not recognised.

#### Scenario: No credentials
- **WHEN** a POST to /mcp has no Authorization header and no development identity is set
- **THEN** the response is 401 with a WWW-Authenticate header and the rejection is counted as missing_credentials

#### Scenario: Malformed or unknown token
- **WHEN** the Authorization header is not of the form "Bearer <token>" with a single token, or the token is not a valid key or access token
- **THEN** the response is 401 and the development identity is not used

### Requirement: WWW-Authenticate challenge
The system SHALL send a WWW-Authenticate challenge on every 401 from /mcp, naming the protected-resource metadata path under the public URL when a public URL is configured and adding error="invalid_token" only when a token was sent.

#### Scenario: Challenge with public URL
- **WHEN** a request without credentials is refused and a public URL is configured
- **THEN** the challenge is a Bearer challenge with a resource_metadata value ending in /.well-known/oauth-protected-resource/mcp and no error field

#### Scenario: Challenge without public URL
- **WHEN** a request with a bad token is refused and no public URL is configured
- **THEN** the challenge is `Bearer error="invalid_token"`

### Requirement: Method and body limits on /mcp
The system SHALL accept only POST, GET and DELETE on /mcp, answer 405 with an Allow value of POST for GET and DELETE once the caller is authenticated (401 first when not), answer 413 when the body exceeds the configured maximum, and answer 401 when a body is not valid JSON or a tools/call body is malformed.

#### Scenario: Authenticated GET
- **WHEN** an authenticated client sends GET or DELETE to /mcp
- **THEN** the response is 405 with Allow: POST

#### Scenario: Oversized body
- **WHEN** a valid credential sends a body larger than the configured maximum bytes
- **THEN** the response is 413 and the application is not reached

#### Scenario: Bad JSON body
- **WHEN** an authenticated POST has a body that is not a JSON object
- **THEN** the response is 401

### Requirement: Hub keys
The system SHALL accept hub keys of the form khk_<10-character id>.<43-character secret>, store only a SHA-256 hash of the secret, and treat a key as a workflow caller restricted to its one group and its tool list; a key is refused when unknown, when the secret does not match, or when its group is no longer active.

#### Scenario: Valid key
- **WHEN** a request presents a key whose secret matches and whose group is active
- **THEN** the caller is a workflow principal holding only that group and only that key's tools, and the key's last-used time is updated

#### Scenario: Key for an inactive group
- **WHEN** a request presents a key whose group is not active in the configuration
- **THEN** the response is 401

### Requirement: OAuth access tokens as callers
The system SHALL accept access tokens that start with kha_ when OAuth is on, require the token's resource to equal the hub's MCP resource (otherwise 401 with code bearer_resource), give the caller the audiences its e-mail holds in the current membership at each call, narrowed by the client limit of each group, and carry the client id of the token on the caller.

#### Scenario: Wrong resource
- **WHEN** an access token was issued for a different resource
- **THEN** the response is 401 and the rejection is counted as bearer_resource

#### Scenario: Membership changes
- **WHEN** a user loses group membership between two calls with the same token
- **THEN** the second call sees the reduced audiences

### Requirement: Key tool allowlist enforced before execution
The system SHALL refuse a tool outside a hub key's allowlist with "this credential may not call this tool" without running the tool, and SHALL refuse any call whose dispatched tool name or arguments differ from the request body that was authenticated, with the text "internal error (ref <id>)".

#### Scenario: Tool outside allowlist
- **WHEN** a key limited to search calls ingest_record
- **THEN** the call fails with "this credential may not call this tool" and no database work happens

### Requirement: Development identity
The system SHALL use the configured development identity only for requests without an Authorization header, and SHALL refuse to start when a development identity is set while KH_ENV is prod.

#### Scenario: Dev identity without header
- **WHEN** KH_DEV_IDENTITY is set outside prod and a request has no Authorization header
- **THEN** the request proceeds as that identity (a claude_client identity gets its e-mail's groups, a workflow identity only its active groups)

#### Scenario: Dev identity with a bad header
- **WHEN** a request carries a bad Authorization header
- **THEN** it is refused with 401 and not treated as the dev identity

#### Scenario: Prod refusal
- **WHEN** KH_ENV is prod and KH_DEV_IDENTITY is set
- **THEN** startup fails with "KH_DEV_IDENTITY is set while KH_ENV=prod; refusing to start"

### Requirement: Per-caller rate limit
The system SHALL limit tool calls per caller with a token bucket whose capacity is KH_RATE_LIMIT_PER_MIN calls per minute, refilled continuously, and answer a refused call with "rate limit exceeded; retry in <n> seconds" where n is at least 1.

#### Scenario: Burst then refusal
- **WHEN** one caller makes more calls than the capacity within a moment
- **THEN** the extra call fails with the rate limit text and other callers are unaffected

#### Scenario: Refill
- **WHEN** time passes after a refusal
- **THEN** tokens refill at capacity divided by 60 per second, never above capacity

### Requirement: Fixed error catalogue
The system SHALL return tool failures only as fixed texts from its catalogue (for example "not found", "unknown label", "audience is not held by this caller or not configured", "body is too large"), and SHALL answer an unexpected failure with "internal error (ref <id>)" without exposing details.

#### Scenario: Unexpected failure
- **WHEN** a tool raises an unexpected error
- **THEN** the caller sees only "internal error (ref <id>)" and the id is logged

### Requirement: Scope-based tool allowlists for governed tools
The system SHALL give an OAuth caller the read tools for kh:read and the write tools mark_record_outdated and save_query for kh:write, and SHALL keep ingest_record, delete_records, sync_document, withdraw_documents, list_source_documents and the dataset write tools for hub keys only.

#### Scenario: Read-only token cannot write
- **WHEN** a token with only kh:read calls mark_record_outdated
- **THEN** the call is refused with "this credential may not call this tool"

### Requirement: kh key command with policies
The system SHALL provide kh key create (an active group, a name, a tool list, an optional expiry and a policy of that group), kh key set-policy KEY POLICY, kh key list (showing the policy) and kh key revoke; revoking a key or removing its policy retires the key's pending revisions.

#### Scenario: Key created with a policy
- **WHEN** kh key create names a key policy of its group
- **THEN** the key is stored with that policy and kh key list shows it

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
