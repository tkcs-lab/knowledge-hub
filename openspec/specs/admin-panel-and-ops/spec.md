# admin-panel-and-ops Specification

## Purpose
Defines the admin panel started by kh panel serve, where administrators listed in kh.yaml sign in through an identity provider, read the state of labels, groups, repos, datasets and the indexing pipeline, run a fixed allowlist of operations and see health checks, together with the usage log of searches and opens and the usage tool that reads it back to find records worth promoting.

## Requirements

### Requirement: Panel settings and startup
The system SHALL start the panel with kh panel serve (default port 8081) only when its KH_PANEL_ settings are complete, and SHALL otherwise print one line to standard error and exit with code 2.

#### Scenario: Config file missing
- **WHEN** KH_CONFIG_FILE is not set
- **THEN** startup fails with "KH_CONFIG_FILE is required" and exit code 2

#### Scenario: Required sign-in setting missing
- **WHEN** the public URL, issuer, client id, client secret file, allowed domains or session key file is missing and no dev admin is set
- **THEN** startup fails naming the first missing KH_PANEL_ variable as "<name> is required"

#### Scenario: Short session key
- **WHEN** the session key file holds fewer than 32 bytes after stripping
- **THEN** startup fails with "KH_PANEL_SESSION_KEY_FILE must hold at least 32 bytes"

#### Scenario: Dev admin outside dev
- **WHEN** KH_PANEL_DEV_ADMIN is set and KH_ENV is not dev or test
- **THEN** startup fails with "KH_PANEL_DEV_ADMIN is only allowed when KH_ENV is dev or test"

#### Scenario: Google issuer without hosted domains
- **WHEN** the issuer host is the Google accounts host and KH_PANEL_OIDC_HOSTED_DOMAINS is empty
- **THEN** startup fails with "KH_PANEL_OIDC_HOSTED_DOMAINS is required for a Google issuer"

### Requirement: Administrator sign-in
The system SHALL let any person sign in through GET /auth/login and GET /auth/callback using an OpenID Connect provider and SHALL grant a session to the verified email that passes the provider checks (allowed domains and hosted domain), whether or not the email is listed in admins of kh.yaml; being an administrator is decided separately and only by that list.

#### Scenario: Login redirect
- **WHEN** a visitor requests /auth/login
- **THEN** the response is a 302 to the provider with a short-lived flow cookie that is HttpOnly

#### Scenario: Not an administrator
- **WHEN** the provider returns an email that is not in admins
- **THEN** the callback grants a session as an ordinary person, who reaches the dashboard pages and none of the administration routes

#### Scenario: Bad state
- **WHEN** the callback state does not match the flow cookie
- **THEN** it answers 400 "invalid request"

#### Scenario: Provider error or missing code
- **WHEN** the provider returns an error or no code
- **THEN** the callback answers 403 "sign-in refused"

#### Scenario: Invalid kh.yaml
- **WHEN** kh.yaml cannot be loaded during the callback
- **THEN** the callback answers 403 "panel unavailable: kh.yaml is invalid"

#### Scenario: Dev admin
- **WHEN** KH_PANEL_DEV_ADMIN is set in a dev or test environment
- **THEN** every request is treated as that administrator without a sign-in

### Requirement: Session cookie
The system SHALL issue a signed session cookie that is HttpOnly, SameSite strict, valid for KH_PANEL_SESSION_HOURS (default 8), prefixed __Host- when the public URL is https, and SHALL re-check on every request whether the email is in admins, so that a person removed from admins keeps their session as an ordinary person and loses the administration routes at once.

#### Scenario: Tampered or expired cookie
- **WHEN** a request carries a cookie with a wrong signature, a wrong purpose or a past expiry
- **THEN** it is treated as not signed in

#### Scenario: Administrator removed
- **WHEN** an administrator's email is removed from admins in kh.yaml
- **THEN** the next request with their existing cookie is treated as an ordinary person and an administration route answers 403 with error "forbidden"

#### Scenario: Logout
- **WHEN** a signed-in client sends POST /api/logout
- **THEN** the response is 204 and the session cookie is cleared

### Requirement: Access gate and headers
The system SHALL answer 401 with error "unauthorized" for /api/ requests without a valid session, answer 403 with error "forbidden" to a signed-in person who is not an administrator for every /api/ path other than /api/me, /api/logout and /api/user/, serve the dashboard page at / even when not signed in, leave /healthz, /auth/login, /auth/callback and /static/ public, and add security headers to every response and Cache-Control no-store to /api/ responses.

#### Scenario: API without session
- **WHEN** GET /api/me is requested without a session
- **THEN** the response is 401 with error "unauthorized"

#### Scenario: Ordinary person on an administration route
- **WHEN** a signed-in person who is not in admins requests /api/groups or posts to /api/ops
- **THEN** the response is 403 with error "forbidden" and nothing is read or run

