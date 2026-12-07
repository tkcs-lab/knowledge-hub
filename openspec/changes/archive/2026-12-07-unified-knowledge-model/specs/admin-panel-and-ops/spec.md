## REMOVED Requirements

### Requirement: Read API
**Reason**: Repositories and their rebuild are removed and usage counts move from tiers to authority categories.
**Migration**: The Repos tab and repo.rebuild are gone; usage fields are renamed (outranked_authoritative, asked_for_authoritative).

### Requirement: Pipeline operations in the panel process
**Reason**: Repositories and their rebuild are removed and usage counts move from tiers to authority categories.
**Migration**: The Repos tab and repo.rebuild are gone; usage fields are renamed (outranked_authoritative, asked_for_authoritative).

### Requirement: Usage event logging
**Reason**: Repositories and their rebuild are removed and usage counts move from tiers to authority categories.
**Migration**: The Repos tab and repo.rebuild are gone; usage fields are renamed (outranked_authoritative, asked_for_authoritative).

### Requirement: Usage tool
**Reason**: Repositories and their rebuild are removed and usage counts move from tiers to authority categories.
**Migration**: The Repos tab and repo.rebuild are gone; usage fields are renamed (outranked_authoritative, asked_for_authoritative).

## ADDED Requirements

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
