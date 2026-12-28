## MODIFIED Requirements

### Requirement: Chunks of processed documents carry source locations
The system SHALL store for every chunk of a rendition its rendition, its first and last page, its heading path and, when the converter reports them, the table identifier and the bounding boxes. Every chunk of a table SHALL hold whole rows under the column headings of that table, with several heading rows joined into one; a row that does not fit one chunk SHALL go on in the next chunk under the same headings without losing a word. A chunk SHALL repeat the group row its first row belongs to, and an empty cell SHALL stay empty.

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

## ADDED Requirements

### Requirement: Headings of a continued table are taken over only on evidence
The system SHALL give a table at the top of a page the column headings of the table that ends the page before only when both have the same columns and edges and the first row holds the numbers or dates of the columns below it, and SHALL say so in the stored text and in every chunk. When the first row of a table may be data but this is not proven, the system SHALL keep the row where the converter put it and mark the table as doubtful in the stored text and in every chunk.

#### Scenario: Continuation without headings
- **WHEN** a table of amounts goes on over the next page without its heading row
- **THEN** the rows of the second page carry the headings of the first page and the note that they were repeated, and its first row is data

#### Scenario: Doubtful first row
- **WHEN** a list of words goes on over the next page without its heading row
- **THEN** its text is kept as read, with the note that the first row may be data

#### Scenario: Clean table and prose
- **WHEN** a document has only prose and tables with clear headings
- **THEN** its stored Markdown is the same as without this check

### Requirement: Checkboxes drawn in table cells are read from the page
The system SHALL store a box drawn in a table cell of a PDF page as selected, empty or unclear, from the drawn shape alone, and SHALL leave a cell unchanged when the file holds text for it or no single box is found. A failure or a limit of this reading SHALL never fail a conversion.

#### Scenario: Drawn boxes
- **WHEN** a list of options shows its selection as drawn boxes, in a text PDF or a scan
- **THEN** a crossed box is stored as `[x]` and an empty box as `[ ]`

#### Scenario: Box that cannot be judged
- **WHEN** the cell of a scan holds a box and a digit
- **THEN** the digit stays and the cell is marked `[unclear mark]`

### Requirement: Doubtful tables are marked with their pages
The system SHALL mark a rendition with a doubtful table or an unclear box for the reader without changing its state, and SHALL record how many tables took over headings, how many are doubtful, how many boxes were read or unclear, and the pages of the tables. No figure SHALL hold document text.

#### Scenario: Rendition with a doubtful table
- **WHEN** a converted document has a table whose first row may be data
- **THEN** the rendition is passed with the mark for unclear tables, and its figures name the page

#### Scenario: Rendition without a doubtful table
- **WHEN** a converted document has only clear tables
- **THEN** it has no such mark
