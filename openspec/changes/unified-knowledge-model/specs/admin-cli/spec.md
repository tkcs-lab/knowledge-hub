## REMOVED Requirements

### Requirement: Settings errors exit 2
**Reason**: Forgejo and technical repositories are removed; documents are governed in the hub.
**Migration**: kh rebuild and kh check become kh reindex; kh repo and kh lint are gone; kh move moves documents in the database.

### Requirement: Maintenance job commands
**Reason**: Forgejo and technical repositories are removed; documents are governed in the hub.
**Migration**: kh rebuild and kh check become kh reindex; kh repo and kh lint are gone; kh move moves documents in the database.

### Requirement: Rebuild command
**Reason**: Forgejo and technical repositories are removed; documents are governed in the hub.
**Migration**: kh rebuild and kh check become kh reindex; kh repo and kh lint are gone; kh move moves documents in the database.

### Requirement: Offline lint
**Reason**: Forgejo and technical repositories are removed; documents are governed in the hub.
**Migration**: kh rebuild and kh check become kh reindex; kh repo and kh lint are gone; kh move moves documents in the database.

### Requirement: Setup plan and apply
**Reason**: Forgejo and technical repositories are removed; documents are governed in the hub.
**Migration**: kh rebuild and kh check become kh reindex; kh repo and kh lint are gone; kh move moves documents in the database.

### Requirement: Label, person and repo admin commands
**Reason**: Forgejo and technical repositories are removed; documents are governed in the hub.
**Migration**: kh rebuild and kh check become kh reindex; kh repo and kh lint are gone; kh move moves documents in the database.

### Requirement: Group admin commands
**Reason**: Forgejo and technical repositories are removed; documents are governed in the hub.
**Migration**: kh rebuild and kh check become kh reindex; kh repo and kh lint are gone; kh move moves documents in the database.

### Requirement: Move items between groups
**Reason**: Forgejo and technical repositories are removed; documents are governed in the hub.
**Migration**: kh rebuild and kh check become kh reindex; kh repo and kh lint are gone; kh move moves documents in the database.

## ADDED Requirements

### Requirement: Settings errors exit 2 for every command
The system SHALL print the error and exit with code 2 when the settings or kh.yaml cannot be loaded for serve, migrate, reindex, daily, requeue-embeddings, knowledge, authority and audit.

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
The system SHALL provide kh move ID --from G --to H --by EMAIL for administrators, moving a record or a document (with all its revisions and chunks, keeping its id) in one database transaction, refusing linked items, equal or inactive groups and an item not in the from group, and recording an audit event.

#### Scenario: Document move keeps its id
- **WHEN** an administrator moves a published document to another group
- **THEN** the document keeps its doc: id, its audience is the target group and an audit event names the administrator

### Requirement: Authority and audit commands
The system SHALL provide `kh authority set ID CATEGORY --by EMAIL` for administrators (any document or record, audited) and `kh audit list [--since DATE] [--action A] [--target ID]` printing audit events as JSON lines.

#### Scenario: Administrator sets authority
- **WHEN** an administrator runs kh authority set on a record with category reference
- **THEN** the record and its chunks carry reference and an audit event with action authority_changed is stored

#### Scenario: Audit list filters by action
- **WHEN** kh audit list --action published runs
- **THEN** only publication events are printed

### Requirement: Knowledge migration command
The system SHALL provide `kh knowledge migrate --plan|--apply`, which turns every document indexed from Forgejo into a published hub document with revision 1 (its current text in S3, provenance repo, path, commit and blob sha), maps T0 to authoritative under the group's people policy and T0a to reference under the policy whose sources contain git:<repo>, keeps chunks and embeddings, refuses to apply while a document or hub key has no policy, and does nothing for documents already migrated.

#### Scenario: Migration imports documents as revision 1
- **WHEN** kh knowledge migrate --apply runs on a database with indexed T0 documents and complete policies
- **THEN** each document is published with revision 1, authority authoritative and unchanged chunks

#### Scenario: Migration is idempotent
- **WHEN** kh knowledge migrate --apply runs twice
- **THEN** the second run reports 0 migrated
