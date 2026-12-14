## Why

Issue #116: AI frontends such as Open WebUI must be able to consume the hub's knowledge through the MCP server that already exists, with citations a person can follow and with the hub still deciding who sees what. Today a search hit has no revision number or link into the hub, the lifecycle of an item must be derived from two flags, a hit cannot be narrowed to one section, there is no per-call audit line, no readiness endpoint, and nothing keeps a group away from AI clients the organisation has not approved.

## What Changes

- Hits and `get_doc` answers carry citation fields: a link into the hub, the revision, the authority rank, a lifecycle word, dates and a ready-made citation text.
- `get_doc` can return one section of a document.
- The MCP server sends instructions that tell a client how to cite and how to treat content.
- Every tool call writes one structured audit line with a request id; tool latency gets histogram buckets; a readiness endpoint and a panel check show the state of the MCP service.
- Hits per call, the size of a returned body and the number of documents a person may open per hour are settings.
- A group may list the clients (by redirect host) through which its content may be read by OAuth tokens.
- A signed-in read page, on only with the browser application, shows one document or record under the person's own groups, so a citation link opens only what the person may read.

## Capabilities

### New Capabilities
- `document-reader-page`: the read page and its sign-in.

### Modified Capabilities
- `mcp-search-and-read`: citation fields, sections, instructions, retrieval limits.
- `caller-authentication`: request ids, the audit line, the open budget, tool metrics.
- `access-control`: the client limit of a group.
- `oauth-server`: tokens remember the redirect host they were issued for.
- `admin-panel-and-ops`: the readiness endpoint and the mcp health check.
- `configuration`: the new settings and the group key.

## Impact

One migration, 0025 (a column on OAuth tokens and two definer functions replaced), new settings, no new container, no new infrastructure. Existing tool names and arguments stay; every new field is added.
