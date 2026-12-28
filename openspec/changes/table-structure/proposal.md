## Why

Issue #154: amounts, dates, selected options and group rows of a table lose their headings between the converter and a search answer. The converter reads most tables correctly; the search chunks then break them into loose "row, column = value" text, and a search hit shows only the start of its chunk.

## What Changes

- Every search chunk of a table is a table of whole rows with its column headings, and says which part it is when the table is split.
- Column headings count as confirmed only when the page shows them; otherwise the table says so and nothing is taken from another page.
- A checkbox drawn in a table cell of a PDF is stored as selected, empty or unclear; other text in the cell stays.
- Search and `get_doc` answers say when a table is not confirmed, and a hit in a table shows the matching rows.
- A page that holds only a table counts as a page with text.

## Capabilities

### Modified Capabilities
- `document-indexing`: table chunks, doubtful tables, drawn checkboxes, the mark, the figures and pages holding only a table.
- `mcp-search-and-read`: the snippet of a hit and the flag of an uncertain table.

## Impact

No migration, no setting and no new dependency. The converter version changes, so every configuration hash changes and the corpus is converted again. The hub is upgraded before the converter.
