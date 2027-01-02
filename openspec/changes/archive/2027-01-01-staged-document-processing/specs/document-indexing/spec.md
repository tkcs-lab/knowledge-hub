## ADDED Requirements

### Requirement: Processing runs in separate stages
The system SHALL store recognition, derived text, assessment and index as separate results and SHALL repeat a later stage from the stored result of the earlier one. An interrupted conversion SHALL continue after its last stored stage.

#### Scenario: New serializer without recognition
- **WHEN** an administrator derives a document again with another serializer or token budget
- **THEN** new chunks exist and no recognizer ran

#### Scenario: New embedding without chunking
- **WHEN** the embedding model changes and a document is indexed again
- **THEN** its stored chunks are embedded again and neither recognition nor chunking ran

#### Scenario: Interrupted conversion
- **WHEN** the worker stops after the recognition was stored
- **THEN** the next run continues with the derivation

### Requirement: Every result has its own identity
The system SHALL tell the configuration of a recognition, an attempt and its result apart, SHALL bind every derived text to one exact result, and SHALL never replace a stored object. A changed original, a partial result and a different answer of a model SHALL each give a result of their own.

#### Scenario: Partial result, then a complete one
- **WHEN** a recognition ended partially and a later attempt with the same configuration succeeds
- **THEN** both results exist, and new texts are derived from the complete one only

#### Scenario: Two different results of one configuration
- **WHEN** two attempts with the same configuration give different documents
- **THEN** both are kept unchanged, and each derived text and assessment names the one it was made from

#### Scenario: Late worker
- **WHEN** a worker finishes an attempt that another worker already took over
- **THEN** its result is not used and its file is deleted

### Requirement: Text and index change together
The system SHALL switch the active text of a converted document and its searchable chunks in one transaction. While the new index is not ready the earlier text and chunks SHALL stay active.

#### Scenario: Search during a change
- **WHEN** searches and reads run while a new text becomes active
- **THEN** each answer comes from the old or from the new text, and never from both

#### Scenario: Embedding is unavailable
- **WHEN** a new text passed and the embedding service is down
- **THEN** the earlier text stays active until the index is ready

#### Scenario: Withdrawal during indexing
- **WHEN** a document is withdrawn while its index is being built
- **THEN** no search finds its text afterwards

### Requirement: Converted text carries an assessment
The system SHALL assess a recognition, and the Markdown, chunks and embedding texts derived from it, by named and versioned checks against their source, SHALL bind the assessment to exactly this derived text and SHALL store the outcome with reasons and places: clear only when every applicable check ran and found nothing, uncertain, or failed. A text without an assessment SHALL be reported as not assessed. An assessment SHALL stay apart from the technical outcome and SHALL never change the text.

#### Scenario: Lost cell
- **WHEN** words of the page lie inside a table and no cell holds them
- **THEN** the assessment is uncertain and names the page and the place

#### Scenario: Missing headings, units or periods
- **WHEN** a table has no confirmed heading or a unit line above it is not part of it
- **THEN** the assessment is uncertain

#### Scenario: Group rows, joined tables and shifted rows
- **WHEN** a group row lost its role, two tables were joined, or a value stands on another row than on the page
- **THEN** the assessment is uncertain and names the place

#### Scenario: State of a control
- **WHEN** the recognized state of a checkbox or option field differs from the field, its appearance or the drawn mark, or is missing
- **THEN** the assessment is uncertain and the state is not reported as empty or selected

#### Scenario: Blank control and blank cell
- **WHEN** a control is not selected, or a cell is empty on the page, and the text says so
- **THEN** no finding is recorded for it

#### Scenario: Valid characters that are wrong
- **WHEN** a digit of the text layer differs from the digit that the page shows
- **THEN** the assessment is uncertain although every character is readable

#### Scenario: Value without its label or heading
- **WHEN** a value lost its label or period, or stands under a heading that is only a column label
- **THEN** the assessment is uncertain

#### Scenario: Fault in the derived text
- **WHEN** the recognition is right and the Markdown, a chunk or its embedding text lost a heading, a row label or the notice about missing headings
- **THEN** the assessment is uncertain and names the place

#### Scenario: Assessment belongs to one text
- **WHEN** a document is derived again
- **THEN** the new text has no assessment until it was checked itself

#### Scenario: Check that could not run
- **WHEN** one applicable check could not run
- **THEN** the assessment is uncertain with that reason and never clear

#### Scenario: Sound document
- **WHEN** a document with correct tables, a sparse matrix, a long progressive table and several heading rows is assessed
- **THEN** its assessment is clear and every cell is exact

#### Scenario: New version of the checks
- **WHEN** the checks change and a document is assessed again
- **THEN** a new assessment exists beside the old one and neither recognition nor chunking ran

### Requirement: Recovery figures without a reference are not a proof
The system SHALL store a recovery figure as unavailable when the earlier text gives no reliable reference, and SHALL NOT count such a figure as a verified recovery.

