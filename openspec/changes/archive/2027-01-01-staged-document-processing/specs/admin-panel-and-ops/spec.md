## ADDED Requirements

### Requirement: Processing controls in the administration
The system SHALL show in the administration the profiles with their effective configuration and problems, the state of each stage per document, the assessments, the enhancement queue and the candidates, and SHALL offer the queue controls and the repetition of one stage with a preview. It SHALL show no document text of a local-only group.

#### Scenario: Edit a profile
- **WHEN** an administrator edits a profile in the advanced editor and it holds a wrong option
- **THEN** the page names the path of the problem and saves nothing

#### Scenario: Preview of a repetition
- **WHEN** an administrator asks to derive all documents again
- **THEN** the page shows the number of documents before anything is queued

#### Scenario: Queue state
- **WHEN** the model runtime is offline
- **THEN** the page says that the queue waits for the runtime and not that it failed
