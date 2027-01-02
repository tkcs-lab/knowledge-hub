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
The system SHALL let a person sign in through GET /auth/login and GET /auth/callback using an OpenID Connect provider, and SHALL grant a session only when the verified email is listed in admins of kh.yaml.

#### Scenario: Login redirect
- **WHEN** a visitor requests /auth/login
- **THEN** the response is a 302 to the provider with a short-lived flow cookie that is HttpOnly

#### Scenario: Not an administrator
- **WHEN** the provider returns an email that is not in admins
- **THEN** the callback answers 403 "not an administrator" and sets no session cookie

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
The system SHALL issue a signed session cookie that is HttpOnly, SameSite strict, valid for KH_PANEL_SESSION_HOURS (default 8), prefixed __Host- when the public URL is https, and SHALL re-check on every request that the email is still in admins.

#### Scenario: Tampered or expired cookie
- **WHEN** a request carries a cookie with a wrong signature, a wrong purpose or a past expiry
- **THEN** it is treated as not signed in

#### Scenario: Administrator removed
- **WHEN** an administrator's email is removed from admins in kh.yaml
- **THEN** the next request with their existing cookie is treated as not signed in

#### Scenario: Logout
- **WHEN** a signed-in client sends POST /api/logout
- **THEN** the response is 204 and the session cookie is cleared

### Requirement: Access gate and headers
The system SHALL answer 401 with error "unauthorized" for /api/ requests without a valid session, redirect GET / to /auth/login when not signed in, leave /healthz, /auth/login, /auth/callback and /static/ public, and add security headers to every response and Cache-Control no-store to /api/ responses.

#### Scenario: API without session
- **WHEN** GET /api/me is requested without a session
- **THEN** the response is 401 with error "unauthorized"

#### Scenario: Root without session
- **WHEN** GET / is requested without a session
- **THEN** the response is a 302 to /auth/login

#### Scenario: Panel health
- **WHEN** GET /healthz is requested
- **THEN** the response is 200 with body ok and no sign-in is needed

#### Scenario: Headers
- **WHEN** any response is returned
- **THEN** it carries a Content-Security-Policy that allows only same-origin scripts and styles, X-Content-Type-Options nosniff, Referrer-Policy no-referrer and X-Frame-Options DENY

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

### Requirement: Operation allowlist
The system SHALL accept POST /api/ops only with a JSON object holding op and args and optionally dry_run, config_sha256 and preview_digest, SHALL validate every argument against strict patterns, and SHALL answer 400 with error "bad_args" for an unknown operation, a missing or unexpected argument, or an invalid value.

#### Scenario: Unknown operation
- **WHEN** op names an operation outside the allowlist
- **THEN** the response is 400 "bad_args" with detail "unknown operation"

#### Scenario: Extra key
- **WHEN** the body has a key other than op, args, dry_run, config_sha256 or preview_digest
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
The system SHALL run one operation at a time, answer 409 with error "busy" while another runs, report a job at GET /api/ops/{id} with state, ok, exit code, output, dry_run, restart_expected and preview_digest, answer 404 with error "no_such_op" for an unknown id, and keep only the 50 most recent jobs.

#### Scenario: Busy
- **WHEN** a second operation is submitted while one is running
- **THEN** the response is 409 with error "busy"

#### Scenario: Finished config edit
- **WHEN** a kh.yaml editing operation finishes with exit code 0 and was not a dry run
- **THEN** the job shows ok true and restart_expected true

#### Scenario: Unknown job
- **WHEN** GET /api/ops/{id} names an id that does not exist
- **THEN** the response is 404 with error "no_such_op"

#### Scenario: Finished preview
- **WHEN** a preview of a withdrawal, purge or dataset deletion finishes
- **THEN** the job shows its preview_digest

### Requirement: Operation execution safety
The system SHALL run command operations as kh subprocesses with a minimal environment (PATH, HOME and every KH_ variable except KH_PANEL_ ones), pass every value after a "--" separator or inside an --option=value token, attribute attributed operations to the signed-in email, enforce a 300 second timeout, cap and redact the output, and write one JSON audit line per operation.

