## ADDED Requirements

### Requirement: Unreadable extracted text is never published
The system SHALL check the normalized extracted text as a whole, by page, by chunk, by table and by heading for unreadable characters, SHALL fail a rendition when a large share of any of these is unreadable and SHALL hold it as degraded when a small share is. A failed rendition SHALL NOT be approved, published or indexed. The stored figures SHALL be counts, shares and page numbers only.

#### Scenario: Mostly unreadable document
- **WHEN** 60.84% of the non-whitespace characters of a converted PDF are replacement characters, under a policy that publishes at once or one that needs an approver
- **THEN** the rendition is failed with the reason `unreadable_text`, the revision stays pending, approving and accepting it are refused and no chunk is stored

#### Scenario: Damage on one page
- **WHEN** one page of a long document is unreadable and the share over the whole document is small
- **THEN** the rendition is failed and the stored figures name the page number

#### Scenario: Damage in only one of the texts
- **WHEN** the chunks are unreadable and the extracted Markdown is clean, or the other way round
- **THEN** the rendition is failed

#### Scenario: A little damage
- **WHEN** a small share of a converted PDF is unreadable, or one formula in a long manual is
- **THEN** the rendition is degraded and an approver can accept it

#### Scenario: Isolated replacement characters
- **WHEN** a Hungarian document with accented letters holds two replacement characters
- **THEN** the rendition is passed and the figures count two

### Requirement: Only checked extractions are approved
The system SHALL refuse the approval of a processed revision with a rendition that was never checked for unreadable characters, and SHALL NOT publish or activate such a rendition without an approver.

#### Scenario: Extraction older than the check
- **WHEN** an approver approves a pending revision with a passed rendition that was made before the check existed
- **THEN** the approval is refused, and the review page says that the document must be reprocessed

### Requirement: Broken PDF text layers are read by OCR
The system SHALL read a PDF page whose text layer is broken by OCR within the same conversion and the same limits of time and memory, SHALL use the text layer of every other page, SHALL check the resulting text like any other, and SHALL record the page numbers, the method and the outcome.

#### Scenario: Page with a broken font
- **WHEN** a PDF is converted whose first page has a font without a usable character map and whose second page is sound
- **THEN** the words, the amounts and the table rows of the first page are correct, the second page keeps its own text and only the first page is recorded as recovered

#### Scenario: Recovery loses text
- **WHEN** the OCR of a broken page returns nothing or far less text than the layer it replaces
- **THEN** the rendition is not passed and the page is recorded as incomplete

#### Scenario: Recovery fails
- **WHEN** the text is still unreadable after the recovery
- **THEN** the rendition is failed with the outcome `not_recovered`, and the original, its digest and an earlier published revision are unchanged

## MODIFIED Requirements

### Requirement: Processed originals publish only with a usable rendition
The system SHALL send every revision whose content type is neither text/markdown nor text/plain to the converter, SHALL store the result as a rendition keyed by document, content hash and processing configuration with its versions, quality metrics and diagnostics, and SHALL leave the revision pending until a rendition that was checked for unreadable text passes the quality check; a passed rendition SHALL then publish the revision when its policy publishes at once, and SHALL let an approver approve it otherwise.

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
The system SHALL provide `kh reprocess`, which queues a conversion with the current configuration only when no rendition with that configuration exists for the published content, does the same for each other content that a pending revision of the published one holds, and SHALL activate a passed rendition of the published revision in one transaction that sets the document's active rendition and writes a `rendition_activated` audit event, without creating a revision or changing the approval, and SHALL then replace the document's chunks with that rendition's chunks.

#### Scenario: Reprocess with a new configuration activates a passed rendition
- **WHEN** the processing configuration changed and `kh reprocess --doc doc:<uuid>` runs and the conversion passes
- **THEN** the document's active rendition is the new one, its revision and approver are unchanged and an audit event `rendition_activated` exists

#### Scenario: Reprocess with an unchanged configuration queues nothing
- **WHEN** `kh reprocess --doc doc:<uuid>` runs and a rendition with the current configuration exists for the published content and for each pending content
- **THEN** the command prints "queued 0"

#### Scenario: Pending update of a published document
- **WHEN** a published document has a pending revision with new content, neither content has a rendition with the current configuration and `kh reprocess --doc doc:<uuid>` runs
- **THEN** the command prints "queued 2" and both contents are converted

#### Scenario: Reprocessing while an update is pending
- **WHEN** a published document has a pending update that publishes by itself and fails, and both contents are reprocessed
- **THEN** the passed rendition of the published content is active

#### Scenario: Failed reprocessing keeps the published text
- **WHEN** the reprocessing of a published document ends with unreadable text
- **THEN** the new rendition is failed, and the active rendition and its chunks are unchanged
