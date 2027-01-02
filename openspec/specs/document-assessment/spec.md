# document-assessment Specification

## Purpose
A converted text carries an assessment that says what the checks found against the original of its format. This capability covers the checks, the meaning of clear, recovery figures and which checks apply to each format and pipeline.

## Requirements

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
