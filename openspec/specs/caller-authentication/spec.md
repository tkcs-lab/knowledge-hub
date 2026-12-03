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
The system SHALL accept access tokens that start with kha_ when OAuth is on, require the token's resource to equal the hub's MCP resource (otherwise 401 with code bearer_resource), and give the caller the audiences its e-mail holds in the current membership at each call.

#### Scenario: Wrong resource
- **WHEN** an access token was issued for a different resource
- **THEN** the response is 401 and the rejection is counted as bearer_resource

#### Scenario: Membership changes
- **WHEN** a user loses group membership between two calls with the same token
- **THEN** the second call sees the reduced audiences

### Requirement: Scope-based tool allowlists
The system SHALL give an OAuth caller the read tools for the kh:read scope and the write tools (mark_record_outdated, propose_doc, propose_doc_deletion, save_query) for the kh:write scope, never the ingest, row-write, delete_records or finish_sync tools, and no tools when no scope is held.

#### Scenario: Read scope only
- **WHEN** a token with only kh:read calls propose_doc
- **THEN** the tool answers "this credential may not call this tool"

#### Scenario: Ingest tools
- **WHEN** a token with kh:read and kh:write calls ingest_record or upsert_rows
- **THEN** the call is refused with "this credential may not call this tool"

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

### Requirement: kh key command
The system SHALL provide `kh key create`, `kh key list` and `kh key revoke`; create requires an active group, a name of letters, digits, spaces, dot, underscore or hyphen, and known tool names, prints the key once or writes it with owner-only permissions to the --out file; list shows id, name, group, tools, expiry, last use and status (active, expired or revoked), with --json available; revoke marks a key revoked.

#### Scenario: Unknown tool
- **WHEN** `kh key create` is given a tool that does not exist
- **THEN** it prints "key: unknown tool <name>" and exits with 1

#### Scenario: Inactive group
- **WHEN** `kh key create --group x` names a group that is not active
- **THEN** it prints "key: group x is not an active group" and exits with 1

#### Scenario: Revoke unknown key
- **WHEN** `kh key revoke` is given an id that does not exist
- **THEN** it prints "key: <id> not found" and exits with 1

### Requirement: Workflow link on a hub key
The system SHALL let `kh key create` take an optional --workflow-url, an https address of at most 300 characters without spaces that names the workflow the key belongs to, store it with the key, show it in `kh key list` and in its --json output, and refuse any other value.

#### Scenario: Link stored and listed
- **WHEN** `kh key create --group a --name drive-feed --workflow-url https://n8n.example.test/workflow/12` succeeds
- **THEN** `kh key list --json` shows that address for the key

#### Scenario: Bad link
- **WHEN** --workflow-url is http://x, contains a space or is longer than 300 characters
- **THEN** the command prints "key: workflow-url is not valid" and exits 1
