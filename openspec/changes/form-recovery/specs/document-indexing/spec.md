## ADDED Requirements

### Requirement: Form fields keep their values and states
The system SHALL keep the visible values of the fields of a PDF form when a page is read by OCR, and SHALL write each visible checkbox and radio button beside the text at its place. A state SHALL be definite only when the field value and the appearance agree, else unclear. It SHALL leave out hidden fields and push buttons, and SHALL hold a rendition with an unclear or unplaced button. No script of the file SHALL run.

#### Scenario: Filled form on a page read by OCR
- **WHEN** a PDF form with filled fields, checkboxes and a hidden field has a page with a broken text layer
- **THEN** the text and the chunks hold every visible value and the state of every visible checkbox beside its label, and the value of the hidden field is absent

#### Scenario: Yes and no in one line
- **WHEN** a sound page holds a question with two radio buttons between the words of one line
- **THEN** each state stands before its own word

#### Scenario: State that the file does not show
- **WHEN** a button names a state that the file has no appearance for
- **THEN** it is written as unclear and the rendition is held

#### Scenario: Value against appearance
- **WHEN** the value of a checkbox says off and its appearance says on
- **THEN** it is written as unclear, never as selected, and the candidate replaces no active rendition

#### Scenario: Malformed value on a parent field
- **WHEN** the parent of a group of radio buttons holds a value that is no name
- **THEN** every button of the group is written as unclear and the rendition is held

#### Scenario: Contradicting radio group
- **WHEN** two buttons of a radio group are on, or the group's value fits none of its buttons or differs between them
- **THEN** no button of the group is written as selected or empty, and the rendition is held

#### Scenario: State without a sure place
- **WHEN** a button lies inside a line whose words cannot be told apart
- **THEN** the rendition is held with a reason of its own

### Requirement: Incomplete form evidence fails closed
The system SHALL hold a rendition whose form evidence is incomplete or cannot be checked. When the widgets of a page or the field tree cannot be read in full, it SHALL write no field text and no definite state for that page. It SHALL NOT treat a value it cannot read or check, own or inherited, as absent.

#### Scenario: An annotation that cannot be read
- **WHEN** the widgets of a page with a hidden field cannot all be read
- **THEN** no field text of the page is in the text, the hidden value included, and the rendition is held

#### Scenario: A hidden field that draws outside its place
- **WHEN** the appearance of a hidden field draws its value onto a visible field
- **THEN** the hidden value is in neither the text nor the chunks, also when the page is read by OCR, and the visible values are

#### Scenario: A widget of an optional content layer
- **WHEN** a PDF form has a widget in an optional content layer that its flags show
- **THEN** its text is in neither the text nor the chunks, and the rendition is held

#### Scenario: Hidden fields that cannot be removed
- **WHEN** a PDF has form fields, and a hidden widget cannot be removed from the converted copy or a page cannot be checked for one
- **THEN** the conversion fails and the published text stays

#### Scenario: A widget only one reader lists
- **WHEN** a field's widget is listed by the parser and not by the renderer, or a visible one the other way round
- **THEN** the rendition is held, and the text of a widget that may be hidden is left out

### Requirement: A page read by OCR is judged by what it lost
The system SHALL compare what the OCR read with the places of the characters of the broken text layer, and SHALL hold a rendition with a page that lost a word (beyond single characters under 1%), a character of a number, a form field value or a sign, whatever its number of characters. It SHALL NOT count dots, dashes or underscores drawn as a line as text. It SHALL record for each such page the counts and the reasons, without document text.

#### Scenario: Form with lines to write on
- **WHEN** a broken page holds dotted lines and underscores that are more than a third of its characters, and all its words and field values are read
- **THEN** the page is complete, no text is made from the lines, and the rendition is passed with the mark of recovered text

#### Scenario: Lost sentence behind a high count
- **WHEN** the OCR of a broken page returns more than 0.7 of its characters but misses a sentence
- **THEN** the rendition is not passed, the page is recorded as incomplete with the reason that words were lost, and an active rendition stays active

#### Scenario: Digit missing on a full page
- **WHEN** the OCR of a large broken page misses one digit of one amount
- **THEN** the page is incomplete and the rendition is held, although less than 1% was lost

#### Scenario: Figures of an older converter
- **WHEN** the answer of a converter holds only the two counts of a recovered page
- **THEN** the page is judged by these counts as before

## MODIFIED Requirements

### Requirement: Broken PDF text layers are read by OCR
The system SHALL read a PDF page whose text layer is broken by OCR within the same conversion and the same limits of time and memory, SHALL use the text layer of every other page, SHALL check the resulting text like any other, and SHALL record the page numbers, the method and the outcome.

#### Scenario: Page with a broken font
- **WHEN** a PDF is converted whose first page has a font without a usable character map and whose second page is sound
- **THEN** the words, the amounts and the table rows of the first page are correct, the second page keeps its own text and only the first page is recorded as recovered

#### Scenario: Recovery loses text
- **WHEN** the OCR of a broken page returns nothing or far less than the words of the layer it replaces
- **THEN** the rendition is not passed and the page is recorded as incomplete

#### Scenario: Recovery fails
- **WHEN** the text is still unreadable after the recovery
- **THEN** the rendition is failed with the outcome `not_recovered`, and the original, its digest and an earlier published revision are unchanged

### Requirement: Damaged characters of a PDF are repaired only on evidence from the file
The system SHALL replace a private-use code of a PDF text layer only by the character that the glyph's known symbol font draws, SHALL do so for a letter that only names a code of such a font, and SHALL restore a lost or soft hyphen only after a letter, before a letter, a space or the end of the text, where the page draws a hyphen. It SHALL leave every other character unchanged for the check of unreadable text, and a failed repair SHALL NOT fail the conversion.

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

#### Scenario: Box typed in a symbol font without a character map
- **WHEN** a line starts with a crossed box typed in a known symbol font without a character map and goes on with a word that holds the same letter in a text font
- **THEN** the text holds the crossed box and the word is unchanged
