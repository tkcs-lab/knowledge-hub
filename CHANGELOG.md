# Changelog

All notable changes to knowledge-hub, the trusted core of the company knowledge layer, are listed here.

## [Unreleased]

### Added

- Migration 0017, the cut-over reset: deletes the pilot documents (source `legacy`) and every record that is not a dataset mirror row, with their chunks, the record tombstones, the `git_push` jobs and jobs naming a deleted row, clears `replaced_by` pointers to deleted ids and writes one audit event (`retired`, target `reset-0017`, the counts in `detail`); then drops `documents.repo`, `path`, `body`, `commit_sha`, `blob_sha`, `tier`, `chunks.tier`, `groups.repo`, `index_jobs.repo`, the tables `kh.repo_state` and `kh.index_alerts`, the job kind `git_push` and the `tier_authority_sync` trigger, and makes documents' `source`, `source_ref`, `policy` and `state` (no default) mandatory and records outside datasets require a policy. Datasets, mirror records and usage events are kept. `list_stale` no longer answers `repo` and `path`; the panel's group figures are counted by authority and its pipeline view no longer lists repos or alerts.
- Directory approvers in `kh.approvers`: `kh directory sync` writes the effective approvers (the group's `kh.yaml` approvers plus the directory's) through `kh.approvers_put` after every snapshot, and `kh setup apply` keeps the directory's approvers from the stored snapshot (static ones only when it is missing or stale) instead of replacing them. Panel read endpoints `/api/authority` and `/api/policies` (with `in_sync`: the applied governance digest equals that of the loaded `kh.yaml`).
- Review page on the public host (read only for now), on when `KH_PUBLIC_URL`, the `KH_OIDC_*` settings, `KH_REVIEW_KEY_FILE` and `KH_DB_REVIEW_PASSWORD_FILE` are set: `/review/login` signs an approver in through the hub's OpenID provider (register the redirect URI `<KH_PUBLIC_URL>/review/callback` there) into the cookie `__Host-kh_review`; `/review` lists the pending revisions of the groups the person approves and `/review/<revision>` shows its metadata, digest and an escaped line diff against the published revision (control and format characters shown as `⟨U+XXXX⟩`, at most 2000 lines) with the decision form. Approver rights are checked again on every request; the pages send a strict Content-Security-Policy and `Cache-Control: no-store` and run no script.
- Review page decisions: `POST /review/<revision>/decision` approves (publishes at the chosen authority, up to the policy's maximum), rejects or requests changes (with a note of at most 2000 characters) through `kh_review` as the signed-in approver; `POST /review/logout` clears the session cookie; every signed-in page carries a "Sign out" button for it. Every POST must come from the hub's own page (`Origin` of `KH_PUBLIC_URL`, `Sec-Fetch-Site: same-origin` when sent, a form body, a csrf token bound to the session, the revision and its digest) or it answers 403 with an empty body and changes nothing. A proposal whose document changed since it was opened answers "the document changed since this proposal; ask for a new proposal"; a revision of a group the person does not approve answers 404.
- Settings `KH_REVIEW_KEY_FILE` and `KH_REVIEW_SESSION_MINUTES` (default 60, 5 to 60) for the review page; `KH_REVIEW_KEY_FILE` and `KH_DB_REVIEW_PASSWORD_FILE` must be set together or the hub refuses to start. The panel and the review page share one signer.
- Migration 0015: `kh.api_keys.policy` (a hub key is bound to an ingestion policy; none means no write works), `kh.api_key_get` returns it, and `kh.records.policy`. `ingest_record` gains `authority`, is decided by the key's policy (refusals answer "no ingestion policy permits this write" and are audited as `policy_denied`) and stores the record's authority and policy. `kh key create --policy`, `kh key set-policy KEY POLICY`; `kh key list` shows the policy; `kh key revoke` and `kh setup apply` retire the pending revisions of a revoked key or a removed policy.
- Migration 0009: table `kh.authority` (authoritative, reference, unverified) and an `authority` column on documents, records and chunks, kept in step with `tier` on documents; `kh.groups.repo` may be NULL.
- Migration 0010: tables `kh.policies`, `kh.governance_state`, `kh.approvers` and the append-only `kh.audit_events`, with the definers `kh.audit_put` and `kh.approvers_put`. `kh setup` gains a `governance` step that writes authority categories, policies, their digest and the approvers from `kh.yaml` (plan reports drift as `governance: <what>`), and `kh audit list [--since] [--action] [--target] [--limit]` prints audit events as JSON lines.
- Migration 0011: `kh.documents` gains `source`, `source_ref`, `policy`, `published_revision`, `source_url`, `withdrawn_at` and `state` (`draft`, `published`, `withdrawn`; default `published`), unique per `(audience, source, source_ref)`, with existing rows marked `legacy`; `repo`, `path`, `commit_sha` and `blob_sha` may be NULL. New table `kh.document_revisions` whose content cannot change after insert (only the decision fields), `kh.chunks.revision_id`, and `kh_app` reads published documents only.
- Database role `kh_review` (created by `kh setup` like `kh_app` and `kh_indexer`; password file `KH_DB_REVIEW_PASSWORD_FILE`). Migration 0012 grants it SELECT on `kh.authority`, `kh.policies`, `kh.approvers` and no table write, and adds the definers `kh.submit_revision` and `kh.withdraw_source_documents` (hub keys, own policy only), `kh.published_revision` (`kh_app`), `kh.revision_view` (approvers, through `kh_review`) and `kh.retire_pending` (`kh_migrator`); `kh.documents.review_by` may be NULL. Run `kh setup apply`, not `kh migrate` alone: 0012 needs the `kh_review` role.
- Migration 0013: the definers `kh.publish_revision` (an approver of the policy's approver group publishes a pending revision bound to its digest and an unchanged base, at an authority up to the policy's maximum), `kh.decide_revision` (reject or request changes) and `kh.pending_for_reviewer`, executable by `kh_review` only, each decision audited with submitter and approver; job kind `index_document`, queued for every publication (approved or automatic).
- Migration 0014: `kh.usage_events.min_tier` becomes `min_authority` (the tier CHECK is dropped; T0, T0a, T3 become authoritative, reference, unverified) and `t0_fts_hits`, `t3_fts_hits` become `top_fts_hits`, `record_fts_hits`. New tool `list_authority` (rank, weight, description of each category).

- Revision store: `S3BlobStore.put_new` (`If-None-Match: *`, `BlobExistsError` on 412), `knowledge_hub.revisions` with `submit` (blob first, removed again when the database refuses) and `read_verified` (`BlobIntegrityError` when the SHA-256 differs), and the `index_document` job, which replaces a document's chunks by those of its published revision (`chunks.revision_id`). Pending revisions have no chunks, so they are not searchable.
- New key tools `sync_document` (creates a document or a revision under the key's document policy: unchanged content creates nothing, the policy publishes at once, publishes with a reduced authority or holds the revision for approval; the answer carries `review_url` when the review page is on), `withdraw_documents` (at most 500 source refs, own policy only, honours `on_source_delete`) and `list_source_documents` (own policy's published documents of a source, paged). Text rules: one-line title, no control or bidirectional characters, no HTML comment or tag.
- Migration 0016: the admin definers `kh.set_authority` and `kh.move_document` (for `kh_migrator`; each audited) and `kh.documents_purge` (for `kh_indexer`). `kh authority set ID CATEGORY --by EMAIL` sets the authority of any document or record (a dataset mirror record keeps its category), `kh move` moves a document in the database with its revisions and chunks and keeps its `doc:` id (refusing linked, withdrawn and equal-group moves; the answer carries `authority` instead of `tier`), and `kh reindex [--doc ID] [--check]` queues `index_document` jobs for the published documents (printing `queued <n>`) or, with `--check`, lists the documents without chunks and exits 1. A bad settings file or `kh.yaml` prints the error and exits 2.
- `kh daily` deletes documents withdrawn more than `KH_DOCUMENT_PURGE_DAYS` days ago (default 90, 1 to 3650) with their revisions, chunks and S3 objects, clears the `replaced_by` of records that named them and audits `purged`; it prints a second line `documents purged: <n>`. `kh move` of a record is now audited too.

### Changed

- `usage` names its fields by authority: `outranked_t0`, `asked_for_t0`, `t3_matches` become `outranked_authoritative`, `asked_for_authoritative`, `record_matches`; a record counts as outranking when no document of the highest-ranked category came before it. `list_groups` no longer returns `repo` and `slack_channel`.
- The job worker runs whenever the database is configured, not only with `KH_FORGEJO_URL`; the Git sync is available only when Forgejo is.
- `get_doc` of a document answers `authority`, `state`, `revision`, `revision_id`, `source`, `source_ref`, `source_url`, `policy`, `submitted_by_type`, `approved_by`, `published_at` and `derived_from` (filtered by the caller's access), reads the body of a revision-backed document through `read_verified`, and no longer answers `tier`, `repo`, `path`, `commit_sha`, `blob_sha`, `outdated` or `source_link`. Records and dataset rows answer `authority` instead of `tier`.
- `search` ranks by authority: the argument `min_tier` becomes `min_authority` (empty means all categories) and a new `authority` list narrows the searched categories; the score weight is the `weight` of the category in `kh.authority`, and the overdue decay applies to every document. Hits carry `authority`, `source`, `source_url`, `revision` (NULL until revisions are indexed), `dataset_row` instead of `tier`, `repo`, `path`, `blob_sha`, `row`. When only lower-ranked items match, the error reads `only items below <min_authority> match; repeat with a lower min_authority to see them`. The similar items of `ingest_record` carry `authority` instead of `tier`.

### Removed

- The `forgejo` package, the `forgejo` and `tech` steps of `kh setup` (steps are now `postgres`, `labels`, `governance`, `ollama`, `s3`) and `kh repo`. `kh group add` creates no Forgejo repository or team and no longer checks for a Forgejo account; `kh group list` has no repo column; `kh group` and `kh person` edits no longer sync Forgejo teams.
- The Forgejo webhook `POST /webhooks/forgejo`, Git sync and tech indexing, the `git_push` job kind (a queued one now fails as an unknown kind), the commands `kh rebuild`, `kh check` and `kh lint`, the panel operation `repo.rebuild` and the metric `kh_webhook_events_total`; `kh setup apply` no longer queues jobs after a label change.
- The settings `KH_PROPOSE_MAX_BYTES` and `KH_PROPOSE_MAX_OPEN`, and the Forgejo pull-request path of `kh move` for documents.
- The tool `list_repos`.
- The tools `propose_doc` and `propose_doc_deletion`: documents enter only through `sync_document`. Browser sign-in tokens (`kh:read`, `kh:write`) now only read, mark records outdated and save queries.
- The setting `KH_TIER_WEIGHTS`; weights live in the `authority` section of `kh.yaml`.
- `kh.yaml` keys `forgejo_web_url`, `bot_login`, `indexer_login`, `tech_org` and `tech_repos`, and the group keys `repo` and `slack_channel`, are refused (the service logins are fixed); settings `KH_FORGEJO_*`, `KH_WEBHOOK_HMAC_FILE`, `KH_TECH_POLL_MINUTES`, `KH_SETUP_FORGEJO_ADMIN_TOKEN_FILE` and `KH_SETUP_SLACK_WEBHOOKS_FILE` are gone. `kh setup` keeps groups by name only. The deploy examples drop the Forgejo variables and secrets and list `KH_DB_REVIEW_PASSWORD_FILE` and `KH_REVIEW_KEY_FILE` as commented secrets.
- Admin panel: the Repos tab and the operations `repo.add`, `repo.set`, `repo.remove` and `repo.rebuild`, the `/api/repos` endpoint, the repo and Slack channel of a group, the tech repos of a label, and the health checks `alerts` and `indexed`. New operation `documents.reindex` (runs `kh reindex`), offered on the Pipeline tab.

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

## [0.1.1] - 2026-11-16

### Changed

- Entity kinds are configurable in `kh.yaml`: each kind names its Grist table, its audiences and an optional label, so the hub is no longer limited to products, components, versions and customers. The old list form keeps working.

## [0.1.0] - 2026-11-15

### Added

- Deployment examples: the release image from GHCR, Ollama with its limits and a one-off model pull, a PrivacyFence upstream declaration, and the install order for a fresh host.
- MCP tools for agents to search, read, list and follow records, plus write tools for raw ingest and derived notes.
- Indexer that builds the database from the canonical Git repositories on every Forgejo webhook push.
- `kh` commands for serving, migrating, rebuilding, checking, recomputing visibility and requeueing embeddings.
- Row-level security that enforces audience visibility, so a caller never sees or detects records outside their audience.
- Container image published to GHCR for linux/arm64.
