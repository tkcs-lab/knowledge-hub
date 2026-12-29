## Why

Issue #161: a filled PDF form stays held as incomplete after its broken page was read by OCR. The check compares numbers of characters, so dotted lines to write on make a complete page look incomplete, while a page that lost a sentence or every field value can pass. The second renderer left out the form fields, and the state of checkboxes was not in the text.

## What Changes

- A page read by OCR is judged by the words, field values and signs that were not read, at their place on the page; lines to write on are no text.
- Filled form fields are read with the page, and the state of checkboxes and radio buttons is written beside their label.
- A sign typed in a known symbol font without a character map comes out as that sign, not as a letter.
- Each page read by OCR has its counts and the reasons why it is incomplete.

## Capabilities

### Modified Capabilities
- `document-indexing`: the completeness of OCR recovery, form fields, signs of symbol fonts and the figures.

## Impact

No migration, no setting and no new dependency. The converter version changes, so every configuration hash changes and the corpus is converted again. The hub is upgraded before the converter.
