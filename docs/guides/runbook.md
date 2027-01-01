# Knowledge hub runbook

For the operator. Names of variables and keys are in [configuration](../reference/configuration.md); the reasons behind the rules are in [design](../architecture/design.md). Commands run as the `kh` user inside the container of the service that holds what they need, with the `KH_*` environment `khctl` rendered for it (see the [deployment guide](deployment.md)); host work uses `khctl`. Which container runs which command, and with which secrets, is in the [deployment guide](deployment.md), section "Where each command runs". Identity (sign-in, directory, keys) has its own [runbook](runbook-identity.md); authority, policies and reviewing in the application are in the [governance guide](governance.md). Secrets are files, never variables, and nothing in this document is a real secret or host.

Not run in the cloud, so yours to do and check by hand: sign-in, the reverse proxy, a restore on your own host and the cut-over below. Check them on the first deploy.

## Install

The install is in the [deployment guide](deployment.md), sections "Bootstrap" and "First setup"; day-two work starts here. The host command is `khctl` (`sudo /opt/knowledge-hub/khctl help`): `up`, `down`, `restart`, `status`, `logs`, `config check`, `backup`, `restore`, `upgrade`, `rollback`, `reset`.

## Sign-in, directory and keys

Sign-in with OAuth, the directory providers and hub keys for n8n are in [runbook-identity](runbook-identity.md).

## Admin panel

