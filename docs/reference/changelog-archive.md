# Changelog archive

Release notes of versions 0.8.0 and older, moved out of [CHANGELOG.md](../../CHANGELOG.md); read when you need the history of an early version.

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

Releases 0.3.1 and older: [changelog 0.1 to 0.3](../archive/changelog-0.1-to-0.3.md).
