# Plan #157: list, withdraw and purge documents, and delete datasets

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** `kh document list --json` shows documents with ids, groups, sources and states. `kh document withdraw` and `kh document purge` take explicit `doc:` ids, and `kh dataset delete` takes one name. Each first runs with `--dry-run`, which prints what would change and a `digest`; it applies only with `--confirm <digest>`. The panel gets a Documents page and a dataset delete form with the same preview.

**Scope:** Administrator withdrawal works whatever the policy says about source deletion, and no policy or key changes. Failed file deletions are now retried, and `kh group remove` also removes its documents' files. A purge deletes revisions, renditions, chunks and stored files. It keeps an empty withdrawn row until the normal retention date, so a feed cannot recreate the document earlier. Dataset deletion refuses while another dataset references it or saved queries use it. Feed withdrawal, retention periods, MCP tools, records and backups do not change. A purge does not reach old backups.

**Security:** New destructive database functions are granted only to the migrator role; MCP callers and hub keys cannot reach them. Withdraw, purge and delete output holds no titles or source references. The panel masks local-only content.

**Performance:** New indexes on the chunk table make large deletes practical; building them lengthens one upgrade.

**Review focus:** the deletion queue filled by database triggers (3.1); the kept row after a purge (3.3); the preview digest (3.4); the lock order of dataset deletion (3.6).

## 1. Goal

