## ADDED Requirements

### Requirement: Snippets of table hits show the matching rows
The system SHALL give a hit whose chunk holds a table a snippet with the column headings, the rows that match the words of the query in their order, and the group row above them, with a sign where rows are left out, of at most 1200 characters. It SHALL keep the notes about the table and every column, or say that the table is too wide to show. The snippet of every other hit SHALL be the first 400 characters of its chunk.

#### Scenario: Row far down in a chunk
- **WHEN** a query names a row that starts after the first 400 characters of its chunk
- **THEN** the snippet holds that row and the column headings

#### Scenario: No row matches
- **WHEN** a table chunk is found but no row holds a word of the query
- **THEN** the snippet holds the headings and the first whole rows that fit about 400 characters

#### Scenario: Prose hit
- **WHEN** the chunk of a hit holds no table
- **THEN** its snippet is the first 400 characters of the chunk

### Requirement: Answers say when a table is not confirmed
A search hit, a section read and a whole read of a processed document SHALL carry `table_uncertain`: true when a table in the answer has headings or checkboxes that are not confirmed, false when its tables were assessed and no structural uncertainty was detected (which SHALL NOT be presented as verified correctness), and null when there is no table or it was not assessed.

#### Scenario: Uncertain table in an answer
- **WHEN** a search hit or a read holds an uncertain table
- **THEN** the answer says `table_uncertain: true` and the text carries the note

#### Scenario: Extraction from before the check
- **WHEN** the active extraction was made without the check
- **THEN** `table_uncertain` is null

#### Scenario: Nothing detected
- **WHEN** the tables of an answer were assessed and nothing was detected
- **THEN** `table_uncertain` is false, not absent and not a statement that the values are correct
