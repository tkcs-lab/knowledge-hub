## ADDED Requirements

### Requirement: Text on a patterned background is read or its loss is said
The system SHALL read text that a scanned PDF page shows on a patterned background after removing the pattern, SHALL mark every table that holds such text as uncertain, and SHALL say in the stored text where such an area could not be read. Reading SHALL be bounded, and a limit SHALL mark the tables of the page.

#### Scenario: Headings on a pattern
- **WHEN** a scanned table has its column headings and group rows on a dotted background
- **THEN** the stored table holds them and says that text was read through a pattern

#### Scenario: Pattern that hides its text
- **WHEN** the pattern is too dense to read the text on it
- **THEN** no text is invented, the stored text says that a part could not be read and the table is uncertain

### Requirement: Separate tables stay separate
The system SHALL separate two tables that were read as one when a full row of words breaks a number or date column of the rows above it and the page shows a second sign of a new table. With one sign only, the table SHALL stay whole and be marked. Each separated table SHALL have its own headings.

#### Scenario: Two tables of one width
- **WHEN** two tables with the same number of columns and different headings stand close together
- **THEN** two tables are stored, each under its own headings

#### Scenario: Row of words in one table
- **WHEN** a table has a row of words under a number column and no second sign
- **THEN** the table is not separated and is marked as uncertain

### Requirement: Group labels written vertically stay with their rows
The system SHALL store a group label written vertically in every row that the ruled lines of its column enclose, and in no other row. Without such lines, or when the label cannot be read, the table SHALL be marked as uncertain.

#### Scenario: Three vertical groups
- **WHEN** a table has vertical labels over groups of two, three and two rows
- **THEN** each row holds the label of its own group

### Requirement: A value with a doubtful row says so
The system SHALL move a value to another row only when it is text of the file itself, a ruled line separates it from the row it was given, it stands on the line of exactly one other row, and that row's cell is empty. A value whose row is doubtful in any other way SHALL stay where it was read with a sign beside it, and the table SHALL be marked as uncertain. The system SHALL NOT fill a cell from arithmetic, from a schema or from a neighbour.

#### Scenario: Subtotal beside an empty option
- **WHEN** a subtotal was given to the empty row above it and a ruled line separates the two
- **THEN** the subtotal stands in its own row and the option above stays empty

#### Scenario: Rows read as one
- **WHEN** two row labels were read into one cell with one value
- **THEN** the value says that its row is not confirmed

#### Scenario: Blank cell
- **WHEN** the page shows nothing in a cell
- **THEN** the cell stays empty and is not marked

#### Scenario: Cell with ink and no text
- **WHEN** the page shows ink in a cell for which no text was read
- **THEN** the cell says that it was not read

### Requirement: Text the page shows is not lost
The system SHALL store words that the page shows and no stored item holds as lines in their printed order with a note, never inside a table cell, except that words read by OCR from a picture which do not stand in rows and columns are counted and not stored. An area whose words stand in rows and columns SHALL be marked as an uncertain table.

#### Scenario: Table taken for a picture
- **WHEN** a table on a dense pattern is taken for a picture
- **THEN** its lines are stored and searchable, with a note and the mark of an uncertain table

#### Scenario: Clean document
- **WHEN** a document has only clear tables, prose and pictures without words
- **THEN** nothing is added and its stored Markdown is Docling's export

### Requirement: Form options take their state from evidence
The system SHALL store an option of a form as selected or not selected only when the form field, a typed sign or the drawn box of that option shows it, and SHALL store it as unclear when there is no evidence or the evidence disagrees. A label and the only value on its line SHALL be stored together; when labels and values cannot be paired they SHALL keep their order and be marked.

#### Scenario: Interactive checkbox
- **WHEN** a form holds a selected and an unselected checkbox field
- **THEN** the first is stored as selected and the second as not selected

#### Scenario: Option without evidence
- **WHEN** an option was recognised and nothing shows its state
- **THEN** it is stored as unclear and never as not selected

#### Scenario: Label and value
- **WHEN** a line holds a label ending in a colon and one value
- **THEN** both are stored in one line in that order

### Requirement: A loss that no text can show is held
The system SHALL hold a rendition for an approver when its extraction lost content that no stored text can say, or when the check of its layout failed. A loss that the stored text shows SHALL only mark the rendition. The figures of the layout check SHALL hold counts and page numbers and no document text.

#### Scenario: Loss without a place
- **WHEN** a part of a page could not be read and no stored text can carry the note
- **THEN** the rendition is degraded and the published text stays as it was

#### Scenario: Loss that the text shows
- **WHEN** every loss is said in the stored text
- **THEN** the rendition is passed with its mark

## MODIFIED Requirements

### Requirement: Checkboxes drawn in table cells are read from the page
The system SHALL store a box drawn in a table cell of a PDF page as selected, empty or unclear, and only for the one cell that holds it. It SHALL replace text of that cell only when the text was read from the box and the drawn shape explains it. A box that cannot be given to one cell, a limit or a failure SHALL mark the table and SHALL never fail a conversion. A table without a box on its page area SHALL NOT be marked for its boxes, whatever its background.

#### Scenario: Drawn boxes
- **WHEN** a list of options shows its selection as drawn boxes
- **THEN** a crossed box is stored as `[x]` and an empty box as `[ ]`

#### Scenario: Box that cannot be judged
- **WHEN** a box holds a number
- **THEN** the number stays in the cell

#### Scenario: Box between two cells
- **WHEN** a drawn box lies in no single column
- **THEN** no cell gets a mark from it and the table says that some checkboxes may not have been read

#### Scenario: Pattern without a box
- **WHEN** a table without a checkbox stands on a pattern of many small dots
- **THEN** the table says nothing about checkboxes