#### Scenario: Root without session
- **WHEN** GET / is requested without a session
- **THEN** the dashboard page is served and its first call to /api/me answers 401

#### Scenario: Panel health
- **WHEN** GET /healthz is requested
- **THEN** the response is 200 with body ok and no sign-in is needed

#### Scenario: Headers
- **WHEN** any response is returned
- **THEN** it carries a Content-Security-Policy that allows only same-origin scripts and styles and requires trusted types for scripts, X-Content-Type-Options nosniff, Referrer-Policy no-referrer and X-Frame-Options DENY

#### Scenario: Unhandled error
- **WHEN** a request raises an unexpected error
- **THEN** the response is 500 with error "internal" and no detail

### Requirement: Host header check
The system SHALL, when KH_PANEL_PUBLIC_URL is set, answer 400 with error "bad_host" for every request except /healthz whose Host header differs from the host of the public URL.

#### Scenario: Wrong host
- **WHEN** a request to /api/me carries another Host value
- **THEN** the response is 400 with error "bad_host"

#### Scenario: Health from any host
- **WHEN** /healthz is requested with another Host value
- **THEN** the response is 200

### Requirement: Origin check on writes
The system SHALL refuse with 403 and error "csrf" any POST, PUT, PATCH or DELETE request whose Origin header differs from the panel's own origin, whose Sec-Fetch-Site is present and not same-origin, or whose content type is not application/json, and SHALL write one audit log line (time, email, method, path, status) for each accepted write request.

#### Scenario: Foreign origin
- **WHEN** a POST to /api/ops carries an Origin of another site
- **THEN** the response is 403 with error "csrf"

#### Scenario: Wrong content type
- **WHEN** a POST to /api/ops has a content type other than application/json
- **THEN** the response is 403 with error "csrf"

### Requirement: Read API
The system SHALL serve to every signed-in person GET /api/me (their email, whether they are an administrator and, for administrators only, the SHA-256 of kh.yaml) and, only to signed-in administrators, GET /api/labels, /api/groups, /api/repos, /api/datasets and /api/pipeline, and SHALL answer 503 with error "config_invalid" when kh.yaml is invalid for the endpoints that read it.

#### Scenario: Me
- **WHEN** a signed-in person requests /api/me
- **THEN** the response holds their email and is_admin, and config_sha256 only when they are an administrator

#### Scenario: Groups and people
- **WHEN** /api/groups is requested
- **THEN** each group lists repo, archived state, slack channel, members, approvers, directory references and stats, and the response lists people by login and email

#### Scenario: Repos
- **WHEN** /api/repos is requested
- **THEN** group repos and technical repos are listed with document counts, last indexed head and indexed time

#### Scenario: Invalid config
- **WHEN** kh.yaml is invalid and /api/labels is requested
- **THEN** the response is 503 with error "config_invalid"

### Requirement: Operation allowlist
The system SHALL accept POST /api/ops only with a JSON object holding op and args and optionally dry_run and config_sha256, SHALL validate every argument against strict patterns, and SHALL answer 400 with error "bad_args" for an unknown operation, a missing or unexpected argument, or an invalid value.

#### Scenario: Unknown operation
- **WHEN** op names an operation outside the allowlist
- **THEN** the response is 400 "bad_args" with detail "unknown operation"

#### Scenario: Extra key
- **WHEN** the body has a key other than op, args, dry_run or config_sha256
- **THEN** the response is 400 "bad_args"

#### Scenario: Dry run restriction
- **WHEN** dry_run is true for an operation that does not edit kh.yaml
- **THEN** the response is 400 with detail "dry_run is not available for this operation"

#### Scenario: Reserved group name
- **WHEN** a group name is owners or ends in -approve
- **THEN** the response is 400 with detail "group name is not valid"

#### Scenario: Accepted
- **WHEN** a valid operation is submitted and none is running
- **THEN** the response is 202 with an id and state "running"

### Requirement: Single runner with job status
The system SHALL run one operation at a time, answer 409 with error "busy" while another runs, report a job at GET /api/ops/{id} with state, ok, exit code, output, dry_run and restart_expected, answer 404 with error "no_such_op" for an unknown id, and keep only the 50 most recent jobs.

#### Scenario: Busy
- **WHEN** a second operation is submitted while one is running
- **THEN** the response is 409 with error "busy"

#### Scenario: Finished config edit
- **WHEN** a kh.yaml editing operation finishes with exit code 0 and was not a dry run
- **THEN** the job shows ok true and restart_expected true

#### Scenario: Unknown job
- **WHEN** GET /api/ops/{id} names an id that does not exist
- **THEN** the response is 404 with error "no_such_op"

### Requirement: Operation execution safety
The system SHALL run command operations as kh subprocesses with a minimal environment (PATH, HOME and every KH_ variable except KH_PANEL_ ones), pass every value after a "--" separator or inside an --option=value token, attribute attributed operations to the signed-in email, enforce a 300 second timeout, cap and redact the output, and write one JSON audit line per operation.

