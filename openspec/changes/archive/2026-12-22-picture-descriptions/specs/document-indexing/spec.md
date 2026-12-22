## ADDED Requirements

### Requirement: Picture descriptions are optional and limited to named groups
The system SHALL describe pictures of processed originals only when picture descriptions are enabled, the document's group is in the configured list, and the format is PDF, PowerPoint, PNG, JPEG or TIFF. Otherwise conversion SHALL produce the same text, chunks and configuration identity as without the feature and SHALL make no model request.

#### Scenario: Disabled changes nothing
- **WHEN** picture descriptions are disabled and an original is converted
- **THEN** its text, chunks, quality and configuration identity are those of a system without the feature, and no model request is made

#### Scenario: Group not listed
- **WHEN** a document of a group outside the configured list is converted
- **THEN** no picture of it is sent to the model

### Requirement: Descriptions are marked and kept apart from native text
The system SHALL keep every native chunk unchanged, SHALL add each description as its own chunk with the picture's page and position, marked "[AI-generated picture description, unverified]", SHALL record the model, model revision, prompt identity, outcome and token use without recording the description text in diagnostics, and SHALL NOT raise the document's authority because of a description.

#### Scenario: Native text is unchanged
- **WHEN** a presentation with a diagram is converted with descriptions enabled
- **THEN** every chunk of the disabled conversion exists unchanged and a marked description chunk is added

### Requirement: Enrichment failure keeps the native text
The system SHALL keep the native rendition when a description request fails, times out, is cut off, is empty or malformed, or names another model, SHALL discard that description and SHALL record the enrichment as complete, limited or failed. It SHALL stop asking after two consecutive request failures and SHALL NOT repeat a request on its own.

#### Scenario: Model unavailable
- **WHEN** the model endpoint does not answer and the original has native text
- **THEN** the native rendition is usable and its enrichment is recorded as failed

#### Scenario: Cut-off answer
- **WHEN** the model answers with a finish reason other than a normal stop
- **THEN** that description is discarded and the enrichment is recorded as failed

#### Scenario: Budget reached
- **WHEN** a document has more pictures than the configured limit
- **THEN** the remaining pictures are skipped and the enrichment is recorded as limited

### Requirement: AI-only content waits for review
The system SHALL hold as degraded, with the reason ai_only, a rendition whose native text is empty and that has a description, and SHALL record it as failed, with the reason empty_text, when it has no description.

#### Scenario: Text-free picture is held
- **WHEN** an image without text is converted and described
- **THEN** nothing is published until an approver accepts the degraded text

### Requirement: A failed enrichment does not replace described text
The system SHALL hold as degraded, with the reason enrichment_incomplete, a rendition whose enrichment failed for a picture that the active rendition of the same original describes.

#### Scenario: Reprocess while the model is down
- **WHEN** a document with descriptions is reprocessed and the descriptions fail
- **THEN** the published text keeps its descriptions

### Requirement: Retry and rollback of enrichment
The system SHALL let an administrator queue again the originals whose newest enrichment failed with `kh reprocess --retry-incomplete`, SHALL activate a passed result of reprocessing without a new approval, and after the settings are turned off again SHALL restore, on the next reprocess, the rendition without descriptions where it passes the quality checks. The command SHALL refuse to be combined with `--retry-failed`. After a retry has succeeded, turning the feature off and on again and reprocessing SHALL restore the rendition without descriptions, and `--retry-incomplete` SHALL NOT select that document.

#### Scenario: Retry after an outage
- **WHEN** the model answers again and `kh reprocess --all --retry-incomplete` runs
- **THEN** the affected originals are converted again and a passed result becomes active

#### Scenario: Turning the feature off
- **WHEN** descriptions are disabled and reprocess runs for a described document whose native text passes the quality checks
- **THEN** the rendition without descriptions is active again
