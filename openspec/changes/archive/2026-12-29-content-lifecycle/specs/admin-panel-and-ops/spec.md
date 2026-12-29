## ADDED Requirements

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

## MODIFIED Requirements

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