#### Scenario: Secret redaction
- **WHEN** an operation's output contains the content of a KH_ secret file of at least 8 characters
- **THEN** the job output shows *** in its place

#### Scenario: Output cap
- **WHEN** an operation prints more than 8192 characters
- **THEN** the stored output is cut to 8192 characters

#### Scenario: Timeout
- **WHEN** an operation runs past the timeout
- **THEN** it is killed, the exit code is -9 and the output ends with "timed out after 300 s"

#### Scenario: Lock refused
- **WHEN** the output contains "admin: cannot lock"
- **THEN** the job is not ok even if the exit code was 0

### Requirement: Pipeline operations in the panel process
The system SHALL offer operations that run inside the panel process: repo.rebuild (queue a rebuild of a configured repo), jobs.retry (requeue dead jobs, optionally by ids), jobs.reclaim (requeue jobs stuck running for over an hour) and embeddings.requeue.

#### Scenario: Rebuild queued
- **WHEN** repo.rebuild names a configured repo with no pending job
- **THEN** the output is "queued rebuild of <repo>"

#### Scenario: Rebuild of unknown repo
- **WHEN** repo.rebuild names a repo that is not configured
- **THEN** the job fails with "repo <repo> is not configured"

#### Scenario: Retry and reclaim
- **WHEN** jobs.retry or jobs.reclaim runs
- **THEN** the output is "retried N jobs" or "reclaimed N jobs"

### Requirement: Health checks
The system SHALL serve GET /api/health with a generated_at time and nine independent checks (config, database, migrations, hub, queue, alerts, indexed, embeddings, directory), each with an id, a status of ok, warn, fail or n/a, and a detail, where one failing check does not stop the others.

#### Scenario: Pending migrations
- **WHEN** shipped migrations are not applied
- **THEN** the migrations check is fail with the count and names

#### Scenario: Hub on an older config
- **WHEN** the hub's /healthz digest differs from the digest of the kh.yaml on disk
- **THEN** the hub check is warn with "the hub runs an older kh.yaml than the one on disk"

#### Scenario: Dead jobs
- **WHEN** failed jobs have used up their attempts
- **THEN** the queue check is fail with "<n> dead jobs"

#### Scenario: No directory provider
- **WHEN** directory.provider is none
- **THEN** the directory check is n/a

### Requirement: Usage event logging
The system SHALL record one usage event for each first-page search and each document or record opened by a person (a Claude client caller with at least one group), after the tool call, only when KH_USAGE_LOG is true and KH_CURSOR_KEY_FILE is set, storing a keyed hash of the caller instead of their identity and never failing the tool call when the write fails.

#### Scenario: Search logged
- **WHEN** a person runs search with offset 0
- **THEN** one event is stored with the query, the minimum tier and the counts of full-text hits per tier

#### Scenario: Later page
- **WHEN** a search continues with a cursor for a later page
- **THEN** no new event is written

#### Scenario: Other callers
- **WHEN** a workflow caller or a caller with no group calls a tool, or logging is off, or no cursor key file is set
- **THEN** no event is written

#### Scenario: Write failure
- **WHEN** the event write fails
- **THEN** the tool result is unchanged and the dropped events are counted

#### Scenario: Normative failure
- **WHEN** a search fails with a normative-tier error
- **THEN** its event is still logged

#### Scenario: Retention
- **WHEN** kh daily runs
- **THEN** usage events older than KH_USAGE_RETENTION_DAYS are deleted

### Requirement: Usage tool
The system SHALL provide the usage tool with view records (ranks records the caller may see by distinct people who found or opened them) or queries (searches that no T0 document matched), parameters days, audience, min_people and limit, and SHALL show only activity by people whose groups the caller also holds and only what at least two distinct people did.

#### Scenario: Records ranked
- **WHEN** usage is called with view records
- **THEN** items carry id, audience, title, labels, people, opens, searches, outranked_t0, last_seen, sample queries and related T0 documents, ordered by people then opens

#### Scenario: Single person hidden
- **WHEN** only one person used a record
- **THEN** it does not appear, and a min_people below 2 is raised to 2

#### Scenario: Clamps
- **WHEN** days exceeds KH_USAGE_RETENTION_DAYS or limit exceeds 50
- **THEN** days is set to the retention, limit to 50, and the response reports the values used

#### Scenario: Queries view
- **WHEN** usage is called with view queries
- **THEN** items carry query, searches, people, t3_matches, asked_for_t0 and last_seen, and no item exposes who searched or their groups

#### Scenario: Archived labels
- **WHEN** a record carries an archived label
- **THEN** that label is left out of the item's labels

#### Scenario: Usage is not logged
- **WHEN** the usage tool is called
- **THEN** it writes no usage event
