## ADDED Requirements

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
