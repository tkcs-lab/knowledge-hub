## Why

Diagrams, charts and screenshots give only their text and captions, so facts that exist only in a picture cannot be found (issue 130).

## What Changes

- An administrator can turn on picture descriptions from a local vision model, for named groups. Off by default.
- Descriptions are marked as AI-generated in the extracted text, in search hits, in get_doc and in the web application.
- A file with no text of its own is held for review.
- Reprocessing can retry failed descriptions, and turning the feature off again restores the text without them.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `document-indexing`: descriptions, their status, holding rules, retry and rollback.
- `distribution`: the configuration, the model gate and its network.
- `mcp-search-and-read`: AI content is marked.
- `web-ui`: AI content is shown.

## Impact

Converter, a new gate service, hub processing job, search and read answers, web application, deployment configuration. No database migration.
