## ADDED Requirements

### Requirement: Enhancement services are optional and separated
The system SHALL offer the enhancement converter and its gate as optional services that are off by default. They SHALL share no network and no credential with the native converter and the picture gate, and only the gate SHALL reach the approved endpoint. Rendering SHALL refuse an incomplete or public route.

#### Scenario: Disabled
- **WHEN** enhancement is not enabled in the deployment configuration
- **THEN** no enhancement service is started and no setting of the hub changes

#### Scenario: Separation
- **WHEN** enhancement is enabled
- **THEN** the two converters share no network, and the token of each service is refused by the other

#### Scenario: Endpoint check
- **WHEN** an operator runs the enhancement check
- **THEN** a synthetic page is sent, the model and the document markup are checked, and only the result is stored

### Requirement: Backup covers all processing results
A backup and its restore SHALL keep recognitions, assessments, indexes, candidates, promotions and the queue consistent with the published documents.

#### Scenario: Restore
- **WHEN** a backup with candidates and a rolled back promotion is restored
- **THEN** search, history and rollback work as before the backup
