## ADDED Requirements

### Requirement: Stored text on its own tab
The application SHALL show on the document page, on a tab separate from the preview of the original, the text the hub stores for the shown revision: the extracted Markdown of a processed original, or the authored text. It SHALL show the text as its source by default and offer a formatted view of Markdown, SHALL show the extraction state and, when the published revision holds model-generated text, the mark for it, and SHALL render the source as text, never as markup.

#### Scenario: Extracted Markdown of a PDF
- **WHEN** a reader opens the tab "Stored text" of a PDF with a usable extraction
- **THEN** the page shows the extracted Markdown source and its extraction state, and "Show formatted" shows it formatted

#### Scenario: Authored text of an older revision
- **WHEN** a reader opens the tab "Stored text" on the link of a retired revision of an authored document
- **THEN** the page shows the text stored for that revision

#### Scenario: No usable extraction
- **WHEN** a reader opens the tab "Stored text" of a revision whose original has no usable extraction
- **THEN** the page shows "No stored text is available for this revision."
