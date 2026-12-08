# Deployment guide

What the hub needs, which secret goes into which container, where each `kh` command runs, which jobs you schedule, and the order of the first deploy, the checks and the upgrade.
Day-two work is in the [runbook](runbook.md); sign-in, directory and hub keys are in the [identity runbook](runbook-identity.md); every variable is in [configuration](../reference/configuration.md).

## What you deploy and what you bring

`deploy/compose.example.yaml` has five services:

- `knowledge-hub`: `kh serve`, the HTTP app (MCP, OAuth, the review page, `/healthz`) and the job worker.
- `knowledge-hub-directory`: `kh directory sync --every 300`, the only container that holds a directory credential. Start it only when `directory.provider` is set.
- `knowledge-hub-panel`: `kh panel serve`, the admin panel.
- `ollama`: embeddings with the model `bge-m3`.
- `kh-convert`: the document converter (Docling and Tesseract), only when you process originals; see "The converter".

You bring: PostgreSQL, an S3-compatible store, a reverse proxy or edge, and timers (see "Scheduled jobs"). The hub needs PostgreSQL, S3, Ollama and the OIDC provider only: it has no Git server, no Git code and no webhook.

This guide is a contract with that stack: this repository cannot test how you run Postgres, the store, the proxy or the timers. It states what the hub needs from each and how to see whether it is there.

```
 internet --> [proxy / edge] --> knowledge-hub --+--> postgres      (db, internal)
   n8n (hub key), Claude           |  |            +--> s3 store      (kh, internal)
 private net / access proxy        |  +------------+--> ollama        (kh, internal)
        |                          |
        +--> knowledge-hub-panel --+

 knowledge-hub-directory --> postgres (db) and the directory provider (egress)
 sign-in issuer (OIDC) <-- egress -- knowledge-hub, knowledge-hub-panel
 timers (yours): kh daily, kh setup plan, backup
```

## Dependencies

| Component | Version | Where pinned | How verified |
|---|---|---|---|
| Python | `>=3.12`; image base `python:3.13-slim`; the release image is `linux/arm64` and `linux/amd64` under one tag | `pyproject.toml` `requires-python`, `Dockerfile`, `.github/workflows/release.yml` | CI runs 3.12 and 3.13 (`.github/workflows/ci.yml`) |
| Python libraries | `mcp==2.3.0`, `ruamel.yaml>=0.18,<0.19`; the others are not pinned and there is no lockfile | `pyproject.toml` | CI installs current versions on each run |
| PostgreSQL | 16 with pgvector (extension `vector`); roles `kh_migrator`, `kh_app`, `kh_indexer`, `kh_review`, none superuser, none `BYPASSRLS`; vector search is exact, no index. Other majors: not verified | `scripts/ensure_test_pg.sh`, `.github/workflows/ci.yml` | CI tests against it; `kh setup plan` (postgres and governance steps) |
| Ollama | `0.40.16`, model `bge-m3`, 1024 dimensions, `mem_limit: 3g` (`KH_EMBED_PROVIDER=http` is the alternative) | `deploy/compose.example.yaml` | the setup `ollama` step |
| S3-compatible store | path-style requests, region default `garage` (`KH_S3_REGION`); Garage in the reference deployment, version not pinned | not pinned | the setup `s3` step (put, get, delete probe) |
| OIDC provider | Google (`KH_OIDC_HOSTED_DOMAINS` is mandatory; the directory needs the Admin SDK and domain-wide delegation) or Keycloak; ID tokens must be RS256 or ES256 | not pinned | by hand, see the [identity runbook](runbook-identity.md) |
| Reverse proxy or edge | operator-provided, in front of the public paths; the panel sits on a private network or behind an access proxy | not pinned | by hand, not verified |
| n8n (the only ingress) | feeds records, documents and datasets with a hub key (`Authorization: Bearer khk_<id>.<secret>`); version not pinned; support for the hub's streamable HTTP endpoint is not confirmed | not pinned | by hand |
| Backup tools | `pg_dump`, `pg_restore`, the `aws` CLI and restic, used by `deploy/backup-kh.sh` | not pinned | not verified: the script is not run in CI |
| Converter image | `kh-convert`, built from `Dockerfile.convert` (`python:3.13-slim`, Docling 2.156.0 pinned in `convert/requirements.txt`, torch and torchvision alone from the PyTorch CPU index via `convert/requirements-torch.txt`, Tesseract `eng` and `hun`, models baked in); the hub image does not contain it | `Dockerfile.convert`, `convert/requirements.txt`, `convert/requirements-torch.txt` | the CI job `convert-image` runs its self-test; no hashes in the requirements yet |
| GHCR | `ghcr.io/tkcs-lab/knowledge-hub`, tags `X.Y.Z`, no `latest` | `deploy/compose.example.yaml` | `docker buildx imagetools inspect` (see "Upgrade") |

