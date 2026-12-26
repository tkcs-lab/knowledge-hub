## Why

Issue #139: after a valid change of kh.yaml the public hub stopped listening but never left, because an open client request kept its shutdown pending, so the hub stayed down until a manual restart.

## What Changes

- The restart after a configuration change is bounded: open requests get 10 seconds, running jobs 60 seconds, and the process leaves after 90 seconds in any case.
- The MCP server no longer offers change subscriptions, which never carried an event and never ended.
- The hub services get a stop grace of 100 seconds, so a stop from outside lets a running job finish.

## Capabilities

### Modified Capabilities
- `configuration`: the bounded restart.
- `mcp-search-and-read`: no change subscriptions.
- `distribution`: the stop grace of the hub services.

## Impact

No migration and no new setting. A client that opens a change subscription gets "Method not found".
