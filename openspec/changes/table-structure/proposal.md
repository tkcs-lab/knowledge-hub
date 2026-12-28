## Why

Issue #154: amounts, dates, selected options and group rows of a table lose their headings between the converter and a search answer. The converter reads most tables correctly; the search chunks then break them into loose "row, column = value" text, and a search hit shows only the start of its chunk.

## What Changes

- Every search chunk of a table is a table of whole rows with its column headings.
- A table that goes on over a page without its headings gets them back when the page proves it, and says so; a doubtful first row is marked, never replaced.
- A checkbox drawn in a table cell of a PDF is stored as selected, empty or unclear.
- A search hit in a table shows the headings and the matching rows.
- Doubtful tables are marked for the reader with their pages, without changing the state of the extraction.

## Capabilities

### Modified Capabilities
- `document-indexing`: table chunks, continued tables, drawn checkboxes, the mark and its figures.
- `mcp-search-and-read`: the snippet of a hit.

## Impact

No migration, no setting and no new dependency. The converter version changes, so every configuration hash changes and the corpus is converted again. The hub is upgraded before the converter.
