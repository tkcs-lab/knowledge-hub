## ADDED Requirements

### Requirement: Snippets of table hits show the matching rows
The system SHALL give a hit whose chunk holds a table a snippet with the column headings, the rows that match the words of the query in their order, and the group row above them, with a sign where rows are left out, of at most 1200 characters. The snippet of every other hit SHALL be the first 400 characters of its chunk.

#### Scenario: Row far down in a chunk
- **WHEN** a query names a row that starts after the first 400 characters of its chunk
- **THEN** the snippet holds that row and the column headings

#### Scenario: No row matches
- **WHEN** a table chunk is found but no row holds a word of the query
- **THEN** the snippet holds the headings and the first whole rows that fit about 400 characters

#### Scenario: Prose hit
- **WHEN** the chunk of a hit holds no table
- **THEN** its snippet is the first 400 characters of the chunk
