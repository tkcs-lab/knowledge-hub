# document-indexing Specification

## Purpose
Document indexing turns the Markdown files of the configured Forgejo repositories into searchable documents and chunks in the hub. It covers the push webhook that triggers a sync, the frontmatter rules every canonical document must satisfy, supersede resolution, the technical-document tier (T0a) read from technical repositories, and the operator commands kh lint, kh rebuild and kh check.

## Requirements

### Requirement: Published revisions are indexed
The system SHALL, when a revision is published, queue an index_document job that reads and verifies the revision's content, chunks and embeds it under the group's embedding rule, inserts chunks tagged with the revision, deletes the chunks of the document's other revisions in the same transaction, and resolves supersede links among the published documents of the group.

#### Scenario: Publication replaces chunks
- **WHEN** a new revision of a document is published and the job runs
- **THEN** every chunk of the document belongs to the new revision

### Requirement: Source documents are synced by keys
The system SHALL provide to hub keys `sync_document(source, source_ref, title, body, content_type, labels, source_revision, source_url, review_by, supersedes, derived_from, authority)`, `withdraw_documents(source, source_refs)` and `list_source_documents(source, cursor, limit)`, each limited to the key's policy, its sources and its source_ref prefixes, answering a source_ref outside them as not found.

#### Scenario: Sync of an unchanged document creates no revision
- **WHEN** a key sends the same content and metadata twice
- **THEN** the second call answers unchanged and stores no revision

#### Scenario: Key lists only its own source documents
- **WHEN** a key calls list_source_documents for a source of another policy
- **THEN** the answer is empty

### Requirement: kh reindex rebuilds chunks from stored revisions
The system SHALL provide `kh reindex [--doc ID]`, which queues index_document jobs for every published document (or one), and SHALL report documents without chunks in `kh reindex --check` with exit 1.

#### Scenario: Reindex of a document
- **WHEN** `kh reindex --doc doc:<uuid>` runs for a published document
- **THEN** one index_document job is queued and the command prints "queued 1"

### Requirement: Synced text rules
The system SHALL refuse a sync_document call whose title is empty or multi-line, whose text holds control characters other than tab and newline, bidirectional controls, HTML comments or tags, whose size exceeds KH_MAX_RECORD_BYTES, or whose labels are unknown or archived, storing nothing.

#### Scenario: Synced document with control characters is refused
- **WHEN** a sync_document body contains a bidirectional control character
- **THEN** the call fails with the bad-text error and nothing is stored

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
The system SHALL provide `kh reprocess`, which queues a conversion with the current configuration for the published content and for each other content of a pending revision, when none exists. A passed rendition of the published revision SHALL become active in one transaction with a `rendition_activated` audit event, without a new revision or approval, and its prepared chunks SHALL replace the document's chunks. A result of the second recognition SHALL NOT become active this way.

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

### Requirement: Chunks of processed documents carry source locations
The system SHALL store for every chunk of a rendition its rendition, its first and last page, its heading path and, when the converter reports them, the table identifier and the bounding boxes. Every chunk of a table SHALL hold whole rows under the column headings of that table and say which part of a split table it is. No chunk SHALL exceed the token budget, and no word or cell SHALL be lost or invented.

#### Scenario: Table chunk keeps its header
- **WHEN** a PDF with a table longer than one chunk is processed
- **THEN** every chunk of that table holds the table's header row above its rows

#### Scenario: Value keeps its row and headings
- **WHEN** a table with prior and new amounts, annual and monthly fields and dates is processed
- **THEN** in the chunk that holds a row, each value stands under its own column heading, joined headings included

#### Scenario: Empty cells stay empty
- **WHEN** a table row has empty cells
- **THEN** the stored text and the chunks hold no value in those cells

#### Scenario: Value with a less-than sign
- **WHEN** a table cell, or the text beside a table, holds a value such as `<LOQ`
- **THEN** the stored text and the chunks hold that value, its less-than sign written as `&lt;`, and the cells after it

#### Scenario: Group row is repeated
- **WHEN** a classification list with group rows is split between the rows of one group
- **THEN** the later chunk repeats that group's row above its rows

#### Scenario: Name-only row
- **WHEN** a row holds only a name and empty cells
- **THEN** it is stored as a row and no later row takes its name

#### Scenario: Lists side by side
- **WHEN** a table holding lists with the same headings side by side is split by columns
- **THEN** each piece holds columns of one list only

