# Changelog

All notable changes to knowledge-hub, the trusted core of the company knowledge layer, are listed here.

## [Unreleased]

### Added

- Optional local picture descriptions (issue 130, off by default): `deployment.yaml` `converter.picture_description` (endpoint, model, groups, limits) starts the gate `kh-vlm-gate` (`kh distribution vlm-gate`) on the internal network `vlm`, the only way from the converter to a local vision model; the key is the file `secrets/kh_vlm_api_key` and `khctl status` expects the gate. For the listed groups (`KH_CONVERTER_DESCRIBE_GROUPS`), diagrams and charts in PDF, PowerPoint and image files get a description chunk marked `[AI-generated picture description, unverified]`; native chunks and quality are unchanged. A file with no text of its own is held for review (`ai_only`). No database migration. See [picture descriptions](docs/guides/picture-descriptions.md). Upgrade the hub and the converter of one release together: an older hub refuses the new `deployment.yaml` key, and `khctl rollback` restores the earlier file.
- `kh reprocess --retry-incomplete` queues again the documents whose picture descriptions failed; it cannot be combined with `--retry-failed`. A reprocess after the feature is turned off restores the earlier text without descriptions (a `superseded` rendition can become active again). Metrics `kh_enrichment_total`, `kh_enrichment_pictures_total`, `kh_enrichment_tokens_total` and `kh_enrichment_seconds`.
- Search hits carry `ai_generated` and `get_doc` of a processed document carries `ai_generated_content`; the server instructions say that such text is an unverified model observation. The web application shows the badge `AI-generated, unverified` on search hits, the document page and the review page, and explains the reasons `ai_descriptions`, `ai_only` and `enrichment_incomplete`.

## [0.11.0] - 2026-12-15

### Breaking