An administrator can clean up evaluation content with supported commands: see what exists, hide selected documents, remove them for good and drop an obsolete dataset, without SQL, object-store work or a reset ([issue 157](https://github.com/tkcs-lab/knowledge-hub/issues/157)).

## 2. Current state

- Only a hub key can withdraw, only when its policy says `on_source_delete: withdraw` (`src/knowledge_hub/migrations/0012_submit_definers.sql:312-352`).
- `withdrawn` is terminal: submit, publish, move and rendition publication stop on it. The row is also what stops a source replay (`migrations/0026_trust_zone.sql:341-343`).
- The only purge is by age, for every withdrawn document (`migrations/0016_admin_definers.sql:107-131`). `jobs/daily.py` deletes rows first and files afterwards; a failed file delete is only logged, so the object is orphaned for good.
- `kh group remove` deletes a group's documents directly and leaves their files (`setup/postgres.py:317`).
- There is no document listing for administrators and no way to delete a dataset or a saved query. `kh.columns.ref_dataset` has no foreign key; `datasets/ddl.py` `add_column` checks the target without a lock.
- `kh.chunks` has no index on `record_id`, `document_id`, `revision_id` or `rendition_id`, so each deleted record scans the table.
- A backup fails when a row names a missing object (`distribution/backup.py:97-104`); unreferenced objects are copied without error.

## 3. Design

### 3.1 Deletion queue (migration `0029_object_deletions.sql`)

Table `kh.object_deletions(id bigint identity primary key, kind text check (kind in ('key','prefix')), value text not null, document_id uuid, queued_at timestamptz not null default now(), attempts int not null default 0, last_error text not null default '', unique (kind, value))`. Row-level security enabled and forced, `REVOKE ALL FROM PUBLIC`, policy `kh_migrator_all`, `GRANT SELECT, INSERT, UPDATE, DELETE` to `kh_indexer` with policy `kh_indexer_all`.

Two `SECURITY DEFINER` trigger functions (`SET search_path = kh, pg_temp`, `REVOKE EXECUTE FROM PUBLIC`), both inserting `ON CONFLICT DO NOTHING`:
- `AFTER DELETE ON kh.document_revisions FOR EACH ROW`: queue `('key', OLD.blob_key, OLD.document_id)` when `blob_key <> ''`.
- `AFTER DELETE ON kh.documents FOR EACH ROW`: queue `('prefix', 'derived/' || OLD.id || '/', OLD.id)`.

So the retention purge, `kh group remove` and the new purge all queue their files. Indexes, each partial on `IS NOT NULL`: `chunks_record_idx`, `chunks_document_idx`, `chunks_revision_idx`, `chunks_rendition_idx`, and `documents_active_rendition_idx` on `kh.documents (active_rendition)`.

`src/knowledge_hub/revisions/object_queue.py`:
- `async def drain(pool, blobs) -> DrainResult(deleted: int, failed: int)`. Reads the queue in batches of 200 by ascending `id` (keyset, so a failing entry is tried once per call). The reference check is one query per batch, and its rendition part reads only the renditions of the entries' `document_id`. No transaction is open during a store call. A `key` entry that a revision, an unconsumed upload, a record or a rendition artifact (`jsonb_path_query(artifacts, 'strict $.**.key')`) still names is dropped from the queue without a delete. A `prefix` entry whose document still has a rendition is dropped the same way; otherwise every key of `list_keys(value)` is deleted. Success removes the entry; a failure adds 1 to `attempts` and stores the exception class name in `last_error`, and `drain` itself logs nothing; `jobs/daily.py` logs one line with the number that failed, and `kh document purge` logs none because its JSON carries `objects_pending`.
- `async def pending(pool) -> int`.

`jobs/daily.py` `purge_documents` keeps its signature `(purged, blob_failures)`: it calls `kh.documents_purge` (unchanged, its returned keys are ignored), then `drain`; `blob_failures` is `failed`. `cli.py` appends `; objects pending deletion: N` to the `documents purged:` line only when `pending` is above 0.

`indexer/process_revision.py`: the transaction that claims the rendition first locks the document row `FOR UPDATE` and returns without claiming when the revision is gone or the document is withdrawn. When `_FINISH` updates no row (the rendition was deleted while converting), insert the keys of the written artifacts into the queue in that transaction and return, on the failure paths too (no `_ready` call).

Rejected: files first (a failed purge would break `khctl backup`); claim the rows, then delete files (the same, plus a new document state).

### 3.2 Listing and withdrawal

`src/knowledge_hub/revisions/lifecycle.py` (imports nothing from `admin`, `mcp` or `panel`) holds the listing query, the preview and the digest. `src/knowledge_hub/admin/document_cmd.py` is the command; register it in `admin/cli.py` `COMMAND_MODULES` and add `"document"` to `admin_commands` in `cli.py`.

`kh document list [--audience G] [--source S] [--policy P] [--state published|draft|withdrawn]... [--limit N] [--after doc:<uuid>] [--json] [--config FILE]`. Default state `published`; `--limit` 1 to 500, default 100; ordered by `id` ascending. Reads as `kh_migrator`, like `kh dataset list` needs no `--by`. With `--json` one object `{"items": [...], "next": "doc:<uuid>" | null}`; each item: `id`, `audience`, `local_only`, `state`, `source`, `source_ref`, `source_url`, `title`, `policy`, `authority`, `published_revision` (its number or null), `latest_revision` (number or null), `revisions`, `pending`, `renditions`, `superseded_by`, `updated_at`, `withdrawn_at`, `purged_at` (null until 3.3). Without `--json` one tab-separated line per item: id, audience, state, source, source_ref, policy. No body or excerpt in either form. `local_only` is true when `kh.yaml` or `kh.groups.local_only` marks the group; the file is `--config` or `KH_CONFIG_FILE`, loaded as `authority_cmd.py` loads it, and a missing file is that command's error.

Migration `0030_admin_withdraw.sql`: `kh.admin_withdraw_documents(p_ids uuid[]) RETURNS integer`, `SECURITY DEFINER`, granted only to `kh_migrator`. For each listed document not yet withdrawn, `ORDER BY id FOR UPDATE`: state `withdrawn`, `withdrawn_at` and `updated_at` now; revisions in `published`, `pending` or `changes_requested` become `retired` with `decided_at` now; chunks deleted; audit `withdrawn` with `{source, source_ref, reason: "administrator"}`. It reads no policy. Drafts are withdrawn the same way. A withdrawn document is left untouched (its retention clock does not restart) and writes no event. `published_revision`, supersede links and queued jobs stay, as with a feed withdrawal; jobs stop by themselves.

`kh document withdraw ID... --by EMAIL [--config FILE] (--dry-run | --confirm DIGEST)`. Exactly one of the last two, else exit 2 with `documents: give --dry-run or --confirm`. 1 to 500 ids of the form `doc:<uuid>`; duplicates count once. Refusals print `documents: <text>` and change nothing: `<email> is not an administrator` (1), `<value> is not a document id` (2), `unknown document doc:<uuid>` (1), `the documents changed since the preview; preview again` (2), `another operation is using one of these documents; try again` (1, `lock_timeout` 5 s). The command connects as `kh_migrator` and sets `kh.sub` to `admin:<email>` and `kh.principal_type` to `admin`, as `authority_cmd.py` does.

Output is one JSON line, keys in this order, never sorted: `digest`, `operation` (`withdraw`), `dry_run`, `count`, `withdrawn` (documents that will be or were withdrawn), `already_withdrawn`, `warnings` (list of strings), `items` (`id`, `audience`, `state` before the call, `revisions`, `pending`, `renditions`, `chunks`). No titles, no source references.

### 3.3 Purge (migration `0031_admin_purge.sql`)

Adds `kh.documents.purged_at timestamptz` and `kh.admin_purge_documents(p_ids uuid[]) RETURNS integer`, `SECURITY DEFINER`, granted only to `kh_migrator`. For each listed document with state `withdrawn` and `purged_at IS NULL`, `ORDER BY id FOR UPDATE`:
1. When a `process_revision` job of one of its revisions is `running` with `lease_until > now()`, raise SQLSTATE `P0K16`.
2. Delete `process_revision` and `index_document` jobs in state `queued` or `failed` whose `payload ->> 'revision_id'` is one of its revisions.
3. Set `published_revision`, `active_rendition` and `source_url` to NULL, `title` to `''`, `labels` to `'{}'`, `purged_at` to now.
4. Delete its chunks; queue the prefix `derived/<id>/`; delete its renditions and its revisions (the trigger queues their files).
5. Audit `purged` with `{source, source_ref, revisions, renditions, reason: "administrator"}`.

The row stays until the retention purge removes it at `withdrawn_at + KH_DOCUMENT_PURGE_DAYS`, so the source identity and supersede links behave as before. Rejected: releasing the source reference at once (a live feed under `on_source_delete: keep` would recreate the document, and the issue asks to preserve tombstone semantics); a permanent tombstone (keeps a possibly confidential reference for ever).

`kh document purge ID... --by EMAIL [--config FILE] (--dry-run | --confirm DIGEST)` and `kh document purge --resume --by EMAIL`. Extra refusals: `doc:<uuid> is not withdrawn; withdraw it first` (1), `doc:<uuid> is being converted; try again when the job ends` (1), `no blob store configured` (2, checked before any change). An already purged document counts in `already_purged`. Output keys in this order: `digest`, `operation` (`purge`), `dry_run`, `count`, `purged`, `already_purged`, after an apply `objects_deleted` and `objects_pending`, then `warnings` and `items` (as above, plus `blocked_until`, the date `withdrawn_at` plus the retention days). Two warnings are always present: `source references stay blocked until each item's blocked_until` and `backups made before now still hold this content`. A failed file delete does not fail the command: exit 0 with `objects_pending` above 0; `--resume` or `kh daily` retries. `--resume` prints `{"objects_deleted": n, "objects_pending": m}`.

### 3.4 Preview digest

`digest_of(operation, items)` = SHA-256 hex of the compact, key-sorted JSON of `{"version": 1, "operation": ..., "items": [...]}`, the items sorted by id with `id`, `state`, `audience`, `published_revision`, `latest_revision`, `revisions`, `pending`, `renditions`, `purged` (a boolean: `false` until 0031, then `purged_at IS NOT NULL`). Chunk and job counts are left out (indexing changes them), and so are titles and source references. An apply locks the documents, recomputes, compares, then calls the definer, in one transaction: all or nothing. Rejected: a plain `--yes`, which cannot notice a change between preview and apply.

### 3.5 Panel

`GET /api/documents?audience&source&policy&state&limit&after` (`state` default `published`, `limit` 1 to 40, default 40), answering `AdminDocumentPage {items: AdminDocumentRow[], next}` with the fields of 3.2; `title`, `source_ref` and `source_url` of a local-only group go through `panel/masking.mask`. The read uses the listing query of `revisions/lifecycle.py` on the indexer pool.

Operations, all `native_dry_run`, `needs_by`, not config operations: `documents.withdraw` and `documents.purge` (argument `docs`, 1 to 40 `doc:` ids), `dataset.delete` (`dataset`, optional `delete_saved_queries` bool; its argv always adds `--max-rows=100000`). `POST /api/ops` gets the key `preview_digest` (string or null). For these three it is required to apply (`preview_digest is required: preview first`, 64 lower-case hex) and refused with a dry run; for every other operation a non-null value is refused. argv turns it into `--confirm=<digest>`. `OpJob` gets `preview_digest: str | None`, taken by the runner from output that starts with `{"digest": "<64 hex>"`. For these three operations the runner keeps `MAX_LIFECYCLE_OUTPUT = 65536` characters instead of `MAX_OUTPUT` (8192): 40 items pass 8192.

### 3.6 Dataset deletion

`src/knowledge_hub/datasets/lifecycle.py`, command `kh dataset delete NAME --by EMAIL [--config FILE] (--dry-run | --confirm DIGEST) [--delete-saved-queries] [--max-rows N]` in `datasets/cli.py`. Refusals, in this order: `dataset: give --dry-run or --confirm` (exit 2), the administrator check of the other subcommands, `dataset: unknown dataset <n>` (exit 1, read without a lock), and for an apply the digest mismatch before the blockers. Blockers are listed in the order ref columns (by dataset, column), saved queries, refresh, row limit. A lock timeout or deadlock prints `dataset: another operation is using this dataset; try again` (exit 1).

One transaction as `kh_migrator`, `lock_timeout` 5 s, with `kh.sub` set to `admin:<email>` and `kh.principal_type` to `admin` so the audit event has an actor. A dry run runs the same reads in a read-only transaction without steps 1 and 4 and without `FOR UPDATE`. An apply:
1. `LOCK TABLE kh_data.<n> IN ACCESS EXCLUSIVE MODE` first (a feed writes the data table and then locks the catalog row; the other order can deadlock).
2. `SELECT ... FROM kh.datasets WHERE name = ... FOR UPDATE`.
3. Count and find blockers: a column of another dataset with `ref_dataset` = NAME (`column <dataset>.<column> references this dataset`); saved queries without `--delete-saved-queries` (`<n> saved queries use this dataset; pass --delete-saved-queries to delete them`); a `dataset_refresh` job of NAME `running` with a live lease (`a refresh of this dataset is running; try again`). A running `embed_record` job is no blocker: it finds no record and ends.
4. Delete `embed_record` jobs of the mirror records and `dataset_refresh` jobs of NAME that are not running with a live lease; clear `kh.records.replaced_by` that names a mirror; delete the mirror records set-wise (chunks cascade); delete syncs, columns and saved queries; `ddl._drop_history`; `DROP TABLE kh_data.<n>` without CASCADE; delete the catalog row; `kh.audit_put('dataset_deleted', 'dataset:<n>', NULL, <counts>)`.

`ddl.add_column` locks a ref target `FOR KEY SHARE`, so no reference can appear during a delete.

Output, one JSON line: `digest`, `operation` (`dataset.delete`), `dry_run`, `dataset`, `blockers`, `warnings`, `counts` (`rows`, `history_rows`, `records`, `chunks`, `jobs`, `syncs`, `columns`, `saved_queries`, `bi_roles` of its groups), `groups` (the dataset's audiences), `saved_queries` (`<group>/<name>`, with `(local only)` for the name of a local-only group, at most 20 then `and <n> more`). A preview exits 0 also with blockers; an apply with a blocker prints `dataset: <first blocker>` and exits 1. More live plus history rows than `--max-rows` is a blocker: `<n> rows are more than the limit of <max>; run kh dataset delete on the host`. The digest covers the operation, name, `delete_saved_queries`, the counts except `chunks` and `jobs`, `max(_updated_at)` of the data table, the saved query names and the blockers. A digest mismatch prints `dataset: the dataset changed since the preview; preview again` (exit 2). An unfinished sync adds the warning `a sync is not finished; stop the feed first`. Groups, other datasets and BI logins stay.

### 3.7 Spec change

`openspec/changes/content-lifecycle/` changes `admin-cli`, `knowledge-governance`, `datasets-and-queries` and `admin-panel-and-ops`. No component or dependency of the architecture model changes.

## 4. Manual steps

**Before implementation:** none. **After implementation:** none. The panel is covered by web tests and the end-to-end suite.

## 5. Risks and open questions

- A purge does not reach backups or old object versions of a versioned bucket. The runbook says so.
- Building four indexes on `kh.chunks` lengthens the upgrade on a large corpus.
- The panel limit of 100 000 rows for dataset deletion is a guess, not a measurement; the command line has none.
- `kh daily` still loses the key of a failed delete for expired uploads and, for records, keeps its own retry. Neither is changed.
- A source may create a purged document again after the retention date, as today. To stop it, remove the item at the source.
- Open: none that blocks.

## Implementation manifest

```yaml
plan_slug: content-lifecycle
manifest_version: 2
feature_branch: claude/awesome-gates-q4wbe7
tracking_issue: 157
spec_change: content-lifecycle
max_parallel: 2
manual_before: []
manual_after: []
verify_after_merge:
  - .venv/bin/python -m pytest -q
final_checks:
  - tld plan deviations check --file docs/plans/157/deviations.md --plan docs/plans/157/plan.md --all exits 0
  - CHANGELOG.md has entries under "## [Unreleased]" and no new version heading
  - tld ops docs-index check --profile .tld/toolkit.yaml exits 0
  - tld ops spec validate --profile .tld/toolkit.yaml exits 0 and openspec/changes/content-lifecycle does not exist
  - npm --prefix web run verify exits 0
phases:
  - id: p1-deletion-queue
    title: Queue stored files for deletion and retry until they are gone
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0029_object_deletions.sql
      - src/knowledge_hub/revisions/object_queue.py
      - src/knowledge_hub/jobs/daily.py
      - src/knowledge_hub/cli.py
      - src/knowledge_hub/indexer/process_revision.py
      - tests/integration/test_object_queue.py
      - tests/integration/test_daily.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/integration/test_rls_policies.py
      - tests/integration/test_schema_tables.py
      - tests/unit/test_cli_rebuild.py
    edit:
      - src/knowledge_hub/migrations/0029_object_deletions.sql
      - src/knowledge_hub/revisions/object_queue.py
      - src/knowledge_hub/jobs/daily.py
      - src/knowledge_hub/cli.py
      - src/knowledge_hub/indexer/process_revision.py
      - tests/integration/test_object_queue.py
      - tests/integration/test_daily.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/integration/test_rls_policies.py
      - tests/integration/test_schema_tables.py
      - tests/unit/test_cli_rebuild.py
    read:
      - src/knowledge_hub/migrations/0016_admin_definers.sql
      - src/knowledge_hub/distribution/backup.py
      - tests/support/blobs.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (the withdrawal and purge bullet, the table of roles and grants)
      Design: section 3.1 of docs/plans/157/plan.md, with its exact names.
      1. Write 0029_object_deletions.sql: the table, its policies and grants, the two trigger functions and triggers, the five indexes.
      2. Write revisions/object_queue.py with DrainResult, drain and pending.
      3. jobs/daily.py purge_documents: replace its own blob and derived deletion by drain; keep the return shape.
      4. cli.py _daily: the pending suffix, importing pending with `from knowledge_hub.revisions import object_queue` and calling object_queue.pending. tests/unit/test_cli_rebuild.py: stub object_queue.pending there to return 0.
      5. indexer/process_revision.py: the case of _FINISH updating no row.
      6. tests/integration/test_object_queue.py: a failed delete keeps the entry and a second drain removes it; a key still referenced is not deleted; a prefix with a rendition is not deleted; deleting a document row directly (as kh group remove does) queues its files. Add 0029 to the migration lists of test_migrate_runner.py and test_migration_0017.py. In test_rls_policies.py add object_deletions to TABLES and to GRANTS as ALL for kh_indexer; in test_schema_tables.py add the table with its columns to EXPECTED.
      Stop with status=blocked if a test shows a revision or document delete running as a role that cannot run the trigger, or if test_document_blob_failures_are_counted cannot keep its result (1, 1).
    acceptance:
      - "Named tests cover the scenarios \"Withdrawn document purged by kh daily\", \"Failed delete is retried\" and \"Group removal leaves no files\""
      - "test_daily.py passes with its current expectations for purged counts and remaining objects"
      - "docs-changed: none"
  - id: p2-list-and-withdraw
    title: kh document list and withdraw
    depends_on: [p1-deletion-queue]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0030_admin_withdraw.sql
      - src/knowledge_hub/revisions/lifecycle.py
      - src/knowledge_hub/admin/document_cmd.py
      - src/knowledge_hub/admin/cli.py
      - src/knowledge_hub/cli.py
      - tests/integration/test_document_lifecycle.py
      - tests/unit/test_document_cmd.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0030_admin_withdraw.sql
      - src/knowledge_hub/revisions/lifecycle.py
      - src/knowledge_hub/admin/document_cmd.py
      - src/knowledge_hub/admin/cli.py
      - src/knowledge_hub/cli.py
      - tests/integration/test_document_lifecycle.py
      - tests/unit/test_document_cmd.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/admin/authority_cmd.py
      - src/knowledge_hub/migrations/0012_submit_definers.sql
      - src/knowledge_hub/zones.py
      - tests/integration/test_admin_authority.py
      - tests/unit/test_record_removal_cli.py
      - tests/support/seed.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (the withdrawal and purge bullet)
      Design: sections 3.2 and 3.4 of docs/plans/157/plan.md, with their exact names, options, texts and output keys.
      1. 0030_admin_withdraw.sql: the definer, REVOKE from PUBLIC, GRANT to kh_migrator.
      2. revisions/lifecycle.py: parse_ids, list_documents(conn, ...), preview(conn, operation, ids, lock), digest_of. Write the listing so that the indexer role can also run it (it reads documents, document_revisions, renditions and groups only).
      3. admin/document_cmd.py: register(sub) with the actions list and withdraw; add it to COMMAND_MODULES and "document" to admin_commands in cli.py.
      4. Tests: listing order, filters, paging, default state and that no body or excerpt appears; withdraw of a published document under a policy with on_source_delete keep, of a draft and of one with a pending revision; repeated withdrawal; stale digest after a new revision; unknown id refuses the whole call; dry run writes nothing; audit event; the feed's sync of the same source_ref is refused; the app and indexer roles cannot call the definer; a --by that is no administrator is refused; a sync of the same source that runs while a withdrawal holds the row lock waits and is then refused.
      5. Add 0030 to the two migration lists.
      Stop with status=blocked if kh_migrator cannot read a table the listing or preview needs.
    acceptance:
      - "Named tests cover the scenarios \"List published documents\", \"Withdrawn and draft only on request\", \"Preview changes nothing\", \"Withdraw under a keep policy\", \"Withdraw again\", \"Changed since the preview\" and \"Administrator withdrawal hides at once\""
      - "docs-changed: none"
  - id: p3-purge
    title: kh document purge
    depends_on: [p2-list-and-withdraw]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0031_admin_purge.sql
      - src/knowledge_hub/revisions/lifecycle.py
      - src/knowledge_hub/admin/document_cmd.py
      - tests/integration/test_document_purge.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/integration/test_schema_tables.py
    edit:
      - src/knowledge_hub/migrations/0031_admin_purge.sql
      - src/knowledge_hub/revisions/lifecycle.py
      - src/knowledge_hub/admin/document_cmd.py
      - tests/integration/test_document_purge.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/integration/test_schema_tables.py
    read:
      - src/knowledge_hub/revisions/object_queue.py
      - src/knowledge_hub/admin/records_cmd.py
      - src/knowledge_hub/migrations/0019_renditions.sql
      - src/knowledge_hub/migrations/0026_trust_zone.sql
      - tests/support/processed.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (the withdrawal and purge bullet)
      Design: section 3.3 of docs/plans/157/plan.md.
      1. 0031_admin_purge.sql: the column and the definer.
      2. lifecycle.py: the purge preview with its eligibility checks and warnings; purged_at in the listing.
      3. document_cmd.py: the action purge with --resume; after the commit call object_queue.drain with the indexer pool and blob store of build_deps, as records_cmd.py builds them.
      4. Tests: a document with two revisions and two renditions leaves no revision, rendition, chunk, queued or failed job, or object; a blob store that fails once gives objects_pending, the backup reference check distribution.backup._missing_reference stays clean, and --resume finishes; a published document is refused; a live conversion job is refused and an expired lease is not; the row stays and sync_document of the source_ref is still refused; kh daily removes it after the retention days (backdate withdrawn_at through the admin connection); the app and indexer roles cannot call the definer; a --by that is no administrator is refused; a worker that claims a job of a withdrawn document creates no rendition; the other documents and their files are untouched.
      5. Add 0031 to the two migration lists and purged_at to the documents row of EXPECTED in test_schema_tables.py.
      Stop with status=blocked if deleting the revisions is refused by a constraint or trigger.
    acceptance:
      - "Named tests cover the scenarios \"Purge a withdrawn document\", \"Purge refuses a published document\", \"Purge waits for a conversion\", \"Failed delete is retried\" and \"Source stays blocked until retention\""
      - "docs-changed: none"
  - id: p4-dataset-delete
    title: kh dataset delete
    depends_on: [p1-deletion-queue]
    complexity: M
    touches:
      - src/knowledge_hub/datasets/lifecycle.py
      - src/knowledge_hub/datasets/cli.py
      - src/knowledge_hub/datasets/ddl.py
      - tests/integration/test_dataset_delete.py
    edit:
      - src/knowledge_hub/datasets/lifecycle.py
      - src/knowledge_hub/datasets/cli.py
      - src/knowledge_hub/datasets/ddl.py
      - tests/integration/test_dataset_delete.py
    read:
      - src/knowledge_hub/migrations/0007_datasets.sql
      - src/knowledge_hub/datasets/rows.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/setup/postgres.py
      - tests/integration/test_dataset_ddl.py
      - tests/support/datasets.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (section on datasets)
      Design: section 3.6 of docs/plans/157/plan.md, with its order of steps, blockers, output keys and texts.
      1. datasets/lifecycle.py: preview and delete, sharing one function that gathers counts and blockers.
      2. datasets/ddl.py add_column: lock the ref target FOR KEY SHARE.
      3. datasets/cli.py: the subcommand delete, handled apart from _mutate because it prints JSON; same administrator check.
      4. Tests: delete a dataset with history, a sync, mirrored records with chunks and queued jobs, then assert every table, mirror, job and grant is gone, the dataset can be created again, the group can be removed (as test_setup_postgres.py removes a group) and another dataset is unchanged; refusal for a ref column, for saved queries and for a running refresh; --delete-saved-queries; stale digest after a row upsert; dry run writes nothing; --max-rows; local-only saved query names masked; audit event with actor admin:<email>; a --by that is no administrator is refused; an upsert_rows that holds the data table lock makes the delete answer try again.
      Stop with status=blocked if DROP TABLE without CASCADE is refused for an object this list does not name.
    acceptance:
      - "Named tests cover the scenarios \"Delete an unreferenced dataset\", \"Referenced dataset is refused\", \"Saved queries need an explicit choice\", \"Dataset changed since the preview\", \"Delete a dataset is a kh dataset command\", \"Non-admin\" (with kh dataset delete) and \"List as JSON\""
      - "docs-changed: none"
  - id: p5-panel-api
    title: Panel API for the document list, the three operations and the preview digest
    depends_on: [p3-purge, p4-dataset-delete]
    complexity: M
    touches:
      - src/knowledge_hub/panel/ops.py
      - src/knowledge_hub/panel/api_ops.py
      - src/knowledge_hub/panel/runner.py
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/api/admin_models.py
      - src/knowledge_hub/api/contract.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - web/src/shared/mocks/admin/previewableOps.json
      - web/src/shared/mocks/admin/operations.ts
      - tests/unit/test_panel_ops.py
      - tests/unit/test_panel_api_ops.py
      - tests/unit/test_panel_runner.py
      - tests/unit/test_admin_api_contract.py
      - tests/integration/test_panel_documents.py
      - web/src/admin/components/OpForm.tsx
    edit:
      - src/knowledge_hub/panel/ops.py
      - src/knowledge_hub/panel/api_ops.py
      - src/knowledge_hub/panel/runner.py
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/api/admin_models.py
      - src/knowledge_hub/api/contract.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - web/src/shared/mocks/admin/previewableOps.json
      - web/src/shared/mocks/admin/operations.ts
      - tests/unit/test_panel_ops.py
      - tests/unit/test_panel_api_ops.py
      - tests/unit/test_panel_runner.py
      - tests/unit/test_admin_api_contract.py
      - tests/integration/test_panel_documents.py
      - web/src/admin/components/OpForm.tsx
    read:
      - src/knowledge_hub/panel/masking.py
      - src/knowledge_hub/revisions/lifecycle.py
      - tests/integration/test_panel_reads.py
      - tests/integration/test_panel_datasets.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (section on the admin panel)
      Design: section 3.5 of docs/plans/157/plan.md, with its exact routes, fields, rules and texts.
      1. admin_models.py and contract.py: the models and the route.
      2. api_read.py: GET /api/documents with masking.
      3. ops.py: the rules "docs" and "delete_saved_queries", the three operations, the digest check in validate, --confirm in argv. api_ops.py: the body key. runner.py: the job field and MAX_LIFECYCLE_OUTPUT. OpForm.tsx: only add preview_digest: null to the request body, so that the types compile.
      4. .venv/bin/kh api openapi --which admin --out web/openapi-admin.json; npm --prefix web ci --ignore-scripts; npm --prefix web run gen:api. Commit no lockfile change.
      5. Mocks: add the three names to previewableOps.json (sorted), preview_digest to the job in operations.ts (64 times "a" for a finished dry run of the three operations, else null), a handler for GET /api/documents with two synthetic rows.
      6. Tests: argv and refusals per operation; a session is required; masking of a local-only row; a full preview then apply through the panel for withdraw, asserting the admin_op audit event; the output of a 40-document purge apply with 64-character group names is shorter than MAX_LIFECYCLE_OUTPUT and objects_pending stands before items.
      Stop with status=blocked if importing revisions.lifecycle from the panel breaks tests/unit/test_import_boundary.py.
    acceptance:
      - "Named tests cover the scenarios \"Document list in the panel\", \"Local-only rows are masked\", \"Apply needs the preview\", \"Not signed in\", \"Extra key\", \"Finished preview\" and \"Output cap\""
      - "npm --prefix web run verify exits 0; the worker runs it and pastes the result"
      - "docs-changed: none"
  - id: p6-web
    title: Documents page and dataset delete in the admin application
    depends_on: [p5-panel-api]
    complexity: M
    touches:
      - web/src/admin/components/OpForm.tsx
      - web/src/admin/components/OpForm.test.tsx
      - web/src/admin/pages/Documents.tsx
      - web/src/admin/pages/Documents.test.tsx
      - web/src/admin/pages/Datasets.tsx
      - web/src/admin/pages/Datasets.test.tsx
      - web/src/admin/nav.ts
      - web/src/admin/routes.tsx
      - web/src/shared/api/queries.ts
      - web/e2e/admin.spec.ts
      - src/knowledge_hub/panel/webui/__init__.py
      - tests/unit/test_panel_admin_build.py
    edit:
      - web/src/admin/components/OpForm.tsx
      - web/src/admin/components/OpForm.test.tsx
      - web/src/admin/pages/Documents.tsx
      - web/src/admin/pages/Documents.test.tsx
      - web/src/admin/pages/Datasets.tsx
      - web/src/admin/pages/Datasets.test.tsx
      - web/src/admin/nav.ts
      - web/src/admin/routes.tsx
      - web/src/shared/api/queries.ts
      - web/e2e/admin.spec.ts
      - src/knowledge_hub/panel/webui/__init__.py
      - tests/unit/test_panel_admin_build.py
    read:
      - web/src/admin/pages/Processing.tsx
      - web/src/shared/components/DataTable.tsx
      - web/src/shared/mocks/admin/operations.ts
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/runbook.md (the admin application section)
      Design: section 3.5 of docs/plans/157/plan.md.
      1. OpForm.tsx: keep the preview_digest of a successful preview job and send it with the apply (null otherwise); add the props alwaysConfirm (ask window.confirm also after a preview) and disabled (disables the preview and apply buttons); show output that parses as JSON indented by two spaces.
      2. Documents.tsx: a State select (published, draft, withdrawn), text filters Group and Source, a DataTable with a checkbox column labelled "Select <id>" (at most 40 selected), the columns title, id, group, state, source, source reference, and two forms: op documents.withdraw labelled "Withdraw" with the text "Hides the selected documents from search and reading. This cannot be undone here; to hide content reversibly, archive its group." and op documents.purge labelled "Purge" with "Permanently deletes the content of withdrawn documents. It cannot be undone. Older backups still hold it." Both use fixed={{docs: selected}}, alwaysConfirm with the same text as confirmText, and pass disabled while nothing is selected.
      3. Datasets.tsx: per dataset a checkbox "Also delete saved queries" and the form op dataset.delete labelled "Delete dataset", confirmText "Delete <name> with its rows, history and mirrored records? This cannot be undone.".
      4. nav.ts: {key: "documents", label: "Documents", to: "/documents"} before "datasets"; routes.tsx: the route; webui/__init__.py ADMIN_ROUTES: "/documents"; queries.ts: admin.documents(params).
      5. Tests: preview enables apply and sends the digest; a changed selection disables apply; declining the dialog sends nothing; the empty state "No documents."; add ["/documents", "Documents"] to ADMIN_PAGES in web/e2e/admin.spec.ts.
      Stop with status=blocked if DataTable cannot render a checkbox cell without a change to DataTable.tsx.
    acceptance:
      - "Named tests cover the scenarios \"Preview before a destructive action\" and \"Declined confirmation\""
      - "npm --prefix web run verify exits 0; the worker runs it and pastes the result"
      - "docs-changed: none"
  - id: p7-scenario
    title: End-to-end cleanup scenario on a synthetic installation
    depends_on: [p3-purge, p4-dataset-delete]
    complexity: M
    touches:
      - tests/integration/test_lifecycle_scenario.py
    edit:
      - tests/integration/test_lifecycle_scenario.py
    read:
      - tests/support/seed.py
      - tests/support/datasets.py
      - tests/support/processed.py
      - tests/integration/test_confidential_matrix.py
      - tests/integration/test_setup_postgres.py
      - tests/integration/test_distribution_restore.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (section on trust zones)
      Design: sections 3.2 to 3.6 of docs/plans/157/plan.md. Synthetic names only.
      1. Seed two groups that stay, a shared and a local-only evaluation group, documents in all four (one with two revisions and two renditions) and two datasets with mirrored records.
      2. Assert in order: the listing is complete, stable across two runs and holds no body text; preview and withdraw the evaluation documents; search and get_doc on the public and the local application no longer return them; purge them with one injected store failure and resume; delete one dataset; delete the evaluation documents' rows by backdating withdrawn_at through the admin connection and running purge_documents; remove the evaluation groups.
      3. Assert the retained groups' documents, citations, records and files are unchanged, every step left its audit event, and the MCP tool list holds no lifecycle tool.
      4. Assert distribution.backup._missing_reference finds nothing after each step.
      Stop with status=blocked if any assertion fails because of product code; report the file and line, do not change product code.
    acceptance:
      - "tests/integration/test_lifecycle_scenario.py passes"
      - "docs-changed: none"
  - id: p8-retirement
    title: Documentation, changelog and spec archive
    depends_on: [p6-web, p7-scenario]
    complexity: M
    touches:
      - docs/guides/runbook.md
      - docs/guides/governance.md
      - docs/guides/deployment.md
      - docs/reference/configuration.md
      - docs/architecture/design.md
      - docs/README.md
      - CHANGELOG.md
      - openspec/**
    edit:
      - docs/guides/runbook.md
      - docs/guides/governance.md
      - docs/guides/deployment.md
      - docs/reference/configuration.md
      - docs/architecture/design.md
      - docs/README.md
      - CHANGELOG.md
    read:
      - src/knowledge_hub/admin/document_cmd.py
      - src/knowledge_hub/datasets/lifecycle.py
    verify:
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/runbook.md, docs/architecture/design.md
      Design: section 3 of docs/plans/157/plan.md, reconciled with docs/plans/157/deviations.md.
      1. runbook.md: a section "Withdraw, purge and delete": listing, dry run and confirm, withdraw versus archive a group versus purge, the kept row until retention, --resume, dataset delete with its blockers, the panel limits (40 documents, 100000 rows), and that backups, old object versions of a versioned bucket and copies in chats and caches keep purged content. Update the "Daily job" row.
      2. governance.md: the lifecycle and the audit actions (add dataset_deleted). configuration.md: rows for kh document list, withdraw, purge and kh dataset delete. deployment.md "Where each command runs": they run in knowledge-hub or the panel.
      3. design.md: the withdrawal and purge bullet, the grants of kh.object_deletions, and replace the sentence saying a dataset is never renamed or dropped.
      4. CHANGELOG.md under "## [Unreleased]": "### Added" the commands and the panel page; "### Fixed" failed file deletes are retried and group removal deletes document files.
      5. docs/README.md: change a row only when its summary became untrue.
      6. Reconcile openspec/changes/content-lifecycle/ with the deviations file.
      7. git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs must exit 0, otherwise stop with status=blocked.
      8. tld ops spec archive --profile .tld/toolkit.yaml content-lifecycle; tld ops spec validate --profile .tld/toolkit.yaml must exit 0; grep -rn "TBD" openspec/specs must print nothing.
      9. tld ops docs-index check --profile .tld/toolkit.yaml until it exits 0; commit.
    acceptance:
      - "tld ops spec validate --profile .tld/toolkit.yaml exits 0 and openspec/changes/content-lifecycle does not exist"
      - "tld ops docs-index check --profile .tld/toolkit.yaml exits 0"
      - "grep -n \"kh document purge\" docs/guides/runbook.md docs/reference/configuration.md prints a line in each"
```
