# unified-portal

## Why

Issue #151: the browser application, the read page and the MCP endpoint become separate switches per instance. The model still says that the read page is on only with the browser application and that reviews happen on the public host.

## What Changes

- `HubRuntime::AppWiring`, `HubRuntime::ReviewPage`, `HubRuntime::ReaderPage`, `HubRuntime::WebApi` and `Operations::Distribution`: the description text only.

## Impact

No part def, port, dependency or connection is added or removed.