#### Scenario: Secret redaction
- **WHEN** an operation's output contains the content of a KH_ secret file of at least 8 characters
- **THEN** the job output shows *** in its place

#### Scenario: Output cap
- **WHEN** an operation prints more than 8192 characters, or more than 65536 for a withdrawal, purge or dataset deletion
- **THEN** the stored output is cut to that limit

#### Scenario: Timeout
- **WHEN** an operation runs past the timeout
- **THEN** it is killed, the exit code is -9 and the output ends with "timed out after 300 s"

#### Scenario: Lock refused
- **WHEN** the output contains "admin: cannot lock"
- **THEN** the job is not ok even if the exit code was 0

### Requirement: Health checks
The system SHALL serve GET /api/health with a generated_at time and eight independent checks (config, database, migrations, hub, mcp, queue, embeddings, directory), each with an id, a status of ok, warn, fail or n/a, and a detail, where one failing check does not stop the others.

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

#### Scenario: MCP service not ready
- **WHEN** the hub's /readyz answers 503
- **THEN** the mcp check is fail with the failing parts

### Requirement: Read API without repositories
The system SHALL serve to signed-in administrators GET /api/me, /api/labels, /api/groups (archived state, members, approvers, directory references and document and record counts per authority), /api/authority, /api/policies (the database copy and whether it matches kh.yaml), /api/pipeline and /api/health.

#### Scenario: Policies API reports drift
- **WHEN** /api/policies is requested while kh.yaml differs from the database copy
- **THEN** the response has in_sync false

### Requirement: Pipeline operations without repository rebuild
The system SHALL offer the in-process operations jobs.retry, jobs.reclaim and documents.reindex (queue index_document jobs for every published document), and SHALL no longer offer repo.rebuild.

#### Scenario: repo.rebuild is unknown
- **WHEN** an operation repo.rebuild is posted
- **THEN** it is answered 400 with "unknown operation"

### Requirement: Usage event logging by authority
The system SHALL log for people only, at offset 0, each search with its query, its min_authority and the counts of full-text matches among top-ranked documents and among records, and each successful get_doc, after the tool's transaction, never failing the tool.

#### Scenario: Search event stores minimum authority
- **WHEN** a person searches with min_authority reference
- **THEN** one event is stored with that min_authority and the two counts

### Requirement: Usage tool by authority
The system SHALL provide the usage tool with view records (records ranked by distinct people, with outranked_authoritative) and view queries (queries with asked_for_authoritative and t3_matches renamed record_matches), listing only what at least two people did.

#### Scenario: Record outranking authoritative documents
- **WHEN** two people's searches ranked a record above every authoritative hit
- **THEN** the record's outranked_authoritative is 2

### Requirement: Admin application served by the panel
The system SHALL serve the administration build of the unified application from the panel at its own public URL, with the same branding as the hub, SHALL serve its hashed files under /assets/ without a session and every other page path only to a signed-in administrator, and SHALL serve no page of the old panel.

#### Scenario: Administrator opens the admin application
- **WHEN** a signed-in administrator requests /groups on the panel
- **THEN** the panel answers 200 with the admin application page

#### Scenario: Asset without session
- **WHEN** a browser without a session requests a file under /assets/
- **THEN** the panel answers it without redirecting to the sign-in

### Requirement: Admin operations are audited
The system SHALL store one event in kh.audit_events for every operation the panel runs, with action admin_op, the administrator as actor, the operation name as target and the argument names, dry-run flag and exit code as detail, never argument values.

#### Scenario: Label added
- **WHEN** an administrator applies label.add
- **THEN** an audit event admin_op with target label.add and the exit code is stored

### Requirement: Processing, key, audit and usage reads
The system SHALL answer administrators the renditions with state, quality, diagnostics and versions but no content, the hub keys with id, name, group, tools, policy, expiry, last use and revocation but no secret hash, the audit events filtered by time, action and target, and usage as counts per day and kind with no query text and no searcher hash, and SHALL offer the operations documents.reprocess and key.revoke through the allowlist.