#### Scenario: Unknown reference
- **WHEN** a page is read by OCR because its text layer is broken and the lost amount is unknown
- **THEN** the figure is unavailable and the assessment is not clear on that account

### Requirement: Assessment compares with the source of each format
The system SHALL assess PDFs, pictures, Word, PowerPoint, Excel and HTML originals by comparing the reading with the original of that format, SHALL fix for each content type and pipeline which checks apply and, for each check that does not apply, the property of the format that it lacks, and SHALL treat an applicable check that gave no answer as not run, never as not applicable. The assessment of a PDF SHALL stay as it was. No check SHALL change a value or name a document.

#### Scenario: Office document and HTML
- **WHEN** a Word, PowerPoint, Excel or HTML original is read with every table cell, heading mark, span and control of its markup in the right place
- **THEN** its assessment is clear, and a lost or moved cell, a lost header mark, a changed span, a joined table, a changed control, a changed heading level or a lost paragraph or digit makes it uncertain

#### Scenario: Picture
- **WHEN** a picture is read by a model and the independent OCR, the drawn lines and the drawn check boxes agree with the reading
- **THEN** its assessment is clear; when it is read by the same OCR engine that the checks would use, the character check does not run and the assessment stays uncertain with that reason

#### Scenario: Inapplicable and not run
- **WHEN** a check applies to a format and could not run, or the converter answers for it that it does not apply
- **THEN** the assessment is uncertain with that reason and never clear, and only a check that the fixed list names as not applicable for the format and pipeline is left out

#### Scenario: Existing assessments after the new check set
- **WHEN** the check set changes to a new quality version
- **THEN** every earlier assessment stays readable, no automatic promotion relies on it, and a new assessment is added without recognition or chunking

#### Scenario: What the comparison leaves out
- **WHEN** a Word, PowerPoint, Excel or HTML original holds page headers and footers, comments, notes, hidden sheets or text inside embedded pictures, or a picture is read under a built-in profile
- **THEN** the first five are not compared and a picture under a built-in profile stays uncertain, because the built-in OCR engine is the one the character check would use; clear still means only that the applicable checks ran and found nothing

#### Scenario: Assessment needs the new check set for an automatic promotion
- **WHEN** an assessment was made before the current quality version
- **THEN** it stays readable and shown, no automatic promotion relies on it, and `kh processing reassess` adds the current one

### Requirement: Chunks respect the token budget
The system SHALL count the tokens of the stored text that is embedded, headings and repeated table headings included, with the tokenizer of the profile, and SHALL hold a text that has a chunk above the budget.

#### Scenario: Budget holds
- **WHEN** long tables and paragraphs are chunked with a budget
- **THEN** no stored embedding text is above it

### Requirement: The daily cleanup completes
The daily job SHALL run to its end when a document has no review date, and SHALL remove expired processing results and their files while kept, shared and published ones stay.

#### Scenario: Daily cleanup
- **WHEN** the daily job runs on an installation with published, promoted, rolled back, partial and withdrawn results and a document without a review date
- **THEN** it completes, exactly the expired results and files are gone, and search, reads and a rollback still work

### Requirement: Old results can be registered
The system SHALL let an administrator register the stored native documents of earlier conversions as recognitions, with a dry run and a way back, without converting, activating or assessing anything, and SHALL continue after an interruption.

#### Scenario: Dry run
- **WHEN** an administrator runs the registration as a dry run
- **THEN** it prints the numbers and changes nothing

#### Scenario: Registration and way back
- **WHEN** the registration runs, is interrupted, runs again and is reverted
- **THEN** published texts, chunks and approvals are unchanged and no registered row remains

#### Scenario: Registered results are not derived yet
- **WHEN** a result was registered as a legacy recognition
- **THEN** it can be indexed again, but no command derives it again, because re-derivation and re-assessment skip documents of the profile `legacy-v1`

## MODIFIED Requirements

### Requirement: Processed originals publish only with a usable rendition
The system SHALL convert every revision that is neither text/markdown nor text/plain and SHALL store the result as a rendition keyed by document, content hash and processing configuration. It SHALL leave the revision pending until a rendition checked for unreadable text passes the quality check, then publish it together with its prepared index when its policy publishes at once, or let an approver approve it.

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

#### Scenario: Approval waits for the index
- **WHEN** an approver approves a revision whose index is not ready
- **THEN** nothing is published and the answer says that the index is being prepared

### Requirement: Reprocessing creates renditions, not revisions
The system SHALL provide `kh reprocess`, which queues a conversion with the current configuration for the published content and for each other content of a pending revision of it, when none exists. A passed rendition of the published revision SHALL become active in one transaction with a `rendition_activated` audit event, without a new revision or approval, and its prepared chunks SHALL replace the document's chunks in the same transaction. A result of the optional second recognition SHALL NOT become active this way.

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
