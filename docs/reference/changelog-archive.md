# Changelog archive

Release notes of versions 0.5.1 and older, moved out of [CHANGELOG.md](../../CHANGELOG.md); read when you need the history of an early version.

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