The admin panel is `kh panel serve`, a separate service of the same image (`knowledge-hub-panel`, on with `panel.enabled` in `deployment.yaml`). Administrators sign in with the company account and use the admin application it serves: they manage labels, groups, people and datasets, read the policies, renditions, hub keys, audit log and usage counts, watch the indexing pipeline and read the health of the stack, without a shell. It holds the `kh_indexer` and migrator passwords (never the PostgreSQL superuser password), its own OIDC client secret and a session key; `kh serve` holds none of the admin credentials, so keep the panel on a private network or behind an access proxy. The reasons are in [design](../architecture/design.md#admin-panel).

**Its own host name.** The panel serves the admin build of the web application on `panel.public_url`. Publish that name separately from the hub's and reachable only from your VPN or an allowlist: the hub renders a link to it (`KH_ADMIN_URL`, from `panel.public_url`) but never holds anything an administrator session can be minted with, and the panel answers only a request whose `Host` is its own. Its sign-in client (`KH_PANEL_OIDC_*`), its key (`kh_panel_session_key`) and its `admins` rule are independent of the hub's browser sign-in.

**Branding.** The look of both applications (name, colours, theme, logo, icon, favicon, font, welcome text and the library facets) comes from the `ui` section of `kh.yaml`; the logo, icon, favicon and font files are plain files in the branding directory (`KH_BRANDING_DIR`, default `branding/` next to `kh.yaml`, so `config/branding/` in the product, which the hub and the panel both read; `khctl` does not create it). A change to `ui` restarts `kh serve` like any `kh.yaml` edit (exit 75); replacing a branding file needs no restart, only the ETag check. All kh containers must run one image tag, because an older image refuses the `ui` key. The identity provider's own sign-in page is branded at the provider, not here.

**First start, in this order.**

1. At the OIDC provider create a client for the panel (Google: a Web application client; Keycloak: a confidential client with the standard flow) and add the redirect URI `https://<panel host>/auth/callback`.
2. Write two secret files: the client secret (`kh_panel_oidc_client_secret`) and a session key of at least 32 bytes (`head -c 48 /dev/urandom | base64 > kh_panel_session_key`). Secrets never go through chat or the repository.
3. Add your email, in lower case, under `admins:` in `kh.yaml`. Only that list decides who gets in, and it is read again on every request; the panel cannot edit it.
4. Start the `knowledge-hub-panel` service with the `KH_PANEL_*` variables of [configuration](../reference/configuration.md#admin-panel-kh-panel-serve-only). Every kh container (`knowledge-hub`, `-directory`, `-panel`, one-off commands) must run the same image tag: an older image refuses a `kh.yaml` that has `admins`.
5. Open the panel address, sign in, and check that a person who is not in `admins` sees `not an administrator`.

**The pages.** The admin application has Overview (with the health checks), Groups, People, Labels, Datasets, Authority, Documents (the list, with Withdraw and Purge for up to 40 selected documents), Processing, Pipeline, Hub keys, Audit and Usage. The first release's five tabs, which are still there:

| Tab | What it does |
|---|---|
| Groups | Per group: members, approvers, directory references and the amount of information (documents by authority, records, chunks, stale and outdated counts, last indexing time). Add, archive, unarchive and remove a group; add and remove members and approvers; add and remove people. |
| Labels | The labels with their document and record counts. Add, describe, archive, unarchive and remove a label. |
| Datasets | The datasets with title, groups, column count and estimated rows; per dataset its columns with flags. New dataset, Add column, Edit flags (one toggle per flag), Rename and Drop (asks to confirm). Changes run `kh dataset ...` as the signed-in administrator. |
| Pipeline | The job counts and failed jobs. Reindex documents, Retry a failed job or every dead job, reclaim jobs stuck in `running`, requeue missing embeddings, move an item. |
| Health | Checks for `config`, `database`, `migrations`, `hub`, `mcp`, `queue`, `embeddings` and `directory` (`mcp` calls the hub's `/readyz`: `fail` with `not ready: database` when the hub cannot reach Postgres, or `readyz answered <status>`), plus the button `setup plan`. |

The panel also serves read-only `/api/authority` and `/api/policies` (with `in_sync`, whether the database copy matches `kh.yaml`), `/api/renditions`, `/api/keys` (no secret hash; keys are created and revoked with `kh key`, the page revokes), `/api/audit` and `/api/usage` (counts only, no query text). Every operation the panel runs writes one `admin_op` audit event with the argument names, never the values. The Hub keys page needs `KH_DB_MIGRATOR_PASSWORD_FILE` in the panel, which it has in the product.

**How a change reaches the hub.** A change to `kh.yaml` has Preview (a dry run that shows the diff and writes nothing) and Apply, which stays disabled until a Preview of the same values succeeded. An operation without a real preview (every dataset operation, Retry, Reclaim and Queue embeddings, which asked nothing before) has no Preview button: its button asks for confirmation and applies at once. The panel reports which operations can be previewed. The panel runs the same `kh label|group|person` commands as the command line, one at a time. After a successful Apply the file has changed; within `KH_CONFIG_WATCH_SECONDS` plus the debounce (about 20 seconds with the default 10) `kh serve` finishes its running jobs and exits with code 75, the container restarts it, and the Health `hub` check turns ok again. While it shows `the hub runs an older kh.yaml than the one on disk` the restart is still pending. A change made only to `admins`, to comments or to formatting restarts nothing. The directory sync service restarts itself the same way, but later: it polls the file once per sync interval and waits two polls, so one to two intervals (5 to 10 minutes at `--every 300`) after a valid change. The host directory of `./config` must be writable by the container user, because the panel writes a lock file and a temporary file next to `kh.yaml`.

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
| Daily job | `kh daily`, once a day from a scheduler: deletes unused uploads (`uploads purged: N expired, M consumed`), recomputes `stale`, purges expired OAuth rows, deletes usage events past `KH_USAGE_RETENTION_DAYS` and dataset history past `KH_DATASET_HISTORY_DAYS`, deletes records that `delete_records` hid more than `KH_RECORD_PURGE_DAYS` ago (row, chunks and S3 body), deletes withdrawn documents older than `KH_DOCUMENT_PURGE_DAYS` (rows, revisions; it prints `documents purged: N`), and then deletes the files that deleted documents and revisions left queued, retrying earlier failures (it ends the line with `; document blobs failed: M` when M deletes failed and `; objects pending deletion: N` while any are queued). See "Withdraw, purge and delete". |
| Read the audit log | `kh audit list [--since YYYY-MM-DD] [--action A] [--target ID] [--limit N]` prints JSON lines, newest first. `--action policy_denied` finds refused writes; `--target doc:<uuid>` the history of one document. |
| Change the authority of one item | `kh authority set doc:<uuid> reference --by <admin email>` (also `rec:<uuid>`). Audited as `authority_changed`. |
| Bind a key to a policy | `kh key set-policy KEY_ID POLICY`; `kh key list` shows the policy. See the [governance guide](governance.md). |
| Undo a wrong removal | `kh records restore --audience <group> --source <source> [--prefix <source_ref start>] [--since <ISO time with zone>] --by <admin email>`. It prints `{"restored": N}`. Only records that `delete_records` hid and the purge has not claimed come back; the feed sending the `source_ref` again with `ingest_record` also restores one. A withdrawn document is not restored: it cannot be synced again. |
| Find records pending deletion | `search` with `include_outdated=true` shows them; `get_doc` shows the `note` `removed from source`. A record that stays in the purge because its S3 body cannot be deleted shows as `record blobs failed: M` in the `kh daily` line, and `ingest_record` of it answers that the record is being deleted until the store works again. |
| Queue missing embeddings | `kh requeue-embeddings` prints the number queued. It also re-queues a record whose job was left `running` by a worker that stopped mid-job. |
| Change the embedding model or chunker | Change `KH_EMBED_MODEL` or `KH_CHUNKER_VERSION`, restart, run `kh setup apply --only ollama`, `kh reindex`, then `kh requeue-embeddings`. |

### Datasets

A dataset is a typed table owned by the hub; a workflow fills it (see [feeds](feeds.md)). All commands need `--by <administrator email>` and run as the panel's Datasets tab does. Datasets cannot be renamed or deleted.

- **Create.** `kh dataset create sf_opportunities --title "Opportunities" --audiences sales --by admin@example.com`. Names are lower case letters, digits and single `_`, start with a letter, do not end with `_` and have at most 40 characters. Each audience must be an active group. The panel's form states these rules, counts the description (200 characters) and offers the active groups as audiences.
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
- **Local-only groups.** The login of a local-only group reads nothing (`kh.bi_group()` is NULL for it).
- **Leavers.** When a person who knew a BI password leaves, rotate that role. A group's logins stop working when the role is dropped.
- `kh setup plan` prints `i bi role <name> for <group>` per mapped role. A cluster role matching `kh_bi_<10 characters>` without a mapping prints `! bi role <name> has no mapping`, and `kh setup apply` then exits 2; drop that role or restore its mapping.
- Residuals are listed in [design](../architecture/design.md), "Datasets".

### Adding a group

Two ways. The command form: `kh person add LOGIN EMAIL` for each new person, then `kh group add NAME --members A,B --approvers A`. It edits `kh.yaml`, creates the group row and prints the diff first (`--dry-run` shows it without writing). The file-edit form:

1. Add the group (and any new people) to `kh.yaml`. Every member needs a `people` entry; approvers are a non-empty subset of members.
2. `kh setup plan`, then `kh setup apply`. It creates the group row; the other groups are untouched.
3. `kh serve` restarts itself within `KH_CONFIG_WATCH_SECONDS` plus the debounce (a second poll) when the restart policy allows it (`restart: unless-stopped` in the bundle); with `KH_CONFIG_WATCH_SECONDS=0` restart it by hand, because the config is read at start.
4. Add a policy for the group under `policies:` and bind the workflow's key to it ([governance guide](governance.md)); until then nothing can be written into the group.

Removing a group is refused while records exist; documents of the group are deleted with it (`kh group remove NAME --yes`).

### Withdraw, purge and delete

Use these commands to clean up content without SQL or a reset. They run in `knowledge-hub` or the panel, and `--by` must be in `admins` of `kh.yaml`.

**List.** `kh document list [--audience G] [--source S] [--policy P] [--state published|draft|withdrawn]... [--limit N] [--after doc:<uuid>] [--json]` lists documents ordered by id, `published` by default, 1 to 500 per page (default 100). With `--json` it prints `{"items": [...], "next": "doc:<uuid>" | null}`; pass `next` as `--after` for the next page. Without it, one tab-separated line per document: id, group, state, source, source reference, policy. It never prints a body or an excerpt. The panel's Documents page shows the same list, 40 at a time, and masks title, source reference and source address of local-only groups.

**Preview, then confirm.** `kh document withdraw`, `kh document purge` and `kh dataset delete` change nothing until you give them the digest of a preview. Run the command with `--dry-run`: it prints one JSON line with the `digest`, the counts and the items. Run it again with `--confirm <digest>` and the same arguments. If a document gained a revision or changed state in between, the command changes nothing and says `the documents changed since the preview; preview again`. A command with neither flag, or both, exits 2. Document commands take 1 to 500 ids of the form `doc:<uuid>`; the panel takes 1 to 40.

**Withdraw.** `kh document withdraw doc:<uuid>... --by <email> (--dry-run | --confirm <digest>)` hides the documents at once whatever their policy says about `operations` or `on_source_delete`, drafts included: published, pending and changes-requested revisions are retired, chunks are deleted, and `withdrawn` is audited with the reason `administrator`. A withdrawn document is not touched again, and its retention clock does not restart. Withdrawal cannot be undone, and the source reference stays blocked: the same `source_ref` is refused as withdrawn.

**Withdraw or archive a group.** Withdraw hides selected documents and keeps the group. Archiving a group (see "Archiving and unarchiving") hides the group's reads and deletes nothing. `kh group remove` deletes the group's documents at once; their files are queued for deletion and removed by the next `kh daily` or `kh document purge --resume`.

**Purge.** `kh document purge doc:<uuid>... --by <email> (--dry-run | --confirm <digest>)` deletes the content of withdrawn documents now instead of at the end of retention: revisions, renditions, chunks, queued conversion jobs and stored files, with `purged` audited. Refusals: `doc:<uuid> is not withdrawn; withdraw it first`, `doc:<uuid> is being converted; try again when the job ends`, and `no blob store configured` (exit 2, before any change). Already purged documents count as `already_purged`. **The kept row.** A purged document leaves an empty row (no title, labels or source address) until `withdrawn_at + KH_DOCUMENT_PURGE_DAYS`, when `kh daily` deletes it. Until then its source reference stays blocked; each item shows the date as `blocked_until`. A feed that sends the reference earlier is refused as withdrawn, and a feed with `on_source_delete: keep` does not recreate it.

**Files and `--resume`.** Deleted documents and revisions queue their files; the files are deleted only when nothing references them. A failed file delete does not fail the command: it exits 0 with `objects_pending` above 0, and `kh daily` retries. `kh document purge --resume --by <email>` retries now and prints `{"objects_deleted": n, "objects_pending": m}`; it takes no ids and no mode flag.

**Delete a dataset.** `kh dataset delete NAME --by <email> (--dry-run | --confirm <digest>) [--delete-saved-queries] [--max-rows N]` removes the dataset in one transaction: its rows and history, columns, sync records, mirrored records with their chunks and queued jobs. It audits `dataset_deleted`. Groups, other datasets and BI logins stay. The preview lists the counts, the groups and the saved queries and exits 0 even with blockers; an apply with a blocker prints `dataset: <blocker>` and exits 1. Blockers: a column of another dataset references it, saved queries use it (pass `--delete-saved-queries`), a refresh of it is running, or it holds more rows (live plus history) than `--max-rows`. An unfinished sync adds the warning `a sync is not finished; stop the feed first`. A lock timeout prints `dataset: another operation is using this dataset; try again`. **Panel limits.** Withdraw and purge take at most 40 documents; dataset deletion in the panel refuses a dataset of more than 100000 rows (live plus history), which you delete with `kh dataset delete` on the host. The panel applies only with the digest of the preview, and its output cap is 65536 characters for these operations. **What a purge does not remove.** Backups made before the purge, old object versions of a versioned bucket, usage history, and copies in chats, caches and downloads still hold the content. The preview says so in its warnings.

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

People do not publish documents. A workflow sends a revision with `sync_document`; the policy of its key publishes it at once or leaves it `pending`. An approver of the policy's approver group opens `<instance>/reviews` on the portal (the local instance, `<local_hub.public_url>`, in the recommended set-up; `<KH_PUBLIC_URL>` when the public hub serves the application), reads the diff and approves, rejects or asks for changes (see the [governance guide](governance.md), "Reviewing in the application"). If nobody can approve, check that the web application is on (`KH_WEB_APP=true`, `KH_SESSION_KEY_FILE` set, `KH_DB_REVIEW_PASSWORD_FILE` set, the redirect URI `/auth/callback` registered), that the person is an approver of the group (`kh directory people --json`, field `approver_of`) and that the directory snapshot is fresh. A revision that waits for a person who left stays pending: another approver rejects it.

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
- Usage events are in the full backup (it dumps the whole database); after a reset without a restore they are rebuilt by waiting.
- The metric `kh_usage_events_dropped_total` counts events dropped before they were stored (no pooled connection within 0.25 s, or a failed insert). A rising value means lost signal, never a failed tool call.

### Calibrating the search similarity floor

`KH_SEARCH_MIN_SIMILARITY` is 0 (off) until it is calibrated for the embedding model, once after the first deploy and again after `KH_EMBED_MODEL` changes.

1. With the floor at 0, run `search` for 10 or more queries that have a known right answer and 10 or more that have none (topics the hub holds nothing about). Use `limit` 50, because hits are ordered by rank and authority weight, not by similarity, so the most similar junk chunk can fall outside the first 10. Note the highest `similarity` among the hits of each query. `similarity` is null for every hit when the search runs in full-text-only mode (a group it covers may not be embedded, see `KH_EMBED_HTTP_ALLOWED_AUDIENCES`), so calibrate with a caller whose groups may all be embedded.
2. Take the lowest of the known-good values and the highest of the no-answer values. If the first is above the second, set the floor between them, nearer the no-answer value; otherwise the model does not separate them and the floor stays 0.
3. Set `KH_SEARCH_MIN_SIMILARITY` in the `knowledge-hub` service environment and restart `kh serve` (a change of the environment is not a change of `kh.yaml`, so it does not restart by itself). Run the no-answer queries again: they return no hits (a hit that still appears matches the query's words by full text; one whose `similarity` is below the floor and that has no word match would be a bug). If a no-answer query still returns a vector-only hit, raise the floor above that hit's `similarity` and repeat; if a good query loses its answer, set the floor back to 0.

### Document processing

The guide is [document processing](document-processing.md) (profiles, model enhancement, upgrade and backfill: [processing profiles](processing-profiles.md), [document enhancement](document-enhancement.md)); setup is in the [deployment guide](deployment.md), "The converter": turn it on with `converter.enabled: true` (the release pins the image; `converter.image` is for a custom build). Commands run in the `knowledge-hub` container.

| Task | Command and notes |
|---|---|
| See renditions | `kh renditions list [--doc doc:<uuid>] [--state S] [--limit 100]` and `kh renditions show RENDITION` print JSON lines: state, `quality` (reasons and metrics), `diagnostics`, converter versions and artifact keys, never content. `quality.metrics` holds `text_integrity` (counts per text in `by_text`, `limits_reached`, `unreadable_pages`), `text_repair`, `table_structure` (counts of uncertain tables, boxes and limits, first 20 pages) and `converter_document_chars`; the reason `text_repaired` marks restored symbols or hyphens, `table_unclear` a table that is not confirmed (a mark, it holds nothing). States: `queued`, `running`, `passed`, `degraded`, `failed`, `superseded`. |
| Convert again | `kh reprocess --doc doc:<uuid>`, `--content-type T` or `--all`, with `--dry-run` (prints `would queue N`) and `--limit N` (default 1000). It queues a conversion for each document whose published original has no rendition with the current configuration, and for each other content of a pending update of it (`--limit` counts conversions), and prints `queued N`. It needs `KH_CONVERTER_URL`. |
| Retry failures | `kh reprocess --all --retry-failed` deletes the failed renditions of the selection (current configuration only) and queues them again. |
| Retry descriptions | `kh reprocess --all --retry-incomplete` queues again the documents whose picture descriptions failed (not together with `--retry-failed`); see [picture descriptions](picture-descriptions.md). |
| Stop a bulk run | `kh reprocess --cancel-queued` deletes every queued `process_revision` job (not only a selection) and prints `cancelled N`. |

**`rendition_held`.** The audit log (`kh audit list --action rendition_held`) shows a rendition that was `degraded`, or a revision left for an approver because its policy changed (`reason: policy_changed`). Open `kh renditions show` for the reasons (`pages_without_text`, `little_text`, `table_errors`, `partial`, `some_unreadable_text`, `recovery_incomplete`). `some_unreadable_text`: a little of the text is unreadable; compare it with the original. `recovery_incomplete`: a page read by OCR is missing text; compare it with the original. Nothing is published. Either an approver accepts the degraded text in the application's Reviews (see the [governance guide](governance.md)), or the source is fixed and fed again, or `KH_PROCESSING_*` is changed and `kh reprocess --doc` run.

**`rendition_failed`.** The reason is a code: `password_protected`, `corrupt`, `unsupported`, `too_many_pages`, `timeout_total`, `no_pages`, `empty_text`, `unreadable_text`, `invalid_encoding` or `converter_error`. A password, corrupt or empty file needs a new original from the source. `unreadable_text`: most of the text is unreadable (often a font problem in the file) and OCR recovery did not help; ask for a new export or a scan. `invalid_encoding`: the converter returned text that is not valid UTF-8; reprocess once and report it if it happens again. A failed rendition is queued again only with `--retry-failed`, and the same file fails the same way, so change the file or the converter first. `too_many_pages` and `timeout_total` are limits (`KH_PROCESSING_MAX_PAGES`, `KH_PROCESSING_DOCUMENT_TIMEOUT`, `KH_CONVERTER_TIMEOUT_SECONDS`); raise them only after the benchmark says the host can bear it, then `kh reprocess --retry-failed`. A converter that is down is not a failure at first: the job retries with its lease, and only its fifth failed attempt marks the rendition `failed` with `converter_error` (the job then shows as a dead job in the Pipeline tab); once the converter is back, run `kh reprocess --doc doc:<uuid> --retry-failed`. A revision whose rendition failed stays `pending`; an earlier published revision is unaffected.

**Upgrade of the converter.** With `converter.enabled: true` the converter is part of the release (its digest is in the release metadata), so `khctl upgrade` deploys the new one together with the new hub (with `converter.image`, build the new image and change the setting first). In this order: deploy the new hub first (an older hub rejects the new converter's answer), then `kh-convert`; run `kh reprocess --all --dry-run`; run `kh reprocess --all --limit 200` and repeat until it prints `queued 0`; check `kh renditions list --state failed` and `--state degraded`. A passed result activates itself with no approval. Watch `kh_renditions_total`, `kh_text_recovery_total` and `kh_conversion_seconds_*`. This release (the check for unreadable text) changes every configuration hash, so **every document is converted again**. The hub goes first: an older hub rejects the new converter's answer. Converter 0.3.0 (symbol codes and lost hyphens repaired, `text_repaired`) changes every hash again, so every document is converted once more, hub first: an older hub refuses the new fields and stores a failed rendition (`kh reprocess --all --retry-failed`). Converter 0.4.0 (table chunks, `table_uncertain`, plan 154) changes every hash again, so every document is converted once more, hub first. A pending original made before the release cannot be approved until it is reprocessed (`not_checked`). A held update of a published document is reprocessed too and can then publish by itself. A published document whose new rendition failed with `unreadable_text` keeps its old text, which may be the damaged one: withdraw it, or feed a new export or a scan.

**A stuck conversion.** A job holds a lease and a heartbeat extends it; when the hub stops mid-conversion another claim takes the job after `KH_PROCESSING_LEASE_SECONDS`. No admin action is needed; Reclaim in the panel is for older rows only.

## Failures and alerts

There is no alert table. Look in three places:

- The Pipeline tab (or `kh_indexer`: `SELECT kind, attempts, last_error FROM kh.index_jobs WHERE state = 'failed'`) shows jobs that failed five times. An `index_document` job that is dead leaves a published document without chunks: fix the cause (usually Ollama or the S3 store, or a blob that no longer matches its SHA-256, which the job refuses to read) and press Retry, or run `kh reindex --doc doc:<uuid>`. `kh reindex --check` lists such documents.
- `kh audit list --action policy_denied` shows refused writes with the reason in `detail`: a key without a policy, a source or content type the policy does not list, an authority above the maximum. A workflow whose key has no policy fails every write until `kh key set-policy` is run.
- The Health tab shows the queue, embeddings and directory checks.

A revision that fails `read_verified` (its stored bytes differ from the SHA-256 in the database) is never served: `get_doc` answers an internal error and the indexing job fails. Restore the blob from the bucket mirror, or send the document again from its source.

### The hub after a change of `kh.yaml`

A valid change of any key except `admins` (comments and formatting do not count) restarts both hub instances (`knowledge-hub`, and `knowledge-hub-local` when it is on), unless `KH_CONFIG_WATCH_SECONDS` is 0. The hub notices a change after up to two checks, about 20 s with the default. Expect a short outage: the hub stops listening at once, open requests get 10 s, running jobs up to 60 s, and the process leaves after 90 s at the latest; then the container starts again. Without open requests or jobs the restart itself takes a few seconds. A request or job that was cut off is not lost silently: the client gets a closed connection or an error and calls again, and the job runs again when its lease ends (10 minutes; `KH_PROCESSING_LEASE_SECONDS`, 20 minutes by default, for a conversion), which counts as one of its five attempts.

Process liveness is not readiness. `docker ps` shows a running container while the hub is still draining; `/healthz` answers `ok` once the new process listens, and its `X-KH-Config-Digest` shows which config it loaded; `/readyz` answers 200 once the database answers too (internal only: the public name answers 404).

If the hub does not answer three minutes after the change:

1. `sudo docker logs --since 10m knowledge-hub-knowledge-hub-1` and look for, in this order: `config changed on disk; exiting with code 75`, `Waiting for connections to close`, `Cancel <n> running task(s), timeout graceful shutdown exceeded` (a client held requests open; harmless, also with the traceback of the cancelled request), `kh serve: still running 90 s after the restart request` (a blocked thread; report it), then the start of the new process.
2. `sudo docker inspect -f '{{.State.Status}} {{.State.ExitCode}} {{.RestartCount}}' knowledge-hub-knowledge-hub-1`: a healthy restart adds one to the count; `restarting`, or a count that keeps growing between two calls, means that the new process does not start; the log names the setting or the `kh.yaml` key.
3. Restart only the instance that is down: `sudo docker restart knowledge-hub-knowledge-hub-1` (the local one is `knowledge-hub-knowledge-hub-local-1`). It waits up to 100 s for running jobs; `-t 30` shortens that. No rollback of `kh.yaml` and no database repair is needed.
4. Check with `sudo khctl status`.

### MCP service

- **`/readyz`** answers JSON `{"status", "checks", "directory_snapshot_age_seconds"}` with `checks` `database` (`ok` after `SELECT 1` within 2 seconds, else `fail` and HTTP 503), `blobs` and `embedder` (`ok` or `missing`) and `oauth` (`on` or `off`). A stale directory snapshot is reported by its age, never failed: membership already falls back to the static entries. It is internal only: the hub answers 404 for it on the public name, so probe it on the container address or `hub.port`. `/healthz` stays the liveness check.
- **Request id.** Every `/mcp` response carries `X-Request-ID` (the caller's value when it matches `^[A-Za-z0-9._-]{8,64}$`, else a new one), also on 401, 405 and 413; a refused request logs it as `request_id=<id>`.
- **Audit line.** One JSON line per tool call that reached the tool guard, on the logger `knowledge_hub.audit` at INFO (printed to stdout by `kh serve`; `KH_MCP_AUDIT_LOG=false` switches it off). Shape: `{"caller":"<32 hex>","client_id":"<oauth client or null>","count":2,"ids":["doc:...","rec:..."],"ms":41,"outcome":"ok","principal":"person","request_id":"...","tool":"search","ts":"2026-12-14T09:30:00Z"}`. `outcome` is `ok`, `error`, `internal`, `rate_limited`, `denied` or `budget`; `ids` holds at most 100 ids returned by `search` and `get_doc` only; `caller` is a keyed hash of the sub (empty without `KH_CURSOR_KEY_FILE`). It never holds query text, titles, snippets, bodies, emails or the sub. Retention is that of your log pipeline.
- **Metrics** (`/metrics`): `kh_tool_calls_total{tool,outcome}` gains the outcomes `denied` (tool outside the credential's allowlist) and `budget` (read budget exhausted); `kh_tool_seconds` is now a histogram with `kh_tool_seconds_bucket{tool,le}` for `le` 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0 and `+Inf`, next to the existing `_sum` and `_count`; `kh_auth_rejections_total{code}` is unchanged. **Existing alerts change:** a call outside the credential's allowlist was counted as `error` and is now counted as `denied`, so a rule on `outcome="error"` no longer sees it (and the error rate drops by that amount); and `kh_tool_seconds_sum` and `kh_tool_seconds_count` are now the sum and count of the histogram `kh_tool_seconds` (`# TYPE histogram`), so a rule or dashboard that read them as plain counters of an untyped family must be checked. The product ships no alert rules: update your own rules after the upgrade.
- **Alert rules to set** (there is no alert table in the product): `increase(kh_tool_calls_total{outcome="denied"}[15m]) > 0` for a client that calls tools its credential does not hold; a sustained rate of `kh_auth_rejections_total` (for example `bearer_resource` or `bearer_unknown` after a client change); `histogram_quantile(0.95, sum by (le, tool) (rate(kh_tool_seconds_bucket[5m]))) > 2.5` for slow tools; and `kh_tool_calls_total{outcome="budget"}` rising for one workload, which means a bulk reader or a tight `KH_MCP_OPENS_PER_HOUR`.

### Moving an item between groups

An administrator (an email in `admins` of `kh.yaml`) moves an item; Claude cannot. Run `kh move rec:<uuid> --from mgmt --to all --by admin@example.com --config kh.yaml` (or `doc:<uuid>`) in the hub container, or use the "Move an item" card on the panel's Pipeline tab (it runs the same command as the signed-in administrator). You need not hold either group. The command prints one JSON line. Exit codes: 0 moved; 1 refused (`move: <text>`, including `move: <email> is not an administrator`); 2 bad arguments or config. A record or a document moves at once and keeps its id; a document keeps its revisions and blobs and is indexed again for the new group. A move is audited as `moved`.

Refusals and what to do:

- `a record with this source and source_ref was moved out of this audience`: a workflow's `ingest_record` re-sent a record that was moved; do not re-send it, or move the record back (that clears the tombstone).
- `another item names this one as its replacement or successor; clear that first`: clear the `replaced_by` of the record, or the supersede links of the document, then run `kh move` again.
- `the target group already has an item with this source and source_ref, path or id`: rename or remove the item in the target group first.
- `the document was withdrawn and cannot be moved`.

- `move: <group> is local-only; add --declassify`: the source group is local-only (in `kh.yaml` or in the database). Confirm the item may leave the local zone, then add `--declassify`; the audit row records it.
- A document moved *into* a local-only group cannot be re-created by the old feed (refused as withdrawn); see [local confidential](local-confidential.md).

A move is not a purge: past usage queries and backups keep the old copy.

## Backup and restore

**What `khctl backup` holds.** One archive, `backups/kh-<version>-<UTC stamp>.tar.gz` (0600 root), with the whole `kh` database (`pg_dump` custom format: records, documents, revisions, the audit log, hub keys and OAuth state, datasets, usage events), every object of the blob bucket with its checksum, `config/kh.yaml`, the product version (the installed release; `written_by` names the release that ran the backup step) and the component versions, and a copy of `deployment.yaml` for reference (never applied). It holds **no secret file**. It does hold all knowledge and the hash of every hub key, so **the archive is sensitive**: copy it off the host to storage you trust (restic, an encrypted bucket) and delete old copies there; encryption at rest is not part of the product.

**While it runs** the hub, the panel, the directory service and the jobs service are stopped (writers must not change the data) and started again on every path, also after an error. n8n calls fail in that window and retry. The downtime grows with the corpus; the object copy is the slow part. The backup checks that every object that a record, a document revision, a pending upload or a rendition points to is in the copy, and fails with `backup: object <key> referenced by <table> is missing` otherwise. A dataset row's search record has no object and is skipped; any other empty reference fails with "backup: <table> holds a row with an empty object key".

`backup.keep` (default 7) archives are kept; older ones are deleted, except those ending `-pre-upgrade`, which `khctl upgrade` writes and nothing deletes. Schedule it with a host timer (see the [deployment guide](deployment.md), "Scheduled backups"); the product ships none.

**Restore.** `sudo khctl restore backups/<archive> --yes` replaces everything: it verifies the archive (kind, checksums and that its migrations are not newer than this release), stops the writers, drops and recreates the `kh` database with the current role passwords, restores the dump in one transaction, puts every object back, replaces `config/kh.yaml` (the old one stays as `backups/kh.yaml.before-restore`), and runs the setup sequence (migrations forward, governance, start, status). Chunks are in the dump, so no `kh requeue-embeddings` is needed. Without `--yes` nothing happens.

- Restore into the same or a newer release; an archive newer than the installed release is refused with `restore: the backup holds migration <m>, newer than this release (<n>); install product <version> or newer first`.
- The secrets are not in the archive. Restore on the same host, or copy `secrets/` to the new host first. The restore re-sets the role passwords from the current files, but `kh_cursor_key` and `kh_session_key` sign cursors and browser sessions, so new keys invalidate the open ones.
- A BI login role is a cluster object and is not in the dump. Restore recreates it without login and prints `restore: bi role <r> recreated without login; recreate the login with kh dataset bi-role`.
- Garage keeps one version of each object, so the archive is only as old as the last backup; history is the archives you keep.

**Reset.** `sudo khctl reset --yes` runs `docker compose down -v --remove-orphans`: it deletes every volume (database, objects, model) and keeps `secrets/`, `config/`, `deployment.yaml` and `backups/`. Use it to start over, or before a restore on a broken host: `khctl reset --yes`, `khctl setup`, `khctl restore <archive> --yes`. `khctl down` never removes volumes.

Rehearse the whole cycle on a staging host once; the CI job `distribution` does it on amd64 with a small data set.

**Not in the backup and not rebuildable:** `deployment.yaml` of a host you lost (the archive holds a reference copy) and the secrets. Keep both off the host.

## Upgrade

The release with local-only groups adds migrations 0026 and 0027 and the secret `kh_local_session_key`, which an upgrade generates; nothing changes until a group is marked. A group that is still local-only in the database after its mark left `kh.yaml` makes setup print `!` and exit 2, so `khctl upgrade` stops until `khctl setup --declassify <group>` is run. `khctl rollback` restores the pre-upgrade backup, which has no local-only handling: see [local confidential](local-confidential.md), "Upgrade, migration and rollback".

`sudo khctl upgrade X.Y.Z` (a version; there is no `latest`):

1. It refuses a version older than the installed one (`khctl rollback` is the way back) and does nothing when it is installed already.
2. It pulls the image, exports the new release into `releases/` and checks that the new release renders your two files and that the PostgreSQL major version is unchanged. A major change stops with `upgrade: PostgreSQL major changes from <a> to <b>; this upgrade needs a dump and restore (see the release notes)`; follow the release notes then.
3. When the converter of the new release differs from the installed one (its fingerprint; `<old>` and `<new>` are the first 12 characters, `<old>` is `none` when the installed release has no converter), it prints `khctl: the converter changes from <old> to <new>; run "kh reprocess" as docs/guides/runbook.md says`: after the upgrade follow "Document processing", "Upgrade of the converter" above. In external embedding mode it also checks your Ollama with the new image first and stops with `upgrade: the external embedding service is not ready for <version>; see the line above` before anything changes.
4. It takes `khctl backup --pre-upgrade` with the installed release (0.11.0 and 0.12.0 with dataset rows: see below), records it in `.previous`, switches `current` to the new release and runs `khctl setup`: the migrations, governance and status of the new release. Read the changelog of the release before you run it: a release that needs manual steps says so there.

**Breaking configuration change.** The release that renamed the `local` block to `local_hub` and made `hub.web_app`, `hub.read_page` and `hub.mcp` separate switches refuses the old file, and the installed release refuses the new one, so you cannot edit `deployment.yaml` in place (the installed release could no longer render it for the backup, and the archive would hold a file it refuses at rollback). Write the new file next to it and let `khctl upgrade` install it:

1. Register the redirect addresses at the identity provider (Google: Authorized redirect URIs; Keycloak: Valid redirect URIs) and save: `<hub.public_url>/oauth/callback`, `<hub.public_url>/read/callback`, `<local_hub.public_url>/oauth/callback`, `<local_hub.public_url>/auth/callback` and `<local_hub.public_url>/read/callback`. Ask the people who approve reviews to open `<local_hub.public_url>`: that is the portal.
2. `sudo cp /opt/knowledge-hub/deployment.yaml /opt/knowledge-hub/deployment.yaml.next`, then edit only the `.next` file as in the [distribution reference](../reference/distribution.md), "Recommended hub and local_hub block": rename `local` to `local_hub`, set `hub.web_app: false`, `hub.read_page: true`, `hub.mcp: true`. `sudo grep -n local_hub /opt/knowledge-hub/deployment.yaml.next` prints the renamed block. The running hub does not change.
3. Export the new release next to the installed one (this adds `releases/X.Y.Z` and rewrites the `khctl` wrapper; `current` does not move):
   `docker run --rm --network none ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z distribution export | sudo tar -x --no-overwrite-dir -C /opt/knowledge-hub`
4. `sudo /opt/knowledge-hub/releases/X.Y.Z/khctl upgrade X.Y.Z`. It accepts an installed 0.11.0 or any 0.12 release, checks the staged copy of `deployment.yaml.next` with the new release (`upgrade: checking …/deployment.yaml.next`), and has the installed release render the unchanged `deployment.yaml` for the backup before any service stops (`upgrade: the installed release <cur> cannot read deployment.yaml; restore it and put the new file in deployment.yaml.next` if it cannot, for example after you edited `deployment.yaml` in place). After the backup it keeps the old file as `deployment.yaml.before-X.Y.Z`, installs the new one as `deployment.yaml`, removes `deployment.yaml.next` and runs setup (`upgrade: installed deployment.yaml.next; the previous file is deployment.yaml.before-X.Y.Z`). A refused `.next` file changes nothing.
5. `sudo /opt/knowledge-hub/khctl status`: every check `ok`, among them `capabilities`, which compares the interfaces each instance runs with the file.

Rollback: `sudo khctl rollback --yes` puts the old release back with its archive, and with the archive the old `deployment.yaml` (the old release refuses `local_hub`). Writes made after the upgrade are lost, and n8n feeds them again. After the switch, old public `/reviews/<revision>` links answer 404 and old `/doc/<uuid>` links lead to the citation page. `deployment.yaml.next` works for every later upgrade too.

A model change (`embedding.model`) is not an upgrade step: follow "Changing the model safely" in the [embedding guide](embedding.md).

`kh serve` does not check the schema; the migrations run in setup, before the services restart. Then run `khctl status` (every check `ok`) and `kh reindex --check` in `knowledge-hub`.

**From 0.11.0 or 0.12.0 with dataset rows.** (Any 0.12 release can use the host command of the new release; the installed release's image renders, dumps and backs up, and only for 0.11.0 and 0.12.0 does the object step run in the new image.) The backup of these two releases refuses dataset rows with `backup: object  referenced by kh.records is missing`, so their `khctl upgrade` stops before the switch and the old services start again; nothing is lost. Let the host command of the new release (`X.Y.Z`, newer than 0.12.0) do the upgrade:

1. Unpack the new release next to the installed one. This adds `releases/X.Y.Z` and rewrites the small `khctl` wrapper; `current` does not move. It is safe to repeat after a failed `khctl upgrade X.Y.Z`.
   `docker run --rm --network none ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z distribution export | sudo tar -x --no-overwrite-dir -C /opt/knowledge-hub`
2. `readlink /opt/knowledge-hub/current` must print `releases/0.11.0` or `releases/0.12.0`.
3. `sudo /opt/knowledge-hub/releases/X.Y.Z/khctl upgrade X.Y.Z`. It prints `upgrade: the pre-upgrade backup of <installed> is written by <image>`. The services, the dump and the configuration stay those of the installed release; only the step that copies and checks the objects runs in the new image. Then it switches and runs setup as in step 4 above.
4. `sudo /opt/knowledge-hub/khctl status`: every check `ok`.

Prerequisites: the image of the installed release is still on the host or can be pulled, and `backups/` has room for one more archive. Limits: only the published 0.11.0 and 0.12 releases are accepted; from any other release use `/opt/knowledge-hub/khctl upgrade`. If the backup fails, the installed release keeps running and `current` has not moved; the unpacked `releases/X.Y.Z` can stay. After the switch, `khctl rollback --yes` returns to the installed release with the archive. That release still cannot back itself up, so upgrade again with these steps.

**Rollback.** `sudo khctl rollback --yes` switches `current` back to the release in `.previous` and restores the pre-upgrade archive with it. Writes made after the upgrade are lost, and n8n feeds them again. It refuses with `khctl: nothing to roll back` when no upgrade ran. The converter returns with the release: the old release pins the old converter image, so `kh reprocess` is not needed for the rollback itself. If the previous release rejects the current `deployment.yaml` (it holds keys that release does not know), rollback puts the reference copy from the pre-upgrade archive in place and keeps yours as `deployment.yaml.before-rollback`. A database that holds a migration the image does not ship is refused by `kh migrate` with `database predates the baseline; a fresh install is required`; the restore is how you return.

**Release notes that still apply.**

- Migration 0007 (datasets) needs the NOLOGIN role `kh_bi`; `khctl setup` creates it with the postgres step. BI logins (`kh dataset bi-role`, off unless `KH_BI_ENABLED=true`) reach PostgreSQL only from the BI network; the product publishes no PostgreSQL port, so a BI login needs a network path you add yourself.
- Migration 0024 (the web application's reader history) creates the indexes `documents_updated_idx` and `documents_labels_idx` on `kh.documents`. The migration runner applies every file in one transaction, where `CREATE INDEX CONCURRENTLY` is not allowed, so each build blocks writes to `kh.documents` (`sync_document` and the other writers wait; reads continue) until it finishes. On a small corpus that is a moment; on a large one run `khctl upgrade` in a quiet window, with the n8n feeds paused.
- The identity release (OIDC sign-in, directory, hub keys): follow the [identity runbook](runbook-identity.md), "Moving from PrivacyFence".
- The release that removed Git is a reset, not a migration: see "Cut-over to the unified model" below.

## Cut-over to the unified model

The release that replaces Git, Forgejo and the tiers with authority categories, policies and revisions is a **reset, not a migration**. The pilot data goes; datasets stay. Plan it as a short outage of knowledge writes: there is a window with no documents, never one with unreviewed ones. Rehearse it on a restored copy of production first.

**What migration 0017 deletes.** Every document the Git path stored (with its chunks), every record that is not a dataset row (with its chunks), all move tombstones, queued `git_push` jobs and jobs naming a deleted row, and the `replaced_by` pointers to deleted ids. It writes one `retired` audit event with the counts. **What stays:** datasets, their rows and mirror records, the usage log, hub keys, groups and labels. Then it drops the Git columns, the tier columns, `kh.repo_state` and `kh.index_alerts`.

**If the database holds pilot data, back it up first** with the backup of the stack you run now; the new product's `khctl backup` does not exist there. Copy the Markdown files out of the Git repositories yourself. Whatever you want to keep is re-fed afterwards by n8n.

Order on the production host:

1. Copy the documents you still need out of Git and run the backup.
2. Create the `kh_review` password file (`KH_DB_REVIEW_PASSWORD_FILE`) and, for the web application, the session key file (`KH_SESSION_KEY_FILE`, with `KH_WEB_APP=true`). Add the `authority:` section and the `policies:` to `kh.yaml`; remove `tech_org`, `tech_repos`, `bot_login`, `indexer_login`, `forgejo_web_url`, `groups.<g>.repo` and `groups.<g>.slack_channel`, which the new image refuses (`org` and `hub_url` are still accepted and unused). Deploy the new image. Remove the settings that no longer exist from the compose files: `KH_FORGEJO_URL`, `KH_FORGEJO_BOT_TOKEN_FILE`, `KH_FORGEJO_INDEXER_TOKEN_FILE`, `KH_FORGEJO_ORG`, `KH_FORGEJO_NOTES_TOKEN_FILE`, `KH_WEBHOOK_HMAC_FILE`, `KH_TECH_POLL_MINUTES`, `KH_SETUP_FORGEJO_ADMIN_TOKEN_FILE`, `KH_SETUP_SLACK_WEBHOOKS_FILE`, `KH_TIER_WEIGHTS`, `KH_PROPOSE_MAX_BYTES` and `KH_PROPOSE_MAX_OPEN`; the hub ignores them, but their secrets should go. The removed `kh.yaml` keys are `bot_login`, `indexer_login`, `forgejo_web_url`, `tech_org`, `tech_repos`, and `repo` and `slack_channel` of every group.
3. Run `kh setup apply --config kh.yaml` (not `kh migrate` alone: migration 0012 grants to `kh_review`, which the postgres step creates first). It applies migrations 0009 to 0017 and writes the categories, policies and approvers.
4. `kh key set-policy` for each hub key that n8n uses. Until then its writes are refused.
5. Update the n8n workflows and skills to the new contract ([feeds](feeds.md)): `min_authority` and `authority`, `sync_document` and `withdraw_documents` for documents, one workflow per former Git repository. Let n8n feed again, then `kh reindex --check`.
6. If you use the web application, register `<KH_PUBLIC_URL>/auth/callback` at the identity provider and check one approval end to end.
7. Verify, then stop Forgejo and remove its tokens, its webhook secret (`KH_WEBHOOK_HMAC_FILE`) and the `KH_FORGEJO_*` and `KH_SETUP_FORGEJO_ADMIN_TOKEN_FILE` entries from the compose files. Forgejo itself was never changed by the release.

Rollback is the backup of step 1 and the old image.

## Rotating secrets

Every secret is a file in `/opt/knowledge-hub/secrets/` (0400, owner 10001); replace the content, keep the mode and owner (`sudo install -m 0400 -o 10001 -g 10001 <new> secrets/<name>`), then restart as written. Take a backup first. `khctl setup` never overwrites an existing file, so a rotation is always your act. Keep an off-host copy of `secrets/` afterwards.

**Session key** (`kh_session_key`). Replace the file and `khctl restart`. Every person signs in to the web application again; nothing else depends on it. `kh_review_key` is no longer used: delete the old file when you like.

**Cursor key** (`kh_cursor_key`). Rotating it also resets the distinct-people counts of the usage log, because the searcher hash is derived from it.

**Metrics token** (`kh_metrics_token`). Replace the file; it is re-read per request, no restart.

**Database passwords** (`pg_kh_migrator`, `pg_kh_app`, `pg_kh_indexer`, `pg_kh_review`). Replace the file, run `khctl setup` (the postgres step always re-sets the role passwords), which also restarts the services.

**PostgreSQL superuser password** (`pg_superuser_password`). The PostgreSQL entrypoint reads it only when it creates a cluster, so replacing the file does not change the role. Change both: first `docker compose exec postgres psql -U postgres -c "ALTER ROLE postgres PASSWORD '<new>'"` (use a `\password postgres` prompt so the value stays out of the shell history), then replace the file, then `khctl setup`. If you replace the file only, `kh-init` fails with an authentication error at the next setup.

**Garage secrets** (`garage_rpc_secret`, `garage_admin_token`). With one node, replace the files and `khctl restart`; the admin token is read at start. The S3 key pair (`kh_s3_access_key`, `kh_s3_secret_key`): replace both files and run `khctl setup`, which imports the new key into Garage; delete the old key from Garage by hand if you want it gone.

**`KH_CURSOR_KEY_FILE` is required when the web application is on.** The hub's `GET /api/v1/documents` signs its paging cursors with it, so `kh serve` refuses to start with `KH_WEB_APP=true` and `KH_CURSOR_KEY_FILE` unset. The product always sets both; a hand-made deployment must set `KH_CURSOR_KEY_FILE` before it turns the web application on.

**Rolling back to an older image.** After the web application release, remove the `ui` section from `kh.yaml` before an older image starts, because an older image refuses unknown keys and exits 2. The migration the release added (0024) only adds functions and indexes, which the older image ignores. Then `khctl rollback --yes` as under "Upgrade". An older image still needs `kh_review_key` and the review page settings: put them back if you use that page, and register `/review/callback` again.

**Panel session key and tokens** (`kh_panel_session_key`, `kh_convert_token`). Replace and `khctl restart`; panel sessions end.

**Hub keys and sign-in.** See "Hub keys" and "Sign-in and OAuth" in [runbook-identity](runbook-identity.md): a key is rotated by creating a new one (with the same `--policy`) and revoking the old; the OIDC client secrets and the directory credentials are files you place (`kh_oidc_client_secret`, `kh_panel_oidc_client_secret`, `kh_directory_google_key`, `kh_directory_keycloak_secret`) and `khctl restart` after replacing.

## Releasing

Knowledge Hub is released with one operation, described in [Release architecture](../architecture/release.md). The version lives only in `src/knowledge_hub/__init__.py`. The product owner does three things:

1. **Merge.** Run `/tld:release`: it moves the `## [Unreleased]` changelog entries under a `## [X.Y.Z] - <date>` heading, bumps `__version__` and opens a `chore/release-<X-Y-Z>` pull request. Review and merge it, then wait until every check of the merge commit has finished green. That includes the `distribution` job, which can run up to 60 minutes after a push to `main`; the release refuses while any check is not completed or is red.
2. **Start the release.** `/tld:release` dispatches `.github/workflows/release.yml` on `main` with `dry_run` true first, and with `dry_run` false when the dry run is green. You can also dispatch `release` from Actions yourself.
3. **Approve once.** The `publish` job waits for your approval of the `release` environment (Actions, the run, "Review deployments"). Nothing else needs an approval and nothing is committed to the repository afterwards. Before you approve, read the converter line of the summary: `reusing the approved converter` means the image was found under the registry tag `fp-<fingerprint>`, and that tag is trusted only as far as write access to the repository and to the packages is trusted, because registry tags are mutable and the offline self-test shows that the image runs, not where it came from. The owner accepted this residual risk; attestation of the converter digest is a possible later hardening.

**One-time setup of the release.** The design relies on these settings in GitHub:

- The `release` environment allows deployments only from `main`.
- `TLD_RELEASE_TOKEN` is an environment secret of `release`, not a repository secret.
- The environment requires the owner as reviewer.
- Package write access is set per repository, not per workflow: in the settings of each of the `knowledge-hub-convert` and `knowledge-hub` packages, this repository has write access, and no other repository or person has it beyond what you accept. GitHub cannot limit it to one workflow.
- `main` has branch protection, and the tags `v*` have a tag ruleset (no deletion, no update, creation only by the release token), so a released tag cannot move.

**What the dry run shows.** It pushes nothing, tags nothing and creates no release. The summary of `release-converter-resolve` says `reusing the approved converter <image>` when the converter inputs are unchanged, or `no approved converter for these inputs: building one`. The converter jobs, `release-hub` and `release-product-test` must be green; `release-converter-candidate` and `release-publish` are skipped. When no approved converter exists the product test runs with the converter off.

**What the release shows.** The same jobs push the converter candidate and the hub image by digest and run the installed-product test with the converter enabled, which checks that `khctl version` names the source commit and the converter digest. After your approval `release-publish` tags the images, creates the tag `vX.Y.Z` and a draft GitHub release with all assets, compares the assets, and publishes the draft as its last step. The notes are the changelog section plus an Images block with the pinned hub and converter images, the converter fingerprint and the source commit.

The release assets are the wheel `knowledge_hub-X.Y.Z-py3-none-any.whl`, `SHA256SUMS`, `kh.example.yaml` and `VERSIONS.json` (the component versions with the hub image digest). The product bundle (`compose.yaml`, `khctl`, the example files) ships inside the image and is exported with `kh distribution export`.

**A version is released only when its GitHub release is published.** A tag, an image tag or a draft alone is not a release. A failed or interrupted run leaves nothing published; run it again on the same commit ("Re-run failed jobs" or a new run). A published version is never replaced: the workflow stops at once for a version that is published. The failure and retry cases are in [Release architecture](../architecture/release.md).

The image is `ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z`. There is no `latest` tag. Check the digest with `docker buildx imagetools inspect ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z`; the tag is one index for both platforms. Never delete a tagged version of `knowledge-hub` or `knowledge-hub-convert` in the registry, and never delete untagged versions of either package by hand: they are the platform images of the tagged ones.

After the first release that carries a converter, set the visibility of the `knowledge-hub-convert` package to Public (operators pull without a login) and give `tkcs-lab/knowledge-hub` Write access under "Manage Actions access".

To roll out, run `khctl upgrade X.Y.Z` as "Upgrade" above says.

Changes to `.github/workflows/release.yml` are applied by the owner by hand.

## Accepted risks

- **Two groups, the wider one.** A caller holding two groups can `mark_record_outdated` records of either; `ingest_record` and `sync_document` are for hub keys only and moves are administrator commands. See [design](../architecture/design.md), "Accepted residuals".
- **A compromised `kh serve`.** It holds the passwords of `kh_app`, `kh_indexer` and `kh_review` and the S3 keys, so it could publish revisions. The `kh_review` role guards against defects in the MCP path, not against a stolen process.
- **Browser session cookie.** It cannot be revoked inside its lifetime (`KH_SESSION_MINUTES`, default 480); removing an approver or a member takes effect at the next request, because groups are resolved on every request, and a review decision needs a sign-in no older than `KH_REVIEW_SESSION_MINUTES`.
- **Stale proposals.** A revision whose base is no longer the published one is refused at approval (`Proposal changed`); it is not marked stale until another revision of the document is published, so an old pending revision can sit in the list. Reject it.
- **Hidden is not secret.** A withdrawn document's blobs stay in S3 until the purge, and in backups after it.
- **Scan timing.** Exact vector scans take time in proportion to the number of hidden rows.
- **Per-process limits.** The rate limiter is not shared between processes.
- **Backups omit documents, hub keys, OAuth state and move tombstones.** See "Backup and restore".
