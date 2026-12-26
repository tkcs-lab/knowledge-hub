## ADDED Requirements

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
