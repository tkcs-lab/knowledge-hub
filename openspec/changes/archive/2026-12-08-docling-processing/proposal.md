## Why

Issue #111: years of company knowledge sit in PDFs, scans, Word, PowerPoint, Excel and HTML files that the hub cannot take today
(documents are UTF-8 Markdown or plain text only). The hub should take such originals, extract their text and structure with an
established open-source converter (Docling) and keep governing them: identity, revisions, authority, approval, access and retrieval.

## What Changes

- Hub keys upload an original (up to 50 MiB) and name the upload in `sync_document`; the original is the revision's content.
- Uploaded originals are converted by a separate converter service into renditions; a rendition passes, is degraded or fails a
  quality check, and only a passed rendition (or one an approver accepted) makes the revision publishable and searchable.
- Reprocessing an unchanged original creates a new rendition, never a new revision; a passed one replaces the active one.
- Approval binds to the revision and to the rendition the approver saw.
- Search hits and get_doc of processed documents carry page and section locations and the rendition's quality.
- Markdown and plain text documents keep the current path.

## Capabilities

### New Capabilities
- none

### Modified Capabilities
- `document-indexing`: upload of originals, renditions, quality hold, reprocessing, chunk locations.
- `knowledge-governance`: approval of processed revisions binds the rendition.
- `mcp-search-and-read`: citation fields of processed documents.
- `configuration`: converter settings.

## Impact

New migrations, a new upload route on the public host for hub keys, a new job lane, a new converter container image, the review
page, `get_doc` and `search` answers, `kh reprocess` and `kh renditions`.
