# Plan 115: one company-branded Knowledge Hub application

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** An employee opens the hub's address (for example `https://knowledge.company.com`), signs in with the corporate Google or Keycloak account and lands in a branded application. They browse the Library by product, region or topic, search, open a document to read its extracted text or PDF, see authority, lifecycle, revisions and processing state, and download the original. Approvers review pending revisions there. Administrators follow an Administration link to the same application served by the panel on its own address.

**Scope:** A new `web/` frontend (React, TypeScript, Vite, Mantine, TanStack Table, PDF.js, react-markdown) built into the image; a browser session, REST API and branded page in `kh serve`; the panel serves the admin build, audits every operation and gains processing, key, audit and usage views; `ui` branding and facets in `kh.yaml`. MCP answers gain document links and search gains `mode` with a keyword fallback; `review_url` points to `/reviews/<uuid>`. The review page and old panel pages are retired, `KH_REVIEW_KEY_FILE` is dropped, `hub.review_page` becomes `hub.web_app`, and operators register `/auth/callback` at the IdP. Uploads and authored articles are not built; no Docling interface is added.

**Security:** The public process gains a session cookie, a REST API and a page showing untrusted content. Reads run under row-level security, writes need the hub origin and a session-bound token, decisions need a sign-in younger than an hour, the page allows no inline or evaluated script, and admin power stays in the panel on its own address (3.4, 3.6, 3.12).

**Performance:** Lists and search are paged on the server (at most 100 rows); at most 4 original downloads run at a time per process.

**Review focus:** the separate admin origin and its sign-in (3.4); the session, CSRF and fresh sign-in rule (3.6); the content security policy with Mantine's style nonce (3.12); revision history after a group move (3.9); the keyset cursor of the Library (3.7).

## 1. Goal

Issue: https://github.com/tkcs-lab/knowledge-hub/issues/115. Today people reach the hub only through AI assistants, the approver page `/review` and, for administrators, the panel on a loopback port. After this plan every employee has one branded browser application on the hub's address that is useful without an AI model: browse, filter, search, read and download what they may read, see authority and lifecycle, and follow stable links that MCP answers now carry. Approvers review there. Administrators use the same application, served by the panel on its own address, for everything the panel did plus processing, hub keys, audit and usage counts. The prototype stage (phases p1 to p13) ends with a human gate so the owner approves the structure before the production phases start.

### Owner decisions (2026-12-08, board asks a-c3ffa7cf461f8759 and a-7e5baed1ad793b4d)

| Question | Answer |
|---|---|
| How to cut the plan | The whole program, with a human gate after the prototype |
| Contribution by people | Deferred: no browser uploads, no authored articles, no change proposals; n8n hub keys stay the only ingress |
| Navigation facets | Label prefixes declared in `kh.yaml` (no taxonomy tables) |
| Language | English only; no message catalog |
| Docling UI | None is deployed anywhere |
| Where the admin pages live | Same codebase, look and SSO, served by the panel on its own host name with its own sign-in client and key |

### Requirement classification

- **Confirmed requirements:** one branded application, corporate SSO, permission-aware navigation, Library, search, preview, reviews, processing status and administration in the same application, RLS as the boundary, no new backend or database, Node only at build time, the old UIs retired.
- **Approved decisions:** the frontend stack (React, TypeScript, Vite, Mantine, TanStack Table, Mantine Tree, PDF.js, react-markdown), the Starlette backend, PostgreSQL and S3, the six answers above.
- **Existing constraints:** the panel holds admin credentials and is never mounted in `kh serve` (design.md "Admin panel"); approvals only through `kh_review` and its definers; `kh_app` cannot read revisions or the audit table; `package-lock.json` is protected; uploads are hub-key only.
- **Proposed implementation decisions:** everything in section 3.
- **Optional future capabilities:** contribution (uploads with Mantine Dropzone, MDXEditor authoring, change proposals), editing of policies and authority categories in the UI, saved views per person, hub key creation in the UI, Hungarian, Office originals previewed in their own format.
- **Open questions:** section 5.

## 2. Current state

### 2.1 Frontend inventory

| UI | Where | What it offers | Auth |
|---|---|---|---|
| Admin panel | `src/knowledge_hub/panel/` (`build_panel_app` at `panel/app.py:155`), `kh panel serve`, port 8081 bound to 127.0.0.1 by default (`distribution/bundle/compose.yaml:101-120`) | Vanilla ES modules in `panel/static/` (no framework, no vendored library). Tabs Groups, Labels, Datasets, Pipeline, Health (`panel/static/app.js:73`). JSON API `/api/me`, `/api/labels`, `/api/groups`, `/api/authority`, `/api/policies`, `/api/datasets`, `/api/pipeline`, `/api/health`, `POST /api/ops`, `GET /api/ops/{id}` (`panel/api_read.py`, `api_health.py`, `api_ops.py`) | Own OIDC client `KH_PANEL_OIDC_*`, cookie `kh_panel` (8 h, stateless), `admins` re-read per request (`panel/auth.py:244`), Origin + JSON content type on writes (`panel/app.py:108`) |
| Review page | `src/knowledge_hub/review/`, mounted in `kh serve` when `review_enabled` (`settings.py:177`) | Server-rendered HTML, no script: pending list (`review/app.py` `pending`), one proposal with facts, metadata diff, unified text diff (`review/render.py`), extraction block, decision form approve / accept degraded / reject / request changes (`review/actions.py:170`) | Hub OIDC client, cookie `__Host-kh_review` (at most 60 min), `kh_review` pool, CSRF HMAC bound to session, revision, digest and rendition |
| Docling UI | none | `kh-convert` (`src/kh_convert/server.py`) has `GET /v1/info` and `POST /v1/convert`, bearer token, internal network `convert` only; docling-serve was rejected (design.md:319) | n/a |
| Consent page | `/oauth/consent` | The OAuth consent for Claude connectors; stays as it is (not an application page) | OAuth flow |

Panel operations (`panel/ops.py` `OPS` at :500): `label.add|describe|archive|unarchive|remove`, `group.add|archive|unarchive|remove`, `member.add|remove`, `approver.add|remove`, `person.add|remove` (subprocess `kh label|group|person` editing `kh.yaml` with `--if-sha256`), `dataset.create|set|add_column|set_flags|rename_column|drop_column|set_choices`, `item.move`, `documents.reindex`, `health.setup_plan`, `health.index_check` (subprocess), `jobs.retry`, `jobs.reclaim`, `embeddings.requeue` (in process, `panel/pipeline_ops.py:242`). One runner, 300 s limit, 50 jobs kept in memory (`panel/runner.py`). Seven health checks (`panel/health.py`). The JSON audit line per operation goes to stdout only; nothing reaches `kh.audit_events`.

### 2.2 Backend facts the design relies on

- `kh serve` routes: `/mcp`, the OAuth paths, `/oauth/callback`, `/oauth/consent`, `/review*`, `/ingest/upload` (internal only), `/healthz`, `/metrics` (`src/knowledge_hub/app.py:34-48`, `PUBLIC_PATHS`; `auth/hostguard.py` answers 404 on the public host for anything else). There is no REST API for people and no download route.
- Tools hold their logic: `async def fn(call: ToolCall, **args)` in `tools/*.py`; `ToolCall(conn, caller, deps, events)` and `tool_guard` live in `mcp/errors.py:90` and `:122`; `tool_guard` reads the MCP request scope.
- `caller_tx(pool, caller)` (`db/caller_tx.py:15`) sets `kh.audiences`, `kh.sub`, `kh.principal_type`, `kh.policy` transaction-locally on `kh_app`. `Caller` is `auth/claims.py:19`. A person's groups come from `MembershipCache.audiences_for_email` (`directory/store.py`); approver groups from `review/auth.py` `approver_groups` (:127).
- `kh_app` sees documents only when `state = 'published'` and the audience is held (migration 0011:97); it cannot read `kh.document_revisions` (definers `kh.published_revision` 0012/0021) or `kh.audit_events`; it reads `kh.renditions` through document visibility (0019:44) and may call `kh.audit_put`.
- Search (`tools/search.py:114`, `search/sql.py:151`) is hybrid RRF; an `EmbeddingError` is not caught (the call fails); hits carry `id, title, audience, labels, authority, source, source_url, snippet, content_type, heading_path, page_from, page_to, rendition, extraction, stale, outdated, replaced_by, score, similarity`. Filters: `min_authority`, `authority`, `labels` (all), `audience`, `include_outdated`; no date filter.
- `get_doc` (`tools/docs.py:265`) returns the published revision; for a processed original the body is the active rendition's Markdown (`processing/artifacts.read_artifact`), cut at 1 MiB. Originals are never returned by MCP. `revisions/store.read_verified` (:39) buffers a blob and checks its SHA-256.
- Labels are flat (`^[a-z0-9][a-z0-9_.:-]{0,62}$`); `product:ember` is a naming convention only (`deploy/kh.example.yaml:28-31`). There is no product, region or collection table.
- Lifecycle values: document `draft | published | withdrawn`; revision `pending | changes_requested | rejected | stale | published | retired`; rendition `queued | running | passed | degraded | failed | superseded`.
- Derived artifacts: `derived/<doc>/<sha256>/<config hash>/content.md`, `document.json.gz`, `chunks.json.gz` (`processing/artifacts.py:12`); no page or picture images are produced (`kh_convert/worker.py:174-186`).
- Audit actions written today: `submitted, published, rejected, changes_requested, withdrawn, retired, rendition_held, rendition_failed, rendition_activated, moved, purged, authority_changed, policy_denied`. No sign-in, download or admin operation is audited.
- `kh.yaml` is `extra="forbid"` (`config.py:136`); a valid change restarts `kh serve` with exit 75 (`config_watch.py`).
- The image (`Dockerfile`) builds a wheel in `python:3.13-slim` and installs it; there is no Node stage. CI (`.github/workflows/ci.yml`) has jobs `lint`, `test`, `image`, `convert-image`, `distribution`.

### 2.3 Feature migration and consolidation matrix

| Existing function | Current implementation | Current authorization | Target location | Backend kept | Frontend rewritten | Consolidate or remove | Acceptance |
|---|---|---|---|---|---|---|---|
| System overview and health | Panel Health tab, `/api/health` | admins | Admin app: Overview | `panel/health.py`, `/api/health` | yes | merge Health into Overview with the pipeline counters | p10 vitest, p13 e2e `admin-overview` |
| Catalog statistics | Groups tab stats (`panel/stats.py`) | admins | Admin app: Groups and Overview | `stats.py` | yes | keep | p11 vitest |
| Users and groups, people | Groups tab, ops group/member/approver/person | admins | Admin app: Groups, People | ops allowlist, CLI | yes | split People into its own page | p11 vitest, e2e `admin-groups` |
| Directory synchronization | read-only directory refs, health `directory` | admins | Admin app: Groups (refs), Overview (check) | unchanged | yes | keep read-only; sync stays `kh directory sync` | p10 vitest |
| Labels and taxonomy | Labels tab, ops label.* | admins | Admin app: Labels, with the facet prefixes shown | ops, `/api/labels` | yes | keep | p11 vitest |
| Authority categories | `/api/authority` (no UI) | admins | Admin app: Authority and policies (read) | `/api/authority` | new | read-only; editing stays in `kh.yaml` | p12 vitest |
| Ingestion policies | `/api/policies` (no UI), `in_sync` | admins | Admin app: Authority and policies (read, drift) | `/api/policies` | new | read-only | p12 vitest |
| Retrieval weights | in authority categories | admins | Authority and policies | same | new | read-only | p12 |
| Service credentials (hub keys) | CLI `kh key` only | operator | Admin app: Hub keys (list, revoke) | new `/api/keys`, op `key.revoke` | new | creation stays CLI (the secret never passes a browser) | p26 integration, p10 vitest |
| Sources and connectors | none (n8n owns connectors) | n/a | Library facet "Sources" (from `documents.source`) and the document's source panel | read API | new | no connector management (scope boundary) | p18 integration |
| Document processing status | review page extraction block; CLI `kh renditions` | approvers; operator | Document page (readers), Admin app: Processing (admins) | renditions under RLS; new `/api/renditions` | new | keep | p20, p26 |
| Background jobs, failed job recovery | Pipeline tab, ops jobs.retry/reclaim, embeddings.requeue | admins | Admin app: Pipeline | unchanged | yes | keep | p10 vitest |
| Reindexing and reprocessing | op documents.reindex; CLI `kh reprocess` | admins; operator | Admin app: Pipeline (reindex), Processing (reprocess with dry run) | op `documents.reprocess` (new) | new | keep bulk reprocess behind a dry run | p26 |
| Structured dataset admin | Datasets tab, ops dataset.* | admins | Admin app: Datasets | unchanged | yes | add the hidden `set_choices`, `history`, `max_outdated_percent` fields | p11 vitest |
| Structured data for readers | MCP `list_datasets`, `query` | groups | Reader app: Datasets (list, browse rows, filter) | tools reused | new | keep typed tables | p20 |
| Item move | Pipeline tab op item.move | admins | Admin app: Pipeline | unchanged | yes | keep | p10 |
| Usage statistics | MCP `usage` (people) | `kh:read` subset rule | Admin app: Usage (counts per day and kind only) | new `/api/usage` | new | no query text, no hashes | p12 vitest, p26 integration |
| Audit events | CLI `kh audit list` | operator | Admin app: Audit | new `/api/audit` | new | keep | p12 vitest, p26 integration |
| System configuration | `kh.yaml` by hand, `kh setup` | operator | unchanged; Overview shows the config digest and drift | unchanged | n/a | no config editor | n/a |
| Review list and decision | `/review` HTML | approvers | Reader app: Reviews | definers, `kh_review` pool | yes | `/review*` redirects | p22, p28 |
| Sign-in, sign-out | review and panel each their own | per UI | one hub session; the panel keeps its own (silent SSO) | `UpstreamClient` | new | review cookie and key removed | p16, p28 |
| Git and Forgejo admin | none left (`repo.rebuild` removed, design.md) | n/a | n/a | n/a | n/a | nothing to remove | n/a |

The panel's dead branch (`pipeline.js:582` reads `config_sha256` that `/api/pipeline` never returns) disappears with the old pages.

### 2.4 Docling interface inventory

No Docling interface exists. What employees, approvers and operators need from processing is already in the hub's data: rendition state, quality reasons and metrics, diagnostics categories, versions (`kh.renditions`), the extracted Markdown (`content.md`) and citations (pages, heading path). The plan exposes them through the hub's API under RLS and the panel's API, never through the converter. Features that need data the pipeline does not produce (page images, picture extraction, per-table views beyond the Markdown tables, OCR settings per document, live progress) are not built: only controls that the architecture supports.

## 3. Design

### 3.1 Target architecture

```
browser ── https://knowledge.company.com ──> reverse proxy ──> kh serve (public process, kh_app + kh_review + kh_indexer pools)
             /              reader build of web/ (index.html, /assets/*)        holds: hub OIDC client, KH_SESSION_KEY_FILE
             /auth/*        browser sign-in (new)                               never: migrator or admin credentials
             /api/v1/*      REST for people (new), reads under RLS
             /branding/*    files named in kh.yaml ui.branding
             /mcp, OAuth    unchanged
             /review*       redirect to /reviews* (after p28)

browser ── https://kh-admin.company.com (VPN or allowlist) ──> kh panel serve (privileged process)
             /              admin build of web/ (admin.html, /assets/*)         holds: panel OIDC client, panel session key,
             /auth/*        panel sign-in (unchanged)                           kh_indexer + migrator credentials
             /api/*         admin JSON API (unchanged plus new reads), audited

kh serve ── internal network ──> kh-convert (unchanged, no UI)
```

