# admin-cli Specification

## Purpose
Defines the kh command line that operators and administrators use to run and maintain the hub: starting the server, migrating the database, planning and applying the deployment setup, editing labels, groups, people and technical repos in kh.yaml, managing hub keys and datasets, moving items between groups, restoring removed records, and running the maintenance jobs and the offline document lint.

## Requirements

### Requirement: Server and migration commands
The system SHALL provide kh serve, which runs the HTTP application and job worker on the port given by --port (default 8080), and kh migrate, which applies pending database migrations as the migrator role and prints one "applied <name>" line per migration.

#### Scenario: Migrate applies pending files
- **WHEN** kh migrate runs against a database with unapplied migrations
- **THEN** it prints "applied <name>" for each one and exits 0

#### Scenario: Migration problem
- **WHEN** an applied migration file was modified, or the database predates the baseline
- **THEN** kh migrate prints the reason to standard error and exits 1

#### Scenario: Serve restart exit code
- **WHEN** the config watcher stops kh serve because kh.yaml changed validly
- **THEN** the process exits with code 75

### Requirement: Safe file commit
The system SHALL commit an admin edit to kh.yaml only after the apply step succeeds, refuse when the file changed since a given --if-sha256 hash, and refuse when the file changed while the command ran.

#### Scenario: Stale preview
- **WHEN** --if-sha256 does not match the current file
- **THEN** it prints "admin: kh.yaml changed since the preview; preview again" and exits 2

#### Scenario: Refusal at apply time
- **WHEN** a step returns a ! line for the target
- **THEN** it prints "kh.yaml unchanged" and exits 2

#### Scenario: Concurrent edit
- **WHEN** the file changed while the command ran
- **THEN** it prints "admin: kh.yaml changed while the command ran; run it again" and exits 2

### Requirement: Restore removed records
The system SHALL provide kh records restore --audience G --source S --by EMAIL with optional --prefix and --since, which makes records hidden by removal live again and prints a JSON line with the restored count.

#### Scenario: Restore done
- **WHEN** an administrator restores records of a group and source
- **THEN** it prints {"restored": N} and exits 0

#### Scenario: Since needs a zone
- **WHEN** --since is not ISO 8601 or lacks a time zone
- **THEN** it prints "records: --since is not a valid time" or "records: --since needs a time zone" and exits 2

#### Scenario: Not an administrator
- **WHEN** --by is not in admins
- **THEN** it prints "records: <email> is not an administrator" and exits 1

### Requirement: Hub key commands
The system SHALL provide kh key create, list and revoke, where create makes a key for one active group with the tools search and ingest_record by default, shows the secret once or writes it to --out with mode 0600, and never lists secrets.

#### Scenario: Bad group or tool
- **WHEN** the group is not active, or a tool is unknown
- **THEN** it prints "key: group <G> is not an active group" or "key: unknown tool <t>" and exits 1

#### Scenario: Revoke unknown key
- **WHEN** kh key revoke names an id that does not exist
- **THEN** it prints "key: <id> not found" and exits 1

#### Scenario: List
- **WHEN** kh key list runs
- **THEN** it prints tab-separated id, name, group, tools, expires, last_used and status (active, expired or revoked)

### Requirement: Dataset admin commands
The system SHALL provide kh dataset subcommands to define datasets and columns, load a CSV file and manage BI logins, for administrators only, printing "dataset: <done>" or "dataset: <reason>".

#### Scenario: Not an administrator
- **WHEN** a mutating dataset command runs with --by not in admins
- **THEN** it prints "dataset: <email> is not an administrator" and exits 1

#### Scenario: No config
- **WHEN** neither --config nor KH_CONFIG_FILE is given
- **THEN** it prints "dataset: --config or KH_CONFIG_FILE is required" and exits 2

### Requirement: Settings errors exit 2 for every command
The system SHALL print the error and exit with code 2 when the settings or kh.yaml cannot be loaded for serve, migrate, reindex, daily, requeue-embeddings, authority and audit.

