## Why

The admin panel serves only administrators, while every staff member needs to see their own change proposals, read the approved documents, know what the hub holds and whether it is healthy, and see where each group's data comes from. Today a proposal can only be merged in the git host's own pages, which the owner wants hidden behind the hub.

## What Changes

- The panel signs in any person who passes the provider checks and keeps the administration tabs and routes for the administrators listed in kh.yaml.
- New pages and routes for every signed-in person: their requests with Accept, Decline and Withdraw, a document browser with a Markdown viewer, status, labels, groups and the data sources of each group per tier.
- Accept and Decline run as the person's own account in the git host.
- `propose_doc` and `propose_doc_deletion` can return a dashboard address instead of the git host's address (optional setting).
- Hub keys can carry an optional workflow link.

## Capabilities

### New Capabilities
- `user-dashboard`: the pages and routes for every signed-in person.

### Modified Capabilities
- `admin-panel-and-ops`: sign-in, session, access gate and read API distinguish an ordinary person from an administrator.
- `document-proposals`: the dashboard link as `pr_url` and in `kh move`.
- `caller-authentication`: the optional workflow link on a hub key.
- `configuration`: the optional dashboard address setting.

## Impact

Affects the panel process, the hub settings, the `kh key` command, one database migration (a function and a column) and the docs. No change to what the MCP tools return when the dashboard address is not set.