#### Scenario: Column split without recognisable lists
- **WHEN** any other table is split by columns
- **THEN** every piece says that the repeated first column may not identify its values and the table is marked as not confirmed

#### Scenario: Long row or heading
- **WHEN** a row or heading does not fit one piece
- **THEN** each part is labelled or ends with a mark of the cut, and no piece is over the budget

#### Scenario: Table too large to split by rows
- **WHEN** a table is over the cell or chunk limit
- **THEN** its chunks are marked as not split by rows and as uncertain, and no row is dropped

#### Scenario: Several heading rows
- **WHEN** a table has several heading rows
- **THEN** they are joined into one heading above every chunk of the table

#### Scenario: Only full-width cells are group rows
- **WHEN** a cell spans the full width of its table
- **THEN** it is a group row, and no empty cell or neighbouring row gives any row a label

#### Scenario: Split table says what it holds
- **WHEN** a table is split by rows or columns
- **THEN** each chunk says which rows and columns it holds and which part of a row

#### Scenario: Cut heading
- **WHEN** a heading is cut to fit
- **THEN** it is marked as cut

### Requirement: Embedding outages do not exhaust jobs
The system SHALL treat an unreachable embedding service, a timeout, a server error, a missing model and a rate limit as a temporary condition: the index job returns to the queue without using one of its attempts and runs again after a short delay, so the queue drains when the service returns. A wrong embedding size or an unreadable answer SHALL stay a permanent failure that uses attempts.

#### Scenario: Outage then recovery
- **WHEN** the embedding service is down while jobs run and comes back later
- **THEN** the jobs stay queued, none is marked failed, and they finish after the service answers again

#### Scenario: Wrong dimension is permanent
- **WHEN** the embedding service answers vectors of a size other than the configured one
- **THEN** the job fails and uses an attempt

### Requirement: Re-embedding after a model change
The system SHALL let an administrator queue embedding jobs for the records and the published documents whose chunks were embedded with a model other than the configured one, with `kh requeue-embeddings --stale-model`, and `kh reindex` SHALL re-embed all published documents with the configured model. Search SHALL compare vectors only with chunks of the configured model.

#### Scenario: Stale records and documents queued
- **WHEN** records and documents have chunks embedded with another model and `kh requeue-embeddings --stale-model` runs
- **THEN** one embed_record job is queued for each such record and one index_document job for each such document, and for no other

#### Scenario: Models never mixed
- **WHEN** chunks of two models exist
- **THEN** a search uses vector matching against the chunks of the configured model only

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
The system SHALL let an administrator queue again the originals whose newest enrichment failed with `kh reprocess --retry-incomplete`, SHALL activate a passed result of reprocessing without a new approval, and after the settings are turned off again SHALL restore, on the next reprocess, the rendition without descriptions where it passes the quality checks.

#### Scenario: Retry after an outage
- **WHEN** the model answers again and `kh reprocess --all --retry-incomplete` runs
- **THEN** the affected originals are converted again and a passed result becomes active

#### Scenario: Turning the feature off
- **WHEN** descriptions are disabled and reprocess runs for a described document whose native text passes the quality checks
- **THEN** the rendition without descriptions is active again

#### Scenario: Retry and turning off combined
- **WHEN** a retry has succeeded, then the feature is turned off and on again and reprocess runs
- **THEN** the rendition without descriptions is restored, and `--retry-incomplete` does not select that document

#### Scenario: Retry flags combined
- **WHEN** `--retry-failed` and `--retry-incomplete` are given together
- **THEN** the command refuses with exit status 2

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

### Requirement: Damaged characters of a PDF are repaired only on evidence from the file
The system SHALL replace a private-use code of a PDF text layer only by the character that the glyph's known symbol font draws, and SHALL restore a lost or soft hyphen only after a letter, before a letter, a space or the end of the text, where the page draws a hyphen. It SHALL leave every other character unchanged for the check of unreadable text, and a failed repair SHALL NOT fail the conversion.

#### Scenario: Known symbol font in a numeric table
- **WHEN** the percentages of a table stand around an arrow of a known symbol font
- **THEN** the extracted text and the chunks hold the arrow between the unchanged numbers, under the unchanged table headers

#### Scenario: Unknown or mixed symbol font
- **WHEN** a private-use code is drawn by a font that is not known, or two fonts draw the same code in one line
- **THEN** the code stays and is checked like any unreadable character