The admin panel adds no component and no Python dependency. Its container needs Postgres, the hub at `KH_PANEL_HUB_URL` (`/healthz`), Ollama and the S3 store (for `setup plan`), and egress to the OIDC issuer.

The image is the supported artefact. A wheel install takes the current versions of every dependency that `pyproject.toml` does not pin.

## Networks, hosts and public paths

The compose example has four networks: `db`, `kh` and `convert` are internal (no internet), `egress` is not internal.

| Service | Networks |
|---|---|
| `knowledge-hub` | `db`, `kh`, `egress` (only for the sign-in), `convert` |
| `knowledge-hub-directory` | `db`, `egress` |
| `knowledge-hub-panel` | `db`, `kh`, `egress` (only for the sign-in issuer) |
| `ollama` | `kh` |
| `kh-convert` | `convert` only: no database, no blob store, no internet |

`egress` is not filtered by the example: allow only the hosts below at a proxy or firewall.

- Hub sign-in with Google: `accounts.google.com`, `oauth2.googleapis.com`, `www.googleapis.com`.
- Directory sync with Google: `oauth2.googleapis.com` and `admin.googleapis.com`. With Keycloak: only the internal admin URL.
- The panel needs egress to the issuer of its own sign-in (`KH_PANEL_OIDC_ISSUER`).

The paths that may be reachable from the internet are listed in the [identity runbook](runbook-identity.md), "Public paths". Do not copy that list into a proxy rule set from here. The panel is never published on the internet: put it on a private network or behind an access proxy.

## Secrets

Every secret is a file; the compose example mounts it at `/run/secrets/<name>` and names it in a `*_FILE` variable. What each variable means is in [configuration](../reference/configuration.md).

| Secret file | Variable | Mounted by | Needed for |
|---|---|---|---|
| `pg_kh_migrator` | `KH_DB_MIGRATOR_PASSWORD_FILE` | hub, panel | `kh migrate`, `kh setup`, admin commands, `kh key`, `kh directory plan\|people\|show` |
| `pg_kh_app` | `KH_DB_APP_PASSWORD_FILE` | hub, panel | the search and tool queries |
| `pg_kh_indexer` | `KH_DB_INDEXER_PASSWORD_FILE` | hub, directory, panel | worker, reindex, daily, audit, directory sync |
| `pg_kh_review` | `KH_DB_REVIEW_PASSWORD_FILE` | hub | the password of the database role `kh_review`, the only role that may publish a revision |
| `kh_convert_token` | `KH_CONVERTER_TOKEN_FILE` (hub) and `KHC_TOKEN_FILE` (converter) | hub, kh-convert | the bearer token between hub and converter, at least 32 bytes; one file, both sides |
| `kh_review_key` | `KH_REVIEW_KEY_FILE` | hub | signing the review page's cookies and form tokens, at least 32 bytes; turns the review page on |
| `kh_s3_access_key` | `KH_S3_ACCESS_KEY_FILE` | hub, panel | record bodies and document revisions in the S3 store |
| `kh_s3_secret_key` | `KH_S3_SECRET_KEY_FILE` | hub, panel | record bodies and document revisions in the S3 store |
| `kh_cursor_key` | `KH_CURSOR_KEY_FILE` | hub, panel | signing result cursors |
| `kh_metrics_token` | `KH_METRICS_TOKEN_FILE` | hub | `/metrics` (on only when set) |
| `kh_oidc_client_secret` | `KH_OIDC_CLIENT_SECRET_FILE` | hub | the hub's OAuth sign-in |
| `kh_directory_google_key` | `KH_DIRECTORY_GOOGLE_CREDENTIALS_FILE` | directory | the Google directory provider |
| `kh_directory_keycloak_secret` | `KH_DIRECTORY_KEYCLOAK_CLIENT_SECRET_FILE` | directory | the Keycloak directory provider |
| `kh_setup_pg_admin_dsn` | `KH_SETUP_PG_ADMIN_DSN_FILE` | panel | `kh setup`: roles, database, extension (without it the postgres step only checks) |
| `kh_panel_oidc_client_secret` | `KH_PANEL_OIDC_CLIENT_SECRET_FILE` | panel | the panel's sign-in |
| `kh_panel_session_key` | `KH_PANEL_SESSION_KEY_FILE` | panel | signing panel sessions |

