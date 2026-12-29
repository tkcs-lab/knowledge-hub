## Why

Issue #162: the extraction of PDF tables and forms can still give a wrong statement without saying so. Headings and group rows on a patterned background are lost, two tables standing close together become one, a group label is bound to the wrong rows, a selected option is stored as not selected, and a label is separated from its value.

## What Changes

- Text on a patterned background is read after the pattern is removed; what stays unreadable is said in the text.
- Two tables that were read as one are separated when the page shows two; group labels written vertically stand in every row of their group.
- A value whose row is doubtful says so beside the value. Nothing is filled in from arithmetic, a schema or nearness.
- Words the page shows and no stored text holds are stored as lines with a note.
- An option of a form is selected or not selected only on evidence for that option; otherwise it is unclear.
- Answers say when the options or labels of a form are not confirmed, apart from tables.
- A number read by OCR is read twice and, when in doubt, stated as not confirmed.
- An extraction with missing content or a possibly wrong binding waits for an approver.
- The change builds on the form evidence of issue #161.

## Capabilities

### Modified Capabilities
- `document-indexing`: patterned backgrounds, separate tables, group labels, doubtful rows, lost text, form options, the hold rule and the figures.
- `mcp-search-and-read`: the flag of an uncertain form.

## Impact

No migration, no setting and no new dependency. The converter version changes, so every configuration hash changes and the corpus is converted again. The hub is upgraded before the converter.
