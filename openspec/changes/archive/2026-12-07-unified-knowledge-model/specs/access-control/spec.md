## REMOVED Requirements

### Requirement: Group names are restricted
**Reason**: Groups no longer have repositories and the tiers are replaced by authority categories.
**Migration**: The repo column and the tier columns are dropped; the reset migration deletes the pilot documents and records first.

### Requirement: Tiers set trust and visibility of results
**Reason**: Groups no longer have repositories and the tiers are replaced by authority categories.
**Migration**: The repo column and the tier columns are dropped; the reset migration deletes the pilot documents and records first.

### Requirement: Search tier filter respects tiers
**Reason**: Groups no longer have repositories and the tiers are replaced by authority categories.
**Migration**: The repo column and the tier columns are dropped; the reset migration deletes the pilot documents and records first.

### Requirement: Archived groups act as removed
**Reason**: Groups no longer have repositories and the tiers are replaced by authority categories.
**Migration**: The repo column and the tier columns are dropped; the reset migration deletes the pilot documents and records first.

## ADDED Requirements

### Requirement: Group names follow the group pattern
The system SHALL accept a group name only when it starts with a lowercase letter or digit, continues with lowercase letters, digits, underscore or hyphen and is at most 63 characters, and SHALL refuse a caller identity whose audience names do not match before any query runs.

#### Scenario: Invalid group name in the database
- **WHEN** a group row with an uppercase name is inserted
- **THEN** the database rejects it

### Requirement: Authority is inherited by chunks
The system SHALL store on every chunk the authority, audience, labels and stale flag of its owner and SHALL propagate later changes of a document's or record's authority, audience, labels or stale flag to its chunks.

#### Scenario: Chunk carries the owner's authority
- **WHEN** a chunk is inserted for a reference document
- **THEN** the chunk carries authority reference

#### Scenario: Authority change propagates
- **WHEN** a document's authority changes from unverified to authoritative
- **THEN** its chunks carry authoritative

### Requirement: Archived groups hide all their items
The system SHALL treat a group marked archived as held by nobody, so that its documents, revisions and records are hidden from every caller and every write into it is refused, without changing the database.

#### Scenario: Archived group's documents are hidden
- **WHEN** a group is archived
- **THEN** search and get_doc return none of its documents and sync_document into it is refused