**The review page is one way on.** Setting `KH_REVIEW_KEY_FILE` (page on) needs `KH_DB_REVIEW_PASSWORD_FILE` too and is checked at start: `KH_REVIEW_KEY_FILE and KH_DB_REVIEW_PASSWORD_FILE are set together`, exit 2. The page and the `kh_review` connection pool exist only when both files, `KH_PUBLIC_URL` and the `KH_OIDC_*` settings are set. The password file alone is allowed (`kh setup` creates the role from it) and leaves the page off. In `deploy/compose.example.yaml` the two review entries are commented out; enable them when you want the page, and register `<KH_PUBLIC_URL>/review/callback` as a redirect URI at the identity provider by hand (see the [governance guide](governance.md), "The review page").

A mounted secret file must exist, or compose fails to start the service. For the directory provider you do not use, an empty file is enough: only `directory.provider` decides which credential is read (`build_provider` in `src/knowledge_hub/directory/provider.py` builds only the provider it is given).

## Where each command runs

| Command | Container | Database role | Extra secrets |
|---|---|---|---|
| `kh serve`, `kh reindex`, `kh daily`, `kh requeue-embeddings`, `kh audit list` | `knowledge-hub` | app and indexer (`kh serve` also review when the page is on) | none; needs `KH_OLLAMA_URL` (with `KH_EMBED_PROVIDER=ollama`) for `kh serve` |
| `kh migrate`, `kh label` | one with the migrator password | migrator | none |
| `kh group\|person` | one-off container or the panel container (like `kh setup`) | migrator | none (they run the postgres and governance steps) |
| `kh setup` | one-off container or the panel container | migrator | setup Postgres admin DSN (optional) |
| `kh reprocess`, `kh renditions`, `kh bench-processing` | `knowledge-hub` (needs `KH_CONVERTER_URL`, except `kh renditions` and `reprocess --cancel-queued`) | indexer | the converter token file |
| `kh eval-search` | `knowledge-hub` | indexer | none |
| `kh move`, `kh authority set`, `kh records restore` | `knowledge-hub`, or the panel container | migrator | the S3 secrets for `kh move`; `--by` must be in `admins` |
| `kh key create\|list\|revoke\|set-policy`, `kh directory plan\|people\|show` | `knowledge-hub` (it has the migrator password) | migrator | none |
| `kh directory sync` | `knowledge-hub-directory` | indexer | the directory credential; needs migration 0006 and the role `kh_indexer` |
| `kh panel serve` | `knowledge-hub-panel` | indexer (statistics, health reads, pipeline operations) and migrator (the `migrations` health check); its subprocesses use migrator | the example mounts the setup Postgres admin DSN |

`kh setup` and `kh group|person` create roles and edit `kh.yaml`; the `knowledge-hub` service never mounts the setup secret, so they run in a one-off container or in the panel container.

## The converter

Processing of PDFs, Office files, HTML and images is optional ([document processing](document-processing.md)). Without `KH_CONVERTER_URL` the upload answers 503 and nothing else changes.

1. **Build the image** from a checkout of the tag you run, on the host that will run it (arm64 on the Mac mini; the first build takes 10 to 20 minutes): `docker build -f Dockerfile.convert -t kh-convert:X.Y.Z .`. The build downloads the Docling layout and table models and the `BAAI/bge-m3` tokenizer into `/opt/kh-convert/models`, writes their checksums to `models.sha256`, and sets `HF_HUB_OFFLINE=1`, so **the model download happens at build time and never at run time**. Check it without the network: `docker run --rm --network none --entrypoint python kh-convert:X.Y.Z -m kh_convert.selftest` (it needs no token: it converts one bundled PDF with Hungarian text and prints `selftest: ok`, the versions and the peak resident memory).
2. **Secret.** Create `kh_convert_token` (for example `openssl rand -hex 32`), at least 32 bytes, and mount it in `kh-convert` (`KHC_TOKEN_FILE`) and in `knowledge-hub` (`KH_CONVERTER_TOKEN_FILE`). Rotate it by replacing the file and restarting both.
3. **Network and limits.** `kh-convert` sits only on the internal network `convert`, which only `knowledge-hub` shares: it has no database, S3 or internet access. It runs read-only with all capabilities dropped, `mem_limit: 7g`, `pids_limit: 256` and `cpus: 6`; one conversion at a time, each in a child process that is killed above `KHC_MEMORY_BYTES` (6 GiB resident). Size `mem_limit` to your host next to Ollama's 3 GB.
4. **Hub settings.** Uncomment `KH_CONVERTER_URL: http://kh-convert:8090`, `KH_CONVERTER_TOKEN_FILE` and the secret in `knowledge-hub`, set `KH_ALLOWED_HOSTS` to the internal host n8n uses (uploads are refused on the public host and when `KH_ALLOWED_HOSTS` is empty), and restart. `kh serve` then runs the processing lane.
5. **Policy and key.** Add a processed content type to a document policy ([governance](governance.md)), `kh setup apply`, and give the workflow's key the tool `upload` (`kh key create ... --tools upload,sync_document,...`).