- One codebase `web/` with two Vite entries: `index.html` (reader build) and `admin.html` (admin build). Both share `web/src/shared/` (shell, theme, API client, components). The reader build contains no admin page code; the admin build contains no review decision code.
- The reader application shows administrators an "Administration" link to `KH_ADMIN_URL` (a new hub setting, the panel's public URL). The panel's sign-in uses the same corporate IdP, so with an active IdP session it is silent.
- No new process, database, identity provider or runtime service. Node is needed only in the image build stage and in CI.

### 3.2 Stack compatibility and versions

Checked against the npm registry on 2026-12-08 (`npm view`, run in this session; licences from the package metadata):

| Package | Version | Licence | Note |
|---|---|---|---|
| react, react-dom | 19.3.1 | MIT | Mantine 9 needs ^19.2 |
| @mantine/core, @mantine/hooks, @mantine/notifications | 9.9.0 | MIT | Node >= 22 at build; `MantineProvider` has `getStyleNonce` (checked in the 9.9.0 tarball); Box styles are set through React's style property (CSSOM), which a CSP does not block |
| @tanstack/react-table | 9.3.1 | MIT | headless; server-side paging, sorting, column visibility |
| @tanstack/react-query | 5.108.7 | MIT | API caching and request state; no other state library |
| react-router | 8.5.3 | MIT | client routes |
| pdfjs-dist | 6.5.438 | Apache-2.0 | CVE-2024-4367 was fixed in 4.2.67; open it with `isEvalSupported: false` |
| react-markdown | 10.1.0 | MIT | with remark-gfm 4.0.1 and rehype-sanitize 6.0.0 (both MIT); never rehype-raw |
| diff | 9.0.0 | BSD-3-Clause | line diff for reviews and revision comparison |
| @tabler/icons-react | 3.56.0 | MIT | icons |
| openapi-fetch | 0.17.0 | MIT | typed client from the generated schema |
| typescript | 5.9.3 | Apache-2.0 | 7.0.2 is current, but openapi-typescript (peer `^5.x`) and typescript-eslint (`<6.1`) do not accept it yet |
| vite 8.4.2, @vitejs/plugin-react 6.3.1, vitest 5.1.2, jsdom 31.0.1, @testing-library/react 16.3.3, msw 3.0.10, openapi-typescript 7.13.0, eslint 10.16.0, @eslint/js 10.0.1, typescript-eslint 8.75.0, @types/react 19.3.3, @types/react-dom 19.3.0 | as listed | MIT / Apache-2.0 | build and test only |
| @playwright/test 1.63.0, @axe-core/playwright 4.14.1 | as listed | Apache-2.0 / MPL-2.0 | test only; 1.63.0 matches the browsers installed in the cloud sessions; MPL-2.0 is file-level copyleft on unmodified test tooling, never shipped |

Not used, with the reason:
- **react-diff-viewer-continued 4.4.0** injects `<style>` elements through `@emotion/css` with no nonce, which the page's CSP refuses (3.12). `diff` plus a 100-line Mantine table (`DiffView`) is used instead.
- **MDXEditor 4.6.2 and Mantine Dropzone** belong to contribution, which the owner deferred. Both stay compatible (MIT, React 19 peers) for that later change.
- **@mantine/dates** is not needed: date filters use `TextInput type="date"`.
- **SVAR, FileBrowser and an OpenAPI generator on the server**: rejected by the change request, or not needed (3.8).

The literal `web/package.json` (the owner creates it with its lockfile in mb1):

```json
{
  "name": "kh-web",
  "private": true,
  "version": "0.0.0",
  "type": "module",
  "engines": { "node": ">=22.12" },
  "scripts": {
    "dev": "vite",
    "dev:mock": "vite --mode mock",
    "gen:api": "openapi-typescript openapi.json -o src/shared/api/schema.d.ts && openapi-typescript openapi-admin.json -o src/shared/api/admin-schema.d.ts",
    "lint": "eslint src",
    "typecheck": "tsc --noEmit",
    "test": "vitest run",
    "build": "tsc --noEmit && vite build",
    "e2e": "playwright test",
    "verify": "npm run lint && npm run typecheck && npm run test && npm run build"
  },
  "dependencies": {
    "@mantine/core": "9.9.0",
    "@mantine/hooks": "9.9.0",
    "@mantine/notifications": "9.9.0",
    "@tabler/icons-react": "3.56.0",
    "@tanstack/react-query": "5.108.7",
    "@tanstack/react-table": "9.3.1",
    "diff": "9.0.0",
    "openapi-fetch": "0.17.0",
    "pdfjs-dist": "6.5.438",
    "react": "19.3.1",
    "react-dom": "19.3.1",
    "react-markdown": "10.1.0",
    "react-router": "8.5.3",
    "rehype-sanitize": "6.0.0",
    "remark-gfm": "4.0.1"
  },
  "devDependencies": {
    "@axe-core/playwright": "4.14.1",
    "@eslint/js": "10.0.1",
    "@playwright/test": "1.63.0",
    "@testing-library/react": "16.3.3",
    "@types/react": "19.3.3",
    "@types/react-dom": "19.3.0",
    "@vitejs/plugin-react": "6.3.1",
    "eslint": "10.16.0",
    "jsdom": "31.0.1",
    "msw": "3.0.10",
    "openapi-typescript": "7.13.0",
    "typescript": "5.9.3",
    "typescript-eslint": "8.75.0",
    "vite": "8.4.2",
    "vitest": "5.1.2"
  }
}
```

Every later phase uses `npm --prefix web ci --ignore-scripts`; no phase adds, removes or upgrades a package (a phase that needs one stops with `status=blocked`, see 5).

### 3.3 Information architecture, roles and journeys

The request's tree is simplified to what the hub has. "My Knowledge" and the contribution entries are dropped (deferred), "Document Processing" for readers is a panel on the document plus one list for approvers, and administration leaves the reader application.

Reader application navigation (left sidebar, Mantine `AppShell.Navbar`):

| Entry | Route | Shown when (from `/api/v1/me`) |
|---|---|---|
| Home | `/` | always: recently updated documents, documents due for review in my groups, my pending reviews count |
| Library | `/library` (all), `/library/<facet prefix>/<label>`, `/library/source/<source>`, `/library/group/<group>` | always; sub-entries are the `ui.facets` of `kh.yaml` (e.g. Products, Regions, Topics, Departments), then Sources and Groups |
| Search | `/search?q=` | always (also the header search box) |
| Datasets | `/datasets`, `/datasets/<name>` | when `datasets` is not empty |
| Reviews | `/reviews`, `/reviews/<revision uuid>` | when `approver_groups` is not empty; the badge shows the pending count |
| Administration | external link to `KH_ADMIN_URL` | when `admin` is true |
| Profile menu | header: theme (light, dark, auto), sign out | always |

Document routes: `/doc/<uuid>` (published revision), `/doc/<uuid>/v/<number>` (a published or retired revision), with the tabs Preview, Details, History, Processing; `#page=<n>` opens the PDF preview at page n.

Admin application navigation (served by the panel): Overview (health checks, pipeline counters, config digest and policy drift), Groups, People, Labels, Datasets, Authority and policies, Processing (renditions, reprocess), Pipeline (failed jobs, retry, reclaim, requeue, reindex, move an item), Hub keys, Audit, Usage.

Conceptual roles map onto the existing model, with no new role table:

| Role | In the hub's model | What the UI gives |
|---|---|---|
| Reader | holds a group (effective membership) | Home, Library, Search, document pages, Datasets |
| Contributor, knowledge editor | a hub key bound to a policy (n8n) | nothing new: contribution is deferred; the document page names the source and opens it |
| Domain reviewer | approver of a policy's approver group (`kh.approvers`) | Reviews for those groups only |
| Administrator | email in `admins` of `kh.yaml` | Administration link; the admin application |

Representative journeys (each one an e2e test in p13, on mock data, and a `manual_after` check on a real deployment):
1. **Employee finds a policy**: sign in, Library, Topics, "hr", sort by updated, open the document, read the extracted text, download the original.
2. **Employee checks authority**: Search "travel expenses", filter authority "authoritative", see a superseded document with "Superseded by" linking to the newer one.
3. **Employee opens a link from Claude**: open `/doc/<uuid>#page=7` from an MCP citation; land on the PDF at page 7; a non-member sees "This document does not exist or you cannot open it."
4. **Approver reviews**: Home shows "2 reviews waiting", open one, read the escaped source diff and the metadata diff, see "Extraction degraded: pages_without_text", accept degraded with authority "reference" and a note.
5. **Administrator recovers processing**: Administration, Processing, filter failed, open diagnostics, run "Reprocess failed" as a dry run, then apply.
6. **Administrator adds a person to a group**: People, add, preview the `kh.yaml` diff, apply, watch the restart notice.

### 3.4 Administration on its own address

- The panel keeps its process, credentials, OIDC client (`KH_PANEL_OIDC_*`), session key (`KH_PANEL_SESSION_KEY_FILE`), Host check, Origin check and `admins` rule unchanged. The owner chose this so the public process never holds anything an administrator session can be minted with.
- The panel serves the admin build: `GET /` and every admin client route answer `admin.html` with the CSP of 3.12 (a signed-in administrator; otherwise the existing 302 to `/auth/login`), `GET /assets/<file>` answers the hashed build files without a session (the realpath guard of `panel/app.py:147` reused), and the old `panel/static/` files are deleted in p29. Admin client routes: `/`, `/groups`, `/people`, `/labels`, `/datasets`, `/authority`, `/processing`, `/pipeline`, `/keys`, `/audit`, `/usage`.
- The admin build reads branding from a new panel route `GET /api/ui/config` (same body as the hub's `/api/v1/ui/config`, from the same `kh.yaml`) and `GET /branding/<file>` (same rules as 3.5).
- Deployment: `deployment.yaml` `panel.public_url` is already required when `panel.enabled`; the runbook tells the operator to publish it on a separate host name reachable only from the VPN or an allowlist. The hub gets `KH_ADMIN_URL` (rendered from `panel.public_url`) only to draw the link.

### 3.5 Branding and facets in `kh.yaml`

New optional section, model `UiConfig` in `src/knowledge_hub/config.py` (all `extra="forbid"`):

```yaml
ui:
  branding:
    name: Company Knowledge          # 1-60 printable characters; default "Knowledge Hub"
    short_name: Knowledge            # 1-20; default: name
    primary_color: "#285B86"         # ^#[0-9A-Fa-f]{6}$; default "#285B86"
    secondary_color: "#176958"       # same rule; default "#176958"
    default_theme: light             # light | dark | auto; default auto
    welcome_title: Corporate knowledge in one place   # 0-120; default ""
    welcome_text: Find, read and trust what the company knows.   # 0-500, plain text; default ""
    logo: company-logo.svg           # branding file name or empty
    icon: icon.png
    favicon: favicon.ico
    font_family: "Source Sans 3"     # ^[A-Za-z0-9 -]{1,60}$ or empty (system font stack)
    font_file: source-sans-3.woff2   # branding file name or empty; used only with font_family
  facets:                            # at most 8
    - {prefix: "product:", title: Products}
    - {prefix: "region:", title: Regions}
    - {prefix: "topic:", title: Topics}
```

- A branding file name matches `^[a-z0-9][a-z0-9._-]{0,62}\.(svg|png|ico|woff2)$`. A facet prefix matches `^[a-z0-9][a-z0-9_.-]{0,30}:$`, at least one label of `labels` starts with it, prefixes are unique, a title is 1-40 printable characters. Errors name the key (`ui.branding.primary_color: must be #RRGGBB`), like the other `kh.yaml` errors.
- Branding directory: `KH_BRANDING_DIR` (hub and panel setting), default `<directory of KH_CONFIG_FILE>/branding`. `GET /branding/<name>` answers only a name that `ui.branding` lists, after `realpath` stays inside the directory and is a regular file of at most 512 KiB whose first bytes match its type (`<svg` or `<?xml` for svg, PNG signature, ICO `00 00 01 00`, `wOF2`). Headers: the type's content type, `X-Content-Type-Options: nosniff`, `Cache-Control: public, max-age=300`, `ETag` = SHA-256 of the bytes, and for svg `Content-Security-Policy: sandbox; default-src 'none'; style-src 'unsafe-inline'`. The SVG is only ever used in `<img>`. Anything else answers 404 with an empty body.
- `GET /api/v1/ui/config` (no sign-in needed, it feeds the login page): `{name, short_name, primary_color, secondary_color, default_theme, welcome_title, welcome_text, logo_url, icon_url, favicon_url, font_family, font_url, facets: [{prefix, title}]}` (URLs are `/branding/<name>` or null). The page title and favicon link of `index.html` are filled in by the server (3.12).
- A change to `ui` is a change of the validated config, so `kh serve` restarts with exit 75 as for any `kh.yaml` edit; a changed branding file needs no restart (ETag). All containers must run one image tag because older images refuse the `ui` key (`extra="forbid"`).
- The IdP's own login page is branded at the IdP (Google Workspace or the Keycloak theme), not here; the runbook says so. Open-source notices: `web/scripts/licenses.mjs` (p27) writes `dist/licenses.txt` during the build, with the name, version, licence and licence text of every production dependency read from `node_modules/<name>/package.json` and its `LICENSE*` file; it is served at `/assets/licenses.txt` and linked from the profile menu "Open-source licences".

### 3.6 Browser session, sign-in and CSRF (hub)

New package `src/knowledge_hub/web/`:

- `web/session.py`: routes `GET /auth/login`, `GET /auth/callback`, `POST /auth/logout`, built with the existing `UpstreamClient` (`oauth/upstream.py`) and the hub's `KH_OIDC_*` client, redirect URI `<KH_PUBLIC_URL>/auth/callback` (the operator registers it: ma1). Flow cookie `__Host-kh_web_flow` (600 s, HttpOnly, Secure, SameSite Lax, `Signer` purpose `web-flow`) holding state, nonce and PKCE verifier; the callback answers 200 with a meta refresh to `/` (a Strict cookie is not reliably sent on the redirect that ends a cross-site navigation, design.md "Admin panel"). No `next` parameter. The login page itself is the application's route `/signin` (branded); its button links to `/auth/login`.
- Session cookie `__Host-kh_session`: `Signer` (`websession.py:23`) purpose `web-session`, key `KH_SESSION_KEY_FILE` (at least 32 bytes, a new file, never the review or panel key), payload `{"email", "iat", "exp"}`, HttpOnly, Secure, SameSite Strict, Path `/`, lifetime `KH_SESSION_MINUTES` (15-720, default 480). An `iat` more than 60 s in the future is refused.
- Callback refusals (fixed texts, HTML page with the application's styles): provider error or missing code: 403 "sign-in refused"; bad state: 400 "invalid request"; the person holds no group and is not in `admins`: 403 "you have no access to the knowledge hub". Each successful sign-in writes `kh.audit_put('signed_in', 'u:<email>', '', '{}')` in a `caller_tx` with the person's caller.
- `web/people.py`: `WebUser(email: str, groups: frozenset[str], approver_groups: frozenset[str], admin: bool, iat: int)`, built on every request from the verified cookie: groups `web.membership.current().audiences_for_email(email, web.config.is_active)` (`directory/model.py:44`), approver groups from `approver_groups(membership: Membership, config: KhConfig, email: str) -> frozenset[str]`, the body of `review/auth.py:127` moved here (`review/auth.py` keeps `approver_groups(ctx, email)` as a one-line wrapper calling it with `_membership(ctx), ctx.config`), admin from `admins` of a freshly loaded `kh.yaml` (the panel's rule). A valid cookie of a person who now holds no group and is not an admin is treated as signed out (401 "unauthorized").
- `WebContext` (frozen dataclass in `web/session.py`): `settings, config, signer (Signer(session key)), key, upstream (UpstreamClient for /auth/callback), app_pool, review_pool, membership (MembershipCache), blobs`. `deps.py` builds it next to the review context (`deps.py:146`), with `upstream_for("/auth/callback")`, when `settings.web_enabled`, and stores it as `Deps.web: WebContext | None` (p18).
- The `kh_review` pool: `Settings.review_enabled` becomes `oauth_enabled and db_review_password_file is not None and (review_key_file is not None or web_enabled)` (p18), so REST reviews work without the old key; after p28 it is `web_enabled and db_review_password_file is not None`.
- `web/csrf.py`: token `HMAC-SHA256(session key, "web-csrf|<iat>|<email>")` hex, returned by `/api/v1/me`, sent as `X-KH-CSRF`. Every `POST` under `/api/` and `/auth/logout` needs `Origin` equal to the origin of `KH_PUBLIC_URL`, `Sec-Fetch-Site` absent or `same-origin`, `Content-Type: application/json` (logout: any), and the header compared with `hmac.compare_digest`; otherwise 403 `{"error":"csrf"}`.
- Review decisions also need `now - iat <= KH_REVIEW_SESSION_MINUTES * 60` (setting kept, 5-60, default 60); otherwise 401 `{"error":"reauth"}`, and the application sends the person through `/auth/login` again (a silent IdP round trip when the IdP session is alive).
- REST accepts the session cookie only: an `Authorization` header on `/api/v1/` answers 401 (an OAuth `kha_` token is bound to `/mcp`).
- Settings: `session_key_file: Path | None`, `session_minutes: int = Field(480, ge=15, le=720)`, `admin_url: str | None` (checked with `check_public_url`), `branding_dir: Path | None`, `download_concurrency: int = Field(4, ge=1, le=32)`. `web_enabled` is true when OAuth is on and `session_key_file` is set; when it is false, `/`, `/auth/*` and `/api/v1/*` answer 404 and the hub runs as today. `KH_SESSION_KEY_FILE` shorter than 32 bytes stops start-up with "KH_SESSION_KEY_FILE must hold at least 32 bytes".
- Usage log: REST reads by people are logged like MCP opens and searches (same `usage_events` path, principal type `claude_client` kept for the people who sign in), because they are the same people's interest signal; design.md says so.

### 3.7 REST API v1 (hub)

Conventions: JSON only; errors `{"error": "<code>", "message": "<fixed text>"}` with codes `unauthorized` 401, `reauth` 401, `csrf` 403, `forbidden` 403, `not_found` 404, `bad_request` 400 (message names the field), `proposal_changed` 409, `rate_limited` 429, `internal` 500 (`ref` uuid logged). Every answer `Cache-Control: no-store` except original downloads (`private, max-age=0, must-revalidate` with ETag). Paging: `limit` (1-100, default 50) and an opaque `cursor`, answer `{items, next_cursor}`. Search keeps `search/cursor.py` (offset, capped by `KH_SEARCH_MAX_OFFSET`). The Library list uses a keyset cursor in `web/cursor.py`: payload `{"s": <sort>, "k": [<last sort value or null>, <last uuid>], "f": <sha256 hex of the canonical filter query string>}` as compact JSON, token = base64url(HMAC-SHA256(cursor key, `web-list|<email>|<payload>`) + payload) without padding, key from `KH_CURSOR_KEY_FILE`; keysets `(updated_at, id)` for the updated sorts, `(lower(title), id)` for the title sorts, `(review_by NULLS LAST, id)` for `review_by_asc`; a cursor that fails the MAC, belongs to another sort or filter, or does not decode answers 400 `bad_request` "cursor: invalid". Ids in paths are bare UUIDs. Every handler runs inside `rest_guard` (`web/guard.py`): resolve `WebUser` (401), rate limit with the existing per-caller limiter, open `caller_tx` with `Caller(sub="u:<email>", principal_type="claude_client", email=email, audiences=groups, token_id=None, tools=None, policy=None)`, build `ToolCall`, map `KhError` to the fixed texts, and after the handler call `usage.write_events(deps, caller, call.events)` as the MCP path does.

| Method and path | Answer | Source |
|---|---|---|
| `GET /api/v1/me` | `{email, groups, approver_groups, admin, admin_url, csrf, datasets: [name], session_expires_at}` | `WebUser`, `datasets.catalog.load_catalog` |
| `GET /api/v1/ui/config` | 3.5; no sign-in | `UiConfig` |
| `GET /api/v1/facets` | `{facets: [{prefix, title, values: [{label, count}]}], sources: [{source, count}], groups: [{group, count}], authority: [{name, rank, count}]}`, counts over published readable documents only | SQL on `kh.documents` under RLS |
| `GET /api/v1/documents` | `{items: [DocumentRow], next_cursor}`; filters `labels` (repeatable, all must match), `prefix` + `label`, `source`, `group`, `authority` (repeatable), `stale` (bool), `include_superseded` (bool, default false), `updated_after`, `updated_before` (dates), `q_title` (case-insensitive substring of title or `source_ref`, at most 100 characters); sort `updated_desc` (default), `updated_asc`, `title_asc`, `title_desc`, `review_by_asc` | `read/documents.py:list_documents` |
| `GET /api/v1/documents/{id}` | `DocumentDetail`: the `get_doc` answer without `body`, plus `url`, `superseded_by_title`, `rendition` summary, `history_count` | `tools/docs.py` logic reused |
| `GET /api/v1/documents/{id}/revisions` | `{items: [RevisionRow]}` | `kh.document_history` (3.9) |
| `GET /api/v1/documents/{id}/content?revision=<n>` | `{format: "markdown"|"text", body, truncated, extraction: "passed"|"degraded"|null, rendition}`; default the published revision; at most 1 MiB | native revision blob (`read_verified`) or the active rendition's `content.md` |
| `GET /api/v1/documents/{id}/original?revision=<n>` | the original bytes, `Content-Type` = the revision's type for pdf (`application/pdf`, needed by PDF.js) and `application/octet-stream` for every other type, `Content-Disposition: attachment; filename="<title sanitized>.<ext>"`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox; default-src 'none'`, `ETag` = sha256; audited `original_downloaded` (target `doc:<uuid>`, detail `{revision}`) | `kh.reader_revision` (3.9), `read_verified`, at most `download_concurrency` at a time (429 beyond) |
| `GET /api/v1/search` | `{mode: "hybrid"|"keyword", hits: [Hit + url], next_cursor}`; parameters as the MCP tool (`q`, `min_authority`, `authority`, `labels`, `audience`, `include_outdated`, `limit` 1-50, `cursor`) | `tools/search.py:search` reused through `ToolCall` |
| `GET /api/v1/datasets` | the `list_datasets` answer | tool reused |
| `GET /api/v1/datasets/{name}/rows` | the `query` answer for `select` all non-sensitive columns, `where` (JSON), `order`, `limit` 1-100, `include_outdated`, `as_of` | tool reused |
| `GET /api/v1/reviews` | `{items: [ReviewRow]}` (3.13); 403 without approver groups | `kh.pending_for_reviewer` on `kh_review` |
| `GET /api/v1/reviews/{rev}` | `ReviewDetail` (3.13) | `kh.revision_view` |
| `POST /api/v1/reviews/{rev}/decision` | body `{decision: "approve"|"accept_degraded"|"reject"|"changes", digest, rendition: uuid|null, authority: str|null, note: str (<= 2000)}` → `{state, revision, number}` | `kh.publish_revision` / `kh.decide_revision` |

`DocumentRow`: `{id: "doc:<uuid>", uuid, title, group, labels, authority, state, stale, review_by, source, source_ref, source_url, content_type, extraction, revision, updated_at, superseded_by, url}`. `RevisionRow`: `{number, title, authority, published_authority, state ("published"|"retired"), approved_by, published_at, summary, source_revision, sha256, content_type, size, url}`.

Superseded documents are hidden from lists and search unless asked, as in MCP. Records (`rec:`) are not listed in the Library (they are raw inputs); they appear in search hits and open as a read-only record view `/rec/<uuid>` that uses `GET /api/v1/records/{id}` (the `get_doc` answer for a record). Dataset rows open in the dataset view.

### 3.8 API contract

- `src/knowledge_hub/api/models.py`: pydantic models for every request and answer of 3.7 and of the panel API (3.14), `model_config = ConfigDict(extra="forbid")` for requests.
- `src/knowledge_hub/api/contract.py`: `ROUTES_HUB` and `ROUTES_ADMIN`, lists of `ApiRoute(method, path, params_model | None, body_model | None, answer_model, summary)`.
- `src/knowledge_hub/api/openapi.py`: `build_openapi(routes, title) -> dict` (OpenAPI 3.1 from `TypeAdapter(...).json_schema(ref_template="#/components/schemas/{model}")`), deterministic key order.
- CLI `kh api openapi --which hub|admin --out PATH` writes the JSON with a trailing newline. The files are committed as `web/openapi.json` and `web/openapi-admin.json`; `npm run gen:api` makes `web/src/shared/api/schema.d.ts` and `admin-schema.d.ts`, also committed.
- Drift checks: `tests/unit/test_api_contract.py::test_committed_openapi_is_current` regenerates both and compares with the files; CI's `web` job runs `npm run gen:api` and `git diff --exit-code web/src/shared/api/`. A handler test asserts each answer validates against its model (`answer_model.model_validate`).

### 3.9 Reader definers and the history rule

Migration `src/knowledge_hub/migrations/0024_reader_views.sql`:

- `kh.document_history(p_doc uuid) RETURNS SETOF jsonb`, SECURITY DEFINER, `SET search_path = kh, pg_temp`, granted to `kh_app` only. It returns nothing unless `EXISTS (SELECT 1 FROM kh.documents d WHERE d.id = p_doc AND d.state = 'published' AND kh.can_read(d.audience))`. Rows: revisions of the document with `state IN ('published','retired')` and `decided_at IS NOT NULL`, only those created after the document's last move: `created_at > coalesce((SELECT max(at) FROM kh.audit_events WHERE action = 'moved' AND target = 'doc:' || p_doc), '-infinity')`. Fields: `number, title, authority, published_authority, state, decided_by AS approved_by, decided_at AS published_at, summary, source_revision, sha256, content_type, size`, ordered by `number DESC`. Rationale: a retired revision was once published to this same group, so readers of the group have seen it; content from before a move belonged to another group and stays hidden.
- `kh.reader_revision(p_doc uuid, p_number int) RETURNS jsonb`: the same visibility and history rule for one revision, returning `{blob_key, sha256, content_type, size, number, revision_id}` or NULL.
- `CREATE INDEX documents_updated_idx ON kh.documents (updated_at DESC, id)` for the Library's default sort and `CREATE INDEX documents_labels_idx ON kh.documents USING gin (labels)` for label filters and facet counts (3.20).
- Tests in `tests/integration/test_reader_definers.py` (p17): pending, rejected, stale and changes-requested revisions are never returned; a hidden document returns nothing; a document moved from group a to b returns only revisions created after the move; `kh_app` cannot SELECT `kh.document_revisions` still.

### 3.10 Search for people and the keyword fallback

- `tools/search.py`: around the query embedding call, catch `EmbeddingError` and `TimeoutError` (the embed call gets a 3 s limit with `asyncio.wait_for` when it runs for a search), log `search: embedder unavailable, keyword only` at warning level with no query text, increment the new counter `kh_search_keyword_fallback_total`, and run the statement with `query_vector=None` (the existing full-text-only path). The answer gains `mode: "hybrid" | "keyword"` (MCP and REST). This is the "Embedding guard" spec change.
- Search profiles in the UI are presets of the existing parameters, no new engine: "Find a document" uses `GET /api/v1/documents?q_title=` (title, filename via `source_ref`); "Discover" is `search` with no filter; "Authoritative only" sets `min_authority` to the top category from `/api/v1/facets`; "Include history" sets `include_outdated=true`. Snippets are shown as text with the query terms highlighted by a client-side `Highlight` (Mantine) over the escaped snippet.
- Date filters exist for the Library list (`updated_after`, `updated_before`); `search` keeps its arguments (a date filter in the search statement is a later change).

### 3.11 Preview and reading strategy

| Content | Preview | Download |
|---|---|---|
| PDF original | PDF.js canvas viewer (`PdfPreview`, `getDocument({data, isEvalSupported: false, enableXfa: false})` from the ArrayBuffer of `/original`), page navigation, `#page=n`; the worker from the bundled `pdf.worker.min.mjs` URL (same origin) | original |
| Word, PowerPoint, Excel, HTML, images, Google exports, Confluence pages delivered as these | the extracted Markdown of the active rendition (`/content`), labelled "Extracted text"; images: the extracted text only (OCR) | original |
| Authored Markdown and plain text (`text/markdown`, `text/plain`) | `react-markdown` + `remark-gfm` + `rehype-sanitize` (default schema, `a[href]` limited to `http`, `https`, `mailto` and relative), links open with `rel="noopener noreferrer"`; images in Markdown are not loaded (`img` removed by the sanitize schema), shown as their alt text | revision blob as `.md` / `.txt` |
| Records | text view of the body | none |

- Labels on every preview: "Original" (PDF.js), "Extracted text" with the quality (passed, degraded with reasons), "Document text" for authored Markdown. There are no AI-generated summaries in the hub; nothing is labelled as one.
- An HTML original is never rendered: extracted text only. A degraded extraction shows a yellow notice "Extraction is incomplete: <reasons in words>" with the reason texts below (`processing/quality.py` emits only codes): `partial` "some pages could not be converted", `pages_without_text` "some pages have no text (scanned without OCR)", `little_text` "very little text was extracted", `table_errors` "some tables could not be read", `password_protected` "the file is password protected", `corrupt` "the file is damaged", `unsupported` "the format is not supported", `too_many_pages` "the file has too many pages", `timeout_total` "processing took too long", `converter_error` "the converter failed"; an unknown code is shown as itself. "Processing succeeded" is never shown as authority: the authority badge and the extraction badge are separate components.
- Headings: the Markdown view gives every heading an `id` from its text (`slug`), so a hit's `heading_path` opens `/doc/<uuid>#h-<slug>`.

### 3.12 Serving the page, security headers and public paths (hub)

- `web/static.py`: the reader build is package data at `src/knowledge_hub/webui/dist/` (copied by the image build, 3.17; absent in a plain checkout, then `/` answers 503 "the web application is not built"). Routes: `GET /assets/{path}` (hashed files, `Cache-Control: public, max-age=31536000, immutable`, realpath guard, content type from the extension, 404 otherwise) and the client routes `/`, `/signin`, `/library{rest}`, `/search`, `/datasets{rest}`, `/reviews{rest}`, `/doc/{rest}`, `/rec/{rest}`, `/profile` (explicit list) answering `index.html` with: `<title>` replaced by the escaped `branding.name`, the favicon link set, a `<meta name="kh-style-nonce" content="<nonce>">`, and headers `Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self' 'nonce-<nonce>'; img-src 'self' blob: data:; font-src 'self'; connect-src 'self'; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; require-trusted-types-for 'script'; trusted-types pdfjs default` (nonce: 16 random bytes, base64, per response), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `Cache-Control: no-store`. The application passes `getStyleNonce={() => nonce}` to `MantineProvider`. The panel uses the same function for `admin.html`.
- `src/knowledge_hub/webpage.py` (p14, no import of `knowledge_hub.mcp`, so the panel may use it): `page_csp(nonce: str) -> str` (the policy above), `page_headers(nonce: str) -> dict[str, str]` (every header above) and `render_page(html: str, title: str, favicon_url: str | None, nonce: str) -> str`, which replaces exactly the three literal strings `<title>Knowledge Hub</title>`, `<link rel="icon" href="/favicon.ico">` and `<meta name="kh-style-nonce" content="">` of the built page (the head p3 writes) with the escaped title, the favicon link (unchanged when None) and the nonce; a page without each string exactly once raises `ValueError("page head changed: <string>")`. `web/static.py` (p23) and the panel (p25) call it.
- Trusted Types: the application registers a `default` policy that throws on any HTML string (`web/src/shared/security/trustedTypes.ts`, imported first in both `main.tsx`, p4), and a `pdfjs` policy only if PDF.js asks for one; a test in p13 fails if the browser reports a CSP or Trusted Types violation on any journey.
- `PUBLIC_PATHS` stays an explicit set; `hostguard.py` gains the explicit prefixes `/assets/`, `/auth/`, `/api/v1/`, `/branding/`, `/library`, `/doc/`, `/rec/`, `/reviews`, `/datasets`, and the exact paths `/`, `/signin`, `/search`, `/profile`. Tests in p23 assert that `/ingest/upload`, `/metrics`, `/healthz`, `/api/admin/groups`, `/v1/info` and `/ui` stay 404 on the public host.
- Frontend rules enforced by lint (`web/eslint.config.js`): `no-restricted-syntax` on `JSXAttribute[name.name='dangerouslySetInnerHTML']`, on `MemberExpression[property.name=/^(innerHTML|outerHTML)$/]` and on `CallExpression[callee.property.name='insertAdjacentHTML']`; `no-restricted-imports` of `rehype-raw`; `no-eval`, `no-implied-eval`, `no-new-func`.

### 3.13 Reviews in the application

- `src/knowledge_hub/review/service.py` (new, p21): the data functions now inside `review/app.py`, `review/actions.py` and `review/render.py` (`pending_for(ctx, email) -> list[ReviewItem]`, `proposal(ctx, email, rev) -> ReviewProposal`, `decide(ctx, email, rev, decision: Decision) -> DecisionOutcome`; frozen dataclasses with the fields of ReviewRow, ReviewDetail and DecisionAnswer; `Decision(decision, digest, rendition, authority, note)`), plus `diff_lines`, the `⟨U+XXXX⟩` marker helper, `facts` and `meta_rows` moved from `review/render.py` (which imports them back), on the `kh_review` pool through `review_tx`. The HTML page keeps working on top of it until p28.
- `ReviewRow`: `{revision, document, title, group, approver_group, policy, number, submitted_at, submitter, content_type, extraction}`. `ReviewDetail`: the facts of `render._facts`, `meta: [{field, published, proposed, changed}]` (the same fields as `_meta_rows`), `diff: {lines: [{kind: "context"|"add"|"del"|"hunk", text}], truncated}` from the existing `diff_lines` (2000 lines, control and format characters replaced by `⟨U+XXXX⟩` on the server), `extraction: {rendition, state, reasons} | null`, `decisions: [allowed values]` (approve or accept_degraded, reject, changes, as the HTML form decides today), `authorities: [names up to the policy maximum]`, `digest`.
- The application shows the escaped source diff first (DiffView with `diff` line kinds as text nodes), the metadata diff table second, and a rendered preview of the proposed text only behind a "Show formatted" toggle, rendered with the same sanitized Markdown component.
- Decisions go through `POST /api/v1/reviews/{rev}/decision` with `X-KH-CSRF`, the digest and the rendition shown; the fresh sign-in rule of 3.6 applies; the database errors map as today (P0K12 → 409 `proposal_changed` "This proposal changed since you opened it. Reload to see the new version.", P0K13 → 404, P0K10 → 400 `bad_request` "authority above the policy maximum", P0K15 → 400 `bad_request` "the extraction is not usable").
- `review_url` in `sync_document` answers becomes `<KH_PUBLIC_URL>/reviews/<revision uuid>` when the web application is on (p24).

### 3.14 The admin API additions (panel)

New read routes (admin only, read-only transactions, 5 s timeout, `Cache-Control: no-store`):

| Route | Answer | Source and role |
|---|---|---|
| `GET /api/renditions?state=&doc=&limit=&before=` | `{items: [{id, document, title, group, state, content_type, created_at, finished_at, reasons, metrics, diagnostics_errors, versions, accepted_by}], next}` (keyset on `created_at, id`; `next` and `before` are base64url of `<created_at ISO>|<id>`, a bad value answers 400; limit 1-200) | `kh.renditions` join `kh.documents` as `kh_indexer` |
| `GET /api/renditions/{id}` | one rendition, no artifact key | same |
| `GET /api/keys` | `{items: [{id, name, group, tools, policy, created_by, created_at, expires_at, last_used_at, revoked_at}]}` | `kh.api_keys` over a short connection to `ctx.hub_settings.dsn("migrator")` (as `panel/health.py:78` does); never `secret_sha256` |
| `GET /api/audit?since=&action=&target=&before=&limit=` | `{items: [{id, at, actor_sub, actor_type, action, target, policy, detail}], next}` | `audit.list_events` as `kh_indexer` |
| `GET /api/usage?days=` (1-180, default 30) | `{days: [{day, searches, opens, people}], top_documents: [{id, title, opens}]}`: counts only; `people` = distinct `who` per day as a number; no query text, no hash | `kh.usage_events` as `kh_indexer` |
| `GET /api/ui/config`, `GET /branding/<file>` | 3.4, 3.5 | config |

New operations in `panel/ops.py`: `documents.reprocess` (subprocess `kh reprocess` with exactly one of `doc` (`^doc:[0-9a-f-]{36}$`), `content_type` (one of `PROCESSED_TYPES`) or `all` (bool), plus `limit` (1-10000), `dry_run`, `retry_failed`, `cancel_queued`; Preview is the dry run) and `key.revoke` (`kh key revoke <id>`, `id` `^[a-z2-7]{10}$`, previewless with a confirm).

Audit: `panel/audit.py` `record_op(pool, email, op, arg_names, dry_run, exit_code)` runs `SELECT kh.audit_put('admin_op', $op, '', $detail)` on the indexer pool after setting `kh.sub = 'u:<email>'` and `kh.principal_type = 'admin'` transaction-locally; `detail = {"args": sorted arg names, "dry_run": bool, "exit_code": int}`. Called by the runner after every subprocess operation and by the in-process operations. A failure to audit is logged at error level and does not change the operation's answer.

### 3.15 Links from MCP and the stable URL scheme

- `src/knowledge_hub/links.py`: `doc_url(settings, uuid, page=None, revision=None) -> str | None`: `None` without `KH_PUBLIC_URL` or when the browser application is off (`web_enabled` false, the spec says the same); else `<public>/doc/<uuid>`, `/v/<n>` for a revision, `#page=<n>` for a page.
- `get_doc` adds `url` for documents; search hits of documents add `url` with `#page=<page_from>` when a page is known; `list_stale` items add `url`. Records and dataset rows get no `url` in this plan.
- Links grant nothing: opening one goes through sign-in and RLS like any page.

### 3.16 Frontend architecture

```
web/
  package.json, package-lock.json        (mb1, owner)
  openapi.json, openapi-admin.json       (p1, p2, generated)
  index.html, admin.html, vite.config.ts, tsconfig.json, eslint.config.js, playwright.config.ts, vitest.setup.ts
  public/mockServiceWorker.js            (msw init, p3)
  scripts/licenses.mjs                   (p27)
  src/shared/api/       schema.d.ts, admin-schema.d.ts, client.ts (openapi-fetch, credentials same-origin, X-KH-CSRF, 401 → /signin, reauth → /auth/login), errors.ts, queries.ts (TanStack Query keys)
  src/shared/theme/     theme.ts (from ui config), BrandingProvider.tsx
  src/shared/components/ AppFrame.tsx (AppShell, header, navbar slot), DataTable.tsx (TanStack Table, server paging, column visibility), AuthorityBadge.tsx, LifecycleBadge.tsx, ExtractionBadge.tsx, StatusPage.tsx (403/404/500/empty), Simulated.tsx
  src/shared/mocks/     browser.ts (msw worker, only in mode "mock" and tests), server.ts (msw node server for vitest), handlers.ts (collects `export const handlers` of every `hub/*.ts` with `import.meta.glob(..., {eager: true})`), admin-handlers.ts (same for `admin/*.ts`), hub/<area>.ts and admin/<area>.ts (one handler and fixture file per area, added by the phase that builds the area)
  src/reader/           main.tsx, routes.tsx, nav.ts, pages/{Home,SignIn,Library,Search,Document,Record,Datasets,Dataset,Reviews,Review,Profile,NotFound}.tsx, components/{FacetTree,DocumentTable,DocumentPanel,PdfPreview,MarkdownView,HistoryTab,ProcessingTab,DiffView,DecisionForm}.tsx
  src/admin/            main.tsx, routes.tsx, nav.ts, pages/{Overview,Groups,People,Labels,Datasets,Authority,Processing,Pipeline,Keys,Audit,Usage}.tsx, components/OpForm.tsx (preview then apply, as the old ops.js)
  e2e/                  journeys.spec.ts, admin.spec.ts, a11y.spec.ts
```

- State: TanStack Query for server state (stale time 30 s for lists, 5 min for ui config and facets), React state for the rest. No global store.
- Desktop layout: navbar (Library facets in a Mantine `Tree`), central `DataTable`, right `DocumentPanel` drawer (Mantine `Drawer` on screens below `md`). Breadcrumbs from the route (`Library / Products / product:ember`). Row context menu (Mantine `Menu`): Open, Open original source, Download original, Copy link.
- Mock mode (`vite --mode mock` and every vitest and Playwright test): `src/shared/mocks/browser.ts` starts msw before render; every screen shows the `Simulated` badge "Sample data" in the header while mock mode is on. Live mode never imports the mocks (dynamic import behind `import.meta.env.MODE === "mock"`).
- Accessibility: Mantine components with labels, `aria-live` regions for loading and errors, a skip link, focus moved to the page heading on route change, colour contrast of the configured colours checked in the theme (`theme.ts` picks white or near-black text by WCAG contrast and warns in the console below 4.5:1).

### 3.17 Build, image and CI

- `Dockerfile` gains a first stage `FROM node:22.23-bookworm-slim AS web` (the Node line the container and Mantine 9 need): `WORKDIR /web`, `COPY web/package.json web/package-lock.json ./`, `RUN npm ci --ignore-scripts`, `COPY web/ ./`, `RUN npm run build && npx vite build --mode admin` (`vite.config.ts` picks the input and output by mode: mode `admin` builds `admin.html` into `dist/admin/`, every other mode builds `index.html` into `dist/reader/`), then `RUN node scripts/licenses.mjs`, which writes `licenses.txt` into both `dist/reader/assets/` and `dist/admin/assets/`. The Python build stage copies `--from=web /web/dist/reader` to `/src/src/knowledge_hub/webui/dist` and `/web/dist/admin` to `/src/src/knowledge_hub/panel/webui/dist` before `python -m build`. The runtime stage is unchanged: no Node in the image.
- `pyproject.toml` `[tool.setuptools.package-data]` adds `"knowledge_hub.webui" = ["dist/**/*"]` and `"knowledge_hub.panel.webui" = ["dist/**/*"]`; `src/knowledge_hub/webui/__init__.py` and `src/knowledge_hub/panel/webui/__init__.py` are empty package files; `.gitignore` adds `web/node_modules/`, `web/dist/`, `web/test-results/`, `web/playwright-report/`, `src/knowledge_hub/webui/dist/`, `src/knowledge_hub/panel/webui/dist/`.
- `.github/workflows/ci.yml` gains a job `web` on `ubuntu-24.04`: `actions/setup-node@v4` (tag pins, as the other actions in ci.yml are), `node-version: 22`, `cache: npm`, `cache-dependency-path: web/package-lock.json`; steps `npm ci --ignore-scripts` (in `web`), `npm run gen:api` then `git diff --exit-code web/src/shared/api/`, `npm run verify`, `npx vite build --mode admin`, `node scripts/size-check.mjs`, `npx playwright install --with-deps chromium`, `npm run e2e` (mock mode, 3.22). The `image` job needs nothing new (the Dockerfile builds the web stage). The pull request names `.github/workflows/ci.yml` and `Dockerfile` under Security.
- `kh serve` without a built `webui/dist` (a plain checkout, the unit tests) answers 503 "the web application is not built" on client routes; tests use a fixture directory with a 3-line `index.html` through the setting `KH_WEBUI_DIR` (test and development only, default the package directory).

### 3.18 Security assessment

| Threat | Control | Proved by |
|---|---|---|
| A stolen or forged browser session | HttpOnly, Secure, `__Host-` cookie, SameSite Strict, HMAC with a key only `kh serve` holds, 8 h at most, membership re-read per request | p16 unit tests, `Removed member loses access` |
| Cross-site request forgery | Origin + `Sec-Fetch-Site` + JSON content type + session-bound `X-KH-CSRF` on every POST | p16, `Missing token`, `Cross-site approval is refused` |
| An old session approving | fresh sign-in within `KH_REVIEW_SESSION_MINUTES` for decisions | `Decision needs a recent sign-in` |
| Cross-site scripting through document content | no `dangerouslySetInnerHTML` (lint), `rehype-sanitize`, no `rehype-raw`, Trusted Types `default` policy that throws, CSP without inline or eval script, source diff as text nodes, HTML originals never rendered, PDF.js with `isEvalSupported: false` | p5 and p8 lint and vitest, p13 e2e violation check, `Inline script refused`, `Review body shown as text` |
| Reading what the person may not read | every query in `caller_tx` under RLS, definers check `kh.can_read`, history only after the last move, facets counted under RLS | p17, p18, p19, `Hidden document`, `Facet counts leak nothing`, `Pending revision not shown` |
| A public process minting admin power | admin stays in the panel with its own OIDC client, key and host; the hub has no admin route | `No admin API on the hub`, p23 hostguard tests |
| Serving active content from the hub origin | originals as attachments with `sandbox` CSP and `nosniff`; branding files by allowlist, magic bytes, SVG only in `<img>` with a sandbox CSP | `Download of a PDF original`, `Unlisted branding file`, p14 tests |
| Converter reached from a browser | `kh-convert` stays on the internal network; no route proxies it | `No converter interface reachable` |
| Tokens in the browser | no access or refresh token reaches the browser; OAuth `kha_` tokens refused on `/api/v1/` | p18 test |
| Download abuse | per-caller rate limit, `download_concurrency` slots, 429 beyond, audit per download | p20 tests |
| Supply chain of the frontend | exact versions, lockfile created by the owner (mb1), `npm ci --ignore-scripts`, no phase adds a package, Node only at build | p27 CI job; risk R2 |
| Privacy of usage | admin usage view is counts only, no query text or searcher hash | `Usage without query text` |

### 3.19 Audit and operational visibility

- New audit actions written through `kh.audit_put` (no schema change, `action` is free text): `signed_in` (target `u:<email>`, detail `{}`), `original_downloaded` (target `doc:<uuid>`, detail `{"revision": n}`), `admin_op` (target the operation name, detail `{"args": [...names], "dry_run": bool, "exit_code": int}`, actor `u:<email>` with principal type `admin`). Review decisions keep their existing actions (`published`, `rejected`, `changes_requested`).
- New metrics on `/metrics` (`metrics.py`): `kh_web_requests_total{route, status}` (route is the route template, never a path with ids), `kh_web_signins_total{result}` (`ok`, `refused`, `no_access`, `error`), `kh_search_keyword_fallback_total`, `kh_downloads_total{result}` (`ok`, `not_found`, `limited`).
- Logs: one line per REST request at info level with route template, status and duration, never query text, titles or ids beyond the route template.

### 3.20 Performance and accessibility acceptance

- `GET /api/v1/documents` with 10 000 published documents in the test database answers within 300 ms at the 95th percentile over 50 calls on the CI runner (p18 integration test `test_document_list_p95`, marked `slow`); it uses the new indexes of migration 0024, `documents_updated_idx` and `documents_labels_idx` (3.9).
- `GET /api/v1/facets` over the same data within 300 ms at the 95th percentile (`test_facets_p95`).
- The reader build's initial JavaScript (the entry chunk and its static imports, gzip) is at most 350 KiB; PDF.js and the PDF worker load only on a PDF preview (dynamic import). Checked by `web/scripts/size-check.mjs` (p27), which CI's `web` job runs after `npm run verify` and which exits 1 above the limit.
- Accessibility: WCAG 2.2 AA. `@axe-core/playwright` on every page of the journeys (reader and admin, light and dark theme) reports zero violations of the `wcag2a`, `wcag2aa`, `wcag21aa` and `wcag22aa` tags (`e2e/a11y.spec.ts`, p13); keyboard only: every journey of 3.3 is completed in a Playwright test using only `Tab`, `Shift+Tab`, `Enter`, `Space` and arrow keys (`e2e/keyboard.spec.ts`, p13). A screen reader spot check is `manual_after` ma4.
- Responsive: the journeys pass at 1280×800 and at 390×844 (Playwright projects `desktop` and `phone`).

### 3.21 Migration, retirement and rollback

- Order: the prototype (p1-p13) changes nothing in production code; the human gate after p13 is the owner's approval of structure and look. Production phases p14-p27 add the new paths next to the old ones. p28 replaces `/review*` with redirects (`/review` → `/reviews`, `/review/<uuid>` → `/reviews/<uuid>`, 308 for GET, 404 for POST), p29 deletes `panel/static/`, p30 changes the distribution. Everything lands on `feature/unified-ui` and reaches `main` in one pull request, after the `manual_after` checks on a real deployment.
- Settings retired by p28: `KH_REVIEW_KEY_FILE` (the review session cookie is gone; `KH_REVIEW_SESSION_MINUTES` stays for the fresh sign-in rule). `kh serve` with `KH_REVIEW_KEY_FILE` still set logs once at warning level "KH_REVIEW_KEY_FILE is no longer used" and starts. The distribution stops rendering it (p30); `khctl upgrade` keeps the old secret file (harmless) and generates `secrets/kh_session_key`.
- The `/review/callback` redirect URI registered at the IdP is no longer used; ma1 replaces it with `/auth/callback`.
- Rollback: before merge, do not merge. After merge, roll the image back with `khctl rollback` (the runbook's path); migration 0024 adds only functions and an index, which the older image ignores; the `ui` section must be removed from `kh.yaml` before an older image starts (it refuses unknown keys), which the runbook's rollback section will say (p31).

### 3.22 Tests

| Level | What | Where |
|---|---|---|
| Unit (Python, `-m unit`) | API models and the committed OpenAPI, `UiConfig` validation, branding file checks, session sign/verify and expiry, CSRF, `WebUser` building, search fallback, `doc_url`, panel audit detail, hostguard prefixes, CSP header | `tests/unit/test_api_contract.py`, `test_ui_config.py`, `test_branding_files.py`, `test_web_session.py`, `test_web_csrf.py`, `test_web_people.py`, `test_search_fallback.py`, `test_links.py`, `test_panel_audit.py`, `test_web_static.py`, `test_hostguard_paths.py` |
| Integration (Python, Postgres) | every REST route under RLS with two groups, the definers, history after a move, decisions with digest and fresh sign-in, downloads and audit, panel reads and the new operations, p95 timings | `tests/integration/test_reader_definers.py`, `test_rest_catalog.py`, `test_rest_content.py`, `test_rest_reviews.py`, `test_panel_reads.py`, `test_panel_audit_ops.py` |
| Component (vitest + msw) | each page renders loading, empty, error and data states from the mock handlers; forms send the CSRF header; Markdown sanitizing drops `<script>`, `javascript:` links and images; DiffView escapes bidirectional controls | `web/src/**/*.test.tsx` |
| End to end (Playwright, mock mode) | the six journeys, CSP and Trusted Types violations (`page.on('console')` and `securitypolicyviolation` listener), axe, keyboard, desktop and phone | `web/e2e/*.spec.ts` |
| Manual on a real deployment | sign-in with the real IdP, the journeys with real data, screen reader | ma1-ma4 |

A Playwright run against a live `kh serve` is not part of CI (it would need the IdP); the REST integration tests and the contract check keep the mock and the server in step.

### 3.23 Rejected alternatives

- **One session for hub and panel, admin pages in `kh serve`**: the public process would hold a key that mints admin sessions; rejected by the architect review and by the owner (separate admin origin).
- **Keep the review page server-rendered next to the new application**: two review UIs and two sessions; the change request wants one application. The HTML page stays only until p28.
- **Bearer tokens in the browser (OAuth PKCE in the SPA)**: tokens in JavaScript reach any injected script; a backend session with an HttpOnly cookie keeps them out.
- **react-diff-viewer-continued**: injects styles without a nonce (3.2).
- **A taxonomy table for products and regions**: the owner chose label prefixes in `kh.yaml`; no schema change.
- **Server-side OpenAPI from Starlette routes (a framework such as FastAPI)**: a second web framework in the public process; the contract module of 3.8 does the same with pydantic.
- **Serving the build from a separate static web server**: one more container and CSP in two places; `kh serve` serves it with the nonce.
- **iframe embedding of the old panel**: forbidden by the change request.

### 3.24 Spec change and architecture change

Spec change `openspec/changes/unified-ui/` (valid with `tld ops spec validate --change unified-ui`): new capability `web-ui`; `admin-panel-and-ops` ADDED (admin application, audited operations, reads); `knowledge-governance` MODIFIED "Review page for approvers"; `mcp-search-and-read` MODIFIED "Open one item with get_doc by revision" and "Embedding guard"; `configuration` ADDED "Application branding and facets in kh.yaml" and "Browser session settings". Every scenario is named in an acceptance item of the implementation manifest.

Architecture change `sysml/changes/unified-ui/` (`tld ops sysml check --change unified-ui`: ok, 25 elements):

```
changed package HubRuntime
changed part def HubRuntime::ReviewPage
added part def HubRuntime::WebApi
added part def HubRuntime::WebSession
added dependency HubRuntime::dependency(AppWiring->WebApi)
added dependency HubRuntime::dependency(AppWiring->WebSession)
added dependency HubRuntime::dependency(ReviewPage->WebSession)
added dependency HubRuntime::dependency(WebApi->Adapters::EmbedBlobs)
added dependency HubRuntime::dependency(WebApi->Adapters::Persistence)
added dependency HubRuntime::dependency(WebApi->Datasets)
added dependency HubRuntime::dependency(WebApi->Governance)
added dependency HubRuntime::dependency(WebApi->McpTools)
added dependency HubRuntime::dependency(WebApi->WebSession)
added dependency HubRuntime::dependency(WebSession->AuthOAuth)
added dependency HubRuntime::dependency(WebSession->Governance)
added dependency HubRuntime::dependency(WebSession->Ingestion::DirectorySync)
changed part def Operations::AdminPanel
added dependency Operations::dependency(AdminPanel->HubRuntime::Governance)
added package WebClient
added part def WebClient::UnifiedApplication
added dependency WebClient::dependency(UnifiedApplication->HubRuntime::ReviewPage)
added dependency WebClient::dependency(UnifiedApplication->HubRuntime::WebApi)
added dependency WebClient::dependency(UnifiedApplication->Operations::AdminPanel)
```

`WebSession` is built by p16, `WebApi` by p18 to p23, `WebClient::UnifiedApplication` by p3 to p13, the changed `ReviewPage` by p21, p22 and p28, the changed `AdminPanel` by p25 and p26.

## 4. Manual steps

### Before implementation

#### mb1-web-lockfile: create `web/package.json` and its lockfile (about 10 minutes)

The lockfile is a protected path, so no worker may create it. You need a checkout of the repository and Node 22.12 or newer with npm 10.

1. `git fetch origin feature/unified-ui && git checkout feature/unified-ui` in your checkout. You see `Switched to branch 'feature/unified-ui'`.
2. `mkdir -p web` and create `web/package.json` with exactly the JSON block of section 3.2 of [this plan](https://github.com/tkcs-lab/knowledge-hub/blob/feature/unified-ui/docs/plans/115/plan.md) (copy it unchanged).
3. `cd web && npm install --package-lock-only --ignore-scripts`. You see `added <n> packages` or `up to date` and a new `web/package-lock.json`; no `node_modules` folder is needed.
4. `npm ci --ignore-scripts` (still in `web`). It exits 0. Then `rm -rf node_modules`.
5. `cd .. && git add web/package.json web/package-lock.json && git commit -m "web: package.json and lockfile for plan 115" && git push origin feature/unified-ui`.

Done when: `git show origin/feature/unified-ui:web/package-lock.json` prints the lockfile, and `npm --prefix web ci --ignore-scripts` exits 0 in a fresh clone of the branch.

### After implementation

All four run on a staging host with the product installed ([deployment guide](https://github.com/tkcs-lab/knowledge-hub/blob/feature/unified-ui/docs/guides/deployment.md)), using an image built from the branch: in a checkout of `feature/unified-ui` on that host, `docker build -t ghcr.io/tkcs-lab/knowledge-hub:<version> .` with `<version>` from `src/knowledge_hub/__init__.py` (Compose uses a local image of that tag instead of pulling), then `khctl upgrade` as the [runbook](https://github.com/tkcs-lab/knowledge-hub/blob/feature/unified-ui/docs/guides/runbook.md) describes. Allow 20 minutes for the build.

#### ma1-sign-in: register the redirect URIs and sign in (about 20 minutes)

1. Google: open https://console.cloud.google.com/apis/credentials, the hub's OAuth client, "Authorized redirect URIs": add `<hub public_url>/auth/callback`, remove `<hub public_url>/review/callback`, Save. Keycloak: Administration console, realm, Clients, the hub's client, "Valid redirect URIs": the same change, Save.
2. Check that the panel's client lists `<panel public_url>/auth/callback` (unchanged from today).
3. In `deployment.yaml` set `hub.web_app: true` (renamed from `review_page` by p30) and `panel.public_url` to the admin host name that only the VPN or an allowlist reaches; `khctl config check` prints `ok`.
4. `khctl upgrade`; it creates `secrets/kh_session_key` (32 random bytes) itself. `khctl status` shows every service healthy.
5. Open `<hub public_url>` in a private window. You see the branded sign-in page; sign in with a member account. You land on Home with your name in the profile menu.
6. Sign in with an account that holds no group: you see "you have no access to the knowledge hub".

Report: `ma1 sign-in: pass` or `fail: <step and what you saw>`.

#### ma2-reader-journeys: journeys 1 to 3 with real data (about 15 minutes)

1. Put a logo file into the branding directory and name it in `kh.yaml` `ui.branding.logo`, plus `name` and `primary_color`; after the restart the header shows them and the tab title is the name.
2. Follow journeys 1, 2 and 3 of section 3.3 as a member: the PDF opens in the viewer, Markdown shows as text with the quality notice where the extraction is degraded, the download is the original file.
3. Open a document link of another group: you see "This document does not exist or you cannot open it."
4. Ask Claude through MCP for a document and open the `url` of its answer: the same document opens.

Report: `ma2 reader journeys: pass` or `fail: <journey, step, what you saw>`.

#### ma3-approver-and-admin-journeys: journeys 4 to 6 (about 20 minutes)

1. As an approver, follow journey 4 with a pending revision fed by n8n; approve it; the document shows the new revision in History.
2. Open an old review link `<hub public_url>/review/<revision uuid>`: it lands on `/reviews/<revision uuid>`.
3. As a non-admin, check there is no Administration entry. As an admin, follow the Administration link: the admin application opens on the admin host without a second password prompt.
4. Follow journeys 5 and 6; then open Audit and find `admin_op` events for both operations.

Report: `ma3 approver and admin journeys: pass` or `fail: <journey, step, what you saw>`.

#### ma4-screen-reader: spot check (about 15 minutes)

1. With NVDA (Windows) or VoiceOver (macOS, `Cmd+F5`), open Library, a document and a review.
2. Check that the skip link, the navigation entries, the table headers, the tabs and the decision form are announced with their names, and that loading and errors are announced.

Report: `ma4 screen reader: pass` or `fail: <page and what was not announced>`.

## 5. Risks and open questions

- **R1 Mantine nonce coverage.** If a Mantine component inserts a `<style>` element without the nonce, the browser refuses it and the e2e CSP check of p13 fails. A worker who sees a `style-src` violation stops with `status=blocked` and names the component; the fix is a plan revision, never `'unsafe-inline'`.
- **R2 Package set.** The lockfile is made from exactly the versions of 3.2. A phase that needs another package, or finds a version that does not install, stops with `status=blocked` and names the package; no phase edits `web/package.json` dependencies or `web/package-lock.json`.
- **R3 PDF.js and Trusted Types.** pdfjs-dist 6.5 may assign HTML to the text layer. If the e2e run reports a Trusted Types violation from `pdf.mjs`, the `pdfjs` policy of 3.12 is the allowed fix (an identity `createHTML` scoped to the PDF viewer element, listed in the CSP); anything wider stops with `status=blocked`.
- **R4 Mock and server drift.** The prototype is built from the contracts of p1 and p2. Production phases implement those models unchanged and never touch `web/`; the handler tests validate every answer against its model, and `test_committed_openapi_is_current` fails on drift. A phase that finds a model of 3.7 or 3.14 wrong stops with `status=blocked` and names the field.
- **R5 Definers and RLS.** If the history rule of 3.9 cannot be written without granting `kh_app` a read on `kh.document_revisions` or `kh.audit_events`, the worker stops with `status=blocked`.
- **R6 Review flow parity.** `review/service.py` must return what the HTML page decides today (allowed decisions, authority maximum, extraction state). A test that cannot be made to pass without changing a definer stops the phase with `status=blocked`.
- **R7 Deployment key rename.** `hub.review_page` becomes `hub.web_app`; an operator with the old key gets a clear error from `khctl config check`. The changelog's Breaking section says so.
- **Open question:** none for the owner. Later changes (contribution, policy editing, saved views) are listed in section 1.

## Implementation manifest

Wave order (at most two phases at a time): p1 to p13 build the contract and the prototype on mock data (only `src/knowledge_hub/api/`, the CLI entry and `web/`); p13 carries the human gate. After the owner approves, the hub chain p14 to p24 (with p21 beside p18 to p20) and the panel chain p25, p26 run side by side, then p27 (build and CI), p28 (review retirement), p29 (old panel pages), p30 (distribution) and p31 (retirement). Phases p14, p15 and p17 do not need the prototype; they wait for the gate only so the owner can still change the contract.

File ownership inside `web/`: p4 writes every route, every navigation entry and one stub file per page (`export default function <Name>() { return <StatusPage kind="empty" title="<Name>" />; }`), so later phases only replace their own page, component and mock files. Production phases (p14 to p30) never edit `web/` except p27 (`web/scripts/`). Only p18 edits `tests/integration/conftest.py`; every other phase keeps new fixtures in its own test file.

```yaml
plan_slug: unified-ui
feature_branch: feature/unified-ui
tracking_issue: 115
spec_change: unified-ui
sysml_change: unified-ui
max_parallel: 2
manual_before:
  - id: mb1-web-lockfile
    title: Create web/package.json and web/package-lock.json on feature/unified-ui
    why: p3 to p13 and p27 run npm --prefix web ci --ignore-scripts; the lockfile is a protected path no worker may create
    done_when: git show origin/feature/unified-ui:web/package-lock.json prints the lockfile and npm --prefix web ci --ignore-scripts exits 0 in a fresh clone
manual_after:
  - id: ma1-sign-in
    title: Register /auth/callback at the IdP and sign in on a staging deployment
    why: the real IdP round trip, the refusal of a person without a group and the generated session key cannot run in CI
  - id: ma2-reader-journeys
    title: Journeys 1 to 3 with real data, branding and an MCP link
    why: real documents, real PDFs, a real logo and a link from a Claude answer
  - id: ma3-approver-and-admin-journeys
    title: Journeys 4 to 6, the old review link and the admin origin
    why: a real pending revision, silent SSO on the panel's host name and the audit of real operations
  - id: ma4-screen-reader
    title: Screen reader spot check
    why: axe cannot judge what a screen reader announces
verify_after_merge:
  - .venv/bin/python -m pytest -q -k api
  - .venv/bin/python -m pytest -q -k web
  - .venv/bin/python -m pytest -q -k rest
  - .venv/bin/python -m pytest -q -k panel
  - .venv/bin/python -m pytest -q -k search
  - .venv/bin/python -m pytest -q -k review
  - test ! -e web/vite.config.ts || (npm --prefix web ci --ignore-scripts && npm --prefix web run verify)
screenshots_after_merge: test ! -e web/e2e/screens.spec.ts || (npm --prefix web ci --ignore-scripts && npm --prefix web run e2e -- --grep @screenshot)
final_checks:
  - "`tld plan deviations check --file docs/plans/115/deviations.md --plan docs/plans/115/plan.md --all` exits 0"
  - "CHANGELOG.md has entries under `## [Unreleased]` and no new version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `openspec/changes/unified-ui` does not exist"
  - "`tld ops sysml render --check --profile .tld/toolkit.yaml` and `tld ops sysml check --profile .tld/toolkit.yaml` exit 0 and `sysml/changes/unified-ui` does not exist"
  - "`test ! -e src/knowledge_hub/panel/static && test ! -e src/knowledge_hub/review/render.py` exits 0"
  - "`.venv/bin/python -m pytest -q` passes with Postgres from scripts/ensure_test_pg.sh"
  - "`npm --prefix web ci --ignore-scripts && npm --prefix web run verify && npm --prefix web run e2e` exits 0"
phases:
  - id: p1-hub-api-contract
    title: "API contract for the hub: pydantic models, route list, OpenAPI file and kh api openapi"
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/api/__init__.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/api/contract.py
      - src/knowledge_hub/api/openapi.py
      - src/knowledge_hub/cli.py
      - web/openapi.json
      - tests/unit/test_api_contract.py
    brief: |
      Read first: README.md, docs/reference/configuration.md, docs/plans/115/plan.md sections 3.7, 3.8, 3.13 and 3.15
      1. src/knowledge_hub/api/__init__.py: a one-line docstring. models.py: pydantic v2 models for every request
         and answer of plan 3.7: ErrorAnswer, Me, UiConfigAnswer, FacetValue, Facet, FacetsAnswer, DocumentRow,
         DocumentPage, DocumentDetail, RevisionRow, RevisionList, ContentAnswer, SearchHit, SearchAnswer,
         RecordDetail, DatasetsAnswer, DatasetRowsAnswer, ReviewRow, ReviewList, ReviewDetail (with MetaRow,
         DiffLine, DiffBlock, ExtractionState) and DecisionRequest/DecisionAnswer, with the exact field names and
         value sets of 3.7 and 3.13 (Literal types for enums). Query parameter models DocumentListParams,
         SearchParams, DatasetRowsParams, ContentParams with the bounds of 3.7. Requests use
         `model_config = ConfigDict(extra="forbid")`. For the get_doc, search hit, list_datasets and query
         answers, copy the keys the tools return today (read tools/docs.py get_doc, tools/search.py, tools/datasets.py
         list_datasets and query) and add `url: str | None` where 3.7 says so; a key whose type you cannot read
         from the code is `Any` with a comment naming the function.
      2. contract.py: `@dataclass(frozen=True) class ApiRoute(method, path, params_model, body_model,
         answer_model, summary)` and `ROUTES_HUB: list[ApiRoute]` with one entry per row of 3.7, plus
         `GET /api/v1/records/{id}` (RecordDetail). `ROUTES_ADMIN: list[ApiRoute] = []` (p2 fills it).
         The original download route has `answer_model=None` (binary).
      3. openapi.py: `build_openapi(routes: list[ApiRoute], title: str) -> dict` as 3.8: OpenAPI 3.1, path
         parameters from `{name}` segments, query parameters from params_model fields, components from
         `TypeAdapter(model).json_schema(ref_template="#/components/schemas/{model}")` with `$defs` lifted into
         components, every dict sorted by key; the binary route answers `application/octet-stream`.
      4. cli.py: subcommand `kh api openapi --which hub|admin --out PATH` writing `json.dumps(doc, indent=2,
         sort_keys=True) + "\n"` (lazy import, like the other subcommands).
      5. Generate web/openapi.json with `kh api openapi --which hub --out web/openapi.json`.
      6. tests/unit/test_api_contract.py (unit marker): test_committed_openapi_is_current (hub file),
         test_every_hub_route_has_models, test_requests_forbid_extra_fields, test_openapi_is_deterministic,
         test_paths_use_bare_uuid_parameters.
      7. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
      Do not add any route to the app: this phase defines the contract only.
      Stop with status=blocked if a model of 3.7 contradicts a tool answer in a way that changes a field name
      the plan fixes (name the field).
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_api_contract.py -q passes"
      - "`.venv/bin/kh api openapi --which hub --out /tmp/h.json && diff /tmp/h.json web/openapi.json` prints nothing"
      - "grep -n 'api/v1/documents/{id}/original' web/openapi.json matches"
  - id: p2-admin-api-contract
    title: "API contract for the panel: admin models, ROUTES_ADMIN and openapi-admin.json"
    depends_on: [p1-hub-api-contract]
    complexity: M
    touches:
      - src/knowledge_hub/api/admin_models.py
      - src/knowledge_hub/api/contract.py
      - web/openapi-admin.json
      - tests/unit/test_api_contract.py
      - tests/unit/test_admin_api_contract.py
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 2.1, 3.4, 3.8 and 3.14
      1. src/knowledge_hub/api/admin_models.py: pydantic models for the answers of the existing panel API
         (`/api/me`, `/api/labels`, `/api/groups`, `/api/authority`, `/api/policies`, `/api/datasets`,
         `/api/pipeline`, `/api/health`, `POST /api/ops`, `GET /api/ops/{id}`) named `AdminMe`, `LabelList`,
         `GroupList`, `AuthorityAnswer`, `PolicyList`, `DatasetAdminList`, `PipelineAnswer`, `HealthAnswer`,
         `OpRequest` and `OpJob` (p10 to p12 use these generated type names): copy the keys their handlers
         return today (panel/api_read.py, panel/api_health.py, panel/api_ops.py, panel/stats.py), and the new
         reads of 3.14 (RenditionRow, RenditionPage, KeyRow, KeyList, AuditRow, AuditPage, UsageDay, UsageTop,
         UsageAnswer) and `/api/ui/config` (reuse UiConfigAnswer from api/models.py). Op request
         `{op: str, args: dict, preview: bool}` as panel/api_ops.py reads it today.
      2. contract.py: fill `ROUTES_ADMIN` with one ApiRoute per route above and per 3.14 row.
      3. Generate web/openapi-admin.json with `kh api openapi --which admin --out web/openapi-admin.json`.
      4. tests/unit/test_api_contract.py: extend test_committed_openapi_is_current to the admin file.
         tests/unit/test_admin_api_contract.py (unit marker): test_existing_panel_answers_validate, building the
         answers of `/api/me`, `/api/labels` and `/api/authority` with the fakes tests/unit/test_panel_read_api.py
         already uses and validating each with its model; test_usage_answer_has_no_query_field (UsageAnswer
         schema has no `query` or `who` key at any depth); test_key_row_has_no_secret (no `secret_sha256`).
      5. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
      Do not change any panel handler. Stop with status=blocked if an existing panel answer cannot be described
      without changing its handler (name the route and key).
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_api_contract.py tests/unit/test_admin_api_contract.py -q passes"
      - "grep -n '/api/renditions' web/openapi-admin.json matches"
      - "git diff --name-only origin/feature/unified-ui...HEAD -- src/knowledge_hub/panel prints nothing"
  - id: p3-web-tooling
    title: "web/ tooling: Vite modes, TypeScript, lint, Playwright config, page heads, generated API types and client"
    depends_on: [p2-admin-api-contract]
    complexity: M
    touches:
      - web/index.html
      - web/admin.html
      - web/vite.config.ts
      - web/tsconfig.json
      - web/eslint.config.js
      - web/playwright.config.ts
      - web/vitest.setup.ts
      - web/public/mockServiceWorker.js
      - web/src/vite-env.d.ts
      - web/src/shared/api/**
      - web/src/shared/mocks/mode.ts
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.2, 3.8, 3.12, 3.16 and 3.17
      0. `npm --prefix web ci --ignore-scripts`. Never edit web/package.json or web/package-lock.json.
      1. web/index.html and web/admin.html, exactly this head (the server of p23 and p25 replaces the three
         marked strings, so keep them literal): `<!doctype html><html lang="en"><head><meta charset="utf-8">
         <meta name="viewport" content="width=device-width, initial-scale=1"><meta name="kh-style-nonce"
         content=""><link rel="icon" href="/favicon.ico"><title>Knowledge Hub</title></head><body><div
         id="root"></div><script type="module" src="/src/reader/main.tsx"></script></body></html>`
         (admin.html: `/src/admin/main.tsx`). No inline script or style anywhere.
      2. vite.config.ts: React plugin; `build.assetsDir: "assets"`, `build.manifest: true`. Modes:
         `admin` builds input `admin.html` into `dist/admin/`; `mock` builds `index.html` into `dist/mock/`;
         `admin-mock` builds `admin.html` into `dist/mock-admin/`; every other mode builds `index.html` into
         `dist/reader/`. For the admin modes a plugin with `configureServer` and `configurePreviewServer`
         rewrites every request path without a file extension to `/admin.html`. vitest: `environment: "jsdom"`,
         `setupFiles: ["./vitest.setup.ts"]`, `include: ["src/**/*.test.tsx", "src/**/*.test.ts"]`.
         src/shared/mocks/mode.ts: `export const isMock = () => import.meta.env.MODE === "mock" ||
         import.meta.env.MODE === "admin-mock" || import.meta.env.MODE === "test";`.
      3. tsconfig.json: strict, `jsx: "react-jsx"`, `moduleResolution: "bundler"`, target ES2022.
         eslint.config.js: @eslint/js recommended, typescript-eslint recommended, and the rules of 3.12 exactly.
      4. playwright.config.ts: testDir `e2e`; two `webServer` entries that serve production-like builds (no
         dev server, whose inline preamble a CSP refuses): `npx vite build --mode mock && npx vite preview
         --mode mock --outDir dist/mock --port 5199 --strictPort` and the same with `admin-mock`,
         `dist/mock-admin` and port 5198; projects `desktop` (1280x800) and `phone` (390x844) on
         `http://localhost:5199` with `testIgnore: /admin.*\.spec\.ts$/`, and `desktop-admin` and `phone-admin`
         on `http://localhost:5198` with `testMatch: /admin.*\.spec\.ts$/`.
      5. `npx msw init public --save=false` writes public/mockServiceWorker.js. `npm run gen:api` writes
         src/shared/api/schema.d.ts and admin-schema.d.ts (commit them).
      6. src/shared/api/client.ts, errors.ts, queries.ts as 3.16: two openapi-fetch clients (`hubApi`,
         `adminApi`), `credentials: "same-origin"`, a middleware adding `X-KH-CSRF` from the cached
         `/api/v1/me` answer on POST, 401 `unauthorized` to `location.assign("/signin")`, 401 `reauth` to
         `location.assign("/auth/login")`; `ApiError` with code and message; TanStack Query keys and stale times.
      7. Tests: src/shared/api/client.test.ts (CSRF header on POST, the two 401 redirects).
      8. `npm --prefix web run lint`, `npm --prefix web run typecheck`, `npm --prefix web run test`.
      Stop with status=blocked if `npm ci` fails or a package of 3.2 lacks an API this brief names (name it).
    acceptance:
      - "cd web && npx vitest run src/shared/api/client.test.ts passes"
      - "npm --prefix web run lint and npm --prefix web run typecheck exit 0"
      - "git diff --exit-code web/src/shared/api/ after npm --prefix web run gen:api"
      - "grep -c 'kh-style-nonce' web/index.html web/admin.html prints 1 for each"
  - id: p4-web-shell
    title: "Application shell: theme, frame, Trusted Types, mocks, every route and navigation entry as stubs"
    depends_on: [p3-web-tooling]
    complexity: M
    touches:
      - web/src/shared/theme/**
      - web/src/shared/security/**
      - web/src/shared/components/AppFrame.tsx
      - web/src/shared/components/StatusPage.tsx
      - web/src/shared/components/Simulated.tsx
      - web/src/shared/components/AppFrame.test.tsx
      - web/src/shared/mocks/browser.ts
      - web/src/shared/mocks/server.ts
      - web/src/shared/mocks/handlers.ts
      - web/src/shared/mocks/admin-handlers.ts
      - web/src/shared/mocks/hub/session.ts
      - web/src/shared/mocks/admin/session.ts
      - web/src/reader/**
      - web/src/admin/**
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.3, 3.4, 3.5, 3.12 and 3.16
      0. `npm --prefix web ci --ignore-scripts`.
      1. src/shared/security/trustedTypes.ts: when `window.trustedTypes` exists, create the `default` policy
         whose `createHTML`, `createScript` and `createScriptURL` throw `Error("Trusted Types: blocked")`;
         exported `installTrustedTypes()`; the first import of both main.tsx files calls it. Test
         trustedTypes.test.ts with a fake `window.trustedTypes`.
      2. src/shared/theme/theme.ts and BrandingProvider.tsx as 3.16: Mantine theme from UiConfigAnswer
         (10-shade palettes from the hex colours, font family with the system stack, contrast pick),
         `getStyleNonce` reading `<meta name="kh-style-nonce">`, colour scheme from `default_theme` and
         localStorage `kh-theme`. Test theme.test.ts (contrast pick, 10 shades).
      3. AppFrame.tsx, StatusPage.tsx, Simulated.tsx exactly as step 5 of 3.16 and these texts: AppFrame has the
         header logo and name, search box slot, profile menu (theme switch, "Open-source licences" linking
         `/assets/licenses.txt`, "Sign out" posting `/auth/logout`), navbar slot, skip link "Skip to content",
         focus to the `h1` on route change. StatusPage kinds 403 "You cannot open this page.", 404 "This
         document does not exist or you cannot open it.", 500 "Something went wrong. Reference: <ref>", empty
         (title prop only). Simulated: badge "Sample data" when `isMock()`.
      4. mocks: browser.ts, server.ts, handlers.ts, admin-handlers.ts as 3.16; hub/session.ts (`/api/v1/me` for
         the fixture people chosen by localStorage `kh-mock-person`: `reader` (groups sales), `approver` (groups
         sales, approver_groups sales), `admin` (admin true, admin_url `https://kh-admin.example.com`); and
         `/api/v1/ui/config` with name "Example Knowledge", facets Products `product:`, Regions `region:`,
         Topics `topic:`); admin/session.ts (`/api/me`, `/api/ui/config`). Fixtures typed by the schema types.
      5. src/reader: main.tsx (installTrustedTypes first, msw only when `isMock()` by dynamic import),
         routes.tsx with every route of 3.3 and 3.7 (`/`, `/signin`, `/library/*`, `/search`, `/datasets`,
         `/datasets/:name`, `/reviews`, `/reviews/:rev`, `/doc/:uuid`, `/doc/:uuid/v/:number`, `/rec/:uuid`,
         `/profile`, `*`), nav.ts (entries and visibility of 3.3), one stub per page of 3.16 (`export default
         function <Name>() { return <StatusPage kind="empty" title="<Name>" />; }`). SignIn.tsx complete (logo,
         name, welcome title and text, button "Sign in" linking `/auth/login`); NotFound.tsx (StatusPage 404);
         Profile.tsx complete (email, groups, approver groups, theme choice). src/admin: the same for the admin
         routes of 3.4, stubs for every admin page, the navigation of 3.3.
      6. Tests: src/reader/nav.test.tsx (Reviews hidden for `reader`, Administration link only for `admin`,
         Datasets hidden with an empty list), src/reader/pages/SignIn.test.tsx, AppFrame.test.tsx (skip link).
      7. `npm --prefix web run verify` and `cd web && npx vite build --mode admin`.
      Stop with status=blocked if Mantine 9.9.0 has no `getStyleNonce` prop.
    acceptance:
      - "npm --prefix web run verify exits 0 and cd web && npx vite build --mode admin writes dist/admin/admin.html"
      - "cd web && npx vitest run src/reader/nav.test.tsx src/shared/security passes (builds part def WebClient::UnifiedApplication: both entries and every route)"
  - id: p5-reading-components
    title: "Shared table, badges, sanitized Markdown, PDF preview and escaped diff components"
    depends_on: [p4-web-shell]
    complexity: M
    touches:
      - web/src/shared/components/DataTable.tsx
      - web/src/shared/components/AuthorityBadge.tsx
      - web/src/shared/components/LifecycleBadge.tsx
      - web/src/shared/components/ExtractionBadge.tsx
      - web/src/shared/components/*.test.tsx
      - web/src/reader/components/MarkdownView.tsx
      - web/src/reader/components/PdfPreview.tsx
      - web/src/reader/components/DiffView.tsx
      - web/src/reader/components/*.test.tsx
      - web/src/shared/mocks/fixtures/sample-pdf.ts
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.11, 3.12, 3.13 and 3.16
      0. `npm --prefix web ci --ignore-scripts`.
      1. DataTable.tsx: TanStack Table, manual paging with `next_cursor` (buttons "Previous" and "Next", the
         cursors of earlier pages kept in state), manual sorting through an `onSort(sort)` prop, column
         visibility menu, empty state through StatusPage, loading skeleton, `aria-busy` on the table.
      2. AuthorityBadge (name and rank colour), LifecycleBadge (document and revision states of 2.2),
         ExtractionBadge (`passed` green "Extraction passed", `degraded` yellow "Extraction degraded", `failed`
         red "Extraction failed", null nothing). The authority and extraction badges are separate components.
      3. MarkdownView.tsx: react-markdown + remark-gfm + rehype-sanitize with the default schema minus `img`,
         `a[href]` limited to http, https, mailto and relative URLs, links with `rel="noopener noreferrer"`
         and `target="_blank"` for absolute ones, heading ids `h-<slug>` (lower case, non-alphanumerics to `-`).
      4. PdfPreview.tsx: dynamic `import("pdfjs-dist")`, `GlobalWorkerOptions.workerSrc` from
         `new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url)`, `getDocument({data, isEvalSupported:
         false, enableXfa: false})`, one canvas page at a time, page input and Previous/Next, starts at the
         `page` prop, label "Original".
      5. DiffView.tsx: renders DiffLine kinds as text nodes in a Mantine Table (`add` green, `del` red, `hunk`
         grey, `context` plain), at most 100 lines per page with "Show more"; `⟨U+XXXX⟩` markers highlighted.
      6. sample-pdf.ts: the bytes of src/kh_convert/selftest.pdf as a base64 string constant (generate it once
         with `base64 -w0`) for the mocks of p7.
      7. Tests: MarkdownView.test.tsx (drops `<script>`, drops `javascript:` links, drops images and keeps the alt
         text, heading ids), DiffView.test.tsx (an `<img onerror>` line shows as text, bidi markers shown),
         DataTable.test.tsx (Next uses next_cursor, empty state), badges test.
      8. `npm --prefix web run verify`.
      Stop with status=blocked if PDF.js needs `isEvalSupported: true` or a CSP relaxation to render.
    acceptance:
      - "cd web && npx vitest run src/reader/components/MarkdownView.test.tsx src/reader/components/DiffView.test.tsx passes"
      - "npm --prefix web run verify exits 0"
      - "grep -rn 'isEvalSupported: false' web/src/reader/components/PdfPreview.tsx matches"
  - id: p6-home-library
    title: "Reader Home and Library with facets, table, filters and the document drawer"
    depends_on: [p5-reading-components]
    complexity: M
    touches:
      - web/src/reader/pages/Home.tsx
      - web/src/reader/pages/Library.tsx
      - web/src/reader/pages/Home.test.tsx
      - web/src/reader/pages/Library.test.tsx
      - web/src/reader/components/FacetTree.tsx
      - web/src/reader/components/DocumentTable.tsx
      - web/src/reader/components/DocumentPanel.tsx
      - web/src/reader/components/FacetTree.test.tsx
      - web/src/shared/mocks/hub/catalog.ts
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.3, 3.7 and 3.16
      0. `npm --prefix web ci --ignore-scripts`.
      1. hub/catalog.ts: handlers for `/api/v1/facets` and `/api/v1/documents` with 60 fixture documents across
         groups sales and hr, labels `product:ember`, `product:flint`, `region:emea`, `region:apac`, `topic:hr`,
         `topic:pricing`, three authorities (authoritative 3, reference 2, informal 1), two superseded, three
         stale, sorting and paging (limit, cursor = base64 offset) and every filter of 3.7 applied in memory.
      2. FacetTree.tsx: Mantine Tree of the facets of `/api/v1/facets` (one root per `ui.facets` entry, then
         Sources, Groups), counts in brackets, selecting a node navigates to its Library route.
      3. DocumentTable.tsx on DataTable: columns title, authority, lifecycle, labels, group, updated, review by,
         extraction; row menu Open, Open original source (only with `source_url`), Download original, Copy link.
      4. Library.tsx: route parsing of 3.3, breadcrumbs, filter bar (authority multi-select, stale switch,
         include superseded switch, updated after/before as `TextInput type="date"`, title filter), sort menu
         with the five sorts; filters live in the URL query.
      5. DocumentPanel.tsx: right drawer (Mantine Drawer below `md`) with title, badges, labels, source,
         "Superseded by" link, buttons Open and Download original.
      6. Home.tsx: welcome title and text, "Recently updated" (first 10 by `updated_desc`), "Due for review"
         (`review_by_asc`, stale only), and for a person with approver groups only, "<n> reviews waiting" from
         the length of `GET /api/v1/reviews` (p8 owns that mock; Home.test.tsx registers its own handler with
         `server.use`).
      7. Tests: Library.test.tsx (facet click filters, sort changes the request, superseded hidden by default),
         Home.test.tsx (reviews waiting shown only for `approver`), FacetTree.test.tsx.
      8. `npm --prefix web run verify`.
    acceptance:
      - "cd web && npx vitest run src/reader/pages/Home.test.tsx src/reader/pages/Library.test.tsx src/reader/components/FacetTree.test.tsx passes"
      - "npm --prefix web run verify exits 0"
  - id: p7-document-page
    title: "Reader document page: Preview, Details, History and Processing tabs"
    depends_on: [p6-home-library]
    complexity: M
    touches:
      - web/src/reader/pages/Document.tsx
      - web/src/reader/pages/Document.test.tsx
      - web/src/reader/components/HistoryTab.tsx
      - web/src/reader/components/ProcessingTab.tsx
      - web/src/reader/components/HistoryTab.test.tsx
      - web/src/reader/components/reasons.ts
      - web/src/shared/mocks/hub/document.ts
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.3, 3.7, 3.11 and 3.15
      0. `npm --prefix web ci --ignore-scripts`.
      1. hub/document.ts: handlers for `/api/v1/documents/{id}`, `/revisions`, `/content` and `/original` over
         the ids of hub/catalog.ts (import its fixtures): one PDF document (original = sample-pdf.ts, content
         Markdown with a degraded extraction `pages_without_text`), one Markdown document with three revisions
         (2 published retired, 3 published), one superseded document; any unknown or other-group id answers 404
         `not_found`.
      2. Document.tsx: routes `/doc/:uuid` and `/doc/:uuid/v/:number`, `#page=<n>` and `#h-<slug>`; header with
         title, AuthorityBadge, LifecycleBadge, "Superseded by <title>" link; tabs Preview (PdfPreview for pdf,
         MarkdownView labelled "Document text" for text/markdown and text/plain, MarkdownView labelled
         "Extracted text" otherwise, with the yellow notice "Extraction is incomplete: <reasons in words>" when
         degraded), Details (every DocumentDetail field in a definition list), History (HistoryTab), Processing
         (ProcessingTab); buttons Download original and Copy link. A 404 shows StatusPage 404 with "This
         document does not exist or you cannot open it."
      3. HistoryTab.tsx: RevisionRow table, open a revision, compare two revisions with DiffView over their
         contents (line diff with the `diff` package), at most 100 lines a page.
      4. ProcessingTab.tsx: rendition state, reasons in words (the map of 3.11 as `web/src/reader/components/reasons.ts`, also used by the
         degraded notice), converter versions.
      5. Tests: Document.test.tsx (scenario `Link opened by a non-member`: an id of group finance shows the
         404 text; PDF tab label "Original"; degraded notice), HistoryTab.test.tsx (compare shows a diff).
      6. `npm --prefix web run verify`.
    acceptance:
      - "cd web && npx vitest run src/reader/pages/Document.test.tsx src/reader/components/HistoryTab.test.tsx passes (includes scenario Link opened by a non-member)"
      - "npm --prefix web run verify exits 0"
  - id: p8-reviews-pages
    title: "Reader Reviews list and review page with escaped diff and decision form"
    depends_on: [p5-reading-components]
    complexity: M
    touches:
      - web/src/reader/pages/Reviews.tsx
      - web/src/reader/pages/Review.tsx
      - web/src/reader/pages/Reviews.test.tsx
      - web/src/reader/pages/Review.test.tsx
      - web/src/reader/components/DecisionForm.tsx
      - web/src/reader/components/DecisionForm.test.tsx
      - web/src/reader/components/ReviewBadge.tsx
      - web/src/reader/nav.ts
      - web/src/shared/mocks/hub/reviews.ts
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.6, 3.7 and 3.13
      0. `npm --prefix web ci --ignore-scripts`.
      1. hub/reviews.ts: `/api/v1/reviews` (two pending revisions of group sales, one with a degraded
         extraction), `/api/v1/reviews/{rev}` (ReviewDetail with a diff containing `<script>` text, a bidi
         marker `⟨U+202E⟩` and a metadata change), `POST /decision` answering 200, or 409 `proposal_changed`
         when the digest is `stale`, or 401 `reauth` when localStorage `kh-mock-reauth` is set; 403 `forbidden`
         for the `reader` person.
      2. Reviews.tsx: table of ReviewRow, extraction badge, link to each review. ReviewBadge.tsx: the pending
         count from `GET /api/v1/reviews` (only for approvers); nav.ts shows it on the Reviews entry.
      3. Review.tsx: facts, DiffView of the source diff first, the metadata diff table second, "Show formatted"
         toggle rendering the proposed text with MarkdownView, extraction block, DecisionForm.
      4. DecisionForm.tsx: radio of the allowed decisions, authority select (`authorities`), note (at most 2000
         characters, counter), submit posts `{decision, digest, rendition, authority, note}`; on 409 shows "This
         proposal changed since you opened it. Reload to see the new version." with a Reload button; on
         success a notification "Decision saved" and back to `/reviews`.
      5. Tests: Review.test.tsx (scenario `Review body shown as text`: the `<script>` line is text and no script
         element exists, the bidi marker is shown), DecisionForm.test.tsx (posts the digest and the CSRF header,
         409 text), Reviews.test.tsx (reader sees StatusPage 403).
      6. `npm --prefix web run verify`.
    acceptance:
      - "cd web && npx vitest run src/reader/pages/Review.test.tsx src/reader/components/DecisionForm.test.tsx passes (includes scenario Review body shown as text)"
      - "npm --prefix web run verify exits 0"
  - id: p9-search-datasets
    title: "Reader Search, record view and dataset pages"
    depends_on: [p6-home-library]
    complexity: M
    touches:
      - web/src/reader/pages/Search.tsx
      - web/src/reader/pages/Record.tsx
      - web/src/reader/pages/Datasets.tsx
      - web/src/reader/pages/Dataset.tsx
      - web/src/reader/pages/Search.test.tsx
      - web/src/reader/pages/Dataset.test.tsx
      - web/src/shared/mocks/hub/search.ts
      - web/src/shared/mocks/hub/datasets.ts
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.7, 3.10 and 3.11
      0. `npm --prefix web ci --ignore-scripts`.
      1. hub/search.ts: `/api/v1/search` returning hits over the catalog fixtures (title or snippet contains q),
         `mode` "keyword" when q contains `offline`, else "hybrid"; `/api/v1/records/{id}` for two records.
         hub/datasets.ts: `/api/v1/datasets` (two datasets) and `/rows` with filter and order.
      2. Search.tsx: query box, the four presets of 3.10 as a SegmentedControl ("Find a document" uses
         `/api/v1/documents?q_title=`), authority and label filters, include history switch; hits with
         highlighted snippet (Mantine Highlight on the escaped text), page and heading link
         `/doc/<uuid>#page=<n>`; a notice "Keyword search only: meaning search is unavailable right now." when
         mode is keyword.
      3. Record.tsx: read-only record view (title, body as text, source).
      4. Datasets.tsx and Dataset.tsx: list, then a DataTable of rows with column filters and sort, `as_of` date.
      5. Tests: Search.test.tsx (keyword notice, preset "Find a document" calls documents), Dataset.test.tsx.
      6. `npm --prefix web run verify`.
    acceptance:
      - "cd web && npx vitest run src/reader/pages/Search.test.tsx src/reader/pages/Dataset.test.tsx passes"
      - "npm --prefix web run verify exits 0"
  - id: p10-admin-operations
    title: "Admin Overview, Pipeline, Processing and Hub keys pages with the operation form"
    depends_on: [p5-reading-components]
    complexity: M
    touches:
      - web/src/admin/pages/Overview.tsx
      - web/src/admin/pages/Pipeline.tsx
      - web/src/admin/pages/Processing.tsx
      - web/src/admin/pages/Keys.tsx
      - web/src/admin/components/OpForm.tsx
      - web/src/admin/**/*.test.tsx
      - web/src/shared/mocks/admin/operations.ts
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 2.1, 2.3, 3.3 and 3.14
      0. `npm --prefix web ci --ignore-scripts`.
      1. admin/operations.ts: handlers for `/api/health`, `/api/pipeline`, `/api/renditions`, `/api/keys`,
         `POST /api/ops` and `GET /api/ops/{id}` (preview answers a diff text, apply answers a job that is
         `done` on the second poll).
      2. OpForm.tsx: the preview-then-apply flow of panel/static/ops.js (read it): form fields from a field
         list prop, Preview shows the diff or dry-run output in a Code block, Apply runs and polls
         `/api/ops/{id}` every second until done, shows exit code and output; previewless ops ask for a confirm.
      3. Overview.tsx (health checks, pipeline counters, config digest, policy drift), Pipeline.tsx (failed jobs,
         retry, reclaim, requeue, reindex, move an item, each through OpForm), Processing.tsx (renditions table
         with state filter, diagnostics drawer, "Reprocess failed" through OpForm with dry run first),
         Keys.tsx (key table, revoke through OpForm; no create button, a note "Create keys with kh key create").
      4. Tests: one test per page for data, empty and error states; OpForm.test.tsx (apply disabled until preview).
      5. `npm --prefix web run verify` and `cd web && npx vite build --mode admin`.
    acceptance:
      - "cd web && npx vitest run src/admin passes"
      - "npm --prefix web run verify exits 0"
  - id: p11-admin-directory-pages
    title: "Admin Groups, People, Labels and Datasets pages with their operations"
    depends_on: [p10-admin-operations]
    complexity: M
    touches:
      - web/src/admin/pages/Groups.tsx
      - web/src/admin/pages/People.tsx
      - web/src/admin/pages/Labels.tsx
      - web/src/admin/pages/Datasets.tsx
      - web/src/admin/pages/Groups.test.tsx
      - web/src/admin/pages/People.test.tsx
      - web/src/admin/pages/Labels.test.tsx
      - web/src/admin/pages/Datasets.test.tsx
      - web/src/shared/mocks/admin/directory.ts
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 2.1, 2.3 and 3.14
      0. `npm --prefix web ci --ignore-scripts`.
      1. admin/directory.ts: handlers for `/api/groups`, `/api/labels`, `/api/datasets` with fixtures typed by
         admin-schema.d.ts.
      2. Pages, each operation through OpForm (op names of panel/ops.py OPS): Groups (stats, members, approvers,
         directory refs read-only; group.*, approver.*), People (person.add/remove, member.add/remove), Labels
         (label.*, the `ui.facets` prefixes marked with a "Facet" badge), Datasets (every dataset.* op, with
         the set_choices, history and max_outdated_percent fields).
      3. Tests per page: data, empty and error states; People.test.tsx applies member.add after a preview.
      4. `npm --prefix web run verify`.
    acceptance:
      - "cd web && npx vitest run src/admin/pages/Groups.test.tsx src/admin/pages/People.test.tsx src/admin/pages/Labels.test.tsx src/admin/pages/Datasets.test.tsx passes"
      - "npm --prefix web run verify exits 0"
  - id: p12-admin-read-pages
    title: "Admin Authority and policies, Audit and Usage pages"
    depends_on: [p10-admin-operations]
    complexity: S
    touches:
      - web/src/admin/pages/Authority.tsx
      - web/src/admin/pages/Audit.tsx
      - web/src/admin/pages/Usage.tsx
      - web/src/admin/pages/Authority.test.tsx
      - web/src/admin/pages/Audit.test.tsx
      - web/src/admin/pages/Usage.test.tsx
      - web/src/shared/mocks/admin/reads.ts
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 2.3 and 3.14
      0. `npm --prefix web ci --ignore-scripts`.
      1. admin/reads.ts: handlers for `/api/authority`, `/api/policies`, `/api/audit` (keyset `next`) and
         `/api/usage`.
      2. Authority.tsx (categories with rank and retrieval weight, policies with approver group and maximum
         authority, a red "Drift" badge when `in_sync` is false; read-only), Audit.tsx (filters since, action,
         target; "Load more" with `before`), Usage.tsx (days table: day, searches, opens, people; top
         documents; no query text anywhere).
      3. Tests per page; Usage.test.tsx asserts no element contains the text "query".
      4. `npm --prefix web run verify`.
    acceptance:
      - "cd web && npx vitest run src/admin/pages/Authority.test.tsx src/admin/pages/Audit.test.tsx src/admin/pages/Usage.test.tsx passes"
      - "npm --prefix web run verify exits 0"
  - id: p13-prototype-e2e
    title: "Playwright journeys, axe, keyboard, CSP check and screenshots on mock data"
    depends_on: [p7-document-page, p8-reviews-pages, p9-search-datasets, p11-admin-directory-pages, p12-admin-read-pages]
    complexity: M
    human_gate: true
    touches:
      - web/e2e/**
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.3, 3.12, 3.20 and 3.22
      0. `npm --prefix web ci --ignore-scripts` and `npx --prefix web playwright install chromium` (in a cloud
         session the browsers are already installed; on a version mismatch use executablePath
         `/opt/pw-browsers/chromium`).
      1. e2e/fixtures.ts: a test fixture that sets localStorage `kh-mock-person`, collects console messages and
         `securitypolicyviolation` events (added with `page.addInitScript`), and fails the test on any.
      2. e2e/journeys.spec.ts: journeys 1 to 4 of 3.3 on mock data, plus `Link opened by a non-member`.
         e2e/admin.spec.ts (admin projects of p3, port 5198): journeys 5 and 6, tests `admin-overview` and
         `admin-groups`, axe on every admin page, and `@screenshot` tests for admin Overview and Processing.
      3. e2e/a11y.spec.ts: @axe-core/playwright on every reader page of the journeys, light and dark, tags of
         3.20, zero violations. e2e/keyboard.spec.ts: journeys 1, 3 and 4 with keyboard only.
      4. e2e/screens.spec.ts tagged `@screenshot`: one full-page screenshot per reader page (Home, Library,
         Document PDF, Review, Search) at desktop size into `test-results/screens/<name>.png`, so the owner finds
         them in `web/test-results/screens/` for the gate.
      5. The servers of p3 are `vite preview` of the mock builds; vite.config.ts and playwright.config.ts are
         not edited. e2e/fixtures.ts adds the CSP of 3.12 through `page.route` on every HTML document response
         (fetch the original with `route.fetch()`, write a fixed nonce into `<meta name="kh-style-nonce"
         content="">`, add the `Content-Security-Policy` header with that nonce), so the violation check runs
         against the production policy.
      6. `npm --prefix web run e2e` exits 0.
      Stop with status=blocked if a CSP or Trusted Types violation comes from Mantine or PDF.js (risks R1, R3),
      naming the component and the directive.
    acceptance:
      - "npm --prefix web run e2e exits 0 (journeys, admin, a11y, keyboard, screens)"
      - "grep -n 'securitypolicyviolation' web/e2e/fixtures.ts matches"
  - id: p14-ui-config-branding
    title: "ui section in kh.yaml, branding files and the branding directory setting"
    depends_on: [p13-prototype-e2e]
    complexity: M
    touches:
      - src/knowledge_hub/config.py
      - src/knowledge_hub/branding.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/panel/settings.py
      - src/knowledge_hub/webpage.py
      - deploy/kh.example.yaml
      - tests/unit/test_ui_config.py
      - tests/unit/test_branding_files.py
      - tests/unit/test_webpage.py
    brief: |
      Read first: README.md, docs/reference/configuration.md, docs/plans/115/plan.md section 3.5
      1. config.py: `UiBranding`, `UiFacet`, `UiConfig` with every key, default and rule of 3.5 (extra="forbid"),
         `ui: UiConfig = UiConfig()` on the root model; the facet-prefix rule checks the root `labels`. Error
         texts `ui.branding.primary_color: must be #RRGGBB`, `ui.branding.<key>: not a safe branding file name`,
         `ui.facets[<i>].prefix: no label starts with <prefix>`.
      2. branding.py: `ui_config_answer(cfg) -> dict` (the body of 3.5 with `/branding/<name>` URLs) and
         `async def branding_response(name: str, cfg, directory: Path) -> Response` implementing every check
         and header of 3.5 (allowlist, realpath, regular file, 512 KiB, magic bytes, ETag, SVG CSP, 404 with an
         empty body otherwise).
      3. settings.py: `branding_dir: Path | None` (`KH_BRANDING_DIR`) and a property resolving the default
         `<dir of config_file>/branding`. panel/settings.py: the same key.
      4. deploy/kh.example.yaml: a commented `ui:` example (the block of 3.5).
      4a. webpage.py: `page_csp`, `page_headers` and `render_page` exactly as 3.12, importing nothing from
         `knowledge_hub.mcp` or `knowledge_hub.web`; tests/unit/test_webpage.py (title escaped, nonce in meta
         and CSP, `ValueError` when a head string is missing, no 'unsafe-inline' or 'unsafe-eval').
      5. Tests (unit marker): test_ui_config.py with scenarios `Bad colour refused`, `Unsafe branding file name`,
         `Defaults without a ui section` (test names test_bad_colour_refused, test_unsafe_branding_file_name,
         test_defaults_without_ui_section) and prefix, title and facet-count rules. test_branding_files.py with
         scenario `Unlisted branding file` (test_unlisted_branding_file), symlink outside the directory, size
         limit, wrong magic bytes, SVG headers, ETag.
      6. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_ui_config.py tests/unit/test_branding_files.py -q passes (scenarios Bad colour refused, Unsafe branding file name, Defaults without a ui section, Unlisted branding file)"
      - ".venv/bin/python -m pytest tests/unit/test_config.py -q passes"
  - id: p15-search-keyword-fallback
    title: "Keyword fallback when the embedder fails, with mode and a counter"
    depends_on: [p13-prototype-e2e]
    complexity: S
    touches:
      - src/knowledge_hub/tools/search.py
      - src/knowledge_hub/metrics.py
      - tests/unit/test_search_fallback.py
      - tests/integration/test_search_embed_guard.py
    brief: |
      Read first: README.md, docs/architecture/design.md (search section), docs/plans/115/plan.md section 3.10
      1. tools/search.py: the archived-label early return (around line 126) answers `"mode": "keyword"` too.
         Around line 142: when `embed` is true, wrap the embed call in
         `asyncio.wait_for(..., 3.0)`; on `EmbeddingError` or `TimeoutError` log the warning of 3.10 (no query
         text), increment `kh_search_keyword_fallback_total`, and continue with `vector = None`. Add
         `"mode": "hybrid" if vector is not None else "keyword"` to the answer.
      2. metrics.py: the counter `kh_search_keyword_fallback_total` (same registry pattern as the others).
      3. tests/unit/test_search_fallback.py: test_embedder_down_returns_keyword_hits (scenario `Embedder down`,
         fake embedder raising EmbeddingError), test_embed_timeout_falls_back, test_fallback_logs_no_query_text,
         test_counter_increments.
      4. tests/integration/test_search_embed_guard.py: assert `mode` in the existing tests of scenarios
         `Multi-group caller without audience` (keyword) and `Single embeddable group` (hybrid).
      5. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_search_fallback.py -q passes (scenario Embedder down)"
      - ".venv/bin/python -m pytest tests/integration/test_search_embed_guard.py -q passes (scenarios Multi-group caller without audience, Single embeddable group)"
  - id: p16-web-session
    title: "Browser sign-in, session cookie, WebUser, CSRF and the session settings"
    depends_on: [p14-ui-config-branding, p15-search-keyword-fallback]
    complexity: M
    touches:
      - src/knowledge_hub/web/__init__.py
      - src/knowledge_hub/web/session.py
      - src/knowledge_hub/web/people.py
      - src/knowledge_hub/web/csrf.py
      - src/knowledge_hub/review/auth.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/metrics.py
      - tests/unit/test_web_session.py
      - tests/unit/test_web_csrf.py
      - tests/unit/test_web_people.py
      - tests/unit/test_settings.py
    brief: |
      Read first: README.md, docs/guides/runbook-identity.md, docs/plans/115/plan.md sections 3.6 and 3.19
      1. settings.py: the settings of 3.6 (`session_key_file`, `session_minutes`, `admin_url`,
         `download_concurrency`), `web_enabled` property, start-up refusal text "KH_SESSION_KEY_FILE must hold at
         least 32 bytes".
      2. web/session.py: `WebContext` exactly as 3.6, and `build_session_routes(web: WebContext) -> list[Route]` for `/auth/login`,
         `/auth/callback`, `/auth/logout` exactly as 3.6 (flow cookie, session cookie, refusal texts, signed_in
         audit through `caller_tx`, meta-refresh page); logout clears the cookie and answers 204. Copy the
         flow-cookie and meta-refresh pattern of review/auth.py.
      3. web/people.py: `WebUser`, `async def resolve_user(request, web: WebContext) -> WebUser | None` (groups
         and admin exactly as 3.6) and `approver_groups(membership: Membership, config: KhConfig, email: str)
         -> frozenset[str]` with the body of review/auth.py:127; review/auth.py keeps
         `approver_groups(ctx, email)` as a wrapper returning `approver_groups(_membership(ctx), ctx.config,
         email)` from web/people.py (its tests stay unchanged).
      4. web/csrf.py: `csrf_token(key, iat, email) -> str` and `check_write(request, settings, user) -> None`
         raising a 403 `{"error":"csrf"}` exactly as 3.6.
      5. metrics.py: `kh_web_signins_total{result}`.
      6. Tests (unit marker, fakes for the IdP and the pools): test_web_session.py with scenarios
         `Sign-in of a member` (test_sign_in_of_a_member), `Person without a group`
         (test_person_without_a_group), `Removed member loses access` (test_removed_member_loses_access),
         `Logout` (test_logout), future iat refused, expiry; test_web_csrf.py with scenario `Missing token`
         (test_missing_token) and Origin, Sec-Fetch-Site and content-type cases; test_web_people.py;
         test_settings.py: scenario `Short session key` (test_short_session_key) and the minutes bounds.
      7. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
      Do not mount the routes in app.py (p18 does). Stop with status=blocked if `UpstreamClient` cannot run a
      second redirect URI without changing its signature (name the method).
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_web_session.py tests/unit/test_web_csrf.py tests/unit/test_web_people.py -q passes (scenarios Sign-in of a member, Person without a group, Removed member loses access, Logout, Missing token)"
      - ".venv/bin/python -m pytest tests/unit/test_settings.py -q -k short_session_key passes (scenario Short session key)"
      - "grep -n 'class WebContext' src/knowledge_hub/web/session.py matches (builds part def HubRuntime::WebSession)"
  - id: p17-reader-definers
    title: "Migration 0024: reader history definers and the Library indexes"
    depends_on: [p13-prototype-e2e]
    complexity: S
    touches:
      - src/knowledge_hub/migrations/0024_reader_views.sql
      - tests/integration/test_reader_definers.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    brief: |
      Read first: README.md, docs/architecture/design.md (access model), docs/plans/115/plan.md section 3.9
      1. Copy the definer style of src/knowledge_hub/migrations/0012 and 0021 (`SECURITY DEFINER`,
         `SET search_path = kh, pg_temp`, `REVOKE ALL ... FROM PUBLIC`, `GRANT EXECUTE ... TO kh_app`).
      2. 0024_reader_views.sql: `kh.document_history`, `kh.reader_revision` and the two indexes exactly as 3.9.
      2a. tests/integration/test_migrate_runner.py: add `READER_VIEWS = "0024_reader_views.sql"` and append it to
         the list of `test_eight_migrations_are_shipped`; tests/integration/test_migration_0017.py: append
         `"0024_reader_views.sql"` to `AFTER`.
      3. tests/integration/test_reader_definers.py: scenario `Pending revision not shown`
         (test_pending_revision_not_shown), rejected, stale and changes-requested hidden, hidden document returns
         nothing, moved document returns only revisions after the move, test_kh_app_cannot_select_revisions.
      4. `.venv/bin/python -m pytest tests/integration/test_reader_definers.py -q` with Postgres from
         scripts/ensure_test_pg.sh.
      Stop with status=blocked as risk R5 says.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_reader_definers.py -q passes (scenario Pending revision not shown)"
  - id: p18-rest-catalog
    title: "REST guard, deps wiring, keyset cursor and the list reads: me, ui config, facets, documents"
    depends_on: [p16-web-session, p17-reader-definers]
    complexity: M
    touches:
      - src/knowledge_hub/web/guard.py
      - src/knowledge_hub/web/cursor.py
      - src/knowledge_hub/web/routes.py
      - src/knowledge_hub/read/__init__.py
      - src/knowledge_hub/read/documents.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/app.py
      - src/knowledge_hub/auth/hostguard.py
      - src/knowledge_hub/metrics.py
      - tests/unit/test_web_cursor.py
      - tests/integration/conftest.py
      - tests/integration/test_rest_catalog.py
    brief: |
      Read first: README.md, docs/architecture/design.md (access model), docs/plans/115/plan.md sections 3.6, 3.7 and 3.20
      1. deps.py: build `WebContext` (p16) as 3.6 when `settings.web_enabled`, with `upstream_for("/auth/callback")`,
         and add `web: WebContext | None = None` to Deps. settings.py: `review_enabled` as 3.6 (the
         `review_key_file or web_enabled` form).
      2. web/guard.py: `rest_guard` as 3.7 (WebUser, rate limit, `caller_tx`, `Caller(..., token_id=None, ...)`,
         ToolCall, KhError mapping, fixed texts, `Cache-Control: no-store`, 401 on an Authorization header,
         `usage.write_events` after the handler, `kh_web_requests_total{route, status}` in metrics.py).
      3. web/cursor.py: `encode_list_cursor(key, email, sort, last, filters) -> str` and
         `decode_list_cursor(key, email, sort, filters, token) -> tuple[Any, uuid.UUID]` exactly as 3.7.
      4. read/documents.py: `list_documents(call, params, cursor_key, email) -> dict` (filters, sorts and keysets
         of 3.7) and `facets(call, ui) -> dict` (counts under RLS).
      5. web/routes.py: `build_web_routes(web, deps, settings) -> list[Route]` with the session routes of p16 and
         `/api/v1/me`, `/api/v1/ui/config`, `/api/v1/facets`, `/api/v1/documents`. app.py mounts them when
         `deps.web` is set; hostguard.py gains the `/auth/` and `/api/v1/` prefixes (p23 adds the rest).
      6. tests/unit/test_web_cursor.py (round trip, foreign email, other sort, changed filters, tampered MAC).
         tests/integration/conftest.py: fixture `web_client(groups, approver_groups=(), admin=False)` that signs
         a session cookie with a test key. tests/integration/test_rest_catalog.py: scenarios `Hidden document`
         at the list level (a finance document is absent), `Facet counts leak nothing`
         (test_facet_counts_leak_nothing), `Administrator link only for administrators`
         (test_admin_link_only_for_admins), OAuth token refused (401), superseded hidden, every sort, paging
         through 120 documents, sources facet, answers validate against the p1 models, usage events written,
         test_document_list_p95 and test_facets_p95 (marked `slow`).
      7. `.venv/bin/python -m ruff check .`, `.venv/bin/python -m pytest -q -m unit` and
         `.venv/bin/python -m pytest tests/integration/test_rest_catalog.py -q`.
      Stop with status=blocked as risk R4 says when an answer cannot match its p1 model.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_rest_catalog.py tests/unit/test_web_cursor.py -q passes (scenarios Facet counts leak nothing, Administrator link only for administrators; builds part def HubRuntime::WebApi)"
      - ".venv/bin/python -m pytest tests/unit/test_api_contract.py -q passes"
  - id: p19-rest-document-reads
    title: "REST document detail, revisions, records and search"
    depends_on: [p18-rest-catalog]
    complexity: M
    touches:
      - src/knowledge_hub/web/reads.py
      - src/knowledge_hub/web/routes.py
      - tests/integration/test_rest_documents.py
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.7, 3.9 and 3.10
      1. web/reads.py: handlers for `/api/v1/documents/{id}` (the get_doc logic of tools/docs.py without `body`,
         plus `url`, `superseded_by_title`, `rendition` summary, `history_count`), `/revisions`
         (`kh.document_history`), `/api/v1/records/{id}` and `/api/v1/search` (tools/search.py `search` through
         ToolCall, hits with `url`), each inside `rest_guard`; ids are bare UUIDs (400 otherwise).
      2. web/routes.py: add the four routes.
      3. tests/integration/test_rest_documents.py: scenarios `Hidden document` (test_hidden_document: 404
         `not_found` for a finance document) and `Link opened by a non-member` (the detail of another group's
         document answers the same 404 as a missing id), revisions after a move, record view, search mode and
         hits, answers validate against the p1 models.
      4. `.venv/bin/python -m ruff check .` and the test file.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_rest_documents.py -q passes (scenarios Hidden document, Link opened by a non-member)"
  - id: p20-rest-content
    title: "REST content, original download with audit and limits, datasets"
    depends_on: [p19-rest-document-reads]
    complexity: M
    touches:
      - src/knowledge_hub/web/content.py
      - src/knowledge_hub/web/routes.py
      - src/knowledge_hub/metrics.py
      - tests/integration/test_rest_content.py
    brief: |
      Read first: README.md, docs/guides/document-processing.md, docs/plans/115/plan.md sections 3.7, 3.11 and 3.19
      1. web/content.py: handlers for `/content`, `/original` (exact headers of 3.7, `kh.reader_revision`,
         `revisions/store.read_verified`, an `asyncio.Semaphore(download_concurrency)` per process tried
         without waiting, 429 `rate_limited` beyond, audit `original_downloaded`, `kh_downloads_total{result}`),
         `/api/v1/datasets` and `/api/v1/datasets/{name}/rows` through the dataset tools.
      2. web/routes.py: add the four routes.
      3. tests/integration/test_rest_content.py: scenario `Download of a PDF original`
         (test_download_of_a_pdf_original: bytes, attachment, nosniff, sandbox CSP, audit event), Markdown
         content, extracted content with extraction state, retired revision content, hidden document 404,
         concurrency 429, datasets rows with filter.
      4. `.venv/bin/python -m ruff check .` and the test file.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_rest_content.py -q passes (scenario Download of a PDF original)"
  - id: p21-review-service
    title: "Extract the review data logic into review/service.py"
    depends_on: [p16-web-session]
    complexity: M
    touches:
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/review/app.py
      - src/knowledge_hub/review/actions.py
      - src/knowledge_hub/review/render.py
      - tests/unit/test_review_service.py
    brief: |
      Read first: README.md, docs/guides/governance.md, docs/plans/115/plan.md section 3.13
      1. review/service.py: `pending_for`, `proposal`, `decide`, the dataclasses `ReviewItem`, `ReviewProposal`,
         `Decision`, `DecisionOutcome`, and `diff_lines`, the marker helper, `facts` and `meta_rows` moved from
         review/render.py, exactly as 3.13. review/render.py imports them back (no duplicate code);
         review/app.py and review/actions.py call the service so the HTML page behaves exactly as before.
      2. tests/unit/test_review_service.py: diff_lines markers for a bidi and a zero-width character, meta_rows
         changed flags, the allowed decisions for a degraded extraction.
      3. `.venv/bin/python -m ruff check .`, `.venv/bin/python -m pytest -q -m unit`, and
         `.venv/bin/python -m pytest tests/integration/test_review_page.py tests/integration/test_review_actions.py -q`
         unchanged and green.
      Stop with status=blocked as risk R6 says.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_review_service.py tests/unit/test_review_render.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_review_page.py tests/integration/test_review_actions.py -q passes with no test file changed"
  - id: p22-rest-reviews
    title: "REST review API with CSRF and fresh sign-in"
    depends_on: [p20-rest-content, p21-review-service]
    complexity: M
    touches:
      - src/knowledge_hub/web/reviews.py
      - src/knowledge_hub/web/routes.py
      - tests/integration/test_rest_reviews.py
    brief: |
      Read first: README.md, docs/guides/governance.md, docs/plans/115/plan.md sections 3.6, 3.7 and 3.13
      1. web/reviews.py: `/api/v1/reviews`, `/api/v1/reviews/{rev}`, `POST /api/v1/reviews/{rev}/decision` on
         `web.review_pool` through review/service.py, CSRF check of p16, the fresh sign-in rule, the error
         mapping of 3.13; 403 `forbidden` without approver groups.
      2. web/routes.py: add the three routes.
      3. tests/integration/test_rest_reviews.py: scenarios `Review page requires sign-in` (401 without the
         cookie), `Approver sees only own groups' revisions`, `Cross-site approval is refused`, `Review body
         shown as text` (diff lines are text with markers), `Reader without review rights` (403 forbidden),
         `Decision needs a recent sign-in` (401 reauth), `Approval of a changed proposal` (409
         proposal_changed), and approve, accept_degraded, reject, changes each storing the existing audit action.
      4. `.venv/bin/python -m ruff check .` and the test file.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_rest_reviews.py -q passes (scenarios Review page requires sign-in, Approver sees only own groups' revisions, Cross-site approval is refused, Review body shown as text, Reader without review rights, Decision needs a recent sign-in, Approval of a changed proposal; changes part def HubRuntime::ReviewPage)"
  - id: p23-web-static
    title: "Serve the reader build with the CSP, nonce, title and the public path prefixes"
    depends_on: [p22-rest-reviews]
    complexity: M
    touches:
      - src/knowledge_hub/web/static.py
      - src/knowledge_hub/web/routes.py
      - src/knowledge_hub/webui/__init__.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/app.py
      - src/knowledge_hub/auth/hostguard.py
      - tests/unit/test_web_static.py
      - tests/unit/test_hostguard_paths.py
      - tests/fixtures/webui/**
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.1, 3.5 and 3.12
      1. settings.py: `webui_dir: Path | None` (`KH_WEBUI_DIR`, default the `knowledge_hub/webui/dist`
         package directory). webui/__init__.py: empty.
      2. web/static.py: `/assets/{path}`, the explicit client routes answering `index.html` through
         `webpage.render_page` and `webpage.page_headers` (p14) with a fresh nonce per response; 503 "the web application is not built" without the
         directory; `/branding/{name}` through branding.branding_response.
      3. hostguard.py and app.py: the prefixes and exact paths of 3.12.
      4. tests/fixtures/webui/index.html (the head of p3 step 1, literally) and assets/app.js.
      5. tests/unit/test_web_static.py: scenarios `Client route served by the hub`
         (test_client_route_served_by_the_hub), `Configured name in the page title`
         (test_configured_name_in_the_page_title), `Inline script refused` (test_inline_script_refused), nonce
         differs per response, 503 without build, assets immutable cache. tests/unit/test_hostguard_paths.py:
         scenarios `No converter interface reachable` (test_no_converter_interface_reachable) and `No admin API
         on the hub` (test_no_admin_api_on_the_hub), plus `/ingest/upload`, `/metrics`, `/healthz` 404.
      6. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_web_static.py tests/unit/test_hostguard_paths.py -q passes (scenarios Client route served by the hub, Configured name in the page title, Inline script refused, No converter interface reachable, No admin API on the hub)"
  - id: p24-mcp-links
    title: "Document links in MCP answers and review_url to the application"
    depends_on: [p23-web-static]
    complexity: S
    touches:
      - src/knowledge_hub/links.py
      - src/knowledge_hub/tools/docs.py
      - src/knowledge_hub/tools/search.py
      - src/knowledge_hub/tools/sync.py
      - tests/unit/test_links.py
      - tests/integration/test_tool_get_doc.py
      - tests/integration/test_list_stale.py
      - tests/integration/test_sync_document.py
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.13 and 3.15
      1. links.py: `doc_url` as 3.15.
      2. tools/docs.py get_doc (documents) and list_stale items add `url`; tools/search.py document hits add
         `url` with `#page=<page_from>`; tools/sync.py `_review_url` answers `<public>/reviews/<revision>` when
         `settings.web_enabled`, else as today.
      3. tests/unit/test_links.py; tests/integration/test_tool_get_doc.py: scenarios `get_doc of a document
         returns authority and revision` (existing test, keep) and `get_doc carries the application link`
         (test_get_doc_carries_the_application_link); test_list_stale.py url; test_sync_document.py review_url.
      4. `.venv/bin/python -m ruff check .` and the test files.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_links.py tests/integration/test_tool_get_doc.py -q passes (scenarios get_doc of a document returns authority and revision, get_doc carries the application link)"
      - ".venv/bin/python -m pytest tests/integration/test_list_stale.py tests/integration/test_sync_document.py -q passes"
  - id: p25-panel-admin-build
    title: "Panel serves the admin build, its ui config and branding"
    depends_on: [p14-ui-config-branding]
    complexity: M
    touches:
      - src/knowledge_hub/panel/app.py
      - src/knowledge_hub/panel/webui/__init__.py
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/panel/settings.py
      - tests/unit/test_panel_app.py
      - tests/unit/test_panel_admin_build.py
      - tests/fixtures/panel_webui/**
    brief: |
      Read first: README.md, docs/guides/runbook.md (admin panel section), docs/plans/115/plan.md sections 3.4 and 3.12
      1. panel/settings.py: `webui_dir: Path | None` (`KH_PANEL_WEBUI_DIR`, default the
         `knowledge_hub/panel/webui/dist` package directory). panel/app.py: `GET /` and every admin client route
         of 3.4 answer `admin.html` through `webpage.render_page` and `webpage.page_headers` (p14; never import
         `knowledge_hub.web`, the import boundary test forbids hub code in the panel) for a
         signed-in admin, the existing 302 otherwise; `GET /assets/{path}` without a session (realpath guard of
         `_static_file`); `/branding/{name}` through branding.branding_response. Keep the old `/static/` route
         until p29.
      2. panel/api_read.py: `GET /api/ui/config` (branding.ui_config_answer).
      3. tests/fixtures/panel_webui/admin.html and assets/app.js. tests/unit/test_panel_admin_build.py:
         scenarios `Administrator opens the admin application` (test_administrator_opens_the_admin_application)
         and `Asset without session` (test_asset_without_session), non-admin 302, CSP header.
      4. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_panel_admin_build.py tests/unit/test_panel_app.py -q passes (scenarios Administrator opens the admin application, Asset without session; changes part def Operations::AdminPanel)"
  - id: p26-panel-reads-audit
    title: "Panel reads for renditions, keys, audit and usage, two new operations, audited operations"
    depends_on: [p25-panel-admin-build]
    complexity: M
    touches:
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/panel/audit.py
      - src/knowledge_hub/panel/ops.py
      - src/knowledge_hub/panel/runner.py
      - src/knowledge_hub/panel/pipeline_ops.py
      - tests/unit/test_panel_audit.py
      - tests/unit/test_panel_ops.py
      - tests/integration/test_panel_reads.py
      - tests/integration/test_panel_audit_ops.py
    brief: |
      Read first: README.md, docs/guides/runbook.md (admin panel section), docs/plans/115/plan.md section 3.14
      1. panel/api_read.py: the four routes of 3.14 with their pools, limits and the `next`/`before` format of
         3.14; `/api/keys` opens a short connection to `ctx.hub_settings.dsn("migrator")` as panel/health.py:78
         does (answer 503 `{"error":"unavailable"}` without a migrator password file).
      2. panel/audit.py: `record_op` exactly as 3.14; panel/runner.py calls it after every subprocess op,
         panel/pipeline_ops.py after every in-process op.
      3. panel/ops.py: `documents.reprocess` and `key.revoke` with the argument rules of 3.14.
      4. tests/unit/test_panel_audit.py (detail holds argument names, never values); test_panel_ops.py (new op
         argument validation). tests/integration/test_panel_reads.py: scenarios `Failed renditions listed` and
         `Usage without query text`, keys without secret hash, audit filters. tests/integration/
         test_panel_audit_ops.py: scenario `Label added` (test_label_added: admin_op event with target
         label.add and exit code). Fixtures stay in these files (do not edit tests/integration/conftest.py).
      5. `.venv/bin/python -m ruff check .` and the test files.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_panel_reads.py tests/integration/test_panel_audit_ops.py -q passes (scenarios Failed renditions listed, Usage without query text, Label added)"
      - ".venv/bin/python -m pytest tests/unit/test_panel_audit.py tests/unit/test_panel_ops.py -q passes"
  - id: p27-build-image-ci
    title: "Dockerfile web stage, package data, licences and size scripts, CI web job"
    depends_on: [p23-web-static, p25-panel-admin-build]
    complexity: M
    touches:
      - Dockerfile
      - pyproject.toml
      - .gitignore
      - .github/workflows/ci.yml
      - web/scripts/licenses.mjs
      - web/scripts/size-check.mjs
      - tests/unit/test_packaging_webui.py
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 3.17 and 3.20
      1. Dockerfile, pyproject.toml and .gitignore exactly as 3.17.
      2. web/scripts/licenses.mjs as 3.5 and 3.17; web/scripts/size-check.mjs: reads
         `dist/reader/.vite/manifest.json` (p3 sets `build.manifest: true`; if the file is missing, stop with
         status=blocked), sums the gzip size of the entry chunk and its static imports, exits 1 above
         350 KiB with the sizes printed.
      3. .github/workflows/ci.yml: the `web` job of 3.17 with `actions/checkout@v4` and `actions/setup-node@v4`
         (the tag pins the other jobs use). The pull request names `.github/workflows/ci.yml` and `Dockerfile`
         under Security.
      4. tests/unit/test_packaging_webui.py: package data globs in pyproject.toml, `.gitignore` lines.
      5. `docker build .` is not required locally; `node web/scripts/size-check.mjs` after
         `npm --prefix web run build` exits 0.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_packaging_webui.py -q passes"
      - "cd web && npm run build && node scripts/size-check.mjs exits 0"
      - "grep -n 'web:' .github/workflows/ci.yml matches and grep -n 'AS web' Dockerfile matches"
  - id: p28-review-retirement
    title: "Retire the server-rendered review page: redirects, key setting and HTML code removed"
    depends_on: [p24-mcp-links, p27-build-image-ci]
    complexity: M
    touches:
      - src/knowledge_hub/review/**
      - src/knowledge_hub/app.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/deps.py
      - pyproject.toml
      - tests/integration/test_review_page.py
      - tests/integration/test_review_actions.py
      - tests/unit/test_review_render.py
      - tests/unit/test_review_redirects.py
      - tests/unit/test_settings.py
    brief: |
      Read first: README.md, docs/guides/governance.md, docs/plans/115/plan.md sections 3.13 and 3.21
      1. Delete review/render.py, review/static/ and the HTML routes of review/app.py and review/actions.py;
         keep review/service.py and review/auth.py (approver checks); app.py mounts the redirects of 3.21
         (308 GET, 404 POST) instead of `build_review_routes`; pyproject.toml drops `"review/static/*"` from
         the `knowledge_hub` package data.
      2. settings.py and deps.py: drop `KH_REVIEW_KEY_FILE`, `ReviewContext` construction and the review session;
         `review_enabled` becomes `web_enabled and db_review_password_file is not None` (3.6); the warning of
         3.21 when the variable is still set.
      3. Tests: delete tests/unit/test_review_render.py and tests/integration/test_review_page.py; move every
         decision case of tests/integration/test_review_actions.py that the REST tests of p22 do not cover into
         tests/integration/test_rest_reviews.py style calls in test_review_actions.py; new
         tests/unit/test_review_redirects.py with scenario `Old address redirects`
         (test_old_address_redirects) and POST 404; test_settings.py: the warning.
      4. `grep -rn 'review/render\|KH_REVIEW_KEY_FILE' src tests` prints only the warning and its test.
      5. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_review_redirects.py -q passes (scenario Old address redirects)"
      - ".venv/bin/python -m pytest tests/integration/test_review_actions.py tests/integration/test_rest_reviews.py -q passes"
      - "test ! -e src/knowledge_hub/review/render.py exits 0"
  - id: p29-panel-static-removal
    title: "Delete the old panel pages"
    depends_on: [p26-panel-reads-audit, p28-review-retirement]
    complexity: S
    touches:
      - src/knowledge_hub/panel/static/**
      - src/knowledge_hub/panel/app.py
      - pyproject.toml
      - tests/unit/test_panel_static.py
      - tests/unit/test_panel_app.py
    brief: |
      Read first: README.md, docs/plans/115/plan.md sections 2.3 and 3.4
      1. Delete src/knowledge_hub/panel/static/ and the `/static/` route of panel/app.py (and `_static_file` if
         the assets route of p25 no longer uses it; otherwise keep it); pyproject.toml drops `"panel/static/*"`
         from the `knowledge_hub` package data.
      2. Delete tests/unit/test_panel_static.py; in tests/unit/test_panel_app.py replace tests of the old index
         by tests that `/static/app.js` answers 404.
      3. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
    acceptance:
      - "test ! -e src/knowledge_hub/panel/static exits 0"
      - ".venv/bin/python -m pytest tests/unit/test_panel_app.py tests/unit/test_panel_admin_build.py -q passes"
  - id: p30-distribution
    title: "Distribution: hub.web_app, the session key, KH_ADMIN_URL and the compose bundle"
    depends_on: [p28-review-retirement]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/secrets.py
      - src/knowledge_hub/distribution/bundle/**
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_bundle.py
    brief: |
      Read first: README.md, docs/guides/deployment.md, docs/reference/distribution.md, docs/plans/115/plan.md sections 3.4, 3.6 and 3.21
      1. config.py: `hub.review_page` becomes `hub.web_app` (same rules; the old key fails with
         "deployment.yaml: hub.review_page was renamed to hub.web_app").
      2. render.py: hub.env gets `KH_SESSION_KEY_FILE`, `KH_ADMIN_URL` (from `panel.public_url` when the panel
         is enabled) and no `KH_REVIEW_KEY_FILE`; required-secrets lists `kh_session_key`.
      3. secrets.py and bundle/khctl: generate `secrets/kh_session_key` (32 random bytes) on setup and upgrade
         when missing, as the other generated secrets; compose.yaml mounts it into the hub; the review key mount
         is removed; deployment.example.yaml and kh.example.yaml show `web_app` and a `ui` example.
      4. Tests: the rename error, env lines, required secrets, bundle mounts.
      5. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_distribution_config.py tests/unit/test_distribution_render.py tests/unit/test_distribution_bundle.py -q passes"
      - "grep -rn 'KH_REVIEW_KEY_FILE' src/knowledge_hub/distribution prints nothing"
  - id: p31-retirement
    title: "Docs, changelog, docs index, spec and architecture archive"
    depends_on: [p29-panel-static-removal, p30-distribution]
    complexity: M
    touches:
      - docs/architecture/design.md
      - docs/guides/*.md
      - docs/reference/*.md
      - docs/README.md
      - README.md
      - CLAUDE.md
      - CHANGELOG.md
      - openspec/**
      - sysml/**
      - docs/architecture.md
      - docs/architecture.svg
    brief: |
      Read first: README.md, docs/README.md, docs/plans/115/plan.md sections 3.1 to 3.24 and docs/plans/115/deviations.md
      1. docs/architecture/design.md: the web application, the browser session, the REST API, the admin origin
         and the rejected alternatives of 3.23; the "Admin panel" section says the panel serves the admin build
         and reads `kh.api_keys` over a migrator connection (no longer only for the migrations check).
      2. docs/guides/governance.md: review in the application at /reviews (replace the review page text).
         docs/guides/runbook.md: the admin host name, branding, the session key rotation, and a rollback
         paragraph: remove the `ui` section from kh.yaml before an older image starts (3.21).
         docs/guides/deployment.md: `hub.web_app`, the admin host name, the redirect URI `/auth/callback`.
         docs/guides/runbook-identity.md: browser sign-in. docs/reference/configuration.md: every new `KH_*`
         setting and the `ui` keys; KH_REVIEW_KEY_FILE removed. docs/reference/distribution.md: `hub.web_app`,
         `session.key`.
      3. README.md: one paragraph on the browser application. CLAUDE.md: the layout line `web/: the browser
         application (React, built into the image)` and the command line `npm --prefix web run verify`.
      4. CHANGELOG.md under `## [Unreleased]`: Added (the application, REST API, branding, MCP links, keyword
         fallback, panel reads and audit), Changed (panel serves the admin build), Removed (review page, old panel
         pages), Breaking (`hub.review_page` renamed `hub.web_app`; register `/auth/callback`).
      5. docs/README.md: replace these six rows with exactly this text, and add a row only for a doc the
         deviations file says was added:
         - [Knowledge hub design](architecture/design.md) - authority categories, ingestion policies, revisions and approval, the access model, the browser application and its session, schema, search and rejected alternatives; read when you change behaviour or need the reason for a rule.
         - [Deployment guide](guides/deployment.md) - the self-contained product: install layout, khctl setup, deployment.yaml, secrets, ports, the admin host name, status and verify; read when you install or change the distribution.
         - [Governance: authority, policies and review](guides/governance.md) - authority categories, ingestion policies, hub key policies, revisions, reviewing in the application and the audit log; read when you set up who may write what, or approve knowledge.
         - [Knowledge hub runbook](guides/runbook.md) - routine tasks, alerts, moves, backup, restore and upgrade with khctl, rotation, releasing, the admin application on its own host name, branding and the cut-over to the unified model; read when you operate the hub.
         - [Identity runbook](guides/runbook-identity.md) - browser and connector sign-in, the directory, hub keys and the move to them; read when you work on sign-in or keys.
         - [Knowledge hub configuration](reference/configuration.md) - every `KH_*` variable, every `kh.yaml` key including `ui`, the `kh` commands including `kh api openapi`, and `kh setup`; read when you add or look up a setting.
         The distribution row gains "(including `hub.web_app`)" after "the deployment.yaml keys".
         Run `tld ops docs-index check --profile .tld/toolkit.yaml` until it exits 0.
      6. Spec: (1) reconcile `openspec/changes/unified-ui/` with docs/plans/115/deviations.md; (2)
         `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs` must exit 0,
         otherwise stop with status=blocked; (3) `tld ops spec archive --profile .tld/toolkit.yaml unified-ui`;
         (4) `tld ops spec validate --profile .tld/toolkit.yaml` must exit 0; (5) `grep -rn "TBD" openspec/specs`
         prints nothing; (6) commit.
      7. Architecture: (1) reconcile `sysml/changes/unified-ui/` with the deviations file; (2)
         `tld ops sysml archive --profile .tld/toolkit.yaml unified-ui` (a `changed since` finding: stop with
         status=blocked naming the file); (3) `tld ops sysml check --profile .tld/toolkit.yaml` and
         `tld ops sysml render --check --profile .tld/toolkit.yaml` exit 0; (4) commit the moved change, the
         model and the drawn docs. A conflict in docs/architecture.md or docs/architecture.svg is resolved by
         `tld ops sysml render --profile .tld/toolkit.yaml`, never by hand.
      8. `.venv/bin/python -m pytest tests/unit/test_docs_links.py -q`.
    acceptance:
      - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
      - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `test ! -e openspec/changes/unified-ui` exits 0"
      - "`tld ops sysml check --profile .tld/toolkit.yaml` and `tld ops sysml render --check --profile .tld/toolkit.yaml` exit 0 and `test ! -e sysml/changes/unified-ui` exits 0"
      - "grep -n 'web_app' docs/reference/distribution.md matches and grep -n 'KH_SESSION_KEY_FILE' docs/reference/configuration.md matches"
      - ".venv/bin/python -m pytest tests/unit/test_docs_links.py -q passes"
```
