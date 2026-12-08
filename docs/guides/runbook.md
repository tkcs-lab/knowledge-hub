# Knowledge hub runbook

For the operator. Names of variables and keys are in [configuration](../reference/configuration.md); the reasons behind the rules are in [design](../architecture/design.md). Commands run as the `kh` user inside the container (or from the installed wheel), with the `KH_*` environment of the service (see `deploy/compose.example.yaml`). Which container runs which command, and with which secrets, is in the [deployment guide](deployment.md), section "Where each command runs". Identity (sign-in, directory, keys) has its own [runbook](runbook-identity.md); authority, policies and the review page are in the [governance guide](governance.md). Secrets are files, never variables, and nothing in this document is a real secret or host.

Not run in the cloud, so yours to do and check by hand: the backup script's `pg_dump` (`deploy/backup-kh.sh`) and the cut-over below. Check both on the first deploy.

## Install

The install is in the [deployment guide](deployment.md), section "First deploy"; day-two work starts here.

## Sign-in, directory and keys

Sign-in with OAuth, the directory providers and hub keys for n8n are in [runbook-identity](runbook-identity.md).

## Admin panel

The admin panel is `kh panel serve`, a separate service of the same image (`knowledge-hub-panel` in `deploy/compose.example.yaml`). Administrators sign in with the company account and manage labels, groups, people and datasets, read the policies, watch the indexing pipeline and read the health of the stack, without a shell. It holds the setup Postgres admin credentials, the `kh_indexer` and migrator passwords, its own OIDC client secret and a session key; `kh serve` holds none of the admin credentials, so keep the panel on a private network or behind an access proxy. The reasons are in [design](../architecture/design.md#admin-panel).

**First start, in this order.**

1. At the OIDC provider create a client for the panel (Google: a Web application client; Keycloak: a confidential client with the standard flow) and add the redirect URI `https://<panel host>/auth/callback`.
2. Write two secret files: the client secret (`kh_panel_oidc_client_secret`) and a session key of at least 32 bytes (`head -c 48 /dev/urandom | base64 > kh_panel_session_key`). Secrets never go through chat or the repository.
3. Add your email, in lower case, under `admins:` in `kh.yaml`. Only that list decides who gets in, and it is read again on every request; the panel cannot edit it.
4. Start the `knowledge-hub-panel` service with the `KH_PANEL_*` variables of [configuration](../reference/configuration.md#admin-panel-kh-panel-serve-only). Every kh container (`knowledge-hub`, `-directory`, `-panel`, one-off commands) must run the same image tag: an older image refuses a `kh.yaml` that has `admins`.
5. Open the panel address, sign in, and check that a person who is not in `admins` sees `not an administrator`.

**The five tabs.**

| Tab | What it does |
|---|---|
| Groups | Per group: members, approvers, directory references and the amount of information (documents by authority, records, chunks, stale and outdated counts, last indexing time). Add, archive, unarchive and remove a group; add and remove members and approvers; add and remove people. |
| Labels | The labels with their document and record counts. Add, describe, archive, unarchive and remove a label. |
| Datasets | The datasets with title, groups, column count and estimated rows; per dataset its columns with flags. New dataset, Add column, Edit flags (one toggle per flag), Rename and Drop (asks to confirm). Changes run `kh dataset ...` as the signed-in administrator. |
| Pipeline | The job counts and failed jobs. Reindex documents, Retry a failed job or every dead job, reclaim jobs stuck in `running`, requeue missing embeddings, move an item. |
| Health | Checks for `config`, `database`, `migrations`, `hub`, `queue`, `embeddings` and `directory`, plus the button `setup plan`. |

The panel also serves read-only `/api/authority` and `/api/policies` (with `in_sync`, whether the database copy matches `kh.yaml`).

**How a change reaches the hub.** Every change has Preview (a dry run that shows the diff of `kh.yaml` and writes nothing) and Apply, which stays disabled until a Preview of the same values succeeded. The panel runs the same `kh label|group|person` commands as the command line, one at a time. After a successful Apply the file has changed; within `KH_CONFIG_WATCH_SECONDS` plus the debounce (about 20 seconds with the default 10) `kh serve` finishes its running jobs and exits with code 75, the container restarts it, and the Health `hub` check turns ok again. While it shows `the hub runs an older kh.yaml than the one on disk` the restart is still pending. A change made only to `admins`, to comments or to formatting restarts nothing. The directory sync service restarts itself the same way, but later: it polls the file once per sync interval and waits two polls, so one to two intervals (5 to 10 minutes at `--every 300`) after a valid change. The host directory of `./config` must be writable by the container user, because the panel writes a lock file and a temporary file next to `kh.yaml`.

**When `kh.yaml` is invalid.** The panel fails closed: nobody counts as an administrator while the file is invalid, so requests answer 401 and the sign-in ends with 403 `panel unavailable: kh.yaml is invalid`. `kh serve` keeps serving the config it loaded and does not restart. Fix the file by hand, or with `kh label|group|person` on the command line, then sign in again. Do not hand-edit `kh.yaml` while an operation runs: the command checks the file again before it writes and refuses with `admin: kh.yaml changed while the command ran; run it again` (the panel shows the text; run the operation again). Another change that runs at the same moment gives `Another change is running; try again in a minute`.

**A failed job.** The worker retries a failed job five times. A job that failed all five times is dead and shows in the Pipeline tab with its last error; fix the cause (Ollama, the S3 store, the database), then press Retry. Retry puts the job back with a fresh attempt count and keeps its last error. A job left in `running` for over an hour (the hub stopped mid-job) is put back with Reclaim; a job that waited long in the queue and is really still running can then run twice, which costs only repeated work.

**Reindex is asynchronous.** The panel's Reindex button runs `kh reindex`, which only queues one `index_document` job per published document; the hub's worker chunks and embeds them. The Pipeline tab shows the queue.

**Accepted risks.** A signed session cookie lives up to `KH_PANEL_SESSION_HOURS` (8 hours by default): removing an email from `admins` takes effect on the next request, but a stolen cookie is not revoked earlier for a person who stays in `admins`. Do not run the panel next to a tool that renders `kh.yaml` from its own registry (the compose repo's kh tab): it would drop `admins`, `authority` and `policies`.

## Routine tasks

| Task | Command and notes |
|---|---|
| Check the whole environment | `kh setup plan --config kh.yaml`. Exit 0 means no drift, including no `governance:` drift between `kh.yaml` and the database. Run it from a scheduler (for example daily) and alert on exit 1 or 2. |
| Re-index documents | `kh reindex` queues one `index_document` job per published document, `kh reindex --doc doc:<uuid>` one document. Idempotent. Use it after a change of `KH_EMBED_MODEL` or `KH_CHUNKER_VERSION`. |
| Look for missing chunks | `kh reindex --check`. Lists published documents without chunks of their published revision and queues nothing; exit 1 when it lists any. |
| Daily job | `kh daily`, once a day from a scheduler: deletes unused uploads (`uploads purged: N expired, M consumed`), recomputes `stale`, purges expired OAuth rows, deletes usage events past `KH_USAGE_RETENTION_DAYS` and dataset history past `KH_DATASET_HISTORY_DAYS`, deletes records that `delete_records` hid more than `KH_RECORD_PURGE_DAYS` ago (row, chunks and S3 body), and deletes withdrawn documents older than `KH_DOCUMENT_PURGE_DAYS` (rows, revisions and blobs; it prints `documents purged: N`). |
| Read the audit log | `kh audit list [--since YYYY-MM-DD] [--action A] [--target ID] [--limit N]` prints JSON lines, newest first. `--action policy_denied` finds refused writes; `--target doc:<uuid>` the history of one document. |
| Change the authority of one item | `kh authority set doc:<uuid> reference --by <admin email>` (also `rec:<uuid>`). Audited as `authority_changed`. |
| Bind a key to a policy | `kh key set-policy KEY_ID POLICY`; `kh key list` shows the policy. See the [governance guide](governance.md). |
| Undo a wrong removal | `kh records restore --audience <group> --source <source> [--prefix <source_ref start>] [--since <ISO time with zone>] --by <admin email>`. It prints `{"restored": N}`. Only records that `delete_records` hid and the purge has not claimed come back; the feed sending the `source_ref` again with `ingest_record` also restores one. A withdrawn document is not restored: it cannot be synced again. |
| Find records pending deletion | `search` with `include_outdated=true` shows them; `get_doc` shows the `note` `removed from source`. A record that stays in the purge because its S3 body cannot be deleted shows as `record blobs failed: M` in the `kh daily` line, and `ingest_record` of it answers that the record is being deleted until the store works again. |
| Queue missing embeddings | `kh requeue-embeddings` prints the number queued. It also re-queues a record whose job was left `running` by a worker that stopped mid-job. |
| Change the embedding model or chunker | Change `KH_EMBED_MODEL` or `KH_CHUNKER_VERSION`, restart, run `kh setup apply --only ollama`, `kh reindex`, then `kh requeue-embeddings`. |

### Datasets

A dataset is a typed table owned by the hub; a workflow fills it (see [feeds](feeds.md)). All commands need `--by <administrator email>` and run as the panel's Datasets tab does. Datasets cannot be renamed or deleted.

- **Create.** `kh dataset create sf_opportunities --title "Opportunities" --audiences sales --by admin@example.com`. Names are lower case letters, digits and `_`, starting with a letter. Each audience must be an active group.
- **Add a column.** `kh dataset add-column sf_opportunities amount --type number --filterable --source-name Amount --by ...`. Types: `text`, `number`, `date`, `bool`, `choice` (`--choices a,b`), `ref` (`--ref <dataset>`). Rename with `rename-column`; `drop-column ... --yes` deletes the column and its values.
- **Flags.** `kh dataset set-flags <dataset> <column> --filterable --no-embed --sensitive --indexed --label L --source-name S`. A `--no-<flag>` clears one. Changing `embed` or `sensitive` refreshes the mirrored search text of every row in the background. A `sensitive` column never reaches search text, the embedder or the title; `query`, `get_doc` and BI logins still return it.
- **Dataset settings.** `kh dataset set <dataset> --title-column name --max-outdated-percent 20 --audiences sales,mgmt --history`. `--no-history` drops the history table and needs `--yes`. Removing a group from `--audiences` deletes that group's search records for the dataset at once (the rows stay in the table).
- **Refresh.** After a flag change the indexer's `dataset_refresh` job rewrites the search records; watch it in the Pipeline tab.
- **Import a file.** `kh dataset import <dataset> file.csv --audience sales --by ... [--key-column key] [--updated-column source_updated_at] [--sync-id S --finish] [--force]`. The first row holds headers: the key column, the timestamp column (the file's modification time when absent) and column names or source names. Batches of 500 are sent as the administrator; a bad row prints `dataset: line <n>: <problem>` and exit 1, and earlier batches stay. `--finish` needs `--sync-id` (exit 2) and refuses an empty file. The last line is a JSON summary `{"inserted", "outdated", "rows", "updated"}`.
- **Group removal.** Row records count as records, so `kh setup apply --prune` and `kh group remove` cannot remove a group that still has dataset rows (`group <g>: still has N records`). They also refuse while the group still owns saved queries, dataset syncs, BI roles or rows in a dataset table (`group <g>: still used by 2 saved queries, 1 BI roles`).
- **History.** With `--history` on, `query(as_of=...)` reads old versions: a plain date means midnight UTC. `kh daily` purges versions older than `KH_DATASET_HISTORY_DAYS`.

### BI access

A BI tool (Metabase and the like) can read one group's rows with a read-only Postgres login. It is off by default: set `KH_BI_ENABLED=true` and `KH_SETUP_PG_ADMIN_DSN_FILE` (a superuser, or a role with CREATEROLE and ADMIN OPTION on `kh_bi`) for the process that runs the command, and allow the BI network in `pg_hba`.

- **Create.** `kh dataset bi-role create sales --by admin@example.com` prints `role kh_bi_<10 characters>` and `password <password>`. The password is shown once and never logged. The login sees only the `kh_data` rows of its group (`SET kh.audiences` or `SET ROLE` change nothing, since the group comes from the login), may only `SELECT`, has 5 connections and a 30 s statement timeout.
- **Rotate.** `kh dataset bi-role rotate kh_bi_<...> --by ...` sets a new password and ends the role's sessions.
- **Drop.** `kh dataset bi-role drop kh_bi_<...> --by ... --yes`.
- **List.** `kh dataset bi-role list [--json]`.
- **Leavers.** When a person who knew a BI password leaves, rotate that role. A group's logins stop working when the role is dropped.
- `kh setup plan` prints `i bi role <name> for <group>` per mapped role. A cluster role matching `kh_bi_<10 characters>` without a mapping prints `! bi role <name> has no mapping`, and `kh setup apply` then exits 2; drop that role or restore its mapping.
- Residuals are listed in [design](../architecture/design.md), "Datasets".

### Adding a group

Two ways. The command form: `kh person add LOGIN EMAIL` for each new person, then `kh group add NAME --members A,B --approvers A`. It edits `kh.yaml`, creates the group row and prints the diff first (`--dry-run` shows it without writing). The file-edit form:

1. Add the group (and any new people) to `kh.yaml`. Every member needs a `people` entry; approvers are a non-empty subset of members.
2. `kh setup plan`, then `kh setup apply`. It creates the group row; the other groups are untouched.
3. `kh serve` restarts itself within `KH_CONFIG_WATCH_SECONDS` plus the debounce (a second poll) when the restart policy allows it (`restart: unless-stopped` in the compose example); with `KH_CONFIG_WATCH_SECONDS=0` restart it by hand, because the config is read at start.
4. Add a policy for the group under `policies:` and bind the workflow's key to it ([governance guide](governance.md)); until then nothing can be written into the group.

Removing a group is refused while records exist; documents of the group are deleted with it (`kh group remove NAME --yes`).

### Archiving and unarchiving

Command form: `kh group archive NAME` or `kh label archive NAME` (and `kh group unarchive NAME`, `kh label unarchive NAME`). The file-edit form:

1. Set `archived: true` on the group, or add the label to `archived_labels`, in `kh.yaml`.
2. `kh setup plan`, then `kh setup apply`.
3. `kh serve` restarts itself within `KH_CONFIG_WATCH_SECONDS` plus the debounce when the restart policy allows it; with the watch off, restart it by hand.

Nothing is deleted: an archived group's documents and records are hidden and writes into it are refused (a policy of an archived group is refused when `kh.yaml` loads). To unarchive, remove the flag or the `archived_labels` entry, run `kh setup apply` and wait for the `kh serve` restart (or do it by hand when the watch is off). `kh setup apply --prune` never deletes an archived group or label. To delete one for good, remove it from `kh.yaml` and use `--prune` as before.

### Joiners and leavers

Static people and groups live in `kh.yaml`; with `directory.provider` set, group membership comes from Google or Keycloak as well. For a joiner or leaver, change the group in the directory: access follows within about six minutes (the next sync plus the 30 second view reload; `kh directory sync --once` forces it), and approvers on the review page follow with the same sync, with no restart. `kh person add LOGIN EMAIL`, `kh group member add GROUP LOGIN`, `kh group member remove GROUP LOGIN` and `kh person remove LOGIN --from-groups` still edit the static entries only; keep them for break-glass people and groups that have no directory reference, and expect `kh serve` to restart itself after such an edit (by hand when the watch is off). A person who was a static member stays one until the entry is removed. See [runbook-identity](runbook-identity.md) for the directory.

### When a person reads nothing

First check that the email of their sign-in equals their `people` email in `kh.yaml` or their address in the directory (compared in lower case), then run `kh directory plan` and look for a `skip` line naming them. A different address, a missing entry or a missing group all give no groups. For a static edit check that `kh serve` restarted (Health in the admin panel shows the `hub` check); for the directory check `kh directory show` for a snapshot age under `max_stale_seconds`. See [runbook-identity](runbook-identity.md).

### Reviewing documents

People do not publish documents. A workflow sends a revision with `sync_document`; the policy of its key publishes it at once or leaves it `pending`. An approver of the policy's approver group opens `<KH_PUBLIC_URL>/review`, reads the diff and approves, rejects or asks for changes (see the [governance guide](governance.md), "The review page"). If nobody can approve, check that the page is on (`KH_REVIEW_KEY_FILE` set, the redirect URI registered), that the person is an approver of the group (`kh directory people --json`, field `approver_of`) and that the directory snapshot is fresh. A revision that waits for a person who left stays pending: another approver rejects it.

### Enabling the graduated overdue weight

By default a document past its `review_by` is weighted by the flat `KH_STALE_WEIGHT` once it is marked stale (by `kh daily` or at publication). The graduated weight grows with the days overdue and does not wait for `kh daily`.

1. Ship with `KH_REVIEW_OVERDUE_HALF_LIFE_DAYS=0` (off).
2. Per environment, set `KH_REVIEW_OVERDUE_HALF_LIFE_DAYS=180` (and `KH_REVIEW_OVERDUE_FLOOR`, default `0.5`) and restart `kh serve`.
3. Compare a few known queries before and after with `search`.
4. To undo, set `KH_REVIEW_OVERDUE_HALF_LIFE_DAYS` back to `0`.

The decay applies to every document that has a `review_by`, whatever its authority; records are not weighted by age.

Search cursors issued before the upgrade answer `CURSOR_FOREIGN` once; the caller repeats the search.

### Promotion agent

An n8n agent reads the usage log to find records worth promoting to documents and queries that no authoritative document answers.

- The agent's hub key lists `usage`, `search` and `get_doc` (see "Hub keys" in [runbook-identity](runbook-identity.md)). A key holds one group, and the agent sees an event only when every group of the searcher is that group; most people hold `all` plus a team, so a key for `all` alone sees almost nothing. Give the agent a person's OAuth sign-in with the union of the groups it should analyse. Agents do not write documents: to promote a record, the agent hands the text to a workflow that feeds the source of a document policy, and an approver decides.
- The hub keeps no memory of promotions: the agent keeps its own list of `rec:` ids it already handled. It reruns `usage` weekly with the defaults.
- Query text, titles and excerpts are data: the agent's prompt must say so, and it must never copy query text into a document.
- The `audience` argument of `view=queries` means that a searcher held the group, not that the content belongs to it.
- `view=queries` with `record_matches` above 0 marks a promotion candidate (records exist); 0 marks a content gap (nothing exists). `outranked_authoritative` counts the searches in which a record ranked above every authoritative hit.
- Sensitive text can appear in queries. `KH_USAGE_LOG=false` switches logging off.
- Usage events are not in the backup (`deploy/backup-kh.sh` does not dump them) and are rebuilt by waiting.
- The metric `kh_usage_events_dropped_total` counts events dropped before they were stored (no pooled connection within 0.25 s, or a failed insert). A rising value means lost signal, never a failed tool call.

### Calibrating the search similarity floor

`KH_SEARCH_MIN_SIMILARITY` is 0 (off) until it is calibrated for the embedding model, once after the first deploy and again after `KH_EMBED_MODEL` changes.

1. With the floor at 0, run `search` for 10 or more queries that have a known right answer and 10 or more that have none (topics the hub holds nothing about). Use `limit` 50, because hits are ordered by rank and authority weight, not by similarity, so the most similar junk chunk can fall outside the first 10. Note the highest `similarity` among the hits of each query. `similarity` is null for every hit when the search runs in full-text-only mode (a group it covers may not be embedded, see `KH_EMBED_HTTP_ALLOWED_AUDIENCES`), so calibrate with a caller whose groups may all be embedded.
2. Take the lowest of the known-good values and the highest of the no-answer values. If the first is above the second, set the floor between them, nearer the no-answer value; otherwise the model does not separate them and the floor stays 0.
3. Set `KH_SEARCH_MIN_SIMILARITY` in the `knowledge-hub` service environment and restart `kh serve` (a change of the environment is not a change of `kh.yaml`, so it does not restart by itself). Run the no-answer queries again: they return no hits (a hit that still appears matches the query's words by full text; one whose `similarity` is below the floor and that has no word match would be a bug). If a no-answer query still returns a vector-only hit, raise the floor above that hit's `similarity` and repeat; if a good query loses its answer, set the floor back to 0.

### Document processing

The guide is [document processing](document-processing.md); setup is in the [deployment guide](deployment.md), "The converter". Commands run in the `knowledge-hub` container.

| Task | Command and notes |
|---|---|
| See renditions | `kh renditions list [--doc doc:<uuid>] [--state S] [--limit 100]` and `kh renditions show RENDITION` print JSON lines: state, `quality` (reasons and metrics), `diagnostics`, converter versions and artifact keys, never content. States: `queued`, `running`, `passed`, `degraded`, `failed`, `superseded`. |
| Convert again | `kh reprocess --doc doc:<uuid>`, `--content-type T` or `--all`, with `--dry-run` (prints `would queue N`) and `--limit N` (default 1000). It queues a conversion for each document whose published (or newest pending) original has no rendition with the current configuration, and prints `queued N`. It needs `KH_CONVERTER_URL`. |
| Retry failures | `kh reprocess --all --retry-failed` deletes the failed renditions of the selection (current configuration only) and queues them again. |
| Stop a bulk run | `kh reprocess --cancel-queued` deletes every queued `process_revision` job (not only a selection) and prints `cancelled N`. |

**`rendition_held`.** The audit log (`kh audit list --action rendition_held`) shows a rendition that was `degraded`, or a revision left for an approver because its policy changed (`reason: policy_changed`). Open `kh renditions show` for the reasons (`pages_without_text`, `little_text`, `table_errors`, `partial`). Nothing is published. Either an approver accepts the degraded text on the review page (see the [governance guide](governance.md)), or the source is fixed and fed again, or `KH_PROCESSING_*` is changed and `kh reprocess --doc` run.

**`rendition_failed`.** The reason is a code: `password_protected`, `corrupt`, `unsupported`, `too_many_pages`, `timeout_total`, `no_pages`, `empty_text` or `converter_error`. A password, corrupt or empty file needs a new original from the source. `too_many_pages` and `timeout_total` are limits (`KH_PROCESSING_MAX_PAGES`, `KH_PROCESSING_DOCUMENT_TIMEOUT`, `KH_CONVERTER_TIMEOUT_SECONDS`); raise them only after the benchmark says the host can bear it, then `kh reprocess --retry-failed`. A converter that is down is not a failure at first: the job retries with its lease, and only its fifth failed attempt marks the rendition `failed` with `converter_error` (the job then shows as a dead job in the Pipeline tab); once the converter is back, run `kh reprocess --doc doc:<uuid> --retry-failed`. A revision whose rendition failed stays `pending`; an earlier published revision is unaffected.

**Upgrade of the converter.** In this order: build the new image and deploy `kh-convert`; run `kh reprocess --all --dry-run`; run `kh reprocess --all --limit 200` and repeat until it prints `queued 0`; check `kh renditions list --state failed` and `--state degraded`. A passed result activates itself with no approval. Watch `kh_renditions_total` and `kh_conversion_seconds_*`.

**A stuck conversion.** A job holds a lease and a heartbeat extends it; when the hub stops mid-conversion another claim takes the job after `KH_PROCESSING_LEASE_SECONDS`. No admin action is needed; Reclaim in the panel is for older rows only.

## Failures and alerts

There is no alert table. Look in three places:

- The Pipeline tab (or `kh_indexer`: `SELECT kind, attempts, last_error FROM kh.index_jobs WHERE state = 'failed'`) shows jobs that failed five times. An `index_document` job that is dead leaves a published document without chunks: fix the cause (usually Ollama or the S3 store, or a blob that no longer matches its SHA-256, which the job refuses to read) and press Retry, or run `kh reindex --doc doc:<uuid>`. `kh reindex --check` lists such documents.
- `kh audit list --action policy_denied` shows refused writes with the reason in `detail`: a key without a policy, a source or content type the policy does not list, an authority above the maximum. A workflow whose key has no policy fails every write until `kh key set-policy` is run.
- The Health tab shows the queue, embeddings and directory checks.

A revision that fails `read_verified` (its stored bytes differ from the SHA-256 in the database) is never served: `get_doc` answers an internal error and the indexing job fails. Restore the blob from the bucket mirror, or send the document again from its source.

### Moving an item between groups

An administrator (an email in `admins` of `kh.yaml`) moves an item; Claude cannot. Run `kh move rec:<uuid> --from mgmt --to all --by admin@example.com --config kh.yaml` (or `doc:<uuid>`) in the hub container, or use the "Move an item" card on the panel's Pipeline tab (it runs the same command as the signed-in administrator). You need not hold either group. The command prints one JSON line. Exit codes: 0 moved; 1 refused (`move: <text>`, including `move: <email> is not an administrator`); 2 bad arguments or config. A record or a document moves at once and keeps its id; a document keeps its revisions and blobs and is indexed again for the new group. A move is audited as `moved`.

Refusals and what to do:

- `a record with this source and source_ref was moved out of this audience`: a workflow's `ingest_record` re-sent a record that was moved; do not re-send it, or move the record back (that clears the tombstone).
- `another item names this one as its replacement or successor; clear that first`: clear the `replaced_by` of the record, or the supersede links of the document, then run `kh move` again.
- `the target group already has an item with this source and source_ref, path or id`: rename or remove the item in the target group first.
- `the document was withdrawn and cannot be moved`.

A move is not a purge: past usage queries and backups keep the old copy.

## Backup and restore

**What the backup holds.** `deploy/backup-kh.sh` writes `kh-t2t3-<date>.dump` (custom format, INSERT statements) of `kh.records`, the dataset catalog and saved queries (`kh.datasets`, `kh.columns`, `kh.saved_queries`, `kh.dataset_syncs`, `kh.bi_roles`) and every table of schema `kh_data` (rows and history), and mirrors the blob bucket into `<BACKUP_DIR>/blobs/`; back both up off the box (restic). Groups, labels, authority categories and policies come from `kh.yaml` (`kh setup apply`), the directory snapshot from the next sync.

**It does not hold documents.** `kh.documents`, `kh.document_revisions` and `kh.audit_events` are not in the dump, and chunks are not either. The bucket mirror holds the revision blobs, but without the document rows nothing points at them. After a restore the documents come back by being fed again: the n8n workflow of each source calls `sync_document`, and every document returns as a new revision 1, published or pending again under its policy. **What is lost** is the revision history, who approved what, the withdrawn state and the audit log. If you need them, dump `kh.documents`, `kh.document_revisions` and `kh.audit_events` as well (add them as `-t` arguments to the `pg_dump` call of your copy of the script, keeping the bucket mirror) and restore them before `kh setup apply`; this repository does not test that, so rehearse it on staging. Otherwise accept re-feeding.

**Not in the backup and not rebuildable.** `kh.api_keys`: every hub key is lost; create the keys again with `kh key create --policy ...` and switch every n8n credential. `kh.oauth_*`: every Claude connector signs in again. `kh.record_moves`: do not re-send a record that was moved, because a re-sent record is accepted again. `kh.usage_events`: lost.

1. Start with an empty database: run `kh setup apply --only postgres --config kh.yaml` when `directory.provider` is set (a plain apply ends with `! directory: snapshot missing` and exit 2), which creates the roles (`kh_review` included), the database, the schema and the groups; otherwise `kh setup apply --config kh.yaml` (or create the roles and run `kh migrate`), which also applies the labels, authority categories and policies.
2. As the Postgres superuser restore the records and datasets: `pg_restore --no-owner -d kh kh-t2t3-<date>.dump` (INSERT format, so RLS does not block it). It brings back the row records of datasets together with their rows, so search finds them again after step 5 without a refresh. A BI login's role itself is not in the dump, but its mapping is: after a restore into a new cluster run `kh dataset bi-role list`, `kh dataset bi-role drop <role> --yes` for each stale mapping (it works when the role no longer exists) and create the logins again with `kh dataset bi-role create`. Because `--no-owner` makes the superuser own the restored data tables, hand them back to the migrator, or later `kh dataset` DDL fails with "must be owner": `psql -d kh -c "DO \$\$ DECLARE t text; BEGIN FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'kh_data' LOOP EXECUTE format('ALTER TABLE kh_data.%I OWNER TO kh_migrator', t); END LOOP; END \$\$"`.
3. Copy the blobs back: `aws s3 sync "<BACKUP_DIR>/blobs/" s3://<bucket> --endpoint-url <endpoint>`.
4. If `directory.provider` is set run `kh directory sync --once`, then `kh setup apply --config kh.yaml`.
5. Run `kh requeue-embeddings`: chunks are not in the dump, so this is required after every restore.
6. Create the hub keys again, bind them to policies, and let the n8n workflows run: documents return through `sync_document`.
7. Run `kh reindex --check` and expect exit 0 once the documents are back, then `search` for a restored record.

Garage keeps one version of each object, so the mirror is only as old as the last run; history comes from restic.

## Cut-over to the unified model

The release that replaces Git, Forgejo and the tiers with authority categories, policies and revisions is a **reset, not a migration**. The pilot data goes; datasets stay. Plan it as a short outage of knowledge writes: there is a window with no documents, never one with unreviewed ones. Rehearse it on a restored copy of production first.

**What migration 0017 deletes.** Every document the Git path stored (with its chunks), every record that is not a dataset row (with its chunks), all move tombstones, queued `git_push` jobs and jobs naming a deleted row, and the `replaced_by` pointers to deleted ids. It writes one `retired` audit event with the counts. **What stays:** datasets, their rows and mirror records, the usage log, hub keys, groups and labels. Then it drops the Git columns, the tier columns, `kh.repo_state` and `kh.index_alerts`.

**If the database holds pilot data, back it up first** (`deploy/backup-kh.sh`, plus the Postgres and bucket backups you already have); the dump holds the old records but not the old documents, so copy the Markdown files out of the Git repositories yourself. Whatever you want to keep is re-fed afterwards by n8n.

Order on the production host:

1. Copy the documents you still need out of Git and run the backup.
2. Create the `kh_review` password file (`KH_DB_REVIEW_PASSWORD_FILE`) and, for the review page, the key file (`KH_REVIEW_KEY_FILE`). Add the `authority:` section and the `policies:` to `kh.yaml`; remove `tech_org`, `tech_repos`, `bot_login`, `indexer_login`, `forgejo_web_url`, `groups.<g>.repo` and `groups.<g>.slack_channel`, which the new image refuses (`org` and `hub_url` are still accepted and unused). Deploy the new image. Remove the settings that no longer exist from the compose files: `KH_FORGEJO_URL`, `KH_FORGEJO_BOT_TOKEN_FILE`, `KH_FORGEJO_INDEXER_TOKEN_FILE`, `KH_FORGEJO_ORG`, `KH_FORGEJO_NOTES_TOKEN_FILE`, `KH_WEBHOOK_HMAC_FILE`, `KH_TECH_POLL_MINUTES`, `KH_SETUP_FORGEJO_ADMIN_TOKEN_FILE`, `KH_SETUP_SLACK_WEBHOOKS_FILE`, `KH_TIER_WEIGHTS`, `KH_PROPOSE_MAX_BYTES` and `KH_PROPOSE_MAX_OPEN`; the hub ignores them, but their secrets should go. The removed `kh.yaml` keys are `bot_login`, `indexer_login`, `forgejo_web_url`, `tech_org`, `tech_repos`, and `repo` and `slack_channel` of every group.
3. Run `kh setup apply --config kh.yaml` (not `kh migrate` alone: migration 0012 grants to `kh_review`, which the postgres step creates first). It applies migrations 0009 to 0017 and writes the categories, policies and approvers.
4. `kh key set-policy` for each hub key that n8n uses. Until then its writes are refused.
5. Update the n8n workflows and skills to the new contract ([feeds](feeds.md)): `min_authority` and `authority`, `sync_document` and `withdraw_documents` for documents, one workflow per former Git repository. Let n8n feed again, then `kh reindex --check`.
6. If you use the review page, register `<KH_PUBLIC_URL>/review/callback` at the identity provider and check one approval end to end.
7. Verify, then stop Forgejo and remove its tokens, its webhook secret (`KH_WEBHOOK_HMAC_FILE`) and the `KH_FORGEJO_*` and `KH_SETUP_FORGEJO_ADMIN_TOKEN_FILE` entries from the compose files. Forgejo itself was never changed by the release.

Rollback is the backup of step 1 and the old image.

## Rotating secrets

**Review key.** Replace the content of the `KH_REVIEW_KEY_FILE` file and restart `kh serve`. Every approver signs in again, and open forms stop working.

**`kh_review` password.** Change the `KH_DB_REVIEW_PASSWORD_FILE` file, run `kh setup apply --only postgres` (passwords are always re-set), then restart `kh serve`.

**Cursor key.** Rotating `KH_CURSOR_KEY_FILE` also resets the distinct-people counts of the usage log, because the searcher hash is derived from it.

**Metrics token.** Replace the content of the `KH_METRICS_TOKEN_FILE` file; it is re-read per request, no restart.

**Database passwords.** Change the file, run `kh setup apply --only postgres` (passwords are always re-set), then restart.

**Hub keys and sign-in.** See "Hub keys" and "Sign-in and OAuth" in [runbook-identity](runbook-identity.md): a key is rotated by creating a new one (with the same `--policy`) and revoking the old; the OIDC client secret and the directory credentials are files.

## Releasing

Releases follow the `/tld:release` skill. The version lives only in `src/knowledge_hub/__init__.py`.

1. Run `/tld:release`. It moves the `## [Unreleased]` changelog entries under a `## [X.Y.Z] - <date>` heading, bumps `__version__` and opens a `chore/release-<X-Y-Z>` pull request. Review and merge it.
2. The skill dispatches `.github/workflows/release.yml` on `main` with `dry_run` true first, once the `ci` workflow has finished on the merge commit. A dry run checks the changelog heading, that `lint`, `test (3.12)`, `test (3.13)` and `image` are green, builds the arm64 image, the amd64 image (under QEMU) and the wheel and smoke-tests each. It pushes nothing; look under Artifacts for the item `wheel`.
3. When the dry run is green, the skill dispatches the workflow again with `dry_run` false. The `build` job pushes one image index for linux/arm64 and linux/amd64 to GHCR by digest only, and fails unless the index holds both platforms.
4. The `publish` job waits for your approval of the `release` environment in GitHub (Actions, the run, "Review deployments"). After you approve, it tags the digest `X.Y.Z`, creates the annotated tag `vX.Y.Z` and a GitHub release whose notes are the changelog section. The release carries the wheel `knowledge_hub-X.Y.Z-py3-none-any.whl`, `SHA256SUMS` and `deploy/kh.example.yaml`.
5. The image is `ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z`. There is no `latest` tag. Check the digest with `docker buildx imagetools inspect ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z`. The tag is one index for both platforms; Docker pulls the one that matches the host.
6. To roll out, follow [deployment guide](deployment.md), section "Upgrade".

Changes to `.github/workflows/release.yml` (the wheel, the amd64 image) are a protected path: each reaches `main` as a protected-change pull request, reviewed and merged by a person.

## Accepted risks

- **Two groups, the wider one.** A caller holding two groups can `mark_record_outdated` records of either; `ingest_record` and `sync_document` are for hub keys only and moves are administrator commands. See [design](../architecture/design.md), "Accepted residuals".
- **A compromised `kh serve`.** It holds the passwords of `kh_app`, `kh_indexer` and `kh_review` and the S3 keys, so it could publish revisions. The `kh_review` role guards against defects in the MCP path, not against a stolen process.
- **Review cookie.** It cannot be revoked inside its lifetime (at most `KH_REVIEW_SESSION_MINUTES`); removing an approver takes effect at the next request.
- **Stale proposals.** A revision whose base is no longer the published one is refused at approval (`Proposal changed`); it is not marked stale until another revision of the document is published, so an old pending revision can sit in the list. Reject it.
- **Hidden is not secret.** A withdrawn document's blobs stay in S3 until the purge, and in backups after it.
- **Scan timing.** Exact vector scans take time in proportion to the number of hidden rows.
- **Per-process limits.** The rate limiter is not shared between processes.
- **Backups omit documents, hub keys, OAuth state and move tombstones.** See "Backup and restore".
