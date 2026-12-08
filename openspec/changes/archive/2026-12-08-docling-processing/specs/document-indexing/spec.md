## ADDED Requirements

### Requirement: Originals are uploaded by keys
The system SHALL accept from a hub key whose allowlist holds `upload` one original of at most 50 MiB per request, store it once with its SHA-256 and answer an upload id that only the same key can use once, within 24 hours, in `sync_document(upload=...)`.

#### Scenario: Upload of a PDF under a policy that lists it
- **WHEN** a key whose policy lists application/pdf uploads a PDF and calls sync_document with the upload id
- **THEN** a revision whose content is the uploaded file is stored and the upload cannot be used again

#### Scenario: Upload of another key is refused
- **WHEN** a key names an upload id that a different key created
- **THEN** sync_document answers "unknown upload" and stores nothing

### Requirement: Uploads are checked before they are stored
The system SHALL refuse an upload when the key's document policy does not list its declared content type, when its leading bytes do not match that type, when it is a legacy Office or RTF file, when a ZIP-based file exceeds the archive limits, or when no converter is configured.

#### Scenario: Upload with a type the policy does not list is refused
- **WHEN** a key whose policy lists only text/markdown uploads a PDF
- **THEN** the upload is refused with "no ingestion policy permits this write" and nothing is stored

#### Scenario: Declared type that does not match the bytes is refused
- **WHEN** a key uploads bytes that are not a PDF with the content type application/pdf
- **THEN** the upload is refused with "the file does not match its content type"

#### Scenario: Upload without a converter is refused
- **WHEN** a key uploads a file while no converter is configured
- **THEN** the upload is refused with "document processing is not configured"

### Requirement: Processed originals publish only with a usable rendition
The system SHALL send every revision whose content type is neither text/markdown nor text/plain to the converter, SHALL store the result as a rendition keyed by document, content hash and processing configuration with its versions, quality metrics and diagnostics, and SHALL leave the revision pending until a rendition passes the quality check; a passed rendition SHALL then publish the revision when its policy publishes at once, and SHALL let an approver approve it otherwise.

#### Scenario: Auto policy publishes after a passed rendition
- **WHEN** a key syncs a PDF under a policy with publish auto and the conversion passes the quality check
- **THEN** the revision is published, its chunks belong to that rendition and search finds its text

#### Scenario: Auto policy does not publish before conversion
- **WHEN** a key syncs a PDF under a policy with publish auto and the conversion has not finished
- **THEN** the revision is pending and get_doc of a new document answers not found

#### Scenario: Degraded rendition is held
- **WHEN** the conversion of a PDF returns no text for more than a fifth of its pages
- **THEN** the rendition is degraded, the revision stays pending and the earlier published revision stays searchable

#### Scenario: Failed conversion keeps the published revision
- **WHEN** the conversion of a new revision of a published document fails
- **THEN** the rendition is failed with its reason and the earlier revision's chunks stay unchanged

### Requirement: Reprocessing creates renditions, not revisions
The system SHALL provide `kh reprocess`, which queues a conversion with the current configuration only when no rendition with that configuration exists for the published content, and SHALL activate a passed rendition of the published revision in one transaction that sets the document's active rendition and writes a `rendition_activated` audit event, without creating a revision or changing the approval, and SHALL then replace the document's chunks with that rendition's chunks.

#### Scenario: Reprocess with a new configuration activates a passed rendition
- **WHEN** the processing configuration changed and `kh reprocess --doc doc:<uuid>` runs and the conversion passes
- **THEN** the document's active rendition is the new one, its revision and approver are unchanged and an audit event `rendition_activated` exists

#### Scenario: Reprocess with an unchanged configuration queues nothing
- **WHEN** `kh reprocess --doc doc:<uuid>` runs and a rendition with the current configuration exists for the published content
- **THEN** the command prints "queued 0"

### Requirement: Chunks of processed documents carry source locations
The system SHALL store for every chunk of a rendition its rendition, its first and last page, its heading path and, when the converter reports them, the table identifier and the bounding boxes, and SHALL keep the column headings of a table in every chunk of that table.

#### Scenario: Table chunk keeps its header
- **WHEN** a PDF with a table longer than one chunk is processed
- **THEN** every chunk of that table starts with the table's header row
