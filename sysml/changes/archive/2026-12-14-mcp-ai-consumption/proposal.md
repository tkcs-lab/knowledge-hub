# mcp-ai-consumption

## Why

Issue #116: AI frontends such as Open WebUI must be able to cite hub knowledge, and a person who follows a citation must land on a page that shows only what they may read. The MCP server, OAuth server and retrieval already exist; the missing part is a page a citation can link to.

## What Changes

- New part def `HubRuntime::ReaderPage`: the read-only document page with its own sign-in.
- `AppWiring` depends on `ReaderPage`; `ReaderPage` depends on `WebSession` (the shared browser sign-in and the application's session key), `AuthOAuth`, `McpTools` (it reuses the document reader), `Ingestion::DirectorySync`, `Adapters::Persistence` and `Adapters::EmbedBlobs`.

## Impact

No new container and no new infrastructure: the page is served by `kh serve` next to the browser application and is on only when that application is on.
