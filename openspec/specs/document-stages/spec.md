# document-stages Specification

## Purpose
Converted originals are processed in separate, stored and repeatable stages. This capability covers the identity of each result, the publication of text and index together, the token budget of chunks, the daily cleanup of results and the registration of results of earlier conversions.

## Requirements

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

#### Scenario: Registered results are derived again without recognition
- **WHEN** a result was registered as a legacy recognition and the document's profile is another than `legacy-v1`
- **THEN** re-derivation reads the registered native document and never recognizes again, the new text is never clear and is no baseline of a comparison, and re-derivation and re-assessment still skip documents whose own profile is `legacy-v1`
