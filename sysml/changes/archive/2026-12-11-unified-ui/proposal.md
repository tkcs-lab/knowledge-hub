# unified-ui

## Why

The hub gets one company-branded browser application (issue #115): a browser session and REST API in `kh serve`, the review API instead of the server-rendered review page, and an administration build served by the panel on its own address.

## What Changes

- HubRuntime: new `WebSession` and `WebApi`; `ReviewPage` becomes the review API of the application.
- Operations: `AdminPanel` serves the administration build and audits its operations.
- New package `WebClient` with `UnifiedApplication` (the `web/` frontend).

## Impact

New dependencies from the web parts to authentication, directory sync, governance, the tools, datasets and the adapters; the panel gains a dependency on Governance (audit).
