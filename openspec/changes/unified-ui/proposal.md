## Why

People reach the hub only through AI assistants, a separate admin panel and an approver page with no script. The owner wants one company-branded web application on the hub's own address where every employee can browse, search and read the knowledge they may read, approvers review, and administrators run the hub, without an assistant and without a second login.

## What Changes

- New capability `web-ui`: one browser application served by `kh serve` at `/`, a browser session after the existing OIDC sign-in, a read-only REST API under `/api/v1` that reads under row-level security, original downloads, reviews, branding and facets from `kh.yaml`, stable document links, and a link to the administration application for administrators.
- `admin-panel-and-ops`: the panel keeps its own address, sign-in and credentials and serves the administration build of the same application instead of its old pages; it audits every operation in `kh.audit_events` and adds processing, key, audit and usage views.
- `knowledge-governance`: approvers review in the application; the server-rendered `/review` pages redirect there.
- `mcp-search-and-read`: hits and `get_doc` carry a `url` to the document in the application; search falls back to full text when the embedder fails.
- `configuration`: the `ui` section of `kh.yaml` and the browser session settings.
- Contribution by people (uploads, authored articles, change proposals) stays out of scope: n8n hub keys remain the only ingress.

## Capabilities

- `web-ui` (new)
- `admin-panel-and-ops` (modified)
- `knowledge-governance` (modified)
- `mcp-search-and-read` (modified)
- `configuration` (modified)

## Impact

A new `web/` frontend built at image build time, new Python modules for the browser session and the REST API, one migration with reader definers, changes to the panel, the review page, the distribution bundle, CI and the docs. MCP tools keep their arguments.
