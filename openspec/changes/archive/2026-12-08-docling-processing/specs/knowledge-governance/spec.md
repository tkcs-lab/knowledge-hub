## MODIFIED Requirements

### Requirement: Approval publishes exactly the reviewed revision
The system SHALL publish a pending revision only through the review database role, only with the revision's approval digest (SHA-256 over content hash, content type, metadata, base revision, policy and kind), only while the document's published revision equals the revision's base, and only up to the policy maximum; SHALL mark other pending revisions on that base stale. Documents enter the hub only from hub keys, so a submitter is never an approver.

#### Scenario: Approval with a stale base is refused
- **WHEN** a revision is approved after another revision of the same document was published
- **THEN** the approval fails with "the document changed since this proposal; ask for a new proposal" and nothing is published (the revision is marked stale when the other revision is published, not by the refused approval)

#### Scenario: Approval digest mismatch is refused
- **WHEN** an approval carries a digest that differs from the revision's digest
- **THEN** nothing is published

#### Scenario: Approval records submitter and approver
- **WHEN** an approver of the group approves a revision that a hub key submitted
- **THEN** the revision is published and the audit event names the key as submitter and the person as approver

## ADDED Requirements

### Requirement: Processed revisions publish with a usable rendition
The system SHALL publish a revision whose content is processed only together with a rendition of its content that passed the quality check or that the approver accepted as degraded, and SHALL record that rendition in the audit event.

#### Scenario: Approval of a processed revision without a usable rendition is refused
- **WHEN** an approver approves a processed revision whose only rendition failed
- **THEN** nothing is published

#### Scenario: Approver accepts a degraded rendition
- **WHEN** an approver chooses accept degraded for a processed revision whose rendition is degraded
- **THEN** the revision is published with that rendition and the audit event records the rendition and the accepted quality
