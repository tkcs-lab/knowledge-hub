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

### Requirement: Settings errors exit 2
The system SHALL print the error and exit with code 2 when the settings or kh.yaml cannot be loaded for the serve, migrate, rebuild, check, daily and requeue-embeddings commands, and for setup, key and admin commands that need them.

#### Scenario: Invalid settings
- **WHEN** kh daily runs with an invalid KH_ setting
- **THEN** the exit code is 2 and nothing is run

### Requirement: Maintenance job commands
The system SHALL provide kh daily, kh requeue-embeddings, kh check and kh rebuild as maintenance jobs that connect with the indexer role.

#### Scenario: Daily summary
- **WHEN** kh daily runs
- **THEN** it recomputes stale flags, purges expired sign-in rows, usage events older than KH_USAGE_RETENTION_DAYS and dataset history older than KH_DATASET_HISTORY_DAYS, and prints one summary line starting "stale flags changed:"

#### Scenario: Records purge without a blob store
- **WHEN** kh daily runs without an S3 store configured
- **THEN** the summary line ends with "records purged: skipped (no blob store)"

#### Scenario: Requeue embeddings
- **WHEN** kh requeue-embeddings runs
- **THEN** it queues an embed job for each record without chunks that has no queued job and prints "queued N embed_record jobs"

#### Scenario: Check reports drift
- **WHEN** kh check finds differences between the index and Forgejo
- **THEN** it prints one line per difference and exits 1, and exits 0 when there is none

### Requirement: Rebuild command
The system SHALL provide kh rebuild, which forgets the indexed head and syncs again, optionally limited by --repo, and with --queue and --repo only deletes the head and queues one git_push job.

#### Scenario: Rebuild one repo
- **WHEN** kh rebuild --repo <repo> runs for a configured repo
- **THEN** it prints "rebuilt <repo> at <head>"

#### Scenario: Queue without repo
- **WHEN** kh rebuild --queue runs without --repo
- **THEN** it prints "kh rebuild --queue needs --repo" and exits 2

#### Scenario: Queue already pending
- **WHEN** a queued job, or a running one younger than an hour, exists for the repo
- **THEN** kh rebuild --queue prints "rebuild of <repo> is already queued"

#### Scenario: Unknown repo
- **WHEN** the repo belongs to no group
- **THEN** the command exits 2 with "repo <repo> is in no group" (or "is archived" for an archived group)

### Requirement: Offline lint
The system SHALL provide kh lint FILE..., which checks the frontmatter of each file without settings or config, prints one "<file>: <reason>" line per problem, and exits 1 if any file has a problem.

#### Scenario: Good file
- **WHEN** every file is a valid document
- **THEN** nothing is printed and the exit code is 0

#### Scenario: Bad or missing file
- **WHEN** a file has bad frontmatter or cannot be read
- **THEN** its line is printed (for example "missing frontmatter" or "cannot read file"), all files are still checked, and the exit code is 1

### Requirement: Setup plan and apply
The system SHALL provide kh setup plan and kh setup apply with --config, --only, --prune and --create-bucket, running the steps postgres, labels, tech, forgejo, ollama and s3 in that order, printing change lines prefixed +, ~, -, !, ? or i.

#### Scenario: Plan exit codes
- **WHEN** kh setup plan runs
- **THEN** it exits 0 with no drift, 1 when any +, ~, - or ! line is printed, and 2 on error

#### Scenario: Apply exit codes
- **WHEN** kh setup apply runs and any ! line remains
- **THEN** it exits 2, otherwise 0

#### Scenario: Step failure
- **WHEN** a step raises an error
- **THEN** it prints "setup: <step>: <message>", skips later steps and exits 2, with secrets in the message masked

#### Scenario: Missing credential
- **WHEN** a required credential setting is not set
- **THEN** it prints "setup: <name> is not set" and exits 2

### Requirement: Label, person and repo admin commands
The system SHALL provide kh label, kh person and kh repo subcommands that edit kh.yaml while keeping comments, validate the result, print a diff, and apply the change to the database and Forgejo where needed.

#### Scenario: Dry run
- **WHEN** a mutating command runs with --dry-run
- **THEN** it prints the diff and planned lines and writes nothing

#### Scenario: No-apply
- **WHEN** a mutating command runs with --no-apply
- **THEN** only the file is edited and it prints "kh.yaml changed; run kh setup apply"

#### Scenario: Nothing to change
- **WHEN** the edit changes nothing
- **THEN** it prints "nothing to change" and exits 0

#### Scenario: Missing config file
- **WHEN** neither --config nor KH_CONFIG_FILE is given
- **THEN** it prints "admin: no config file: pass --config or set KH_CONFIG_FILE" and exits 2

#### Scenario: List commands
- **WHEN** kh label list, kh person list or kh group list runs with --json
- **THEN** it prints the entries from the file as a JSON array without touching any service

### Requirement: Group admin commands
The system SHALL provide kh group add, remove, archive, unarchive, member add or remove, approver add or remove and list, and SHALL refuse to remove a group that still has records and require --yes to remove one.

#### Scenario: Remove without confirmation
- **WHEN** kh group remove runs without --yes
- **THEN** it prints the document count and the kept Forgejo repo, and exits 2

#### Scenario: Group still has records
- **WHEN** kh group remove --yes targets a group with records
- **THEN** it refuses with "group <g> still has N records" (when the apply check runs) and leaves kh.yaml unchanged

#### Scenario: Unknown Forgejo account
- **WHEN** kh group add or member add names a login with no Forgejo account
- **THEN** it refuses with "account <login> does not exist in Forgejo; create it first"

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

### Requirement: Move items between groups
The system SHALL provide kh move ID --from G --to H --by EMAIL, which moves a record (rec:<uuid>) at once or a document (doc:<uuid>) with a pull request in the target repo and a removal pull request in the source repo, only for an email listed in admins of kh.yaml.

#### Scenario: Not an administrator
- **WHEN** --by names an email not in admins
- **THEN** it prints "move: <email> is not an administrator" and exits 1

#### Scenario: Record moved
- **WHEN** a live record in group G is moved to an active group H
- **THEN** it prints one JSON line with moved true, and exits 0

#### Scenario: Refused move
- **WHEN** the item is not in the from group, is a technical-repo document, is linked to a replacement, or the groups are equal or not active
- **THEN** it prints "move: <refusal text>" and exits 1

#### Scenario: Removal pull request fails
- **WHEN** the document's add pull request opens but the removal pull request cannot be opened
- **THEN** the JSON line carries a note, the command exits 3, and running it again opens the missing pull request

#### Scenario: Bad arguments
- **WHEN** a group name is not valid or no config is given
- **THEN** it exits 2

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