- `deployment.yaml` `hub.review_page` is renamed `hub.web_app` (plan 115): the old key is refused with `hub.review_page was renamed to hub.web_app`. Register `<hub.public_url>/auth/callback` at the identity provider (the application's sign-in); `/review/callback` is no longer used. `KH_REVIEW_KEY_FILE` is removed and only logs a warning once while it is set. The old panel pages are removed (plan 115, p29): `panel/static/` and the panel's `/static/` route are gone, `/static/app.js` answers 404; the panel serves the admin build only. The server-rendered review page is retired (plan 115, p28): `GET /review` and `GET /review/<revision uuid>` answer 308 to `/reviews` and `/reviews/<revision uuid>`, every other method and path under `/review` answers 404, and the page's sign-in, cookie and form code is removed. `KH_REVIEW_KEY_FILE` is no longer used (`kh serve` logs a warning once when it is still set and starts); the `kh_review` pool is on when the web application is on (`KH_SESSION_KEY_FILE`) and `KH_DB_REVIEW_PASSWORD_FILE` is set. Register `/auth/callback` at the identity provider; `/review/callback` is not used.
- One clean break to the unified knowledge model (issue #109), with no compatibility period: tiers T0, T0a and T3 become authority categories, Forgejo is gone, documents enter only through n8n and hub keys are refused until they are bound to a policy. Migration 0017 deletes the pilot documents and every record outside datasets (datasets, mirror records and usage events are kept), so back up first. Run `kh setup apply`, not `kh migrate` alone (migration 0012 needs the `kh_review` role). Follow [the runbook](docs/guides/runbook.md), section "Cut-over to the unified model": `kh setup apply`, `kh key set-policy` for every hub key, then update the n8n workflows and skills (`min_authority`, `authority`, `sync_document`).
- Existing clients must change in the same rollout: `search` takes `min_authority` instead of `min_tier`, hits and `get_doc` carry `authority` and `revision` instead of `tier`, `repo`, `path` and `blob_sha`, and `usage` fields are renamed.
- `deploy/compose.example.yaml` and `deploy/backup-kh.sh` are removed (#112). Install the product with khctl (a fresh install, then re-feed through n8n).

### Added
- One release operation (plan 121, which also publishes the converter image of plan 118 as `ghcr.io/tkcs-lab/knowledge-hub-convert`): a release now builds or reuses the converter image (by the fingerprint of its build inputs) and pins its digest in the release metadata of the hub image, with no commit afterwards. `khctl version` and `kh distribution version` name the source commit and the converter fingerprint and digest (`source_commit`, `converter_fingerprint`; `null` in a build without release metadata), the release gains a `VERSIONS.json` asset, and the upgrade hint prints 12-character converter fingerprints. The owner applies the new release workflow by hand.
- `hub.oauth_redirect_uris` in `deployment.yaml`: extra https redirect URIs (for example Open WebUI) added to the OAuth allowlist after the built-in defaults; needs `hub.oidc`.
- `hub.oauth_scopes` in `deployment.yaml` (`KH_OAUTH_SCOPES`): limits the scopes every OAuth client can get. `[kh:read]` limits all OAuth clients to the read tools (write tools stay listed and are refused when called with `TOOL_NOT_ALLOWED`), at once for tokens already issued too; the default stays `[kh:read, kh:write]`. It must include `kh:read`.
- `kh distribution embed-check [--json] [--pull]` checks an external Ollama (reachable, model present, optional digest, 1024 dimensions) and prints `embedding-external`; `khctl status` reports that line instead of `embedding` and no longer expects an `ollama` service when `KH_DISTRIBUTION_EMBEDDING=external`, and `kh distribution setup` skips the ollama step there (plan 118). New setting `KH_OLLAMA_PULL` (default true): with false the ollama setup step reports a missing model instead of pulling it.
- `kh requeue-embeddings --stale-model` queues an `embed_record` job for every record and an `index_document` job for every published document that has chunks embedded by a model other than the configured one; `kh distribution status` gets the check `embedding-models`, a warning with the number of such chunks (plan 118).
- `deployment.yaml` `resources.hub_memory` (3g), `postgres_memory` (2g), `garage_memory` (512m) and `converter_cpus` (4.0, was a fixed 6) set the container ceilings; `postgres_shared_buffers` must be below `postgres_memory` and `converter_cpus` may not exceed the host CPUs when the converter is on (plan 118).
- `scripts/bench_search.py` (search latency with N concurrent MCP sessions, printing p50, p95, p99 and the count of answers per `mode`), with `scripts/bench_sample.sh` for container samples.
- Guides [embedding](docs/guides/embedding.md), [shared host](docs/guides/shared-host.md) and [capacity and benchmark](docs/guides/capacity.md), and a rewritten Open WebUI guide.
- CI job `distribution-external` runs the distribution check against an external Ollama (`scripts/ci_distribution_external.sh`).
- `converter.enabled` (plan 118, p7): `deployment.yaml` `converter.enabled: true` uses the converter image the release pins (a build without release metadata refuses with a message); it excludes `converter.image`, which stays a custom override. `kh-convert` gets a health check on `/v1/info`, `resources.converter_memory` must be at least 3g and `KHC_MEMORY_BYTES` is the limit minus 1 GiB, and `khctl upgrade` prints a `kh reprocess` hint when the converter fingerprint changes.
- External embedding mode in `khctl` (plan 118, p4): `setup` starts no Ollama, removes a managed install's leftover `ollama` container (never its volume), runs the one-off `kh-embed-check` before anything starts, and `status` reports the check. Compose profiles `managed-ollama` and `managed-tools` replace the always-on Ollama and `ollama-pull` under `tools`.
- `deployment.yaml` gains an `embedding` block (plan 118, p1): `mode` managed or external, `url`, `model`, `pull_missing`, `model_digest` and `groups`, with the rules checked on load. The renderer adds the `managed-ollama` profile in managed mode, `KH_OLLAMA_PULL`, `KH_DISTRIBUTION_EMBEDDING`, optional `KH_EMBED_ALLOWED_AUDIENCES` and `KH_EMBED_MODEL_DIGEST`, and the new generated file `embed.env`.
- Embedding outage resilience (plan 118): an unreachable or refusing embedding service (`EmbeddingUnavailable`: transport errors, 401, 403, 404, 429, 5xx) no longer uses up index job attempts; the job stays queued and is retried after 60 seconds, while a wrong dimension still fails after five attempts. Search answers in keyword mode meanwhile. Ollama requests connect within 5 seconds, non-finite vectors are refused, and `KH_EMBED_ALLOWED_AUDIENCES` limits which groups the Ollama provider embeds (unset: all).
- AI consumption through MCP (plan 116): MCP citation fields (`hub_url`, `revision`, `authority_rank`, `lifecycle`, `citation`), a `section` argument of `get_doc`, server instructions, request ids and a structured audit line, tool latency buckets and `denied`/`budget` outcomes, `/readyz` and a panel check, retrieval limits (`KH_MCP_MAX_HITS`, `KH_MCP_MAX_BODY_BYTES`, `KH_MCP_OPENS_PER_HOUR`), a per-group clients limit stored on OAuth tokens (migration 0025, `client_host`), a read page at `/read/<id>`, and the [Open WebUI guide](docs/guides/open-webui.md).
- Metrics change with plan 116: a tool call outside the credential's allowlist is counted as `denied` instead of `error` in `kh_tool_calls_total`, and `kh_tool_seconds` is a histogram (`_bucket` rows next to `_sum` and `_count`). Update alerts and dashboards that read these series; see the [runbook](docs/guides/runbook.md), "MCP service".
- The browser application (plan 115): a React application (`web/`, built into the image) that the hub serves on its public address for people (Home, Library with facets, Search, documents with preview, history and processing, datasets, Reviews, Profile) and that the panel serves as the admin build on its own host name. It signs in with the hub's OIDC client (`/auth/callback`), reads through the REST API `/api/v1/*` as the signed-in person under row-level security, is branded by the `ui` section of `kh.yaml`, and is on when `KH_SESSION_KEY_FILE` is set. See [design](docs/architecture/design.md), "The web application", and [configuration](docs/reference/configuration.md), "Web application".
- Documentation of the application (plan 115): the governance guide, runbooks, deployment guide, configuration and distribution references describe the browser sign-in, the admin host name, branding, the session key rotation and the rollback (remove `ui` from `kh.yaml` before an older image starts). Known limits are documented: `kh serve` refuses to start with `KH_SESSION_KEY_FILE` set and `KH_CURSOR_KEY_FILE` unset; `GET /api/v1/ui/config` answers `font_family` as an empty string when no font is set; the public-host prefixes are plain `startswith` matches.
- Distribution (plan 115): `deployment.yaml` `hub.review_page` is renamed `hub.web_app` (the old key fails with "hub.review_page was renamed to hub.web_app"); with it the hub gets `KH_SESSION_KEY_FILE` (secret `kh_session_key`, generated by `khctl setup` and `khctl upgrade` when missing, listed in `required-secrets.txt`) and, when the panel is enabled, `KH_ADMIN_URL` from `panel.public_url`. `KH_REVIEW_KEY_FILE` is no longer rendered and the `kh_review_key` mount is removed (an existing secret file is left in place).
- MCP answers link into the application (plan 115): `get_doc` of a document, `list_stale` items and document search hits carry `url` (`<KH_PUBLIC_URL>/doc/<id>`, with `#page=<n>` on a search hit), `null` without the web application; `review_url` of `sync_document` answers `<KH_PUBLIC_URL>/reviews/<revision>` when the web application is on.
- The hub serves the reader build (plan 115): the client routes `/`, `/signin`, `/library`, `/search`, `/datasets`, `/reviews`, `/doc/…`, `/rec/…` and `/profile` answer `index.html` with the configured name as title, a per-response style nonce and the strict content security policy; `/assets/*` (immutable cache) and `/branding/*` are public paths too, and without a build the page answers 503. `KH_WEBUI_DIR` overrides the build directory. `/ingest/upload`, `/metrics`, `/healthz`, `/v1/*`, `/ui` and `/api/admin/*` stay 404 on the public host.
- REST API v1 reviews (plan 115): `GET /api/v1/reviews`, `GET /api/v1/reviews/{rev}` (metadata diff and an escaped source diff as text lines, control characters marked) and `POST /api/v1/reviews/{rev}/decision` (approve, accept_degraded, reject, changes) for approver groups only; a decision needs the CSRF token and a sign-in not older than `KH_REVIEW_SESSION_MINUTES` (401 `reauth`), and a changed proposal answers 409 `proposal_changed`.
- REST API v1 content and downloads (plan 115): `GET /api/v1/documents/{id}/content` (Markdown or extracted text with the extraction state, any published or retired revision, at most 1 MiB), `/api/v1/documents/{id}/original` (the original as an attachment with `nosniff` and a sandbox CSP, ETag revalidation, an `original_downloaded` audit event, at most `KH_DOWNLOAD_CONCURRENCY` at once and 429 beyond), `/api/v1/datasets` and `/api/v1/datasets/{name}/rows`; the metric `kh_downloads_total{result}`.
- REST API v1 reads of the browser application (plan 115): `GET /api/v1/me`, `/api/v1/ui/config`, `/api/v1/facets` and `/api/v1/documents` (filters, five sorts, keyset paging) behind the session cookie, counted in `kh_web_requests_total{route,status}`; with `KH_SESSION_KEY_FILE` set the `kh_review` pool no longer needs `KH_REVIEW_KEY_FILE`.
- REST API v1 document reads (plan 115): `GET /api/v1/documents/{id}` (the `get_doc` answer without `body`, plus `url`, `superseded_by_title`, `rendition` and `history_count`), `/api/v1/documents/{id}/revisions`, `/api/v1/records/{id}` and `/api/v1/search` (hits with `url`, `mode`); a hidden document answers the same 404 as a missing one.
- `ui` section in `kh.yaml` (branding and facets, plan 115) and `KH_BRANDING_DIR` for the branding files; see the [configuration reference](docs/reference/configuration.md).
- Browser sign-in for the application (plan 115): `KH_SESSION_KEY_FILE` (at least 32 bytes), `KH_SESSION_MINUTES` (15-720, default 480), `KH_ADMIN_URL` and `KH_DOWNLOAD_CONCURRENCY`; routes `/auth/login`, `/auth/callback` and `/auth/logout` (mounted by a later phase), and the metric `kh_web_signins_total{result}`.
- The panel serves the admin application build (`KH_PANEL_WEBUI_DIR`, default the packaged `panel/webui/dist`) on its admin routes, with `GET /assets/`, `GET /branding/` and `GET /api/ui/config`; the old `/static/` files stay until the build replaces them.
- Admin panel reads `GET /api/renditions`, `/api/renditions/{id}`, `/api/keys`, `/api/audit` and `/api/usage` (no extracted text, no secret hash, no query text), the operations `documents.reprocess` and `key.revoke`, and one `admin_op` audit event for every operation the panel runs (argument names only).
- Migration 0024: `kh.document_history` and `kh.reader_revision` give the web reader the published and retired revisions of a readable document, only those created after its last group move, without any `kh_app` read on revisions or audit events; plus the `documents_updated_idx` and `documents_labels_idx` indexes for the Library (plan 115, p17).
- `search` falls back to keyword-only results when the embedder fails or takes longer than 3 s, answers `mode` (`hybrid` or `keyword`) and counts the fallback in `kh_search_keyword_fallback_total`.
- Reader Search (four presets, authority and label filters, highlighted snippets with page and heading links, a notice when only keyword search ran), the read-only record view and the dataset list and rows pages with column filter, sort and `as_of` (unified UI, p9).
- Admin app Groups, People, Labels and Datasets pages with every group, member, approver, person, label and dataset operation (preview, then apply), the facet labels marked and the dataset `set_choices`, history and `max_outdated_percent` settings.
- Reader Home and Library in the new web application: facet tree, document table with filters and sorting, and a document panel (unified UI, p6).
- Admin application: the Overview, Pipeline, Processing and Hub keys pages with a shared operation form (preview, then apply, polling the job); keys are revoked there and created with `kh key create` (plan 115, phase p10).
- Reader document page in the new web application: Preview (PDF.js original or extracted text, degraded-extraction notice), Details, History with a revision diff, and Processing tabs (unified UI, p7).
- Web application shell (plan 115, p4): theme from the branding config, application frame, Trusted Types default policy, mock handlers, and every reader and admin route and navigation entry as a stub.
- Admin Authority and policies (with a Drift badge), Audit (filters and Load more) and Usage (counts only, no query text) pages (plan 115, p12).
- Web application reading components (plan 115, p5): shared data table, authority, lifecycle and extraction badges, sanitized Markdown view, PDF.js preview and escaped diff view.
- Web application Reviews (plan 115, p8): the Reviews list and review page with the escaped source diff, the metadata table, a "Show formatted" toggle and the decision form (digest, CSRF, 409 reload).
- `kh api openapi --which hub|admin --out PATH` writes the OpenAPI 3.1 document of the REST API contract (`knowledge_hub.api`: pydantic models and route lists); the hub's file is committed as `web/openapi.json` (plan 115).
- The self-contained distribution (#112): `khctl setup`, `up`, `down`, `status`, `backup`, `restore`, `upgrade` and `rollback` run PostgreSQL 16 with pgvector 0.8.7, Garage v2.6.0 and Ollama 0.40.16 with bge-m3:567m pinned, plus `kh distribution`, `kh daily --every` with the jobs service, and full backups with documents, revisions, audit, keys and objects.
- Document processing for uploaded originals (PDF, DOCX, PPTX, XLSX, HTML, PNG, JPEG, TIFF) through a separate Docling converter, with renditions and a quality check, citations with page and section, and the commands and metrics below (#111).
- `kh bench-processing DIR --out FILE` converts a folder once and writes timings, states and chunk counts as JSON lines plus a summary (file names are hashed, no text is written); `kh eval-search QUERIES.yaml --group G --out FILE` reports recall@5, recall@10 and MRR of `search` for a group, overall and by language.
- Metrics `kh_renditions_total{state}`, `kh_conversion_seconds_sum` and `_count`, and `kh_uploads_total{result}` on `/metrics` for document processing and uploads.
- `search` hits carry `content_type`, `rendition`, `extraction`, `page_from`, `page_to` and `heading_path`, null where they do not apply, so an agent can cite a page of an uploaded original; `get_doc` of a processed document returns the active rendition's extracted Markdown (cut at 1 MiB with `truncated`), `content_type`, `original_sha256`, `original_size` and the `rendition` object. The original's bytes are never returned.
- The review page shows the extracted Markdown of an uploaded original (PDF, Office and the like) with its content type, rendition and quality reasons, and approves it with that rendition; a degraded extraction is accepted only by the explicit decision "Accept degraded extraction", and a running or failed extraction cannot be approved. The decision's CSRF token binds the rendition.
- `kh reprocess (--doc ID | --content-type T | --all) [--dry-run] [--limit N] [--retry-failed]` queues a conversion for each processed document whose rendition does not have the current configuration hash (after a converter upgrade or a changed `KH_PROCESSING_*` setting; needs `KH_CONVERTER_URL`) and prints `queued <n>`; a passed result becomes active without a new approval. `kh reprocess --cancel-queued` deletes the queued conversions. `kh renditions list|show` prints the rendition rows as JSON lines (keys, quality, diagnostics and versions, never content). `kh daily` also deletes the `derived/<document>/` artifacts of purged documents.
- The `kh-convert` image (`Dockerfile.convert`, pins in `convert/requirements.txt`) with a self-test (`python -m kh_convert.selftest`) that CI runs offline in the new `convert-image` job.
- The `process_revision` job and the processing lane: when `KH_CONVERTER_URL` is set, `kh serve` starts a second worker (lease `KH_PROCESSING_LEASE_SECONDS`) that sends the original of a processed revision to the converter, stores the Markdown, document and chunk artifacts of the rendition, and calls `kh.rendition_ready`. `index_document` indexes a processed document from its active rendition's chunks (pages and locator included). The hub refuses to start when the converter token file is missing or shorter than 32 bytes.
- `POST /ingest/upload` for originals (PDF, DOCX, PPTX, XLSX, HTML, PNG, JPEG, TIFF), reachable only on a host of `KH_ALLOWED_HOSTS` that is not the public host, for hub keys with the new key tool `upload` (`kh key create --tools upload,...`). The upload is checked against the key's document policy (content types and the `X-KH-Source` header), `Content-Length` (`KH_MAX_ORIGINAL_BYTES`, default 50 MiB) and the file's magic bytes, and is capped per key (`KH_UPLOADS_PER_KEY`) and in concurrency (`KH_UPLOAD_CONCURRENCY`). It answers `{"upload": "upl:<uuid>", "sha256", "size", "expires_at"}`, and 503 "document processing is not configured" while `KH_CONVERTER_URL` is unset. `sync_document` gains `upload`: with an upload id, an empty `body` and the upload's content type, the original becomes the revision, is processed before it publishes, and the answer carries `processing: true` (an unknown, expired, used or foreign upload answers "unknown upload"; a processed type without an upload answers "argument content_type is invalid"). `kh daily` deletes expired, unused uploads with their blobs and used upload rows after 7 days (`KH_UPLOAD_TTL_HOURS`, default 24).
- Authority categories: the `authority:` section of `kh.yaml` (name, rank, weight, description; defaults `authoritative` 1.0, `reference` 0.7, `unverified` 0.4) copied to `kh.authority` by `kh setup apply`; documents, records and chunks carry one. New tool `list_authority` (rank, weight, description of each category). `kh authority set ID CATEGORY --by EMAIL` changes the authority of a document or record (audited).
- Ingestion policies: the `policies:` section of `kh.yaml` (group, kind, sources, scope, content types, authority and maximum, labels, operations, `publish`, `on_update`, `reduced_authority`, `on_source_delete`, approvers), mirrored to `kh.policies` with the digest of the loaded file in `kh.governance_state`. Deny by default: a write the key's policy does not permit answers "no ingestion policy permits this write" and is audited as `policy_denied`; automatic publication can never reach the top authority. The new `governance` step of `kh setup` writes categories, policies and approvers and reports drift in `kh setup plan`. Hub keys are bound to a policy: `kh key create --policy`, `kh key set-policy KEY POLICY`; `kh key list` shows it; revoking a key or removing its policy retires its pending revisions. `ingest_record` gains `authority` and is decided by the key's policy.
- Documents as immutable revisions: content in S3 (`docs/<document>/<revision>/<sha256>` for a published document; a revision of a never-published draft may carry a different uuid in its key, written once, SHA-256 checked on every read) and a lifecycle in Postgres (documents `draft`, `published`, `withdrawn`; revisions `pending`, `changes_requested`, `rejected`, `stale`, `published`, `retired`). New key tools `sync_document` (creates a document or a revision under the key's policy; unchanged content creates nothing; answers `review_url` when the review page is on), `withdraw_documents` and `list_source_documents`. A publication queues an `index_document` job that replaces the document's chunks; pending revisions are not searchable. `get_doc` reads the published revision and answers its policy, submitter and approver.
- Review page on the public host (on when `KH_PUBLIC_URL`, the `KH_OIDC_*` settings, `KH_REVIEW_KEY_FILE` and `KH_DB_REVIEW_PASSWORD_FILE` are set): approvers sign in through the hub's OpenID provider (register `<KH_PUBLIC_URL>/review/callback` there), see the pending revisions of the groups they approve with an escaped text and metadata diff, and approve (up to the policy maximum), reject or ask for changes, bound to the revision's digest. Strict Content-Security-Policy, no script, approver rights re-checked on every request, every POST needs the hub origin and a CSRF token. Settings `KH_REVIEW_KEY_FILE` and `KH_REVIEW_SESSION_MINUTES` (default 60, 5 to 60).
- Database role `kh_review` (created by `kh setup`; password file `KH_DB_REVIEW_PASSWORD_FILE`) is the only role that may publish; the definers `kh.submit_revision`, `kh.publish_revision`, `kh.decide_revision` and the others re-check policy, approver, digest and base revision inside Postgres. Append-only `kh.audit_events` and `kh audit list [--since] [--action] [--target] [--limit]` (JSON lines). `kh.approvers` holds the effective approvers: `kh setup apply` and every `kh directory sync` write them.
- `kh reindex [--doc ID] [--check]` queues `index_document` jobs (or lists documents without chunks and exits 1). `kh daily` deletes documents withdrawn more than `KH_DOCUMENT_PURGE_DAYS` days ago (default 90, 1 to 3650) with their revisions, chunks and S3 objects, and audits `purged`; `kh move` moves documents in the database, keeping their `doc:` id, and is audited. Panel: read endpoints `/api/authority` and `/api/policies` (with `in_sync`) and the operation `documents.reindex`.
- Migrations 0009 to 0023 (see the migration files for each); `S3BlobStore.put_new` and `knowledge_hub.revisions` (`submit`, `read_verified`).

### Changed

- `search` falls back to keyword-only results on any embedding connection failure, not only a timeout, and index jobs wait out an embedding outage (retried after 60 seconds) without using attempts (plan 118).
- Default container limits are hub 3g, postgres 2g and garage 512m, and `converter_cpus` is 4 instead of a fixed 6; `KHC_MEMORY_BYTES` follows `resources.converter_memory` (the limit minus 1 GiB).
- `khctl` finds its install directory from its own location (the directory that holds `releases/`), `KHCTL_HOME` still wins, `/opt/knowledge-hub` is the fallback; `khctl setup` refuses a second install of project `knowledge-hub` on one host; `khctl rollback` swaps in the pre-upgrade `deployment.yaml` (keeping `deployment.yaml.before-rollback`) when the previous release rejects the current one; in external mode `khctl upgrade` checks the embedding service first (plan 118, p9); it refuses an install directory, or a parent of it, that is not owned by root or is writable by group or others (`khctl: <home> must be owned by root and not writable by others`), and `rollback` swaps the file only when the render fails with the configuration error (exit 2) and shows the render error (fix-4). **Upgrade note:** `khctl` refuses to run (exit 2, `khctl: <dir> must be owned by root and not writable by others`) when the install directory or any parent, by its physical path, is not owned by root or is writable by group or others, and a relative `KHCTL_HOME`. Before upgrading an install under a user-owned parent, run `sudo chown root:root <dir>` and `sudo chmod go-w <dir>` on the install directory and each parent it names.
- Search hits now carry the published revision number (plan 116).
- The panel serves the admin build of the web application instead of its own static pages (plan 115): `admin.html` on every admin route, `/assets/` without a session, `/branding/` and `GET /api/ui/config`; the Hub keys page reads `kh.api_keys` over the migrator connection, so the migrator password file is no longer used only for the migrations check.
- Index jobs carry a lease (`claimed_at`, `lease_until`, migration 0018) that the worker extends while it runs: a job whose worker died is claimed again without admin action, and `reclaim_stuck` uses the lease. A worker can be limited to job kinds or exclude some, and the new `process_revision` kind has its own lane (the main lane skips it). `kh.revision_digest` covers the content type (#111).
- `search` ranks by authority: `min_authority` (empty means all categories) replaces `min_tier`, a new `authority` list narrows the searched categories, the score weight is the category's `weight`, and the overdue decay applies to every document. Hits carry `authority`, `source`, `source_url`, `revision` and `dataset_row`. When only lower-ranked items match, the error reads `only items below <min_authority> match; repeat with a lower min_authority to see them`.
- `get_doc` of a document answers `authority`, `state`, `revision`, `revision_id`, `source`, `source_ref`, `source_url`, `policy`, `submitted_by_type`, `approved_by`, `published_at` and `derived_from` (filtered by the caller's access); records and dataset rows answer `authority` instead of `tier`. `list_stale` no longer answers `repo` and `path`; `list_groups` no longer returns `repo` and `slack_channel`.
- `usage` names its fields by authority: `outranked_t0`, `asked_for_t0`, `t3_matches` become `outranked_authoritative`, `asked_for_authoritative`, `record_matches`; `usage_events.min_tier` becomes `min_authority`.
- The job worker runs whenever the database is configured. Browser sign-in tokens (`kh:read`, `kh:write`) now only read, mark records outdated and save queries. A bad settings file or `kh.yaml` makes the new commands exit 2.

### Removed

- The server-rendered review page and its cookie, form and key code (`/review` redirects to `/reviews`), and the panel's old pages under `panel/static/` (plan 115).
- Forgejo: the `forgejo` package, the `forgejo` and `tech` steps of `kh setup` (steps are now `postgres`, `labels`, `governance`, `ollama`, `s3`), the webhook `POST /webhooks/forgejo`, Git sync, tech-repo indexing and polling, the `git_push` job kind, the metric `kh_webhook_events_total`, and Forgejo handling in `kh group`, `kh person` and `kh move`.
- Tiers: `T0`, `T0a`, `T3`, `KH_TIER_WEIGHTS`, `min_tier` and the tier columns.
- Tools: `list_repos`, `propose_doc` and `propose_doc_deletion` (documents enter only through `sync_document`).
- Commands: `kh lint`, `kh rebuild`, `kh check` (replaced by `kh reindex`) and `kh repo`; in the panel the Repos tab, `repo.add`, `repo.set`, `repo.remove`, `repo.rebuild`, `/api/repos` and the health checks `alerts` and `indexed`.
- Settings and `kh.yaml` keys: `KH_FORGEJO_*`, `KH_WEBHOOK_HMAC_FILE`, `KH_TECH_POLL_MINUTES`, `KH_SETUP_FORGEJO_ADMIN_TOKEN_FILE`, `KH_SETUP_SLACK_WEBHOOKS_FILE`, `KH_PROPOSE_MAX_BYTES`, `KH_PROPOSE_MAX_OPEN`; `forgejo_web_url`, `bot_login`, `indexer_login`, `tech_org`, `tech_repos` and the group keys `repo` and `slack_channel` are refused. Deploy examples drop the Forgejo variables and secrets and list `KH_DB_REVIEW_PASSWORD_FILE` and `KH_REVIEW_KEY_FILE` as commented secrets.
- Pilot documents (source `legacy`) and records outside datasets, deleted by migration 0017 with their chunks, the record tombstones and the Git jobs (one `retired` audit event, target `reset-0017`, holds the counts).

## [0.10.1] - 2026-12-01

### Added

- `tech_repos.<repo>.origin_url`: the https URL of the original repository of a tech repo; `kh repo add|set --origin-url` sets it (`--origin-url ""` clears it) and `kh repo list` shows it.

### Changed

- The `source_link` of a T0a document no longer points to Forgejo: it is a link into the original repository from `origin_url` (empty until `origin_url` is set), and `search` returns it as `source_url` for T0a hits. T0 and T3 are unchanged.

## [0.10.0] - 2026-11-27

### Added

- `list_groups` and `list_repos`: read-only tools (scope `kh:read`, not limited by group) that list the groups with their approvers and the indexed repos with audience and index state. An existing hub key needs a new key (`kh key`) to get them.

## [0.9.0] - 2026-11-27

### Added

- `tech_repos.<repo>.audience` (default `all`) sets the group that reads a tech repo's T0a documents; `kh repo add|set --audience` sets it, and the panel's Repos tab shows it. Changing it on an indexed repo moves its documents in place on the next sync (their ids are kept; chunks and vectors are kept when the embedder treats both groups alike).

### Changed

- `kh move` refuses a T0a document (`a T0a document moves with its repo; run kh repo set <repo> --audience <group>`); the config check of `tech_repos` names the repo whose audience is missing or archived instead of `tech_repos needs the group all`.

## [0.8.0] - 2026-11-27

### Added

- The tool `propose_doc_deletion` (scope `kh:write`, hub keys allowed) opens a pull request that deletes a T0 document; an approver merges it and the indexer then removes the document. It refuses T0a documents, a document that another item names as its replacement or successor, and a second open deletion for the same document, and it lists the documents that become current again.
- The tool `delete_records` (hub keys only) hides the records of a source that the source no longer has, by `source_ref` or prefix; sending a hidden record again with `ingest_record` restores it.
- `kh records restore` makes records that `delete_records` hid live again (administrators only).
- The setting `KH_RECORD_PURGE_DAYS` (default 30) and the purge in `kh daily`, which deletes hidden records, their chunks and S3 bodies after that time.
- The settings `KH_REVIEW_OVERDUE_HALF_LIFE_DAYS` (default 0, off) and `KH_REVIEW_OVERDUE_FLOOR` (default 0.5): `search` can weight a T0 document by how long it is past its `review_by`, decaying toward the floor, instead of the flat `KH_STALE_WEIGHT`; T0a, T3, superseded and outdated hits are unchanged. Once enabled, a document a few days overdue ranks almost as if it were current, where today it is halved at once.
- The setting `KH_DEFAULT_REVIEW_DAYS` (default 365).

### Changed

- Migration `0008_record_delete.sql`: a new column `outdated_reason`; `kh.mark_record_outdated` and `kh.move_record` are redefined, and a person's mark cancels the purge; `kh move` refuses a record that was removed from its source.
- `kh daily` prints `; records purged: N`. Upgrading needs `kh migrate`, and there is no rollback script for 0008.
- `propose_doc`'s `review_by` is optional: left empty, the file gets the proposal date plus `KH_DEFAULT_REVIEW_DAYS`, also when it edits an existing document.
- Search cursors carry the search's reference date; cursors issued before the upgrade answer `CURSOR_FOREIGN` once.

## [0.7.1] - 2026-11-26

### Added

- Releases: the GHCR image is also built for linux/amd64 (under QEMU on the arm64 runner), and one tag `X.Y.Z` serves both platforms. The release dry run smoke-tests both images, and the real run checks that the pushed index holds both. The `release.yml` change reaches `main` as a protected-change pull request.

## [0.7.0] - 2026-11-23

### Added

- Structured datasets owned by the hub: migration `0007_datasets.sql` (catalog, a typed table per dataset in schema `kh_data` with forced row-level security, saved queries, sync state and BI role mapping) and the `kh dataset` commands (`create`, `add-column`, `rename-column`, `drop-column`, `set-flags`, `set-choices`, `set`, `import`, `list`, `show`, `bi-role`).
- Six tools: `list_datasets`, `query`, `save_query`, `upsert_rows`, `delete_rows` and `finish_sync` (the write tools are for hub keys only), with four settings `KH_QUERY_TIMEOUT_MS`, `KH_QUERY_MAX_ROWS`, `KH_DATASET_HISTORY_DAYS` and `KH_BI_ENABLED`.
- One T3 search hit per dataset row, with a `row` id that `get_doc` opens as `row:<dataset>:<uuid>`; `get_doc` answers `id must be doc:<uuid>, rec:<uuid> or row:<dataset>:<uuid>` for a malformed id.
- Opt-in dataset history, read with `query(as_of=...)` (a plain date means midnight UTC) and purged by `kh daily`.
- Read-only per-group BI database logins (`kh dataset bi-role`, off unless `KH_BI_ENABLED=true`), and `kh setup plan` lines for them.
- The panel's Datasets tab.
- `docs/guides/feeds.md`, a guide to feeding a dataset from n8n with the Salesforce reference recipe.
- `deploy/backup-kh.sh` also dumps the dataset catalog, saved queries, sync state, BI mapping and every table of `kh_data`.

### Changed

- Upgrading needs the NOLOGIN role `kh_bi` before `kh migrate`: run `kh setup apply --only postgres` with `KH_SETUP_PG_ADMIN_DSN_FILE`, or create it as an administrator. There is no rollback script for 0007.
- `ingest_record` refuses a `source` that starts with `dataset:`; `mark_record_outdated` and `kh move` refuse dataset row records.
- `kh daily` prints one more count: `; dataset history rows purged: N`.
- Documentation: the panel has six tabs, and the README, design, configuration, runbook and deployment guide describe datasets and BI access.

### Fixed

- `kh group remove` and `kh setup apply --prune` refuse a group that still owns saved queries, dataset syncs, BI roles or dataset rows (`group <g>: still used by ...`) instead of failing with a database error.
- `kh dataset bi-role drop` removes a mapping whose database role is gone, as after a restore into a new cluster.
- The panel accepts at most 50 choices for a dataset column.
- The runbook's restore steps hand the restored `kh_data` tables back to `kh_migrator`, and the design doc describes what `kh_app` sees of `datasets` and `columns`.

## [0.6.1] - 2026-11-20

### Changed

- **Breaking:** `move_item` is no longer an MCP tool. Move an item with `kh move` or the panel's "Move an item" form; an old OAuth token loses it at its next call, and `kh key create --tools move_item` now gives `key: unknown tool move_item`.
- **Breaking:** `ingest_record` is for hub keys only (n8n). Claude connectors lose it at their next call and any other caller is refused with `this tool is available to workflows only`. The default OAuth scopes stay `kh:read kh:write`; `kh:write` now covers `propose_doc` and `mark_record_outdated`.
- Documentation: new `docs/guides/deployment.md` (components and dependencies, secrets, where each command runs, scheduled jobs, first deploy, verify and upgrade). The runbooks, the configuration reference, the design notes and the compose example are corrected against the code, and the one-off rollout notes of 0.4.0 and 0.5.0 are removed from the runbook.

### Added

- `kh move ID --from G --to H --by EMAIL` moves a record or a document between groups; only an administrator (`admins` in `kh.yaml`) may, and exit 3 says a document's removal pull request still has to be opened.
- The panel's Pipeline tab has a "Move an item" form that runs `kh move` as the signed-in administrator.
- `kh check` ends the audience-drift line with `; run kh rebuild --repo <repo>`.

### Fixed

- After a repo is reassigned to another group, stored documents kept the old group until the file changed; the next sync or `kh rebuild --repo` now reads them again under the new group.
- With the http embedder, a search sent its query out even when a group it covered may not be embedded; it now runs on full text only and each `similarity` is null.

## [0.6.0] - 2026-11-19

### Added

- App wiring of authentication: `BearerResolver` (hub keys and OAuth access tokens, scope-limited tool allowlists, audiences from the live membership), `PublicHostGuard` (404 for non-public paths on the public host), `build_deps` building the OAuth stack when configured, and a membership refresh task in the app lifespan.
- OAuth routes (`oauth/routes.py`, `oauth/consent.py`): hub-owned authorization-server and protected-resource metadata, the SDK routes with limiters on `/register` and `/authorize`, `/oauth/callback` and `/oauth/consent`, and the consent page with its security headers. App wiring arrives in a later phase.
- OAuth authorization flow (`oauth/flow.py`): the upstream callback, the consent ticket and decision, and single-use authorization codes. The routes arrive in a later phase.
- `kh setup` and the admin commands build Forgejo teams from the effective membership (static plus directory snapshot); directory people without a Forgejo account or with a different account email are left out and reported, and a missing or stale snapshot prints `! directory: ...`.
- Google directory provider (`directory/google.py`): Directory API with domain-wide delegation, two read-only scopes, no Google client library.
- Keycloak directory provider (`directory/keycloak.py`): client-credentials token, group lookup by name or path, direct members (subgroups optional), and a `kh-test` realm fixture for a live test.
- Hub keys for workflows: `kh key create|list|revoke` (`auth/keys.py`, `auth/keys_cli.py`), keys `khk_<id>.<secret>` bound to one group and a tool list, and a tool allowlist in `tool_guard` that refuses a tool outside `Caller.tools` with `this credential may not call this tool`. The request path that accepts these keys arrives with the caller middleware.
- `directory/store.py`: the directory snapshot store, `MembershipCache` (fails closed to the static membership when the snapshot is missing, of another provider or older than `max_stale_seconds`) and `load_membership`; the gauge `kh_directory_snapshot_age_seconds`.
- `oauth/provider.py`: `HubAuthProvider`, the MCP SDK authorization-server provider (client registration with the redirect allowlist, authorize, single-use codes, hashed access and refresh tokens, refresh rotation with reuse detection, family revocation). The routes and the callback arrive with later phases.
- Migration `0006_identity.sql`: tables and `SECURITY DEFINER` functions for hub keys, the OAuth server state and the directory snapshot, and `deploy/rollback-0006.sql` to undo it. `kh daily` purges expired OAuth state through `jobs/daily.py` `purge_identity`.

- `kh directory sync [--once | --every N] [--accept-change]`, `plan`, `people [--json]` and `show` (`directory/sync.py`, `directory/cli.py`): the separate sync process that fetches directory groups, refuses a snapshot whose user count shrinks or grows too much (exit 3) and stores it as `kh_indexer`. `kh daily` also purges expired OAuth state and prints `identity rows purged`.

- The hub is its own OAuth authorization server with a consent page, and signs people in at an upstream OIDC provider through `KH_PUBLIC_URL` and `KH_OIDC_*`. Claude connects with OAuth; see `docs/guides/runbook-identity.md`.
- Directory groups from Google or Keycloak: providers `google` and `keycloak`, `kh directory sync|plan|people|show` and the `directory` keys of `kh.yaml` (`directory` and `groups.<g>.directory`). The sync runs as a separate service, `knowledge-hub-directory`, in `deploy/compose.example.yaml`.
- Hub keys for workflows: `kh key create|list|revoke`.
- Migration `0006_identity.sql`, applied by `kh migrate` or the postgres step of `kh setup apply`. `deploy/rollback-0006.sql` undoes it; run it before an older image is started.
- `docs/guides/runbook-identity.md`: sign-in, directory, hub keys and the move off PrivacyFence.

- Admin panel: `kh panel serve [--port 8081]`, a separate process of the same image with sign-in through the panel's own OIDC client (`KH_PANEL_*`), five tabs (Groups, Labels, Repos, Pipeline, Health), Preview and Apply for every change of labels, groups, people and technical repos through the existing admin commands, per-group figures, and health checks. See the runbook, "Admin panel".
- `admins` key in `kh.yaml`: lower-case emails of the panel's administrators (at most 50); not editable through the panel and ignored by the restart check.
- `kh rebuild --repo R --queue`: queue the sync of one repo for the hub's worker instead of running it in the process.
- `--if-sha256 HEX` on the admin commands (`kh label|group|person|repo`): refuse when `kh.yaml` changed since a preview; every command also checks the file again before it commits.
- The `knowledge-hub-panel` service and its secrets in `deploy/compose.example.yaml`.

### Changed

- `kh serve` and `kh directory sync --every` exit with code 75 when `kh.yaml` changes validly (a restart policy starts them again; set `KH_CONFIG_WATCH_SECONDS=0` to switch it off, default 10), so a change no longer needs a restart by hand. `/healthz` still answers `ok` and gains the header `X-KH-Config-Digest`. The drain on shutdown is 60 s.
- `kh.yaml` gains a `directory` section and `groups.<g>.directory` lists; `groups.<g>.approvers` may be empty when the group has directory approvers. New settings `KH_PUBLIC_URL`, `KH_OIDC_*`, `KH_OAUTH_*` and `KH_DIRECTORY_*` are read and validated.
- `/mcp` callers are now identified by a single bearer-token middleware (`auth/middleware.py`); a refused request is a 401 with a `WWW-Authenticate` header, also for GET and DELETE. The replay table `kh.claim_jti` and function `kh.claim_seen` are dropped by migration 0006. The metric `kh_claim_rejections_total` is renamed `kh_auth_rejections_total`. The `list_audiences` tool is removed, and the hub no longer builds the PrivacyFence claim verifier (`KH_PF_*` settings are no longer required).
- `groups.<g>.approvers` may be empty when the group has directory approvers; `kh setup` reads the effective membership (static plus directory snapshot) and prints new `i account` and `! directory` lines; `kh daily` purges identity rows instead of claims; the metric `kh_claim_rejections_total` is renamed `kh_auth_rejections_total`.

### Added

- `knowledge_hub.oauth.upstream`: the OIDC relying party for the upstream identity provider (discovery, PKCE, code exchange, strict ID-token validation: signature algorithm and key binding, issuer, audience, nonce, verified email, allowed and hosted domains). It is not wired into the app yet.

### Removed

- The PrivacyFence integration: the claim verifier and replay cache modules, the `KH_PF_ISSUER`, `KH_PF_AUDIENCE` and `KH_PF_JWKS_URL` settings (a leftover `KH_PF_*` variable is ignored), the audience-count limits in `kh.yaml` validation, the `pf-kh` network and `KH_PF_*` variables of `deploy/compose.example.yaml`, and `deploy/privacyfence-upstream.example.yaml`. `kh daily` no longer purges claim rows.
- Operators: move n8n workflows to hub keys and Claude to the hub connector before or right after the deploy; PrivacyFence-minted tokens and its connector stop working at the deploy.
- PrivacyFence: the claim header and verifier, the tool `list_audiences`, `KH_PF_ISSUER`, `KH_PF_AUDIENCE`, `KH_PF_JWKS_URL`, `deploy/privacyfence-upstream.example.yaml`, the `pf-kh` network of the compose example, PrivacyFence's audience-table limits and the replay table dropped by migration `0006`.

### Security

- The hub now serves a public OAuth surface (`/mcp`, `/authorize`, `/token`, `/register`, `/revoke`, the two `.well-known` documents, `/oauth/callback`, `/oauth/consent`); other paths answer 404 on the public name. The directory sync uses a service account with two read-only Google scopes (`admin.directory.group.member.readonly`, `admin.directory.user.readonly`).

- `kh repo list|add|set|remove`: edit the technical repos (`tech_repos`) of `kh.yaml` and apply the change; `remove` deletes the repo's indexed documents.
- `tech_repos.<r>.dirs`: the directories whose `.md` files are indexed (default `[docs]`); the root `CLAUDE.md` is always indexed.

## [0.5.1] - 2026-11-18

### Added

- `search` takes a similarity floor, `KH_SEARCH_MIN_SIMILARITY` (0 to 1, default 0 = off): vector candidates less similar to the query are dropped, so a query with no real match returns no hits and `min_tier=T0` answers the normative text instead of an unrelated document. Every hit carries `similarity` (cosine similarity of its chunk to the query) to calibrate it; see the runbook.
- `kh label add|rename|archive|unarchive|remove|list`: edit the labels of `kh.yaml` (comments kept) and apply the change.
- `kh group add|remove|archive|unarchive|member|approver|list`: edit the groups of `kh.yaml` and apply the change to the database and Forgejo. A group cannot be renamed.
- `kh person add|remove|list`: edit `people`; `remove --from-groups` also removes the login from every group.

### Changed

- `deploy/compose.example.yaml` mounts `./config:/etc/kh:ro` instead of the file `./kh.yaml`: move `kh.yaml` into `./config/` and recreate the stack.
- `kh setup` removes members that `kh.yaml` no longer lists from the teams of an archived group (it adds none).
- `kh group remove` also deletes the group's record moves.

## [0.5.0] - 2026-11-18

### Added

- The tool `list_audiences`: PrivacyFence's audiences source (PrivacyFence ADR 0325). It answers only PrivacyFence's service claim with the members' emails of each active group. The declaration example sets `audiences_tool: list_audiences`: upgrade PrivacyFence first, then restart `kh serve` and PrivacyFence. The `upstream_mcp.kh.groups` map and any membership file kept for the hub can go; existing n8n tokens stay valid.
- The tool `move_item` (`kh_move_item`, gate `popup`, Claude clients only).
- Migration `0005_move_record.sql`: run `kh migrate`, then restart `kh serve` and PrivacyFence and allow the tool.
- `ForgejoBot.delete_file`.
- `ingest_record` refuses a `source_ref` that was moved out of the group (`a record with this source and source_ref was moved out of this audience`).
- `move_item` moves a document (`doc:`) between two groups you hold with two pull requests: one adds the file to the target group's repo, one removes it from the source group's repo (merge the add first). Calling it again returns the open pulls or opens the missing removal; the moved document gets a new id once the target repo is indexed. `ForgejoBot.delete_file` backs the removal.
- Tech repos are kept current: a push to a tech repo's default branch queues an index job, the worker re-syncs every tech repo hourly (`KH_TECH_POLL_MINUTES`, default 60, 0 switches it off), and `kh rebuild` and `kh check` cover tech repos and check each document's tier.
- `get_doc` returns the document's real `tier` and links a T0a document under `tech_org`; its description warns that T0a text is unreviewed data. `usage` counts only T0 documents for `outranked_t0` and `related_docs`.
- `tech_org` and `tech_repos` in `kh.yaml` name the Forgejo org and repositories whose technical docs the hub will index (audience `all`); a tech repo may list `labels`.
- Tier T0a (technical documents indexed without review): migration `0004_tech_tier.sql`, the `search` tool's `min_tier` accepts `T0a`, and `KH_TIER_WEIGHTS` takes an optional `T0a` weight (default `T0:1.0,T0a:0.7,T3:0.4`; a missing T0a is the midpoint of T0 and T3). Run `kh migrate`, and restart PrivacyFence if it caches the `search` schema.
- `kh setup` checks the tech org (missing, unmanaged and collaborator lines for each tech repo, an indexer read grant, a `tech webhook`), queues a `git_push` job for each tech repo after a new label, and has a `tech` step that reports T0a documents of a repo no longer in `tech_repos`; `kh setup apply --prune` deletes the documents of a withdrawn tech repo.
- `sync_repo` indexes a tech repo from its default branch (`CLAUDE.md` and `docs/**/*.md`, tier T0a, audience `all`, labels from `kh.yaml`) without a rewrite alert; `ForgejoReader.default_branch` reads the branch.
- `groups.<g>.slack_channel` in `kh.yaml` and the setup file `KH_SETUP_SLACK_WEBHOOKS_FILE`: `kh setup` keeps one Forgejo Slack hook per group repo that posts pull request events to the group's approver channel.

### Changed

- `kh.yaml` is refused with more than 200 active groups, more than 20000 group members in all, or an audience table over 1000000 characters.
- The embed worker re-checks a record's group under a lock.
- `mark_record_outdated` takes row locks.
- `search` takes `min_tier` `T0a` (T0 and T0a only); `min_tier=T0` fails with `only T0a documents or T3 records match` when only T0a items match.
- `KH_TIER_WEIGHTS` accepts a T0a weight and must satisfy `T0 >= T0a >= T3`.
- `similar` in `ingest_record` and `propose_doc` may list T0a items of group `all`.

## [0.4.0] - 2026-11-18

### Added

- `archived: true` on a group and `archived_labels` in `kh.yaml` hide a group or label as if removed, without deleting any data; `kh setup` archives the group's Forgejo repo. Unarchiving needs a `kh serve` restart and `kh rebuild --repo <repo>`.
- The table `kh.usage_events` and migration `0002_usage_events.sql`: people's searches and opens, stored for 180 days, the searcher as a keyed hash.
- The tool `usage` (`kh_usage`) with the views `records` and `queries`.
- Settings `KH_USAGE_LOG` and `KH_USAGE_RETENTION_DAYS`.
- The metric `kh_usage_events_dropped_total`.
- Frontmatter key `supersedes` (list of document ids, at most 20, same repo): once the document is merged, `search` stops returning the documents it replaces; `get_doc` shows `supersedes`, `superseded_by` and `outdated`. Alerts `supersedes unknown id`, `superseded by <n> documents` and `supersedes cycle`. `propose_doc` takes `supersedes`.
- The tool `mark_record_outdated` (`kh_mark_record_outdated`, gate `popup`): hides a raw record, optionally with `replaced_by` and `note`; `outdated=false` brings it back.
- `search` argument `include_outdated`, and the fields `outdated` and `replaced_by` on every hit; `get_doc` of a record shows `outdated`, `outdated_at`, `replaced_by` and `note`. Included outdated hits are weighted by `KH_STALE_WEIGHT`.
- `ingest_record` and `propose_doc` return `similar` (up to three items of the same group) and the settings `KH_SIMILAR_LIMIT` and `KH_SIMILAR_MIN_SCORE`.
- Migration `0003_supersede.sql`: run `kh migrate`, then `kh rebuild`; restart PrivacyFence and create the n8n tokens again for the new tool. Every document is read once again, so `commit_sha`, `indexed_at` and `source_link` change once.

### Changed

- `kh daily` also deletes usage events past the retention and prints their count.
- The search statement returns `t0_fts_hits` and `t3_fts_hits` (internal).
- `list_stale` no longer lists superseded documents. Cursors issued before this release answer `cursor does not belong to this query` once.

## [0.3.1] - 2026-11-17

### Changed

- `search` now searches T0 and T3 by default (`min_tier` defaults to `T3`); `min_tier="T0"` still searches documents only and fails with `only T3 records match; repeat with min_tier T3 to see them` when only records match. The tool description says there are exactly two tiers.

### Fixed

- `ingest_record` refuses a NUL character in any text argument with `argument <name> is invalid` before storing anything; before, a NUL late in the body was stored and its embedding job failed on every attempt.
- The `embed_record` job removes NUL characters from a stored body before chunking, so records stored before this fix can be indexed with `kh requeue-embeddings`.
- `kh requeue-embeddings` no longer skips a record whose job was left `running` by a stopped worker.

## [0.3.0] - 2026-11-17

Breaking release: fresh install only. A database with the old migrations is refused (`database predates the baseline; a fresh install is required`), and the n8n tokens in PrivacyFence must be created again.

### Added

- Two tiers: T0 (Markdown on `main` of a group's Forgejo repo, merged by a pull request that one of the group's approvers merges) and T3 (raw records with `ingest_record`). Ids are `doc:<uuid>` and `rec:<uuid>`; tier weights default to `T0:1.0,T3:0.4`.
- Groups: `kh.yaml` lists `people` (Forgejo login to verified email) and `groups` (members, approvers, optional repo). A person reads the groups that list their verified email; an n8n token carries group names as audiences. A change to `people` or a group needs a `kh serve` restart.
- Labels: defined in `kh.yaml`, stored in `kh.labels`, checked on documents and records, and filterable in `search`; the new tool `list_labels` lists them.
- `kh setup plan|apply --config kh.yaml [--only STEP] [--prune] [--create-bucket]` builds and checks the whole environment from `kh.yaml`: Postgres roles, database, extension and tables, groups, labels, Forgejo teams, repos, branch protection and org webhook (read back after every write), the Ollama model and the S3 bucket. `plan` exits 1 on drift and is meant to run on a schedule. New settings `KH_SETUP_PG_ADMIN_DSN_FILE` and `KH_SETUP_FORGEJO_ADMIN_TOKEN_FILE`; the serving app never imports the setup code.
- `kh lint FILE...` checks frontmatter offline (`id`, `title`, `review_by`, optional `labels`).
- The tool `ingest_record` stores a raw record readable by a group the caller holds (body in S3 at `records/<uuid>`, 2000-character excerpt, repeat returns the existing id with `existed: true`). It replaces `ingest_raw`.
- The tool `propose_doc` opens a pull request that proposes one document in a group's repo (checked path, text, labels and size; at most `KH_PROPOSE_MAX_OPEN` open proposals). New settings `KH_PROPOSE_MAX_BYTES` and `KH_PROPOSE_MAX_OPEN`.
- The tools `search`, `get_doc` and `list_stale` return the new shapes (`min_tier` `T0` or `T3`, `labels` all-of, `audience`, 400-character snippets); `search` with `min_tier="T0"` fails with `only T3 records match; repeat with min_tier T3 to see them` when only records match.
- The Forgejo push webhook queues a `git_push` job only for `refs/heads/main` of a repo that belongs to a group; the job worker syncs the tree of `main` (a `(path, blob_sha)` diff of `*.md` files) and embeds T3 records; failed jobs retry five times. `kh check` and `kh rebuild [--repo R]` work on the new tables, and `main` being rewritten raises the alert `main of <repo> was rewritten; run kh rebuild after review`.
- Releases: the GitHub release carries the wheel, `SHA256SUMS` and `deploy/kh.example.yaml` next to the GHCR image, so an operator can install without Docker (`pip install knowledge_hub-<v>-py3-none-any.whl`, then `kh setup plan`). The `release.yml` change reaches `main` as a protected-change pull request.
- CI: the `ci` workflow lints, runs the whole test suite on Python 3.12 and 3.13 against PostgreSQL 16 with pgvector, and builds the image on every pull request and every push to `main`.

### Changed

- Forgejo is the control for T0: the indexer reads `main` as Forgejo reports it, and branch protection (no direct push, merge whitelist the `<group>-approve` team) decides what is approved.
- One migration, `0001_baseline.sql`, replaces the nine old ones: tables `groups`, `labels`, `documents`, `records`, `chunks` and the index tables, three roles, and one row-level rule `kh.can_read(audience)`. A record insert needs the audience and `created_by_sub = kh.caller_sub()`. A label is checked by a trigger (SQLSTATE `P0K05`) and a label in use cannot be deleted (`P0K06`).
- A caller's groups come from the verified email and `people`; the audiences of a `claude_client` claim are format-checked but grant nothing, and `KH_DEV_IDENTITY.audiences` is ignored for a `claude_client`. An `n8n_workflow` keeps the claim audiences that are configured groups. The PrivacyFence declaration keeps `email_for_visibility: true`, and its Workspace-group mapping is no longer used for people.
- `kh.yaml` is rewritten: `org`, `bot_login`, `indexer_login`, `forgejo_web_url`, `hub_url`, `people`, `groups` and `labels` replace `repos`, `audiences`, `entities` and the rest; unknown keys are refused. See `deploy/kh.example.yaml`.
- Settings renamed or changed: `KH_FORGEJO_ORG` is now `org:` in `kh.yaml`, `KH_MAX_RAW_BYTES` is `KH_MAX_RECORD_BYTES`, the `KH_TIER_WEIGHTS` default is `T0:1.0,T3:0.4`, and an embedder's `may_embed` takes the audience name.
- `kh daily` recomputes stale flags and purges expired claim ids; `kh requeue-embeddings` queues `embed_record` jobs.
- Deploy files: the compose example holds only the settings the hub still reads; `backup-kh.sh` dumps only `kh.records` and its restore order is `pg_restore`, `kh setup apply`, `kh rebuild`, `kh requeue-embeddings`, S3 sync; the PrivacyFence declaration lists the six tools.
- PrivacyFence: the changed tool gates void old approvals, so every n8n token is created again with group names as audiences and the gated tools `ingest_record` and `propose_doc` ticked.
- Docs: README, design, configuration and runbook are rewritten for two tiers; `docs/governance.md` is deleted.
- PrivacyFence setup: the group-to-audience map in PrivacyFence's `admin_config.json` stays for n8n tokens (people need none), and the administrators who create tokens must be members of the mapped groups through a `static` membership file or the default `snapshot` sync. The declaration example and the runbook say how.

### Removed

- T1 notes, T2 derived records, candidates, conflicts, promotion, domains, entities and Grist, `owners.yml` and the governance gates, the trust walk, the requester record (`kh/requested-by`), `allowed_emails`, any-of audiences and `raw_audience_map`.
- The tools `ingest_raw`, `write_derived`, `write_note`, `propose_change`, `propose_edit`, `get_entity`, `pr_status`, `list_my_proposals` and the other old tools; the agent write tools and `kh.proposals`.
- The commands `kh validate`, `kh domain-owners`, `kh governance`, `kh recompute-visibility` and `kh rebuild --rejudge`.
- The role `kh_provenance`, `kh.email` and the nine old migrations.
- Settings `KH_FORGEJO_NOTES_TOKEN_FILE`, every `KH_AGENT_*`, `KH_CI_STATUS_LOGINS`, `KH_PROMOTION_DAILY_LIMIT`, `KH_SUPERSEDED_WEIGHT`, `KH_DISPUTED_WEIGHT` and `KH_GRIST_*`.

## [0.2.0] - 2026-11-16

### Added

- Governance config: `reference_audiences` per entity kind (default for `cus`: contracts and mgmt), `governance.owner_teams` in `kh.yaml`, and the `owners.yml` model with `CODEOWNERS` rendering.
- `kh governance render` writes the frontmatter JSON Schema, `owners.yml`, `CODEOWNERS`, the pull request template and the `kh` Forgejo workflow for a canonical repository.
- Forgejo client: compare files, branch head lookup, team and membership reads, and `post_status` guarded to the `kh/validate` and `kh/domain-owners` contexts.
- `kh validate --repo R --base B --head H` checks the markdown files a pull request changes in a canonical repository, prints one `path: reason` line per problem, exits 0, 1 or 2 and posts the `kh/validate` commit status. Ids are checked only across the repos the token can read (unreadable ones are skipped), no Grist table is read for a kind the repo may not cite, and errors never name another repository.
- `kh governance render --runner-label` sets the runner label of the rendered workflow, so each audience can have its own runner (default `kh-validate:host`).
- `kh domain-owners --repo R --pr N` checks that the teams named in `owners.yml` (and, for a `widen-audience/<audience>` label, the audience's owner teams) have approved the current head of a pull request, prints one line per missing approval and posts the `kh/domain-owners` commit status.
- `self_merge_teams` in `kh.yaml`: a merged pull request is also trusted when its author, a member of a team that owns every touched path in `owners.yml`, merged it themselves. Such documents carry the new stamp `owner_merge`.
- `stamp` (`reviewed`, `owner_merge`, `anchor` or empty) in `search` and `get_doc` results, next to `approved_by`; `stamp` is a forbidden frontmatter key.
- Merge verdicts are stored in `kh.merge_verdicts` and reused by every sync and rebuild; `kh rebuild --rejudge` judges every merge afresh.
- `bot_logins` in `kh.yaml` (default `[kh-hub-bot]`, which is always included): bots never self-merge and their approvals never count.
- `kh domain-owners` passes a pull request whose author may self-merge as owner.

### Changed

- `kh domain-owners` prints the approval or self-merge that applied when it passes.
- An audience list in `entities.<kind>.audiences` or `raw_audience_map` now means any one of the audiences may read the rows; derived records, candidates and conflicts still need every source. Check multi-audience lists before upgrading (migration 0007).
- `generated_by` and `derived_from` are forbidden frontmatter keys, like the other keys the server writes.
- The indexer skips paths with a dot-prefixed segment, so `.forgejo/pull_request_template.md` raises no alert.
- The PrivacyFence declaration example sets `email_for_visibility: true`.

## [0.1.1] - 2026-11-16 and [0.1.0] - 2026-11-15

### Added

- Deployment examples: the release image from GHCR, Ollama with its limits and a one-off model pull, a PrivacyFence upstream declaration, and the install order for a fresh host.
- MCP tools for agents to search, read, list and follow records, plus write tools for raw ingest and derived notes; Indexer that builds the database from the canonical Git repositories on every Forgejo webhook push; `kh` commands for serving, migrating, rebuilding, checking, recomputing visibility and requeueing embeddings; Row-level security that enforces audience visibility, so a caller never sees or detects records outside their audience; Container image published to GHCR for linux/arm64.

### Changed

- Entity kinds are configurable in `kh.yaml`: each kind names its Grist table, its audiences and an optional label, so the hub is no longer limited to products, components, versions and customers. The old list form keeps working.
