## MODIFIED Requirements

### Requirement: Move records and documents between groups
The system SHALL provide kh move ID --from G --to H --by EMAIL for administrators, moving a record or a document (with all its revisions and chunks, keeping its id) in one database transaction, refusing linked items, equal or inactive groups and an item not in the from group, recording an audit event, and refusing a move out of a local-only group without --declassify.

#### Scenario: Document move keeps its id
- **WHEN** an administrator moves a published document to another group
- **THEN** the document keeps its doc: id, its audience is the target group and an audit event names the administrator

#### Scenario: Move out of a local-only group needs declassify
- **WHEN** an item is moved from a local-only group to another without --declassify
- **THEN** the move is refused

## ADDED Requirements

### Requirement: Local client commands
The system SHALL provide kh client create, list, rotate and revoke, writing a new secret once to a file with mode 0600, never listing it, and auditing each change.

#### Scenario: Client is registered by an administrator
- **WHEN** kh client create runs with a name and an https redirect URI
- **THEN** the secret is written once and the database holds only its hash

#### Scenario: Rotation ends tokens
- **WHEN** a client is rotated or revoked
- **THEN** all its tokens stop working
