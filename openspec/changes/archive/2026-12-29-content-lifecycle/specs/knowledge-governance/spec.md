## ADDED Requirements

### Requirement: Administrators withdraw selected documents
The system SHALL let an administrator withdraw explicitly listed documents, drafts included, whatever their policy says about operations and source deletion, without changing the policy or any key, retiring published and pending revisions, deleting their chunks and recording an audit event for each, all or none. Withdrawing a withdrawn document SHALL change nothing. No MCP caller or hub key SHALL be able to do it.

#### Scenario: Withdraw under a keep policy
- **WHEN** an administrator withdraws a document whose policy keeps documents after source deletion
- **THEN** it leaves search and get_doc, the policy is unchanged and a sync of the same source reference is refused

#### Scenario: Withdraw again
- **WHEN** an already withdrawn document is withdrawn again
- **THEN** its withdrawal time is unchanged and no event is recorded

#### Scenario: Administrator withdrawal hides at once
- **WHEN** a document with a pending revision is withdrawn by an administrator
- **THEN** the pending revision cannot be published

### Requirement: Administrators purge withdrawn documents
The system SHALL let an administrator purge explicitly listed withdrawn documents, deleting their revisions, renditions, chunks, conversion jobs and stored files and recording an audit event, and SHALL keep the empty withdrawn document until the retention period ends, so that its source reference stays blocked. It SHALL refuse a document that is not withdrawn or is being converted.

#### Scenario: Purge a withdrawn document
- **WHEN** an administrator purges a withdrawn document
- **THEN** its content and files are gone, other documents are unchanged and the audit events remain

#### Scenario: Purge refuses a published document
- **WHEN** a listed document is published or a draft
- **THEN** nothing is changed

#### Scenario: Purge waits for a conversion
- **WHEN** a conversion of the document is running
- **THEN** the purge is refused until it ends or its lease expires

#### Scenario: Source stays blocked until retention
- **WHEN** a source sends a purged document again before the retention period ends
- **THEN** the write is refused as withdrawn

### Requirement: Stored files of deleted documents are deleted or retried
The system SHALL queue the files of every deleted revision and document, delete a queued file only when nothing references it, and retry a failed deletion until it succeeds.

#### Scenario: Failed delete is retried
- **WHEN** the object store refuses a deletion
- **THEN** the file stays queued, the backup still succeeds and a later run deletes it

#### Scenario: Group removal leaves no files
- **WHEN** a group with documents is removed
- **THEN** the files of those documents are deleted by the next run

## MODIFIED Requirements

### Requirement: Withdrawn documents are purged after retention
The system SHALL, in each `kh daily` run, delete withdrawn documents older than KH_DOCUMENT_PURGE_DAYS with their revisions, chunks and S3 objects, including what an administrator's earlier purge left, clear record replaced_by pointers to them, and record a purge audit event.

#### Scenario: Withdrawn document purged by kh daily
- **WHEN** a document was withdrawn longer ago than KH_DOCUMENT_PURGE_DAYS and kh daily runs
- **THEN** its rows and S3 objects are gone and a record that named it as replacement has an empty replaced_by
