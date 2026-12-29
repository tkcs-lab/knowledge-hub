## MODIFIED Requirements

### Requirement: Chunks of processed documents carry source locations
The system SHALL store for every chunk of a rendition its rendition, its first and last page, its heading path and, when the converter reports them, the table identifier and the bounding boxes. Every chunk of a table SHALL hold whole rows under the column headings of that table, with several heading rows joined into one; a row that does not fit one chunk SHALL go on in the next chunk under the same headings without losing a word. Only a cell that spans the full width of its table SHALL be treated as a group row, and a chunk SHALL repeat the group row its first row belongs to. Empty cells and neighbouring rows SHALL give no row a label. An empty cell SHALL stay empty. A chunk of a split table SHALL say which rows and columns it holds, and which part of a row. A table split by columns SHALL NOT place the identifier of one side-by-side list beside the values of another; when the headings do not show which column identifies which, every piece SHALL say so and the table SHALL be marked as not confirmed. No chunk of a table SHALL exceed the token budget: a table that cannot keep it by rows SHALL be split by lines, marked and counted. A heading that is cut SHALL be marked as cut.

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

## ADDED Requirements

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
