## REMOVED Requirements

### Requirement: Webhook accepts only signed pushes
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories are fed by n8n workflows through sync_document.

### Requirement: Webhook queues an index job for pushes to the main branch
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories are fed by n8n workflows through sync_document.

### Requirement: Technical repository pushes use the default branch
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories are fed by n8n workflows through sync_document.

### Requirement: Frontmatter rules for canonical documents
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories are fed by n8n workflows through sync_document.

### Requirement: Labels and supersedes lists are validated
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories are fed by n8n workflows through sync_document.

### Requirement: Sync selects, rejects and deletes documents
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories are fed by n8n workflows through sync_document.

### Requirement: Supersede resolver links successors
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories are fed by n8n workflows through sync_document.

### Requirement: Technical repositories become T0a documents
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories are fed by n8n workflows through sync_document.

### Requirement: kh lint checks frontmatter offline
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories are fed by n8n workflows through sync_document.

### Requirement: kh rebuild resyncs repositories
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories are fed by n8n workflows through sync_document.

### Requirement: kh check reports drift
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories are fed by n8n workflows through sync_document.

## ADDED Requirements

### Requirement: Published revisions are indexed
The system SHALL, when a revision is published, queue an index_document job that reads and verifies the revision's content, chunks and embeds it under the group's embedding rule, inserts chunks tagged with the revision, deletes the chunks of the document's other revisions in the same transaction, and resolves supersede links among the published documents of the group.

#### Scenario: Publication replaces chunks
- **WHEN** a new revision of a document is published and the job runs
- **THEN** every chunk of the document belongs to the new revision

### Requirement: Source documents are synced by keys
The system SHALL provide to hub keys `sync_document(source, source_ref, title, body, content_type, labels, source_revision, source_url, review_by, supersedes, derived_from, authority)`, `withdraw_documents(source, source_refs)` and `list_source_documents(source, cursor, limit)`, each limited to the key's policy, its sources and its source_ref prefixes, answering a source_ref outside them as not found.

#### Scenario: Sync of an unchanged document creates no revision
- **WHEN** a key sends the same content and metadata twice
- **THEN** the second call answers unchanged and stores no revision

#### Scenario: Key lists only its own source documents
- **WHEN** a key calls list_source_documents for a source of another policy
- **THEN** the answer is empty

### Requirement: kh reindex rebuilds chunks from stored revisions
The system SHALL provide `kh reindex [--doc ID]`, which queues index_document jobs for every published document (or one), and SHALL report documents without chunks in `kh reindex --check` with exit 1.

#### Scenario: Reindex of a document
- **WHEN** `kh reindex --doc doc:<uuid>` runs for a published document
- **THEN** one index_document job is queued and the command prints "queued 1"

### Requirement: Synced text rules
The system SHALL refuse a sync_document call whose title is empty or multi-line, whose text holds control characters other than tab and newline, bidirectional controls, HTML comments or tags, whose size exceeds KH_MAX_RECORD_BYTES, or whose labels are unknown or archived, storing nothing.

#### Scenario: Synced document with control characters is refused
- **WHEN** a sync_document body contains a bidirectional control character
- **THEN** the call fails with the bad-text error and nothing is stored
