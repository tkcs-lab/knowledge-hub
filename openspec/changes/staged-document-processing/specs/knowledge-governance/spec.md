## ADDED Requirements

### Requirement: Evidence cannot be forged by the worker
The system SHALL let the processing role add assessments but not change or delete them, and SHALL let only the governance functions write promotions, grants and queue controls.

#### Scenario: Worker role
- **WHEN** the processing role tries to change an assessment, or to write a promotion, a grant or a queue control
- **THEN** the database refuses it

## MODIFIED Requirements

### Requirement: Processed revisions publish with a usable rendition
The system SHALL publish a revision whose content is processed only together with a rendition of its content that passed the quality check or that the approver accepted as degraded, and with the prepared index of that rendition, and SHALL record that rendition in the audit event.

#### Scenario: Approval of a processed revision without a usable rendition is refused
- **WHEN** an approver approves a processed revision whose only rendition failed
- **THEN** nothing is published

#### Scenario: Approver accepts a degraded rendition
- **WHEN** an approver chooses accept degraded for a processed revision whose rendition is degraded
- **THEN** the revision is published with that rendition and the audit event records the rendition and the accepted quality

### Requirement: Administrators purge withdrawn documents
The system SHALL let an administrator purge explicitly listed withdrawn documents, deleting their revisions, recognitions, renditions, assessments, candidates, grants, chunks, conversion and enhancement jobs and stored files and recording an audit event, and SHALL keep the empty withdrawn document until the retention period ends, so that its source reference stays blocked. It SHALL refuse a document that is not withdrawn or is being converted or enhanced.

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

#### Scenario: Purge waits for an enhancement
- **WHEN** an enhancement of the document is running
- **THEN** the purge is refused until it ends or its lease expires

#### Scenario: Late file after a purge
- **WHEN** a worker stores a file of a document that was purged meanwhile
- **THEN** the file is deleted by the next run and no row remains