#### Scenario: Reindex with invalid settings
- **WHEN** kh reindex runs with an invalid kh.yaml
- **THEN** it prints the config error and exits 2

### Requirement: Setup plan and apply without a forge
The system SHALL provide kh setup plan and apply with the steps postgres, labels, governance, ollama and s3, where governance writes the authority categories, the policies with the kh.yaml digest and the static approvers, and plan exits 1 on drift.

#### Scenario: Setup has no forgejo step
- **WHEN** kh setup plan --only forgejo runs
- **THEN** argument parsing fails and lists the five steps

### Requirement: Label, person and group admin commands
The system SHALL provide kh label, kh person and kh group subcommands that edit kh.yaml while keeping comments, validate the result, print a diff and apply the postgres, labels and governance steps, without checking any forge account.

#### Scenario: Group add without a forge account
- **WHEN** kh group add names a member login that exists only in kh.yaml
- **THEN** the group is added and no forge is contacted

### Requirement: Move records and documents between groups
The system SHALL provide kh move ID --from G --to H --by EMAIL for administrators, moving a record or a document (with all its revisions and chunks, keeping its id) in one database transaction, refusing linked items, equal or inactive groups and an item not in the from group, recording an audit event, and refusing a move out of a local-only group without --declassify.

#### Scenario: Document move keeps its id
- **WHEN** an administrator moves a published document to another group
- **THEN** the document keeps its doc: id, its audience is the target group and an audit event names the administrator

#### Scenario: Move out of a local-only group needs declassify
- **WHEN** an item is moved from a local-only group to another without --declassify
- **THEN** the move is refused

### Requirement: Authority and audit commands
The system SHALL provide `kh authority set ID CATEGORY --by EMAIL` for administrators (any document or record, audited) and `kh audit list [--since DATE] [--action A] [--target ID] [--limit N]` printing audit events as JSON lines.

#### Scenario: Administrator sets authority
- **WHEN** an administrator runs kh authority set on a record with category reference
- **THEN** the record and its chunks carry reference and an audit event with action authority_changed is stored

#### Scenario: Audit list filters by action
- **WHEN** kh audit list --action published runs
- **THEN** only publication events are printed

### Requirement: Local client commands
The system SHALL provide kh client create, list, rotate and revoke, writing a new secret once to a file with mode 0600, never listing it, and auditing each change.

#### Scenario: Client is registered by an administrator
- **WHEN** kh client create runs with a name and an https redirect URI
- **THEN** the secret is written once and the database holds only its hash

#### Scenario: Rotation ends tokens
- **WHEN** a client is rotated or revoked
- **THEN** all its tokens stop working

### Requirement: Document listing
The system SHALL provide kh document list, which lists documents ordered by id with their group, state, source, source reference, policy, revision numbers and lifecycle times, filtered by group, source, policy and state, paged, as text or as one JSON object, without any body or excerpt. Only published documents SHALL be listed unless other states are asked for.

#### Scenario: List published documents
- **WHEN** an administrator runs kh document list --json
- **THEN** the published documents are listed in the same order on every run, with a next id when more exist and no body text

#### Scenario: Withdrawn and draft only on request
- **WHEN** the command is run with --state withdrawn or --state draft
- **THEN** documents of that state are listed, which the default listing leaves out

### Requirement: Destructive document commands need a preview
The system SHALL provide kh document withdraw and kh document purge for explicit document ids, only for an administrator named with --by, and SHALL change nothing unless --confirm carries the digest of a preview made with --dry-run that still matches the documents. Their output SHALL be one JSON line without titles or source references.

#### Scenario: Preview changes nothing
- **WHEN** a command is run with --dry-run
- **THEN** it prints the digest and what would change, and nothing is written

#### Scenario: Changed since the preview
- **WHEN** a listed document gained a revision or changed state after the preview
- **THEN** the command with the old digest changes nothing and says to preview again