Upgrade of the converter: [runbook](runbook.md), "Document processing".

## Scheduled jobs

This repository ships none of these timers; your stack provides them.

- `kh daily`: once a day. It also deletes withdrawn documents older than `KH_DOCUMENT_PURGE_DAYS`, with their revisions, blobs and derived artifacts, and uploads that were never used (`KH_UPLOAD_TTL_HOURS`).
- `kh setup plan`: as a drift alarm, alert on exit 1 or 2 (it reports `governance:` lines when `kh.yaml` and the database copy of authority, policies and approvers differ).
- The `knowledge-hub-directory` service (`kh directory sync --every 300`), when a provider is set. It also refreshes the approvers the review page checks.
- `deploy/backup-kh.sh` and the backup of documents (see "Backup and restore").

**Restarts.** `kh serve` exits with code 75 within `KH_CONFIG_WATCH_SECONDS` plus a debounce after a valid change of `kh.yaml` (not of `admins` or comments); `restart: unless-stopped` brings it back. `kh directory sync --every` exits with code 75 as well, but it polls the file once per sleep and debounces over two polls, so it restarts one to two sync intervals after the change (5 to 10 minutes at 300). `KH_CONFIG_WATCH_SECONDS` only switches that watch on (above 0). With `directory.provider: none` the sync exits 0 with a note and `unless-stopped` restarts it in a loop: start the service only when a provider is set.

## First deploy

On an empty database `kh directory sync --once` cannot run first: the role `kh_indexer`, the database and the function `kh.directory_snapshot_put` (migration 0006) do not exist yet. The order is:

1. **Prepare.**
   - Have Postgres, the S3 store and Ollama running.
   - Write the secret files of "Secrets", including `pg_kh_review` (the `kh_review` password).
   - Copy `deploy/kh.example.yaml` to `./config/kh.yaml` next to the compose file and edit it: groups, people, and the `authority:` and `policies:` sections of the [governance guide](governance.md).
   - Pull the Ollama model with a one-off container that shares the volume `kh-ollama-models`:

   ```bash
   docker run --rm -v kh-ollama-models:/root/.ollama --entrypoint sh ollama/ollama:0.40.16 \
     -c 'ollama serve >/dev/null 2>&1 & until ollama list >/dev/null 2>&1; do sleep 1; done; ollama pull bge-m3'
   ```

   This runs before the first setup because Ollama sits on the internal `kh` network and cannot download the model. Otherwise the setup `ollama` step fails, the later steps are skipped and `kh setup apply` exits 2. Until the model is available embedding fails; run `kh reindex` and `kh requeue-embeddings` afterwards. To measure speed: `docker compose exec -T knowledge-hub python - --count 200 < scripts/bench_embed.py` prints chunks per second.
2. **Plan the database.** `kh setup plan --only postgres --config config/kh.yaml`. This step assumes the setup Postgres admin DSN (`KH_SETUP_PG_ADMIN_DSN_FILE`), which a first deploy needs unless the roles and the database already exist. With it, expect `+` lines for the roles (`kh_review` included) and the database, exit 1; without it the step prints `!` lines and exits 2. A full `kh setup plan` on an empty server exits 2 and prints `setup: labels: <error>`, because the labels step cannot connect to the missing database.
3. **Apply.** With a directory provider: `kh setup apply --only postgres --config config/kh.yaml`, then `kh directory sync --once`, then `kh setup apply --config config/kh.yaml`. Without a provider: `kh setup apply --config config/kh.yaml`. The postgres step creates the four roles and applies the migrations (migration 0012 grants to `kh_review`, so the role must exist before `kh migrate` runs alone); the governance step writes the authority categories, the policies and the effective approvers. A plain `kh setup apply` with a provider set and no snapshot ends with `! directory: snapshot missing` and exit 2, and directory-only approvers are missing until the next apply or sync.
4. **Plan again.** `kh setup plan --config config/kh.yaml`: only `i` lines, exit 0.
5. **Start the services.** `kh serve` (the image does it; the worker always runs: it indexes documents and embeds records. `/healthz` answers `ok` once the server is up), the sync service when a provider is set, and the panel when you want it (first start: [runbook](runbook.md), "Admin panel").
6. **Keys.** `kh key create ... --policy P` for every workflow, as the [governance guide](governance.md) says.
7. **Identity.** Set up sign-in, the directory and hub keys as the [identity runbook](runbook-identity.md) says. For the review page also register `<KH_PUBLIC_URL>/review/callback` at the identity provider.

