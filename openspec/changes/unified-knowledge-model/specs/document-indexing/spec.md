## REMOVED Requirements

### Requirement: Webhook accepts only signed pushes
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories push their files with scripts/kh_git_sync.py.

### Requirement: Webhook queues an index job for pushes to the main branch
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories push their files with scripts/kh_git_sync.py.

### Requirement: Technical repository pushes use the default branch
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories push their files with scripts/kh_git_sync.py.

### Requirement: Frontmatter rules for canonical documents
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories push their files with scripts/kh_git_sync.py.

### Requirement: Labels and supersedes lists are validated
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories push their files with scripts/kh_git_sync.py.

### Requirement: Sync selects, rejects and deletes documents
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories push their files with scripts/kh_git_sync.py.

### Requirement: Supersede resolver links successors
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories push their files with scripts/kh_git_sync.py.

### Requirement: Technical repositories become T0a documents
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories push their files with scripts/kh_git_sync.py.

### Requirement: kh lint checks frontmatter offline
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories push their files with scripts/kh_git_sync.py.

### Requirement: kh rebuild resyncs repositories
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories push their files with scripts/kh_git_sync.py.

### Requirement: kh check reports drift
**Reason**: Forgejo is removed; nothing is read from git repositories.
**Migration**: Published revisions are indexed by the index_document job; external Git repositories push their files with scripts/kh_git_sync.py.

## ADDED Requirements

### Requirement: Published revisions are indexed
The system SHALL, when a revision is published, queue an index_document job that reads and verifies the revision's content, chunks and embeds it under the group's embedding rule, inserts chunks tagged with the revision, deletes the chunks of the document's other revisions in the same transaction, and resolves supersede links among the published documents of the group.

#### Scenario: Publication replaces chunks
- **WHEN** a new revision of a document is published and the job runs
- **THEN** every chunk of the document belongs to the new revision

### Requirement: Source documents are synced by keys
The system SHALL provide to hub keys `sync_document(source, source_ref, title, body, content_type, labels, source_revision, source_url, review_by)`, `withdraw_documents(source, source_refs)` and `list_source_documents(source, cursor)`, each limited to the key's policy, its sources and its source_ref prefixes, answering a source_ref outside them as not found.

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

### Requirement: External Git repositories through the push connector
The system SHALL ship `scripts/kh_git_sync.py`, run in a checkout of a Git repository with a hub key, which sends each Markdown file under the given directories with sync_document (source `git:<repo>`, source_ref the path, source_revision the commit) and withdraws the documents whose files are gone.

#### Scenario: Git connector withdraws deleted files
- **WHEN** a file synced earlier is no longer in the checkout
- **THEN** the script calls withdraw_documents with its path