#### Scenario: Lost hyphen that the page shows
- **WHEN** the hyphen inside a word comes out as a replacement character and the page draws a hyphen there
- **THEN** the word holds a hyphen

#### Scenario: Another sign lost between letters
- **WHEN** a slash, a middle dot or a dash of another size between two letters comes out as a replacement character
- **THEN** the replacement character stays

#### Scenario: Lost character next to a number
- **WHEN** a replacement character or a soft hyphen stands next to a digit
- **THEN** it stays and the numbers are unchanged

#### Scenario: Word split by a soft hyphen
- **WHEN** a word is split over two lines by a soft hyphen that the page shows as a hyphen
- **THEN** the extracted text holds the whole word

#### Scenario: Repair fails
- **WHEN** the repair of a page cannot be done
- **THEN** the page keeps its text, the conversion goes on and the failure is counted

### Requirement: Repairs and remaining damage are recorded as figures
The system SHALL mark a rendition with repaired characters for the reader without changing its state, SHALL record the counts of repairs and their page numbers, and SHALL record the unreadable characters of the extracted Markdown, the chunks and the indexed text apart, with the affected pages and the number of limits reached by scope. No figure SHALL hold document text.

#### Scenario: Repaired document
- **WHEN** every damaged character of a converted PDF was repaired
- **THEN** the rendition is passed with the mark of repaired text and records the counts and the pages

#### Scenario: Document that stays degraded
- **WHEN** a converted PDF is still held after the conversion
- **THEN** the figures show the counts of each text, the pages that hold an unreadable character and the scopes that reached a limit

#### Scenario: Healthy document
- **WHEN** a PDF without a damaged character is converted
- **THEN** its text is unchanged, no repair is recorded and no page is read by OCR for a repair

### Requirement: Column headings are confirmed only by the page that shows them
The system SHALL NOT give a table the column headings of another page, and SHALL NOT bind a row as headings when none was detected; such a table SHALL be marked as not confirmed. A table that may continue the table of the page before, and does not repeat its headings, SHALL be marked as not confirmed in the stored text and in every chunk; when nothing stands between the two tables, no row of it SHALL be bound as column headings. All its cells SHALL be kept.

#### Scenario: Continuation without headings
- **WHEN** a table goes on over the next page without its heading row
- **THEN** the second part has no column headings, its first row is data and it says that it may continue the table of the page before

#### Scenario: No detected headings
- **WHEN** a table has no detected heading row
- **THEN** its first row is stored as data under empty headings and the table says that none were detected

#### Scenario: Independent tables of one shape
- **WHEN** two tables with their own numeric headings stand at the same place on consecutive pages
- **THEN** the second keeps its headings as cells, takes none from the first and is marked as not confirmed

#### Scenario: Clean table and prose
- **WHEN** a document has only prose and tables with headings the page shows
- **THEN** its stored Markdown is Docling's export

### Requirement: Checkboxes drawn in table cells are read from the page
The system SHALL store a box drawn in a table cell of a PDF page as selected, empty or unclear, and only for the one cell that holds it. It SHALL replace text of that cell only when the text was read from the box and the drawn shape explains it. A box that cannot be given to one cell, a limit or a failure SHALL mark the table and SHALL never fail a conversion.

#### Scenario: Drawn boxes
- **WHEN** a list of options shows its selection as drawn boxes
- **THEN** a crossed box is stored as `[x]` and an empty box as `[ ]`

#### Scenario: Box that cannot be judged
- **WHEN** a box holds a number
- **THEN** the number stays in the cell

#### Scenario: Box between two cells
- **WHEN** a drawn box lies in no single column
- **THEN** no cell gets a mark from it and the table says that some checkboxes may not have been read

### Requirement: Doubtful tables are marked with their pages
The system SHALL mark a rendition that has an uncertain table without changing its state, and SHALL record counts and page numbers of uncertain tables and marks. No figure SHALL hold document text. A page whose only text is in a table SHALL count as a page with text.

#### Scenario: Rendition with a doubtful table
- **WHEN** a converted document has a table that is not confirmed
- **THEN** the rendition is passed with the mark for unclear tables, and its figures name the page

#### Scenario: Rendition without a doubtful table
- **WHEN** a converted document has only clear tables
- **THEN** it has no such mark

#### Scenario: Pages holding only a table
- **WHEN** more than a fifth of the pages of a document hold only a table
- **THEN** the rendition is not degraded for pages without text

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