## Verify

After the first deploy:

- A second `kh setup plan` shows only `i` lines.
- Run a workflow that calls `sync_document` under a policy with `publish: approval`; its answer carries a `review_url`. Open it, sign in as an approver, approve, and find the document with `search`.
- Send a changed version, reject it, and check that `search` still shows the first version.
- `kh audit list --limit 20` shows `submitted`, `published` and `rejected` rows.
- A listed person reads only their groups, and a person whose sign-in email is in neither `people` nor the directory reads nothing.
- A key without a policy is refused with `no ingestion policy permits this write`.
- Any `+`, `~` or `!` line after apply is a bug.

The search similarity floor is calibrated once after the first deploy: see [runbook](runbook.md), "Calibrating the search similarity floor".

## Upgrade

1. All kh services (`knowledge-hub`, `knowledge-hub-directory`, `knowledge-hub-panel`, one-off commands) run the same image tag. Pin the digest: `docker buildx imagetools inspect ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z`. There is no `latest` tag.
2. Migration 0007 (datasets) needs the NOLOGIN role `kh_bi` first: run `kh setup apply --only postgres` with `KH_SETUP_PG_ADMIN_DSN_FILE` set (it creates `kh_bi`), or create it as a Postgres administrator with `CREATE ROLE kh_bi NOLOGIN`. There is no rollback script for 0007 (it is for a fresh deploy). BI logins (`kh dataset bi-role`, off unless `KH_BI_ENABLED=true`) reach Postgres only from the BI network: allow that network in `pg_hba` and keep it closed to the rest.
3. `kh serve` does not check the schema. Run `kh setup apply --only postgres` (or `kh migrate`) with the new image before you restart anything.
4. Restart `kh serve`, the sync service and the panel.
5. `kh setup plan` expects exit 0; then run `kh reindex --check`.
6. `kh migrate` and the postgres step refuse a database that holds a migration the image does not ship, with `database predates the baseline; a fresh install is required` (`kh serve` itself checks nothing). An older image says the same after migration 0006; the rollback is in the [identity runbook](runbook-identity.md), "Moving from PrivacyFence".
7. The identity release (OIDC sign-in, directory, hub keys): follow the [identity runbook](runbook-identity.md), "Moving from PrivacyFence".
8. **The release that removed Git is a reset, not a migration.** Migration 0017 deletes the pilot documents (every document the Git path stored) and every record that is not a dataset row, with their chunks, plus the move tombstones; datasets, their rows and the usage log stay. **On a database with pilot data, back up first** (see "Backup and restore"), copy any document you still need out of the old Git repositories, and follow the [runbook](runbook.md), "Cut-over to the unified model". Hub keys without a policy are refused from the moment the release runs.
9. Without Docker: `pip install knowledge_hub-X.Y.Z-py3-none-any.whl`, then `kh setup plan --config kh.yaml`. The wheel does not pin its dependencies.

## Backup and restore

The backup is `deploy/backup-kh.sh`. The restore is in the [runbook](runbook.md), section "Backup and restore".

**What the script dumps.** `kh.records`, the dataset catalog (`kh.datasets`, `kh.columns`, `kh.saved_queries`, `kh.dataset_syncs`, `kh.bi_roles`) and every table of schema `kh_data`, plus a mirror of the S3 bucket. **It does not dump documents, their revisions or the audit log** (`kh.documents`, `kh.document_revisions`, `kh.audit_events`), and not hub keys, OAuth state, the policy tables (they come from `kh.yaml`) or the usage log.

**What an operator must do for documents.** Documents are re-fed: every document comes from an n8n workflow, so after a restore the workflows call `sync_document` again, and the documents come back as new revisions, published or waiting for approval again under their policy. What a restore therefore loses is the approval history (who approved which revision), the older revisions and the audit log. If that history matters, add `-t kh.documents -t kh.document_revisions -t kh.audit_events` to the `pg_dump` call of your copy of the script; the blob bucket is mirrored already, and the revision rows point at objects in it. This repository does not test that restore, so try it on a staging copy first. Otherwise accept re-feeding. Withdrawn documents are not re-fed.
