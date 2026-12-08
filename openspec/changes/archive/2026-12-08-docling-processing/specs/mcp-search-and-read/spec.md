## ADDED Requirements

### Requirement: Citations of processed documents
The system SHALL add to every search hit and to get_doc of a document whose content is processed the original's content type, the rendition id, the extraction quality, and for a hit the first and last page and the heading path of the hit's chunk; get_doc SHALL return the extracted Markdown of the active rendition as body and SHALL never return the original's bytes; a caller that cannot read the document SHALL learn none of these fields.

#### Scenario: Hit of a processed document carries its page
- **WHEN** a search matches text on page 7 of a published PDF the caller may read
- **THEN** the hit carries page_from 7, the heading path and the rendition's quality

#### Scenario: get_doc of a processed document returns extracted text
- **WHEN** a caller opens a published document whose original is a PDF
- **THEN** the body is the active rendition's extracted Markdown and the answer names the content type application/pdf