#### Scenario: Failed renditions listed
- **WHEN** an administrator requests GET /api/renditions?state=failed
- **THEN** each item carries the reasons and no extracted text

#### Scenario: Usage without query text
- **WHEN** an administrator requests GET /api/usage
- **THEN** no item carries a query text or a searcher hash

### Requirement: Readiness endpoint
The system SHALL serve GET /readyz on the internal host only (never on the public host) with a JSON body of named checks and the answer 200 when the database answers and 503 otherwise, reporting without failing on it whether the blob store and the embedder are configured, whether OAuth is on and the age of the directory snapshot.

#### Scenario: Ready
- **WHEN** the database answers
- **THEN** the status is 200 and the body lists every check

#### Scenario: Database down
- **WHEN** the database does not answer within two seconds
- **THEN** the status is 503 and the database check is fail

#### Scenario: Stale snapshot does not fail readiness
- **WHEN** the directory snapshot is older than its limit
- **THEN** the status stays 200 and the check reports the age

#### Scenario: Not on the public host
- **WHEN** /readyz is requested with the public host name
- **THEN** the answer is 404

### Requirement: Preview only where it exists
The admin application SHALL offer a preview only for operations the panel reports as previewable, and SHALL ask for confirmation before it applies any other operation.

#### Scenario: Creating a dataset
- **WHEN** an administrator submits a valid new dataset and confirms
- **THEN** the dataset is created, and nothing is created when the confirmation is declined

#### Scenario: Stopping history
- **WHEN** an administrator stops the history of a dataset and confirms the loss
- **THEN** the history is dropped

### Requirement: Dataset forms state the rules
The dataset forms SHALL show the rules the panel reports, flag input that breaks them before it is sent, keep the entered values after a refusal and offer only active groups as audiences.

#### Scenario: Description too long
- **WHEN** a description has 201 characters
- **THEN** the form says so and does not submit, and 200 characters are accepted

#### Scenario: Invalid dataset name
- **WHEN** a name has a hyphen, two underscores in a row or a trailing underscore
- **THEN** the form says so and the panel refuses it with the rule

### Requirement: Administrators see the document list
The system SHALL serve signed-in administrators a paged list of documents by state with id, group, source, source reference, title and lifecycle data, SHALL mask title, source reference and source address of local-only groups, and SHALL serve no body.

#### Scenario: Document list in the panel
- **WHEN** an administrator requests GET /api/documents
- **THEN** published documents are listed with a cursor when more exist

#### Scenario: Local-only rows are masked
- **WHEN** a listed document belongs to a local-only group
- **THEN** its title, source reference and source address read (local only)

#### Scenario: Not signed in
- **WHEN** the list is requested without an administrator session
- **THEN** the answer is 401

### Requirement: Destructive operations carry the preview digest
The system SHALL offer withdrawal and purge of up to 40 selected documents and deletion of a dataset as operations with a preview, SHALL apply them only with the digest of that preview, and SHALL ask for confirmation in the application, saying whether the change can be undone.

#### Scenario: Apply needs the preview
- **WHEN** one of these operations is posted to apply without a preview digest
- **THEN** it is refused with 400

#### Scenario: Preview before a destructive action
- **WHEN** an administrator has not previewed the current selection
- **THEN** the apply button is disabled

#### Scenario: Declined confirmation
- **WHEN** the administrator declines the confirmation
- **THEN** nothing is sent

### Requirement: Processing controls in the administration
The system SHALL show in the administration the profiles with their effective configuration and problems, the state of each stage per document, the assessments, the enhancement queue and the candidates, and SHALL offer the queue controls and the repetition of one stage with a preview. It SHALL show no document text of a local-only group.

#### Scenario: Edit a profile
- **WHEN** an administrator edits a profile in the advanced editor and it holds a wrong option
- **THEN** the page names the path of the problem and saves nothing

#### Scenario: Preview of a repetition
- **WHEN** an administrator asks to derive all documents again
- **THEN** the page shows the number of documents before anything is queued

#### Scenario: Queue state
- **WHEN** the model runtime is offline
- **THEN** the page says that the queue waits for the runtime and not that it failed
