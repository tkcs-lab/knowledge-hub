## REMOVED Requirements

### Requirement: Propose a new document
**Reason**: Forgejo and its pull requests are removed; documents live in the hub as revisions governed by ingestion policies (knowledge-governance).
**Migration**: `kh knowledge migrate` imports the current documents; see the requirements added below and in knowledge-governance.

### Requirement: Edit an existing document
**Reason**: Forgejo and its pull requests are removed; documents live in the hub as revisions governed by ingestion policies (knowledge-governance).
**Migration**: `kh knowledge migrate` imports the current documents; see the requirements added below and in knowledge-governance.

### Requirement: Argument rules for proposals
**Reason**: Forgejo and its pull requests are removed; documents live in the hub as revisions governed by ingestion policies (knowledge-governance).
**Migration**: `kh knowledge migrate` imports the current documents; see the requirements added below and in knowledge-governance.

### Requirement: Default review date
**Reason**: Forgejo and its pull requests are removed; documents live in the hub as revisions governed by ingestion policies (knowledge-governance).
**Migration**: `kh knowledge migrate` imports the current documents; see the requirements added below and in knowledge-governance.

### Requirement: Labels on proposals
**Reason**: Forgejo and its pull requests are removed; documents live in the hub as revisions governed by ingestion policies (knowledge-governance).
**Migration**: `kh knowledge migrate` imports the current documents; see the requirements added below and in knowledge-governance.

### Requirement: Supersedes on proposals
**Reason**: Forgejo and its pull requests are removed; documents live in the hub as revisions governed by ingestion policies (knowledge-governance).
**Migration**: `kh knowledge migrate` imports the current documents; see the requirements added below and in knowledge-governance.

### Requirement: Id and open-proposal limits
**Reason**: Forgejo and its pull requests are removed; documents live in the hub as revisions governed by ingestion policies (knowledge-governance).
**Migration**: `kh knowledge migrate` imports the current documents; see the requirements added below and in knowledge-governance.

### Requirement: Failures of the repository host are hidden
**Reason**: Forgejo and its pull requests are removed; documents live in the hub as revisions governed by ingestion policies (knowledge-governance).
**Migration**: `kh knowledge migrate` imports the current documents; see the requirements added below and in knowledge-governance.

### Requirement: Bot writes are confined
**Reason**: Forgejo and its pull requests are removed; documents live in the hub as revisions governed by ingestion policies (knowledge-governance).
**Migration**: `kh knowledge migrate` imports the current documents; see the requirements added below and in knowledge-governance.

### Requirement: Propose deleting a document
**Reason**: Forgejo and its pull requests are removed; documents live in the hub as revisions governed by ingestion policies (knowledge-governance).
**Migration**: `kh knowledge migrate` imports the current documents; see the requirements added below and in knowledge-governance.

### Requirement: Deletion guards
**Reason**: Forgejo and its pull requests are removed; documents live in the hub as revisions governed by ingestion policies (knowledge-governance).
**Migration**: `kh knowledge migrate` imports the current documents; see the requirements added below and in knowledge-governance.

## ADDED Requirements

### Requirement: Propose a new document or a revision
The system SHALL provide `propose_doc(group, id, title, body, review_by, labels, supersedes, derived_from, authority, base_revision, summary)` to people holding the group, under its people policy, storing a pending revision of a new draft document (empty base_revision, unused id) or of the published document with that id, and answering the document id, revision id, state and review URL; empty review_by and authority take the defaults.

#### Scenario: Proposal creates a pending revision
- **WHEN** a member proposes a new document in a group they hold
- **THEN** the answer carries doc:<uuid>, the revision id, state pending and a review URL, and search does not return the document

#### Scenario: Proposal with outdated base is refused
- **WHEN** base_revision is not the document's published revision
- **THEN** the call fails with "the document changed since base_revision"

### Requirement: Propose a withdrawal
The system SHALL provide `propose_withdrawal(id, summary)` to people who can read the document and hold its group, storing a pending withdrawal revision that an approver publishes like content, refusing a document that another item names as successor or replacement and a document with a pending withdrawal.

#### Scenario: Withdrawal proposal
- **WHEN** a member proposes withdrawing a published document
- **THEN** a pending withdrawal revision is stored and the document stays published until an approver publishes the withdrawal

### Requirement: Proposal argument rules
The system SHALL refuse a proposal whose id does not match the document id pattern, whose title is empty or multi-line, whose text holds control characters other than tab and newline, bidirectional controls, HTML comments or tags, whose size exceeds KH_PROPOSE_MAX_BYTES, whose labels are unknown or archived, whose supersedes list breaks the frontmatter rules, or whose caller has KH_PROPOSE_MAX_OPEN pending revisions in the group.

#### Scenario: Proposal with control characters is refused
- **WHEN** a proposal body contains a bidirectional control character
- **THEN** the call fails with the bad-text error and nothing is stored
