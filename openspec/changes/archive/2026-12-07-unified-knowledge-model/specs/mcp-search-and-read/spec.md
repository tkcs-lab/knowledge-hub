## REMOVED Requirements

### Requirement: Hybrid search across tiers
**Reason**: The tiers T0, T0a and T3 are replaced by configurable authority categories (knowledge-governance) and the repository fields by revisions.
**Migration**: Callers pass min_authority instead of min_tier and read authority and revision instead of tier, repo, path and blob sha; there is no compatibility period.

### Requirement: Minimum tier and the normative rule
**Reason**: The tiers T0, T0a and T3 are replaced by configurable authority categories (knowledge-governance) and the repository fields by revisions.
**Migration**: Callers pass min_authority instead of min_tier and read authority and revision instead of tier, repo, path and blob sha; there is no compatibility period.

### Requirement: Hit fields
**Reason**: The tiers T0, T0a and T3 are replaced by configurable authority categories (knowledge-governance) and the repository fields by revisions.
**Migration**: Callers pass min_authority instead of min_tier and read authority and revision instead of tier, repo, path and blob sha; there is no compatibility period.

### Requirement: Ranking weights and staleness
**Reason**: The tiers T0, T0a and T3 are replaced by configurable authority categories (knowledge-governance) and the repository fields by revisions.
**Migration**: Callers pass min_authority instead of min_tier and read authority and revision instead of tier, repo, path and blob sha; there is no compatibility period.

### Requirement: Open one item with get_doc
**Reason**: The tiers T0, T0a and T3 are replaced by configurable authority categories (knowledge-governance) and the repository fields by revisions.
**Migration**: Callers pass min_authority instead of min_tier and read authority and revision instead of tier, repo, path and blob sha; there is no compatibility period.

### Requirement: Catalogue listings
**Reason**: The tiers T0, T0a and T3 are replaced by configurable authority categories (knowledge-governance) and the repository fields by revisions.
**Migration**: Callers pass min_authority instead of min_tier and read authority and revision instead of tier, repo, path and blob sha; there is no compatibility period.

## ADDED Requirements

### Requirement: Hybrid search across authority categories
The system SHALL provide a `search` tool that fuses vector and full-text matching over published documents and records, ranks each hit by its fused score times the weight of its authority category, and by default searches every category.

#### Scenario: Default search ranks by authority weight
- **WHEN** an authoritative document, a reference document and an unverified record match equally
- **THEN** they are returned in that order

### Requirement: Minimum authority filter
The system SHALL accept `min_authority` (a category name, default the lowest-ranked) and `authority` (a list of category names, default all) to restrict the searched items, and SHALL, when nothing at or above min_authority matches but lower-ranked items of held groups do, fail with "only items below <min_authority> match; repeat with a lower min_authority to see them".

#### Scenario: Only lower-authority items match
- **WHEN** a search with min_authority authoritative matches only reference items of held groups
- **THEN** it fails with "only items below authoritative match; repeat with a lower min_authority to see them"

### Requirement: Hit fields carry authority
The system SHALL give each hit its id, authority, title, audience, visible labels, source and source_url, revision number (documents), occurred_at and dataset row id (records), score, similarity, stale and outdated flags, and replaced_by.

#### Scenario: Hit carries authority
- **WHEN** a search returns a document
- **THEN** the hit carries its authority and revision number and no tier, repo, path or blob sha

### Requirement: Ranking weights and staleness for every authority
The system SHALL demote stale items, superseded documents and outdated records (when included) by KH_STALE_WEIGHT and documents past their review date by the overdue half-life rule, whatever their authority.

#### Scenario: Overdue document demoted
- **WHEN** a reference document is past its review date and KH_REVIEW_OVERDUE_HALF_LIFE_DAYS is above zero
- **THEN** its score is multiplied by the overdue weight

### Requirement: Open one item with get_doc by revision
The system SHALL answer get_doc for a published document with id, authority, state, audience, visible labels, title, body of the published revision, revision number and id, review date, stale flag, source, source_ref, source_url, provenance (policy, submitter, approver, publication time) and supersede links, and for a record or dataset row as before; a draft, withdrawn, missing or hidden id answers not found.

#### Scenario: get_doc of a document returns authority and revision
- **WHEN** a caller opens a published document of a held group
- **THEN** the answer carries its authority, its revision number and the body of that revision

### Requirement: Catalogue listings without repositories
The system SHALL provide list_labels, list_groups (active groups with approvers and the directory groups they come from, without repositories) and list_authority (the categories with rank and weight) to any signed-in caller, and SHALL no longer provide list_repos.

#### Scenario: list_groups without repositories
- **WHEN** a caller runs list_groups
- **THEN** no group carries a repo or slack_channel field
