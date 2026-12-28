## Why

Issue #151: the public and the private address both serve the whole browser application, so people do not know which one is the portal, and the citation page cannot be kept without the application. The private instance already shows shared and confidential knowledge together, so it can be the one portal.

## What Changes

- The browser application with its REST API, the read page behind citations and the MCP endpoint are switched on and off separately on each instance.
- **BREAKING** `deployment.yaml`: the block `local` is now `local_hub`. The old name is refused with a message that says what to do.
- An upgrade can check and install a new `deployment.yaml` that the installed release cannot read.
- The status names the interfaces of each instance.
- A review link leads to the portal when the public instance has no browser application.
- The application on the local instance marks every item as shared or confidential, and the library filters by it.

## Capabilities

### New Capabilities

None.

### Modified Capabilities
- `configuration`: a switch per interface and their checks.
- `document-reader-page`: the read page no longer depends on the browser application.
- `web-ui`: the application is served where it is switched on; confidentiality marks and filter; old document links on an instance without the application.
- `distribution`: `local_hub`, the interfaces per instance, the upgrade with a new configuration file, the status.
- `knowledge-governance`: where a review link leads.

## Impact

Settings, route registration, the deployment configuration and its rendering, `khctl upgrade`, the browser API and application, and the guides. No migration, no new service, no change of an MCP tool contract, of an OAuth issuer or of a classification.
