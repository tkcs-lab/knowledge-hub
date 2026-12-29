## Why

Issue #157: administrators cannot list what the hub holds, withdraw content a policy keeps, remove it before retention ends or delete an obsolete dataset without SQL or a reset.

## What Changes

- `kh document list`, `withdraw` and `purge`, and `kh dataset delete`, with a preview and confirmation by digest.
- Stored files of deleted documents are queued and retried until they are gone, also after `kh group remove`.
- A Documents page and dataset deletion in the admin application.

## Capabilities

### New Capabilities

None.

### Modified Capabilities
- `admin-cli`: the document commands.
- `knowledge-governance`: administrator withdrawal and purge, retried file deletion.
- `datasets-and-queries`: dataset deletion.
- `admin-panel-and-ops`: the document list and the destructive operations.

## Impact

Three migrations, the command line, the panel API and the admin application. No change of an MCP tool, a policy, a retention period or the backup format.
