# Plan 112: Knowledge Hub as one self-contained product

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** An administrator exports the bundle from the release image with one `docker run`, edits two files in `/opt/knowledge-hub` (`deployment.yaml` for host settings, `config/kh.yaml` for governance), places the OIDC client secret files in `secrets/`, and runs `sudo /opt/knowledge-hub/khctl setup`. That one command generates the internal secrets, pulls the pinned images and the embedding model, starts PostgreSQL with pgvector, Garage and Ollama, creates the Garage layout, key and bucket, applies the migrations and the governance, starts the hub and prints a status that must be all `ok`. Day two is `khctl up|down|status|logs|backup|restore|upgrade <X.Y.Z>|rollback`.

**Scope:** New package `knowledge_hub.distribution` (configuration, rendering, secrets, Garage bootstrap, status, backup, restore) with the compose bundle and the POSIX `khctl` as package data of the hub image; `kh daily --every` and a jobs service, so scheduled maintenance is inside the product; a CI job that installs, backs up, resets and restores the real stack. The reverse proxy, the OIDC provider, n8n and the converter image build stay outside. `deploy/compose.example.yaml` and `deploy/backup-kh.sh` are removed; a hand-off doc tells the compose repository what to drop. No migration of an existing stack (owner: fresh install).

**Security:** `khctl` runs as root and writes generated secrets as files (0400, uid 10001); no secret is ever a variable. The PostgreSQL superuser password and the Garage admin token are mounted only into the one-off `kh-init` tool and their own component (PostgreSQL, Garage), never into the hub or the panel. Backups hold all knowledge and key hashes but no secret; they are 0600 root. Published ports default to loopback; any other address needs `public_bind: true`.

**Performance:** A backup stops the writers (hub, panel, directory, jobs) for its duration. Setup downloads the images and the 1.2 GB model once.

**Review focus:** the secret ownership and the kh-init-only credentials (3.4, 3.6); backup consistency and the restore order (3.9, 3.10); the release layout and upgrade/rollback (3.11); the Garage bootstrap against unconfirmed API details (3.7, 6).

## 1. Goal

The owner asked (issue [#112](https://github.com/tkcs-lab/knowledge-hub/issues/112)) that Knowledge Hub be distributed as one self-contained, independently deployable product with all its backend dependencies (the hub, PostgreSQL with pgvector, Ollama with the embedding model, Garage), with one distribution, one product version pinning every component, one setup command, one configuration entry point, one start and stop, one upgrade, one backup and restore and one health and status interface. The Compose definition, component versions, networks, volumes, service configuration and initialisation logic belong to this repository; the consuming infrastructure repository only deploys the product and wires its external integration points (OIDC, n8n, reverse proxy).

Owner decisions (board asks a-4def4c218fb651bf and a-284dcd2411eb1758, 2026-12-08):

- **entry `khctl`**: a POSIX shell script plus the compose bundle, both shipped inside the release image and exported with one `docker run`; the host needs only Docker with the compose plugin; the heavy logic runs in containers.
- **backup `full`**: the whole `kh` database, every Garage object and `kh.yaml`, in one archive with the product version, no secrets.
- **migrate `fresh`**: no import of an existing stack; a new install is re-fed by n8n.
- **expose `ports`**: hub and panel are published on a configurable host address, default `127.0.0.1:8080` and `127.0.0.1:8081`.
- **config `two-files`**: one install directory is the entry point: `deployment.yaml` (host settings, root-owned) next to `config/kh.yaml` (governance, as today) and `secrets/`, all checked by `khctl config check`.

Baseline: `main` at `e08bcd0` (plan 111, document processing, merged).

## 2. Current state

- **Deploy files.** `deploy/compose.example.yaml` has five services (`knowledge-hub`, `knowledge-hub-directory`, `knowledge-hub-panel`, `kh-convert`, `ollama`) and leaves PostgreSQL, the S3 store, the proxy and the timers to the operator (`docs/guides/deployment.md`, "What you deploy and what you bring"). Images are tags; only Ollama is pinned (`ollama/ollama:0.40.16`). The infrastructure repository `andras-tkcs/tkcs-work-compose` renders its own copy (see `docs/plans/58/compose-handoff.md`).
- **Setup.** `kh setup plan|apply` (`src/knowledge_hub/setup/cli.py:15-102`) runs the steps `postgres`, `labels`, `governance`, `ollama`, `s3` through `setup.steps.run` (`src/knowledge_hub/setup/steps.py:40-59`). The postgres step creates the roles, the database and the `vector` extension with an admin DSN read from `KH_SETUP_PG_ADMIN_DSN_FILE` (`setup/postgres.py:261-284`, `_apply_server`) and then migrates (`apply`, `setup/postgres.py:253-259`). The ollama step pulls the model through the Ollama service (`setup/ollama.py:54-65`), which cannot work on the internal network, so the guide pulls it with a one-off container (deployment.md, "First deploy"). The s3 step only creates a bucket with `--create-bucket` (`setup/s3.py:76-90`); Garage layout and keys are manual.
- **Backup.** `deploy/backup-kh.sh` dumps `kh.records`, the dataset catalog and `kh_data.*` with `--inserts` and mirrors the bucket with the `aws` CLI; documents, revisions, the audit log, hub keys and OAuth state are not backed up (runbook "Backup and restore").
- **Health.** `kh serve` answers `/healthz` (`src/knowledge_hub/app.py`); the panel runs nine checks (`src/knowledge_hub/panel/health.py`); `kh setup plan` is the drift alarm. There is no single status for the whole stack.
- **Scheduled jobs.** `kh daily` must be run by the operator's timer (deployment.md, "Scheduled jobs"); `kh directory sync --every 300` is the only built-in loop (pattern to copy).
- **Image.** `Dockerfile` installs the wheel and runs as uid 10001 (`USER kh`); package data comes from `[tool.setuptools.package-data]` in `pyproject.toml` (`migrations/*.sql`, `panel/static/*`, `review/static/*`). The release workflow `.github/workflows/release.yml` builds and pushes `ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z` (arm64 and amd64) and is a guarded path: no phase may edit it. The converter image `kh-convert` is built locally from `Dockerfile.convert` (deployment.md, "The converter").
- **CI.** `.github/workflows/ci.yml`: `lint`, `test (3.12)`, `test (3.13)`, `image`, `convert-image`. `release.yml` requires the first four by name and every other check green.
- **Tests that pin deploy files.** `tests/unit/test_deploy_files.py` checks `deploy/compose.example.yaml`, `deploy/backup-kh.sh`, `deploy/kh.example.yaml` and the `Dockerfile`; `tests/unit/test_import_boundary.py` keeps admin code out of `knowledge_hub.app` and `knowledge_hub.panel.app`.

## 3. Design

### 3.1 Shape

A multi-container Docker Compose project named `knowledge-hub`, owned by this repository, with upstream images for PostgreSQL, Garage and Ollama pinned by tag and digest, the hub image for the hub services, and two one-off tools (`kh-init`, `ollama-pull`) in the compose profile `tools` that `up` never starts. Rejected: one appliance container with a process supervisor (a 2.5 GB image, every component CVE becomes a hub rebuild, the hub would share a process space with the superuser and the Garage admin token); logic in host shell talking to `psql` and the Garage CLI (host tool versions leak in, untestable, contradicts the owner's "heavy logic in containers"). The Garage CLI was rejected for bootstrap because it prints tables, not a stable format, and needs `exec` into the container.

### 3.2 Install layout

Default home `/opt/knowledge-hub` (override: environment variable `KHCTL_HOME` for the `khctl` process only; it is not a secret).

```
/opt/knowledge-hub/
  khctl                       wrapper: exec "$(dirname "$0")/current/khctl" "$@"  (0755 root)
  current -> releases/X.Y.Z   symlink, switched atomically (ln -s + mv -T)
  releases/X.Y.Z/             compose.yaml, khctl, deployment.example.yaml, kh.example.yaml, VERSIONS.json
  deployment.yaml             host settings (0600 root)
  config/kh.yaml              governance (dir 0750, owner 10001:10001; file 0640 10001)
  secrets/                    0700 root; each file 0400, owner 10001:10001
  generated/                  0700 root; compose.env, hub.env, panel.env, directory.env, jobs.env, init.env,
                              convert.env, garage.toml, required-secrets.txt (all 0644 root, no secret values)
  backups/                    0700 root; kh-<version>-<UTC yyyymmddThhmmssZ>[-pre-upgrade].tar.gz (0600 root)
  .khctl.lock/                lock directory holding the file pid
  .previous                   release and pre-upgrade backup of the last upgrade (two lines: version, archive path)
```

Bootstrap of a host (the only command outside `khctl`):

```bash
sudo mkdir -p /opt/knowledge-hub
docker run --rm ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z distribution export | sudo tar -x -C /opt/knowledge-hub
sudo /opt/knowledge-hub/khctl setup
```

`kh distribution export` writes to stdout an uncompressed tar with the members `khctl` (the wrapper, mode 0755), `releases/<version>/compose.yaml` (0644), `releases/<version>/khctl` (0755), `releases/<version>/deployment.example.yaml`, `releases/<version>/kh.example.yaml`, `releases/<version>/VERSIONS.json` (0644). It never writes `current`; `khctl setup` creates `current` when it is missing and points it at the release that holds the running script (`$(dirname "$0")` resolved with `cd -P`), and `khctl upgrade` switches it. The wrapper text is exactly:

```sh
#!/bin/sh
# Knowledge Hub host command; the release in use is the target of current/.
exec "$(dirname "$0")/current/khctl" "$@"
```

### 3.3 Component versions (one source)

`src/knowledge_hub/distribution/versions.py`:

```python
from knowledge_hub import __version__

PRODUCT = __version__
HUB_IMAGE = f"ghcr.io/tkcs-lab/knowledge-hub:{__version__}"
POSTGRES_IMAGE = "pgvector/pgvector:0.8.7-pg16@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f"
POSTGRES_MAJOR = 16
GARAGE_IMAGE = "dxflrs/garage:v2.6.0@sha256:4b5a318fc9fe2fbec5d3af590eeafe05d83492e6411266fa0b9e215c20264013"
OLLAMA_IMAGE = "ollama/ollama:0.40.16@sha256:910d0d8107b538fb0894e63163eb195de0cc7aefcbc666dc62d3b18f71124592"
EMBED_MODEL = "bge-m3:567m"
EMBED_DIM = 1024
BUCKET = "kh-blobs"
S3_REGION = "garage"

def as_dict() -> dict[str, object]: ...   # every constant above, keys lower-case; written as VERSIONS.json
```

Sources (owner's research r-20261208-1 and r-20261208-2, 2026-12-08): Garage v2.6.0 index digest from `https://hub.docker.com/v2/repositories/dxflrs/garage/tags/v2.6.0`; pgvector 0.8.7-pg16 and Ollama 0.40.16 digests from the Docker Hub tag API (`https://hub.docker.com/v2/repositories/pgvector/pgvector/tags/0.8.7-pg16`); `bge-m3:567m` is the explicit tag of the same model as `bge-m3:latest` (`https://ollama.com/library/bge-m3/tags`). pgvector 1.0.0-pg16 was pushed on 2026-12-08 and is not used: the hub scans exactly without an index and gains nothing from a new major. The hub image is referenced by tag only (its own digest does not exist when the bundle is built). `compose.yaml` holds no version literal: every image comes from a variable of `generated/compose.env`, rendered from `versions.py`; a test compares them.

### 3.4 Secrets

Every secret is a file in `secrets/`, mounted by compose at `/run/secrets/<name>`, owner 10001:10001, mode 0400 (readable by the hub user, by Garage and by the PostgreSQL entrypoint, which run as root; not world-readable, which Garage refuses). `khctl` requires root (`id -u` is 0) because Docker access is root-equivalent and the files must be chowned. It refuses rootless Docker and user-namespace remapping, because the uid mapping breaks the ownership scheme (`docker info --format '{{.SecurityOptions}}'` contains `rootless` or `userns`).

Generated by `khctl setup` when missing (never overwritten), with `kh distribution gen-secret <kind>` run as `docker run --rm --network none <hub image> distribution gen-secret <kind>`:

| File | Kind | Format |
|---|---|---|
| `pg_superuser_password` | `password` | `secrets.token_urlsafe(32)` |
| `pg_kh_migrator`, `pg_kh_app`, `pg_kh_indexer`, `pg_kh_review` | `password` | same |
| `garage_rpc_secret` | `hex32` | `secrets.token_hex(32)` (64 hex characters) |
| `garage_admin_token` | `token` | `secrets.token_hex(32)` |
| `kh_s3_access_key` | `garage-key-id` | `"GK" + secrets.token_hex(12)` (GK and 24 hex characters) |
| `kh_s3_secret_key` | `garage-secret` | `secrets.token_hex(32)` |
| `kh_cursor_key`, `kh_review_key`, `kh_panel_session_key`, `kh_metrics_token`, `kh_convert_token` | `token` | `secrets.token_hex(32)` |

`gen-secret` prints the value and a newline to stdout and nothing else; `khctl` writes it to `secrets/<name>.tmp.$$` under `umask 077`, `chown 10001:10001`, `chmod 0400`, then `mv` to the final name (atomic).

External secrets, placed by the administrator (never generated): `kh_oidc_client_secret` (hub sign-in), `kh_panel_oidc_client_secret` (panel sign-in), `kh_directory_google_key`, `kh_directory_keycloak_secret`. `kh distribution render` writes `generated/required-secrets.txt`, one line `<file> <setting>` for each external secret the configuration needs (for example `kh_oidc_client_secret hub.oidc`); `khctl` checks each is a non-empty file and otherwise stops with `khctl: secrets/<file> is missing or empty (needed by <setting>)`, exit 2. For every external secret that is not required, `khctl` creates an empty placeholder (0400, 10001), so compose can mount every declared secret.

**Lost secrets.** When a generated secret file is missing and the volume `knowledge-hub_pgdata` or `knowledge-hub_garage-meta` exists (`docker volume inspect`), `khctl setup` stops with `khctl: secret <name> is missing but volume <volume> holds data; restore secrets/ from your copy, or run khctl reset --yes and restore a backup`, exit 2.

**Who mounts what.** `pg_superuser_password` and `garage_admin_token` are mounted only by `kh-init` (and `pg_superuser_password` by `postgres`, `garage_admin_token` and `garage_rpc_secret` by `garage`). The panel no longer mounts a setup admin DSN: it runs `setup plan`, which needs the migrator password only. `kh-init` builds the superuser DSN in memory (`host=postgres port=5432 user=postgres dbname=postgres password=<file content>`); no DSN file exists.

### 3.5 Configuration: `deployment.yaml`

Validated by `knowledge_hub.distribution.config.DeploymentConfig` (pydantic, every model `extra="forbid"`). Keys and defaults:

```yaml
version: 1                      # required, must be 1
hub:
  bind_address: 127.0.0.1       # IPv4 or IPv6 literal
  port: 8080                    # 1..65535
  public_url: null              # https URL without path; sign-in and the review page need it
  allowed_hosts: []             # extra host[:port] values for KH_ALLOWED_HOSTS
  oidc: null                    # {issuer, client_id, allowed_domains: [..], hosted_domains: [..]}; secret kh_oidc_client_secret
  review_page: false            # true needs public_url and oidc
  metrics: false                # true mounts kh_metrics_token
panel:
  enabled: false
  port: 8081
  public_url: null              # required when enabled
  oidc: null                    # required when enabled; secret kh_panel_oidc_client_secret
public_bind: false              # true allows a bind_address that is not loopback
directory:                      # non-secret provider settings; the provider itself is directory.provider in kh.yaml
  google_subject: null
  keycloak_url: null
  keycloak_realm: null
  keycloak_client_id: null
converter:
  image: null                   # e.g. kh-convert:0.11.0 built per docs/guides/deployment.md; null = no converter
resources:
  ollama_memory: 3g
  converter_memory: 7g
  postgres_shared_buffers: 256MB
backup:
  keep: 7                       # 1..365 archives kept in backups/ (pre-upgrade archives are never deleted)
```

Validation errors (exact texts, each printed as `deployment.yaml: <text>`, exit 2):

- `hub.bind_address <value> is not loopback; set public_bind: true to publish on it` (same for the panel, which shares `hub.bind_address`).
- `hub.review_page needs hub.public_url and hub.oidc`.
- `panel.enabled needs panel.public_url and panel.oidc`.
- `<path>.public_url must be an https URL without a path`.
- `<path>.oidc.hosted_domains is required for a Google issuer` (issuer host `accounts.google.com`).
- `<path>.oidc.allowed_domains must not be empty`.
- `directory provider google needs directory.google_subject` and `directory provider keycloak needs directory.keycloak_url, keycloak_realm and keycloak_client_id` (checked by `render`, which reads `directory.provider` from `kh.yaml`).
- pydantic's own errors as `<dotted location>: <message>` (unknown key: `<loc>: Extra inputs are not permitted`).

Values written into env files must not contain `$`, a quote, a backslash or a control character: `<path>: characters $ " ' \ and control characters are not allowed`.

`khctl config check` = render into a temporary directory, nothing else; exit 0 with `config: ok`.

### 3.6 Rendering and the compose bundle

`kh distribution render` reads a tar on stdin holding `deployment.yaml` and `config/kh.yaml` (`khctl` creates it with `tar -C "$HOME" -cf - deployment.yaml config/kh.yaml`), validates both (`load_config` for kh.yaml) and writes a tar to stdout with the files of `generated/`. `khctl` extracts it into `generated/` (after `rm -rf generated.new`, extract into `generated.new`, then swap). Every env file starts with `# generated by kh distribution render; do not edit` and holds `KEY='value'` lines.

`generated/compose.env` (compose interpolation): `KH_IMAGE`, `KH_POSTGRES_IMAGE`, `KH_GARAGE_IMAGE`, `KH_OLLAMA_IMAGE`, `KH_CONVERTER_IMAGE` (empty without converter), `KH_EMBED_MODEL`, `KH_BIND_ADDRESS`, `KH_HUB_PORT`, `KH_PANEL_PORT`, `KH_OLLAMA_MEMORY`, `KH_CONVERTER_MEMORY`, `KH_PG_SHARED_BUFFERS`, `KH_BACKUP_KEEP` (read by `khctl` from its own generated file, not by compose), `COMPOSE_PROFILES` (comma list of `panel` when panel enabled, `directory` when `kh.yaml` `directory.provider` is not `none`, `convert` when `converter.image` is set; empty otherwise). `KHCTL_IMAGE` in the environment of `khctl` replaces `KH_IMAGE` (CI and tests only; `khctl` then prints `khctl: using image <ref> from KHCTL_IMAGE` to stderr on every run).

`generated/hub.env`: `KH_ENV=prod`, `KH_DB_HOST=postgres`, `KH_DB_NAME=kh`, `KH_DB_*_PASSWORD_FILE` (migrator, app, indexer; review only with `review_page`), `KH_CONFIG_FILE=/etc/kh/kh.yaml`, `KH_EMBED_PROVIDER=ollama`, `KH_OLLAMA_URL=http://ollama:11434`, `KH_EMBED_MODEL=bge-m3:567m`, `KH_S3_ENDPOINT=http://garage:3900`, `KH_S3_BUCKET=kh-blobs`, `KH_S3_REGION=garage`, `KH_S3_ACCESS_KEY_FILE`, `KH_S3_SECRET_KEY_FILE`, `KH_CURSOR_KEY_FILE`, `KH_ALLOWED_HOSTS` (`knowledge-hub:8080`, `<bind_address>:<port>`, `localhost:<port>`, the public URL's host, then `hub.allowed_hosts`, comma-joined), and only when configured: `KH_PUBLIC_URL`, `KH_OIDC_ISSUER`, `KH_OIDC_CLIENT_ID`, `KH_OIDC_CLIENT_SECRET_FILE`, `KH_OIDC_ALLOWED_DOMAINS`, `KH_OIDC_HOSTED_DOMAINS`, `KH_REVIEW_KEY_FILE`, `KH_METRICS_TOKEN_FILE`, `KH_CONVERTER_URL=http://kh-convert:8090`, `KH_CONVERTER_TOKEN_FILE`. `panel.env`: the panel variables of today's compose example (`KH_PANEL_*`, `KH_PANEL_HUB_URL=http://knowledge-hub:8080`) plus the hub DB, S3, Ollama, config and cursor variables, no `KH_SETUP_*`. `directory.env`: `KH_ENV`, DB indexer, config, the `KH_DIRECTORY_*` settings of `deployment.yaml` and both credential file variables. `jobs.env`: DB (migrator, app and indexer password files: `kh daily` builds the full dependencies through `deps.build_deps`, which opens the app pool), config, S3, cursor. `init.env`: everything of `hub.env` without OIDC and review, plus `KH_DB_REVIEW_PASSWORD_FILE` always, `KH_DISTRIBUTION_SUPERUSER_PASSWORD_FILE=/run/secrets/pg_superuser_password`, `KH_DISTRIBUTION_GARAGE_ADMIN_URL=http://garage:3903`, `KH_DISTRIBUTION_GARAGE_ADMIN_TOKEN_FILE=/run/secrets/garage_admin_token`, `KH_DISTRIBUTION_PANEL=<true|false>`, `KH_DISTRIBUTION_CONVERTER=<true|false>`, `KH_DISTRIBUTION_PUBLIC_BIND=<true|false>`, `KH_DISTRIBUTION_IMAGE=<the KH_IMAGE of compose.env, or the image_override>`. `convert.env`: the `KHC_*` values of today's compose example with `KHC_TOKEN_FILE=/run/secrets/kh_convert_token`.

`generated/garage.toml` (no secret values):

```toml
metadata_dir = "/var/lib/garage/meta"
data_dir = "/var/lib/garage/data"
db_engine = "lmdb"
metadata_fsync = true
data_fsync = true
metadata_auto_snapshot_interval = "6h"
replication_factor = 1
rpc_bind_addr = "[::]:3901"
rpc_public_addr = "127.0.0.1:3901"
rpc_secret_file = "/run/secrets/garage_rpc_secret"

[s3_api]
s3_region = "garage"
api_bind_addr = "[::]:3900"

[admin]
api_bind_addr = "[::]:3903"
admin_token_file = "/run/secrets/garage_admin_token"
```

`src/knowledge_hub/distribution/bundle/compose.yaml` (`name: knowledge-hub`; `khctl` always runs `docker compose --project-directory "$HOME" -f "$HOME/current/compose.yaml" --env-file "$HOME/generated/compose.env"`, so relative paths resolve against the install directory). Every kh service keeps today's hardening: `read_only: true`, `tmpfs: [/tmp]`, `cap_drop: [ALL]`, `security_opt: ["no-new-privileges:true"]`, `restart: unless-stopped`.

| Service | Image | Profile | Networks | Ports | Secrets (beyond its env files) | Volumes |
|---|---|---|---|---|---|---|
| `postgres` | `${KH_POSTGRES_IMAGE}` | | `db` | | `pg_superuser_password` (`POSTGRES_PASSWORD_FILE`, `POSTGRES_USER=postgres`) | `pgdata:/var/lib/postgresql/data` |
| `garage` | `${KH_GARAGE_IMAGE}` | | `s3` | | `garage_rpc_secret`, `garage_admin_token` | `garage-meta:/var/lib/garage/meta`, `garage-data:/var/lib/garage/data`, `./generated/garage.toml:/etc/garage.toml:ro` |
| `ollama` | `${KH_OLLAMA_IMAGE}` | | `kh` | | | `ollama-models:/root/.ollama` |
| `knowledge-hub` | `${KH_IMAGE}` | | `db`, `s3`, `kh`, `convert`, `egress` | `${KH_BIND_ADDRESS}:${KH_HUB_PORT}:8080` | DB, S3, cursor, review, metrics, oidc, convert token | `./config:/etc/kh:ro` |
| `knowledge-hub-panel` | `${KH_IMAGE}`, `command: ["panel","serve","--port","8081"]` | `panel` | `db`, `s3`, `kh`, `egress` | `${KH_BIND_ADDRESS}:${KH_PANEL_PORT}:8081` | DB, S3, cursor, panel oidc, panel session | `./config:/etc/kh` (read-write, as today) |
| `knowledge-hub-directory` | `${KH_IMAGE}`, `command: ["directory","sync","--every","300"]` | `directory` | `db`, `egress` | | indexer, both directory credentials | `./config:/etc/kh:ro` |
| `knowledge-hub-jobs` | `${KH_IMAGE}`, `command: ["daily","--every","86400"]` | | `db`, `s3` | | migrator, app, indexer, S3, cursor | `./config:/etc/kh:ro` |
| `kh-convert` | `${KH_CONVERTER_IMAGE}` | `convert` | `convert` | | `kh_convert_token` | `mem_limit: ${KH_CONVERTER_MEMORY}`, `pids_limit: 256`, `cpus: 6`, `tmpfs: ["/tmp:size=1g,mode=1777"]` |
| `kh-init` | `${KH_IMAGE}`, `entrypoint: ["kh"]`, no `restart` | `tools` | `db`, `s3`, `kh` | | every generated secret | `./config:/etc/kh:ro`; backup and restore add a bind mount of `backups/.work-<stamp>` at `/work/<stamp>` |
| `ollama-pull` | `${KH_OLLAMA_IMAGE}`, `entrypoint: ["sh","-c"]`, command `ollama serve >/dev/null 2>&1 & until ollama list >/dev/null 2>&1; do sleep 1; done; ollama pull "$KH_EMBED_MODEL"`, `environment: {KH_EMBED_MODEL: ${KH_EMBED_MODEL}}`, no `restart` | `tools` | `egress` | | | `ollama-models:/root/.ollama` |

Healthchecks: `postgres` `["CMD-SHELL","pg_isready -U postgres -d postgres"]` (10s, 5s, 12, start 30s); `ollama` `["CMD","ollama","list"]`; `knowledge-hub` and the panel as in today's compose example; Garage has no shell, so it has no healthcheck and `kh-init` waits for it through the admin API. `knowledge-hub`, the panel and the directory `depends_on` `postgres: {condition: service_healthy}`; the hub also `garage: {condition: service_started}` and `ollama: {condition: service_healthy}`.

Networks: `db`, `s3`, `kh`, `convert` with `internal: true`; `egress` not internal (the hub and the panel publish their ports there: Docker publishes only on a non-internal network). Volumes: `pgdata`, `garage-meta`, `garage-data`, `ollama-models` (compose prefixes them with `knowledge-hub_`). Secrets: one top-level entry per file, `file: ./secrets/<name>`.

The `Dockerfile` is unchanged: the work directories are host bind mounts that `khctl` creates and chowns to 10001.

### 3.7 Garage bootstrap

`knowledge_hub.distribution.garage.GarageBootstrap` (name `garage`, a `setup.steps.Step`), httpx with bearer `garage_admin_token`, base `KH_DISTRIBUTION_GARAGE_ADMIN_URL`. Field names from the admin v2 spec (`https://garagehq.deuxfleurs.fr/api/garage-admin-v2.json`, info.version v2.6.0, read 2026-12-08). Every response is checked for the fields used; a missing one raises `GarageError("garage: unexpected response from <endpoint>: missing <field>")`; a non-2xx answer other than the documented "not found" raises `garage: <endpoint> answered <status>`.

1. Wait: `GET /v2/GetClusterHealth` every 2 s for at most 120 s until it answers 200 (connection errors count as not ready); then `garage: not reachable after 120 s`.
2. `GET /v2/GetClusterStatus` → `nodes` (list, exactly one element, else `garage: expected one node, found <n>`) → `nodes[0].id`.
3. `GET /v2/GetClusterLayout` → `version` (int), `roles` (list of objects with `id`). If no role has the node id: `POST /v2/UpdateClusterLayout` with `{"roles":[{"id":<id>,"zone":"kh","capacity":1000000000000,"tags":["kh"]}]}`, then `POST /v2/ApplyClusterLayout` with `{"version": <version + 1>}`; line `+ garage layout`. Otherwise line nothing.
4. Key: `GET /v2/GetKeyInfo?id=<access key id>`; 200 → nothing; 404 or 400 → `POST /v2/ImportKey` with `{"accessKeyId":<id>,"secretAccessKey":<secret>,"name":"knowledge-hub"}`; line `+ garage key knowledge-hub`.
5. Bucket: `GET /v2/GetBucketInfo?globalAlias=kh-blobs`; 200 → `id`; 404 or 400 → `POST /v2/CreateBucket` with `{"globalAlias":"kh-blobs"}` → `id`; line `+ bucket kh-blobs`.
6. `POST /v2/AllowBucketKey` with `{"bucketId":<id>,"accessKeyId":<key id>,"permissions":{"read":true,"write":true,"owner":false}}` every run (idempotent).

`plan()` does steps 1 to 5 read-only and returns the `+` lines it would add; `apply()` does all. The S3 key is imported, never created, so a failed run can be repeated: CreateKey shows its secret only once.

### 3.8 `kh distribution` commands

Dispatched from `src/knowledge_hub/cli.py` like `setup` (`if argv and argv[0] == "distribution"`), implemented in `src/knowledge_hub/distribution/cli.py`. Exit codes: 0 ok, 1 not ready or drift, 2 usage, settings or configuration error.

| Command | Where | What |
|---|---|---|
| `export` | any | the tar of 3.2 to stdout |
| `version` | any | prints `VERSIONS.json` content (`versions.as_dict()`, sorted keys) |
| `gen-secret <kind>` | `--network none` | 3.4 |
| `render` | `--network none`, stdin tar | 3.6 |
| `bootstrap` | `kh-init` | runs `GarageBootstrap` through `setup.steps.run(..., "apply")` |
| `setup [--only postgres]` | `kh-init` | builds the setup steps with `setup.cli.build_steps(settings, config, create_bucket=False, admin_dsn=<superuser DSN>)` and runs `apply` |
| `status [--json]` | `kh-init`, stdin: `docker compose ps --all --format json` output | 3.12 |
| `backup --dir /work/<name>` | `kh-init` | 3.9 |
| `restore-prepare --dir /work/<name>` / `restore-objects --dir /work/<name>` | `kh-init` | 3.10 |
| `verify --dir /work/<name>` | `kh-init` | manifest and checksums, 3.10 step 1 |

`setup.cli.build_steps` gains the keyword `admin_dsn: str | None = None`; when given, the postgres step uses it instead of reading `KH_SETUP_PG_ADMIN_DSN_FILE`. `kh setup` itself is unchanged.

### 3.9 Backup

`khctl backup [--pre-upgrade]`:

1. Lock; render; stop the writers: `docker compose stop knowledge-hub knowledge-hub-panel knowledge-hub-directory knowledge-hub-jobs` (a service of a disabled profile is skipped by compose). A shell `trap` on EXIT starts them again (`docker compose up -d --no-recreate <the four that are enabled>`) on every path.
2. `work=/opt/knowledge-hub/backups/.work-<stamp>`; `mkdir`, `chown 10001:10001`, `chmod 0700`. It is bind-mounted into `kh-init` at `/work/<stamp>` (the run adds `-v "$work:/work/<stamp>"`).
3. `docker compose exec -T postgres pg_dump -Fc -U postgres -d kh > "$work/db.dump"` (the dump runs inside the PostgreSQL container, so client and server versions match; local socket, as superuser, so row-level security does not hide rows).
4. `kh-init distribution backup --dir /work/<stamp>`: connects as superuser to `kh`; lists every object of the bucket (paginated `list_objects_v2`) and writes each to `objects/<6-digit index>` with `objects.json` = list of `{key, file, sha256, size, content_type}`; copies `/etc/kh/kh.yaml` to `config/kh.yaml`; checks references (below); records the `kh_bi_*` login roles (`SELECT rolname FROM pg_roles WHERE rolname ~ '^kh_bi_[a-z2-7]{10}$'`); writes `manifest.json`:

   ```json
   {"kind": "knowledge-hub-backup", "format": 1, "product_version": "X.Y.Z", "migration_head": "0023_rendition_hardening",
    "components": {...versions.as_dict()...}, "created_at": "<UTC ISO>", "bi_roles": [...], "objects": <n>,
    "members": {"db.dump": "<sha256>", "objects.json": "<sha256>", "config/kh.yaml": "<sha256>", "objects/000001": "<sha256>", ...}}
   ```

   `migration_head` is `max(name)` of `kh.schema_migrations` (the table `knowledge_hub.db.migrate` writes) without a trailing `.sql`.
   **Reference check:** every key in `SELECT blob_key FROM kh.records`, `SELECT blob_key FROM kh.document_revisions`, `SELECT blob_key FROM kh.uploads WHERE consumed_at IS NULL AND expires_at > now()` and `SELECT jsonb_path_query(artifacts, 'strict $.**.key') #>> '{}' FROM kh.renditions` must be in the copied set; else `backup: object <key> referenced by <table> is missing`, exit 1.
5. `khctl` writes `deployment.yaml` into the work directory as `reference/deployment.yaml` (information only, never applied), then `tar -C "$work" -czf backups/<name>.tar.gz .` under `umask 077`, removes the work directory, and deletes the oldest `kh-*-[0-9]*Z.tar.gz` archives beyond `backup.keep` (names ending `-pre-upgrade.tar.gz` are never deleted). It prints `backup: backups/<name>.tar.gz`.

Scheduled backups are a host timer calling `khctl backup` (documented; the product ships no host timer).

### 3.10 Restore and reset

`khctl restore <archive> --yes` (without `--yes`: `khctl: restore replaces every document, record and key; repeat with --yes`, exit 2):

1. Lock; extract the archive into `backups/.work-<stamp>` (chown 10001); `kh-init distribution verify --dir …`: `manifest.json` `kind` must be `knowledge-hub-backup` (`restore: not a knowledge-hub backup`), every member's sha256 must match (`restore: checksum mismatch for <member>`), `migration_head` must not be newer than the newest shipped migration (`restore: the backup holds migration <m>, newer than this release (<n>); install product <version> or newer first`, where `<version>` is the archive's `manifest.product_version`). Exit 1 on any.
2. Render; stop the four writers; `docker compose up -d --wait postgres garage`.
3. `kh-init distribution restore-prepare`: as superuser on database `postgres`: `DROP DATABASE IF EXISTS kh WITH (FORCE)`; then `PostgresStep.apply_server(create_extension=False)` (the public form of today's `_apply_server`, 3.13) recreates the roles with the current passwords and an empty database owned by `kh_migrator`; then `CREATE ROLE <r> NOLOGIN NOSUPERUSER NOBYPASSRLS` for every `manifest.bi_roles` entry that does not exist, printing `restore: bi role <r> recreated without login; recreate the login with kh dataset bi-role`.
4. `docker compose exec -T postgres pg_restore --exit-on-error --single-transaction -U postgres -d kh < "$work/db.dump"` (ownership kept: no `--no-owner`).
5. `kh-init distribution restore-objects`: puts every object of `objects.json` back under its key with its content type (plain `put_object`, overwriting), verifying sha256 first.
6. `config/kh.yaml` is copied to `config/kh.yaml.before-restore` and replaced by the archive's copy (owner 10001, 0640).
7. The setup sequence from step 9 of 3.11 (bootstrap, migrations forward, governance, start, status). Chunks are in the dump, so no requeue is needed.

`khctl reset --yes` (the only command that removes data): `docker compose down -v --remove-orphans`; it keeps `secrets/`, `config/`, `deployment.yaml` and `backups/`. Without `--yes`: `khctl: reset deletes every volume; repeat with --yes`, exit 2. `khctl down` never passes `-v`.

### 3.11 `khctl`

POSIX `sh` (`#!/bin/sh`, `set -eu`), no bash features, at most about 500 lines, no secret value ever on a command line or in a variable that is printed. Helpers: `release_image` (prints `$KHCTL_IMAGE` when set, else `ghcr.io/tkcs-lab/knowledge-hub:<v>` where `<v>` is the base name of the directory that holds the running script, `basename "$(cd -P "$(dirname "$0")" && pwd)"`; this is the `<hub image>` of 3.4 and 3.6 and works before `generated/` exists), `version_key <file> <key>` (reads an integer or string value from a `VERSIONS.json` with `sed -n 's/^ *"<key>": *"\{0,1\}\([^",]*\)"\{0,1\},\{0,1\}$/\1/p'`; `VERSIONS.json` is written by `json.dumps(versions.as_dict(), indent=1, sort_keys=True)`, so every key is on its own line), `die` (message to stderr, exit code), `compose` (the invocation of 3.6), `lock`/`unlock` (`mkdir "$HOME/.khctl.lock"`, pid file, removed by `trap` on EXIT; a held lock: `khctl: another khctl run holds <home>/.khctl.lock (pid <pid>); remove it if no khctl runs`, exit 2), `ensure_secret <name> <kind>`, `render`, `init_run` (`compose run --rm -T kh-init distribution …`).

Preconditions of every command but `version` and `help`: root (`khctl: run as root (sudo)`, exit 2); `docker compose version --short` at least 2.24 (`khctl: docker compose 2.24 or newer is required`, exit 2); not rootless and no userns remap (`khctl: rootless Docker and user namespace remapping are not supported`, exit 2).

| Command | Steps |
|---|---|
| `setup` | 1 lock. 2 create `current` if missing (3.2). 3 if `deployment.yaml` or `config/kh.yaml` is missing, copy it from `current/deployment.example.yaml` (0600 root) or `current/kh.example.yaml` (0640, 10001), print `khctl: wrote deployment.yaml and config/kh.yaml from the examples; edit them, then run khctl setup again`, exit 3. 4 render. 5 generated secrets (3.4, lost-secret check first), external secret check and placeholders. 6 `compose --profile tools pull`. 7 `compose stop ollama`; `compose run --rm ollama-pull`. 8 `compose up -d --wait postgres garage ollama`. 9 `init_run bootstrap`. 10 `init_run setup --only postgres`; when the profile `directory` is on, `compose run --rm knowledge-hub-directory directory sync --once`; `init_run setup`. 11 `compose up -d --wait --remove-orphans`. 12 `init_run status` with `compose ps --all --format json` on stdin; not exit 0: `khctl: setup finished but the status is not ok; see the lines above`, exit 1. Idempotent: a second run on a running product changes nothing and ends `ok`. |
| `up` | lock, render, `compose up -d --wait --remove-orphans` |
| `down` | lock, `compose down --remove-orphans` (volumes stay) |
| `restart` | `down` then `up` |
| `status [--json]` | render (no lock), step 12 of setup, passing `--json` |
| `logs [service]` | `compose logs --tail 200 [service]` |
| `backup` / `restore` / `reset` | 3.9, 3.10 |
| `upgrade <X.Y.Z>` | below |
| `rollback --yes` | below |
| `config check` | 3.5 |
| `version` | `current` release and `docker run --rm <image> distribution version` |

`upgrade <X.Y.Z>` (target must match `^[0-9]+\.[0-9]+\.[0-9]+$`, else `khctl: <arg> is not a version`, exit 2):

1. Lock. Refuse a target older than the current release (`upgrade: <target> is older than the installed <current>; downgrades go through khctl rollback`, exit 2) and the same version (`upgrade: <target> is already installed`, exit 0).
2. `docker pull ghcr.io/tkcs-lab/knowledge-hub:<target>` (or `KHCTL_IMAGE`); `rm -rf releases/.new-<target>`; extract the export into `releases/.new-<target>` (its members carry the prefixes `khctl` and `releases/<target>/`). Nothing outside `releases/.new-<target>` changes yet.
3. Render with the new image into `generated.check`; on failure remove `releases/.new-<target>` and `generated.check` and exit 2 with the render output. Compare `postgres_major` (`version_key`) of `current/VERSIONS.json` and `releases/.new-<target>/releases/<target>/VERSIONS.json`; different: remove both, `upgrade: PostgreSQL major changes from <a> to <b>; this upgrade needs a dump and restore (see the release notes)`, exit 2. Passed: `mv releases/.new-<target>/releases/<target> releases/<target>`, `mv releases/.new-<target>/khctl khctl` (the wrapper), `rm -rf releases/.new-<target> generated.check`.
4. `khctl backup --pre-upgrade` with the current release (archive `kh-<current>-<stamp>-pre-upgrade.tar.gz`).
5. Write `.previous` (two lines: current version, archive path). Switch `current` atomically: `ln -s releases/<target> current.new && mv -T current.new current`.
6. `exec "$HOME/current/khctl" setup` (the new script runs the setup sequence from step 4 on; `exec`, so the old script is no longer read).

`rollback --yes`: reads `.previous` (missing: `khctl: nothing to roll back`, exit 2); switches `current` to that release; runs `restore <archive> --yes` with that release's `khctl` (`exec`). Writes made after the upgrade are lost; n8n re-feeds them.

### 3.12 Status

`kh distribution status [--json]` prints one line per check, `ok|warn|fail <check>: <detail>`, and exits 1 when any is `fail`. `--json` prints `{"product_version": "...", "checks": [{"id","status","detail"}]}`. Checks, in this order:

| id | ok when | else |
|---|---|---|
| `containers` | every service of the enabled profiles (from stdin `compose ps` JSON, one object per line or a list) is `running`, and `healthy` where it has a healthcheck | `fail`: `<service> <state>` list |
| `images` | every running kh service's `Image` equals `KH_DISTRIBUTION_IMAGE` (init.env) | `fail`: `<service> runs <image>` |
| `database` | superuser connects to `kh`, extension `vector` exists | `fail` |
| `migrations` | `knowledge_hub.db.migrate.pending(migrator dsn)` is empty | `fail`: `<n> pending` |
| `setup` | `plan()` of the steps postgres (without admin DSN), labels, governance, ollama, s3 returns no `+ ~ - !` line | `fail`: the first three drift lines |
| `embedding` | `POST <KH_OLLAMA_URL>/api/embed` with model `KH_EMBED_MODEL` and input `status` answers one vector of length `versions.EMBED_DIM` (1024) | `fail`: `model <m> answers <n> dimensions, expected 1024` or the HTTP error |
| `garage` | `GarageBootstrap.plan()` returns no line and `GET /v2/GetClusterHealth` field `status` is `healthy` | `fail` |
| `hub` | `GET http://knowledge-hub:8080/healthz` answers `ok` | `fail` |
| `panel` | panel enabled: `GET http://knowledge-hub-panel:8081/healthz` answers `ok`; disabled: `n/a` (printed as `ok panel: disabled`) | `fail` |
| `exposure` | `public_bind` false | `warn`: `ports are published on a non-loopback address` |

Implementation: `knowledge_hub.distribution.status.run_status(settings, config, ps_json, http=None) -> list[dict]`, each check a small async function returning `{"id","status","detail"}` like `panel/health.py`; an exception becomes `fail` with `<ExceptionName>: <first 200 characters>` with secrets redacted by `setup.steps._message`'s pattern.

### 3.13 Changes to existing code

- `src/knowledge_hub/setup/postgres.py`: rename `_apply_server` to `apply_server(self, *, create_extension: bool = True) -> None` (public), keep the body; with `create_extension=False` skip the final `CREATE EXTENSION`. `apply` calls `apply_server()`.
- `src/knowledge_hub/setup/cli.py`: `build_steps(..., admin_dsn: str | None = None)` (3.8).
- `src/knowledge_hub/cli.py`: dispatch `distribution`; `daily` gains `--every SECONDS` (60 to 604800; outside: argparse error, exit 2). With `--every` the command builds the dependencies once and loops: run `_daily`, print its lines, then wait `SECONDS`; SIGTERM and SIGINT end the loop with exit 0. Mechanism (nothing in `src/` handles signals today): `loop.add_signal_handler(signal.SIGTERM, stop.set)` and the same for SIGINT on an `asyncio.Event` `stop`; the wait is `asyncio.wait_for(stop.wait(), SECONDS)` with `TimeoutError` meaning the next run. The jobs service has no config watcher and never exits 75: a `kh.yaml` change reaches it at `khctl restart`. A failed run prints `daily: <ExceptionName>: <message>` and the loop continues.
- `pyproject.toml` package-data: add `"distribution/bundle/*"`.
- `tests/unit/test_import_boundary.py`: `knowledge_hub.app` and `knowledge_hub.panel.app` do not import `knowledge_hub.distribution`.

### 3.14 Removed

`deploy/compose.example.yaml` and `deploy/backup-kh.sh` (with their tests in `tests/unit/test_deploy_files.py`): the product bundle replaces them. `deploy/kh.example.yaml` stays (release asset); `bundle/kh.example.yaml` is a byte-identical copy, checked by a test.

### 3.15 The spec change

New capability `distribution` in `openspec/changes/self-contained-distribution/specs/distribution/spec.md` (written with this plan). No existing capability is modified: `kh setup` keeps its behaviour, and `kh daily --every` is specified in the new capability.

### 3.16 The architecture change

`sysml/changes/self-contained-distribution/model/operations.sysml` (written with this plan); `tld ops sysml check --change self-contained-distribution` prints:

```
added part def Operations::Distribution
added dependency Operations::dependency(Distribution->Adapters::EmbedBlobs)
added dependency Operations::dependency(Distribution->Adapters::Persistence)
added dependency Operations::dependency(Distribution->AdminSetup)
```

### 3.17 Hand-off for the compose repository

`docs/plans/112/compose-handoff.md` (written in p8), for `andras-tkcs/tkcs-work-compose`: remove its `knowledge_hub` services, its PostgreSQL database and roles for the hub, its Garage bucket and key for the hub, the Ollama service and the `kh daily` timer; install the product with the three bootstrap commands of 3.2 from an Ansible task; template `deployment.yaml` and `config/kh.yaml`; place the four external secret files; point nginx upstreams at `127.0.0.1:8080` (hub) and `127.0.0.1:8081` (panel); add a daily `khctl backup` timer; fresh install, re-feed through n8n (owner decision). It is a hand-off, not an executed plan.

## 4. ADRs

none (the profile has no ADR directory; the decisions are recorded in section 3).

## 5. Manual steps

### Before implementation

None.

### After implementation

1. **ma1-staging-install** (about 45 minutes) on the arm64 staging host, from the feature branch:
   1. On the host: `git clone https://github.com/tkcs-lab/knowledge-hub.git && cd knowledge-hub && git checkout feature/self-contained-distribution`, then `docker build -t knowledge-hub:pr-112 .`. Every `khctl` command below carries `KHCTL_IMAGE=knowledge-hub:pr-112`, because the ghcr tag of this version is not published.
   2. `sudo mkdir -p /opt/knowledge-hub && docker run --rm knowledge-hub:pr-112 distribution export | sudo tar -x -C /opt/knowledge-hub`.
   3. `sudo KHCTL_IMAGE=knowledge-hub:pr-112 /opt/knowledge-hub/khctl setup`: it writes the two files and exits 3. Edit `deployment.yaml` (hub public URL, OIDC client id and domains, panel enabled with its own OIDC client) and `config/kh.yaml` (your groups, one document policy with `publish: approval`); put the client secrets into `/opt/knowledge-hub/secrets/kh_oidc_client_secret` and `kh_panel_oidc_client_secret` (`sudo install -m 0400 -o 10001 -g 10001 <file> <target>`); register `<public_url>/review/callback` and the panel callback `<panel public_url>/auth/callback` at the identity provider ([identity runbook](https://github.com/tkcs-lab/knowledge-hub/blob/feature/self-contained-distribution/docs/guides/runbook-identity.md)).
   4. Run `sudo KHCTL_IMAGE=knowledge-hub:pr-112 /opt/knowledge-hub/khctl setup` again; it must end with every status line `ok`.
   5. Point the staging nginx at `127.0.0.1:8080` and `127.0.0.1:8081`; sign in to the panel and to the review page.
   6. With `K='sudo KHCTL_IMAGE=knowledge-hub:pr-112 /opt/knowledge-hub/khctl'`: `$K backup`, `$K reset --yes`, `$K setup`, `$K restore <archive> --yes`: the approved document is back with its approval history.
   Report: `ma1-staging-install: pass|fail <step>`.
2. **ma2-compose-handoff** (about 15 minutes): read `docs/plans/112/compose-handoff.md` on the branch ([link](https://github.com/tkcs-lab/knowledge-hub/blob/feature/self-contained-distribution/docs/plans/112/compose-handoff.md)) and confirm the order fits `andras-tkcs/tkcs-work-compose`. Report: `ma2-compose-handoff: pass|fail <what is wrong>`.

## 6. Risks and open questions

- **Garage API details not confirmed** (research r-20261208-2 Unknowns): the query parameter names of `GetKeyInfo` and `GetBucketInfo`, and the `metadata_auto_snapshot_interval` value format. The p7 CI job is the contract test. A worker that sees the CI job fail at bootstrap fixes only the parser or the request named in the failing line and records it in the deviations file.
- **Image digests** come from the owner's research (Docker Hub tag API); a wrong digest makes `compose pull` fail in the p7 job (`manifest unknown`). The fix is the digest from `docker buildx imagetools inspect <image>:<tag>` in the CI log, recorded as a deviation.
- **The model is pinned by tag only** (`bge-m3:567m`): its registry digest was not confirmed. Accepted; status checks the dimension (1024).
- **Garage and `If-None-Match: *`**: whether Garage v2.6.0 answers 412 is unknown. Revision and artifact keys end in their own sha256, so an overwrite writes the same bytes; accepted, not tested.
- **Secrets as bind mounts**: compose does not document uid, gid or mode for file secrets outside swarm; the design does not rely on them (files are chowned on the host). Docker Desktop, rootless Docker and userns remap are refused.
- **Backup downtime** grows with the corpus (the object copy is the slow part). Above about 10 minutes an online mode is a new decision.
- **Backups are sensitive**: all knowledge, personal data, hub-key and token hashes. 0600 root; encryption at rest is not in scope.
- **The converter image is not published by the release** (release.yml is guarded): `converter.image` names an image the administrator builds as today. Publishing it is a follow-up for the owner (a release.yml change).
- **CI cost and release timing**: the p7 job downloads about 2 GB (images and model) on each run and is not in release.yml's required list; a failure still blocks a release through the "Checks not green" step, and while it runs (up to 60 minutes after a push to main) release.yml refuses because the check is not completed. The runbook's "Releasing" section (p8) says to wait for the `distribution` job before starting a release.
- **Hosts with SELinux** may need `:z` on bind mounts; not handled; `khctl status` shows the container failing.
- **A worker cannot run Docker** in its session: phases p4 to p6 test `khctl` with a fake `docker` on `PATH`; the real run is p7's CI job, which runs on the pull request. If the PR's `distribution` job fails, the fix round fixes it.

## Implementation manifest

```yaml
plan_slug: self-contained-distribution
feature_branch: feature/self-contained-distribution
tracking_issue: 112
spec_change: self-contained-distribution
sysml_change: self-contained-distribution
max_parallel: 2
manual_before: []
manual_after:
  - id: ma1-staging-install
    title: "Install the product from the branch on the arm64 staging host with real OIDC, then back up, reset and restore"
    why: "CI runs amd64 without sign-in; only a real host, identity provider and nginx prove the published ports, the callbacks and the restored approval history"
  - id: ma2-compose-handoff
    title: "Confirm the compose hand-off order for andras-tkcs/tkcs-work-compose"
    why: "This repository cannot see the compose repository's roles and timers"
verify_after_merge:
  - .venv/bin/python -m pytest -q -k distribution
  - .venv/bin/python -m pytest -q -k khctl
final_checks:
  - "`tld plan deviations check --file docs/plans/112/deviations.md --plan docs/plans/112/plan.md --all` exits 0"
  - "CHANGELOG.md has entries under `## [Unreleased]` and no new version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `openspec/changes/self-contained-distribution` does not exist"
  - "`tld ops sysml render --check --profile .tld/toolkit.yaml` and `tld ops sysml check --profile .tld/toolkit.yaml` exit 0 and `sysml/changes/self-contained-distribution` does not exist"
  - "`test ! -e deploy/compose.example.yaml && test ! -e deploy/backup-kh.sh` exits 0"
  - "`.venv/bin/python -m pytest -q` passes with Postgres from scripts/ensure_test_pg.sh"
phases:
  - id: p1-deployment-config
    title: "distribution package: versions, deployment.yaml model, render, gen-secret"
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/distribution/__init__.py
      - src/knowledge_hub/distribution/versions.py
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/secrets.py
      - src/knowledge_hub/distribution/cli.py
      - src/knowledge_hub/cli.py
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_secrets.py
      - tests/unit/test_import_boundary.py
    brief: |
      Read first: README.md, docs/reference/configuration.md, docs/plans/112/plan.md sections 3.3 to 3.6, 3.8 and 3.13
      1. src/knowledge_hub/distribution/__init__.py: a one-line docstring. versions.py exactly as plan 3.3, with
         `as_dict()` returning the constants as a dict with lower-case keys (product, hub_image, postgres_image,
         postgres_major, garage_image, ollama_image, embed_model, embed_dim, bucket, s3_region).
      2. config.py: pydantic `DeploymentConfig` and its sub-models with every key, default and validation of plan
         3.5, `model_config = ConfigDict(extra="forbid")` on each model, and
         `load_deployment(text: str) -> DeploymentConfig` that raises `DeploymentError` (a ValueError) whose lines are
         `deployment.yaml: <text>` with the exact texts of plan 3.5 (pydantic errors as `<dotted loc>: <msg>`).
         Loopback means `ipaddress.ip_address(value).is_loopback`. Reuse the https-without-path rule of
         `knowledge_hub.settings` (read how `KH_PUBLIC_URL` is checked there and call or copy that check).
      3. render.py: `render(deployment: DeploymentConfig, kh: KhConfig, *, image_override: str | None = None)
         -> dict[str, str]` returning file name -> content for every file of plan 3.6 (compose.env, hub.env,
         panel.env, directory.env, jobs.env, init.env, convert.env, garage.toml, required-secrets.txt), with the
         header line and `KEY='value'` lines; reject unsafe values with the plan 3.5 text; the directory checks of
         plan 3.5 read `kh.directory.provider`. `render_tar(stdin: BinaryIO, stdout: BinaryIO) -> int` reads the
         input tar (members `deployment.yaml`, `config/kh.yaml`; any other member or a missing one:
         `render: the input tar must hold deployment.yaml and config/kh.yaml`, exit 2), writes the output tar,
         returns 0 or prints errors to stderr and returns 2. kh.yaml is parsed with `knowledge_hub.config` (find the
         function that loads from text or write the text to a tempfile and call `load_config`).
      4. secrets.py: `generate(kind: str) -> str` for the kinds of plan 3.4 (unknown kind: ValueError
         `gen-secret: unknown kind <kind>`).
      5. cli.py: `main(argv) -> int` with argparse subcommands `render`, `gen-secret <kind>`, `version`
         (later phases add more; keep one function per subcommand). src/knowledge_hub/cli.py: dispatch
         `distribution` like `setup` (lazy import) and add a `distribution` help entry to the subparser list.
      6. Tests (unit marker): test_distribution_config.py one test per rule of plan 3.5, including
         test_unknown_key_refused, test_non_loopback_needs_public_bind, test_review_page_needs_oidc,
         test_panel_enabled_needs_oidc, test_unsafe_characters_refused. test_distribution_render.py:
         test_compose_env_images_come_from_versions, test_profiles_follow_config (panel, directory from kh.yaml,
         convert), test_optional_oidc_keys_absent_when_off, test_required_secrets_lists_external_files,
         test_allowed_hosts, test_garage_toml_has_no_secret_values, test_jobs_env_has_app_password (jobs.env names
         KH_DB_MIGRATOR_PASSWORD_FILE, KH_DB_APP_PASSWORD_FILE and KH_DB_INDEXER_PASSWORD_FILE),
         test_init_env_names_distribution_image, test_render_tar_round_trip,
         test_render_tar_rejects_extra_member. test_distribution_secrets.py: formats and lengths per kind,
         test_garage_key_id_format (`^GK[0-9a-f]{24}$`). test_import_boundary.py: add
         test_app_import_leaves_distribution_out and test_panel_app_import_leaves_distribution_out (copy the
         existing subprocess pattern).
      7. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
      Stop with status=blocked if `knowledge_hub.config` has no way to validate kh.yaml text without the
      database, or if the settings module has no reusable public-URL rule and copying it would change its text.
    acceptance:
      - "Scenario 'Unknown key refused': test_unknown_key_refused passes"
      - "Scenario 'Non-loopback address needs public_bind': test_non_loopback_needs_public_bind passes"
      - "Scenario 'Component versions come from the product': test_compose_env_images_come_from_versions passes"
      - "Scenario 'Profiles follow the configuration': test_profiles_follow_config passes"
      - "`.venv/bin/python -m pytest -q tests/unit/test_import_boundary.py` passes"
      - "`.venv/bin/python -m pytest -q -m unit` passes"

  - id: p2-bundle
    title: "Compose bundle as package data, export, kh daily --every, jobs service"
    depends_on: [p1-deployment-config]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - src/knowledge_hub/distribution/bundle/kh.example.yaml
      - src/knowledge_hub/distribution/cli.py
      - src/knowledge_hub/cli.py
      - pyproject.toml
      - tests/unit/test_distribution_bundle.py
      - tests/unit/test_cli_daily_every.py
    brief: |
      Read first: README.md, docs/guides/deployment.md, docs/plans/112/plan.md sections 3.2, 3.4, 3.6 and 3.13
      1. bundle/compose.yaml exactly per plan 3.6 (services table, healthchecks, depends_on, networks, volumes,
         top-level secrets `file: ./secrets/<name>` for every secret of plan 3.4, hardening on kh services, every
         image from a variable). Copy the environment-free service blocks and healthchecks of
         deploy/compose.example.yaml; services read their variables only through `env_file: ./generated/<x>.env`.
      2. bundle/deployment.example.yaml: every key of plan 3.5 with its default and a short comment.
         bundle/kh.example.yaml: `cp deploy/kh.example.yaml` byte for byte.
      3. pyproject.toml: add "distribution/bundle/*" to package-data. The Dockerfile stays unchanged.
      4. distribution/cli.py: `export` writes the tar of plan 3.2 to stdout (bundle files read with
         importlib.resources; the `khctl` member of releases/<version>/ is added by p4: until then export skips a
         missing bundle/khctl silently, and the wrapper text is a module constant). `version` already exists.
      5. src/knowledge_hub/cli.py: `daily --every SECONDS` per plan 3.13, with the signal mechanism written there
         (the loop shape of `run_every` in src/knowledge_hub/directory/sync.py is a guide; it has no signal handling
         and its config watcher is not copied).
      6. tests/unit/test_distribution_bundle.py: test_internal_networks (every network but egress internal),
         test_no_secret_values (copy the pattern of test_compose_example_has_no_secret_values in
         tests/unit/test_deploy_files.py), test_compose_has_no_version_literal (no `:` followed by a digit in any
         `image:` value; every image is `${...}`), test_superuser_and_admin_token_only_in_init (no service but
         kh-init, postgres, garage lists pg_superuser_password or garage_admin_token; the panel lists neither),
         test_tools_profile (kh-init and ollama-pull have profiles [tools]), test_ports_templated,
         test_every_secret_declared, test_kh_example_copy_identical, test_export_tar_members (members and modes of
         plan 3.2), test_bundle_is_package_data (importlib.resources finds compose.yaml).
         tests/unit/test_cli_daily_every.py: test_daily_every_range (59 and 604801 exit 2), test_daily_every_loops
         (monkeypatch the daily run; SECONDS patched short; two iterations then `stop` set; exit 0).
      7. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
      Stop with status=blocked if compose interpolation of `${KH_BIND_ADDRESS}` inside `ports:` cannot be
      expressed in the long or short port syntax as written in plan 3.6.
    acceptance:
      - "Scenario 'Superuser credential only in the init tool': test_superuser_and_admin_token_only_in_init passes"
      - "Scenario 'Export writes the install layout': test_export_tar_members passes"
      - "Scenario 'Daily runs on its interval': test_daily_every_loops passes"
      - "`.venv/bin/python -m pytest -q tests/unit/test_distribution_bundle.py tests/unit/test_cli_daily_every.py` passes"
      - "`.venv/bin/python -m pytest -q -m unit` passes"

  - id: p3-garage-status
    title: "Garage bootstrap, kh-init setup and the consolidated status"
    depends_on: [p2-bundle]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/garage.py
      - src/knowledge_hub/distribution/status.py
      - src/knowledge_hub/distribution/cli.py
      - src/knowledge_hub/setup/cli.py
      - tests/unit/test_distribution_garage.py
      - tests/unit/test_distribution_status.py
      - tests/unit/test_setup_cli.py
    brief: |
      Read first: README.md, docs/reference/configuration.md, docs/plans/112/plan.md sections 3.7, 3.8, 3.12 and 3.13
      1. garage.py: `GarageBootstrap` and `GarageError` exactly per plan 3.7 (httpx.AsyncClient; constructor takes
         admin url, token, key id, key secret and an optional `transport` for tests, like OllamaStep in
         src/knowledge_hub/setup/ollama.py). Field checks fail closed with the plan's texts.
      2. setup/cli.py: `build_steps(..., admin_dsn: str | None = None)` per plan 3.8. Extend
         tests/unit/test_setup_cli.py with test_build_steps_uses_given_admin_dsn.
      3. status.py: `run_status` and the checks of plan 3.12, each an async function, httpx with optional
         transport; text and JSON output functions.
      4. distribution/cli.py: subcommands `bootstrap`, `setup [--only postgres]`, `status [--json]` per plan 3.8;
         settings from `load_settings()`, the superuser DSN built in memory from
         `KH_DISTRIBUTION_SUPERUSER_PASSWORD_FILE` (read the env var with os.environ; it is a file path).
         The admin URL and token file come from `KH_DISTRIBUTION_GARAGE_ADMIN_URL` and
         `KH_DISTRIBUTION_GARAGE_ADMIN_TOKEN_FILE`, the key id and secret from `KH_S3_ACCESS_KEY_FILE` and
         `KH_S3_SECRET_KEY_FILE`.
      5. tests/unit/test_distribution_garage.py with httpx.MockTransport: test_fresh_cluster_bootstraps (layout,
         import, bucket, allow requests and bodies exactly as plan 3.7), test_bootstrap_twice_changes_nothing,
         test_missing_field_fails_closed (`garage: unexpected response from /v2/GetClusterStatus: missing nodes`),
         test_two_nodes_refused, test_plan_is_read_only (no POST). tests/unit/test_distribution_status.py:
         test_all_ok_exit_0, test_failing_container_exit_1, test_json_output_shape, test_public_bind_warns,
         test_embedding_dimension_checked (MockTransport answering 768 dimensions gives `fail embedding`),
         test_exception_becomes_fail_with_redacted_detail (fake checks; no database).
      6. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
      Stop with status=blocked if `knowledge_hub.db.migrate.pending` does not exist under that name.
    acceptance:
      - "Scenario 'Bootstrap twice changes nothing': test_bootstrap_twice_changes_nothing passes"
      - "Scenario 'Unexpected admin answer fails closed': test_missing_field_fails_closed passes"
      - "Scenario 'Failing component sets exit 1': test_failing_container_exit_1 passes"
      - "Scenario 'Machine-readable status': test_json_output_shape passes"
      - "`.venv/bin/python -m pytest -q tests/unit/test_distribution_status.py -k test_embedding_dimension_checked` passes"
      - "`.venv/bin/python -m pytest -q -m unit` passes"

  - id: p4-khctl-core
    title: "khctl: setup, up, down, status, logs, config check, reset, secrets and lock"
    depends_on: [p2-bundle]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/bundle/khctl
      - tests/unit/test_khctl.py
      - tests/support/fake_docker.sh
    brief: |
      Read first: README.md, docs/plans/112/plan.md sections 3.2, 3.4, 3.6, 3.10 (reset only) and 3.11
      1. bundle/khctl: POSIX sh per plan 3.11 with the helpers `release_image` and `version_key` exactly as written there (every
         `docker run <hub image>` uses `release_image`), the commands setup, up, down, restart, status, logs,
         config check, reset, version, help, the preconditions, lock, ensure_secret, the lost-secret check, the
         external secret check and placeholders, render (plan 3.6 invocation) and every message of plan 3.11 and
         3.4 verbatim. backup, restore, upgrade and rollback print `khctl: <command> is not available yet` and exit
         2 (p5 and p6 replace them). Mode 0755 in git (`git update-index --chmod=+x`).
         For tests the script honours `KHCTL_HOME`, `KHCTL_IMAGE` and two test hooks only: `KHCTL_UID` (replaces
         `id -u`) and `KHCTL_CHOWN` (replaces `chown`, default `chown`); document both in a comment as test-only.
      2. tests/support/fake_docker.sh: a POSIX sh `docker` stand-in that appends its argv (one line, words joined
         by a space) to `$FAKE_DOCKER_LOG` and answers: `compose version --short` -> `2.29.0`; `info` -> a line
         without rootless; `volume inspect` -> exit 1 unless `$FAKE_DOCKER_VOLUMES` names the volume;
         `run ... distribution gen-secret <kind>` -> `secret-<kind>`; `run ... distribution render` -> a tar with
         the files of plan 3.6 (build it with `tar` from fixed contents; required-secrets.txt from
         `$FAKE_REQUIRED_SECRETS`); `compose ... run ... distribution status` -> exit `${FAKE_STATUS_EXIT:-0}`;
         everything else exit 0.
      3. tests/unit/test_khctl.py (unit marker; skip the module when `sh` is missing): run khctl with
         `env -i PATH=<fake dir>:/usr/bin:/bin KHCTL_HOME=<tmp> KHCTL_UID=0 KHCTL_CHOWN=true ...`.
         test_syntax (`sh -n`), test_not_root_refused, test_first_run_writes_examples_and_exits_3,
         test_generated_secrets_are_kept (a second run does not call gen-secret for an existing file),
         test_lost_secret_with_data_refused, test_missing_external_secret_named, test_setup_order (the logged
         docker calls follow plan 3.11 steps 6 to 12 in order), test_setup_fails_when_status_fails,
         test_lock_refuses_second_run, test_reset_needs_yes, test_down_never_removes_volumes (no `-v`),
         test_no_secret_on_command_line (no logged line contains a generated value),
         test_release_image_from_directory (no KHCTL_IMAGE: gen-secret runs `ghcr.io/tkcs-lab/knowledge-hub:<dir name>`),
         test_version_key_reads_versions_json.
      4. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
      Stop with status=blocked if a step of plan 3.11 needs a bash feature.
    acceptance:
      - "Scenario 'First run writes examples and stops': test_first_run_writes_examples_and_exits_3 passes"
      - "Scenario 'Generated secrets are kept': test_generated_secrets_are_kept passes"
      - "Scenario 'Lost secrets with existing data refused': test_lost_secret_with_data_refused passes"
      - "Scenario 'Missing external secret named': test_missing_external_secret_named passes"
      - "Scenario 'Setup ends ready': test_setup_order and test_setup_fails_when_status_fails pass"
      - "Scenario 'Concurrent run refused': test_lock_refuses_second_run passes"
      - "`.venv/bin/python -m pytest -q tests/unit/test_khctl.py` passes"

  - id: p5-backup-restore
    title: "Full backup and restore"
    depends_on: [p3-garage-status, p4-khctl-core]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/backup.py
      - src/knowledge_hub/distribution/restore.py
      - src/knowledge_hub/distribution/cli.py
      - src/knowledge_hub/setup/postgres.py
      - src/knowledge_hub/distribution/bundle/khctl
      - tests/unit/test_distribution_backup.py
      - tests/integration/test_distribution_restore.py
      - tests/unit/test_khctl.py
      - tests/support/fake_docker.sh
    brief: |
      Read first: README.md, docs/guides/runbook.md section "Backup and restore", docs/plans/112/plan.md sections 3.9, 3.10 and 3.13
      1. setup/postgres.py: `apply_server(self, *, create_extension: bool = True)` per plan 3.13; `apply` calls it.
         The existing tests (tests/integration/test_setup_postgres.py) stay green unchanged.
      2. backup.py: `backup(dir: Path, settings, superuser_dsn, s3_client) -> int` per plan 3.9 step 4 (objects,
         objects.json, config copy, reference check with the four queries verbatim, bi roles, manifest).
         `migration_head` is `SELECT max(name) FROM kh.schema_migrations` with a trailing `.sql` removed; the
         newest shipped one is the last name of `knowledge_hub.db.migrate._migration_files()`, compared the same way.
      3. restore.py: `verify(dir) -> int`, `prepare(dir, settings, config, superuser_dsn) -> int`,
         `restore_objects(dir, s3_client) -> int` per plan 3.10 steps 1, 3 and 5 with the exact messages.
      4. distribution/cli.py: subcommands `backup`, `verify`, `restore-prepare`, `restore-objects`.
      5. bundle/khctl: replace the `backup` and `restore` stubs per plan 3.9 and 3.10 (a trap restarts the writers;
         retention keeps the `KH_BACKUP_KEEP` newest regular archives, read with
         `sed -n "s/^KH_BACKUP_KEEP='\([0-9]*\)'$/\1/p" "$KHCTL_HOME/generated/compose.env"`; pre-upgrade archives are never deleted).
         Extend tests/support/fake_docker.sh for `exec -T postgres pg_dump` (writes `dump`) and `pg_restore`.
      6. Tests: tests/unit/test_distribution_backup.py (S3 stub object with list/get/put and a fake connection
         class that answers the reference and role queries from fixed rows; no database): test_manifest_lists_every_member,
         test_missing_object_fails_backup, test_verify_rejects_checksum_mismatch,
         test_verify_rejects_newer_migration, test_verify_rejects_foreign_archive.
         tests/integration/test_distribution_restore.py (copy fixtures of tests/integration/test_setup_postgres.py):
         test_prepare_recreates_empty_database_and_roles, test_bi_roles_recreated_without_login,
         test_reference_check_on_real_schema (the four reference queries of plan 3.9 run against the migrated test
         database and find a missing object), test_restore_round_trip (pg_dump -Fc of a database with a document, a revision, a hub key and an audit
         event via `pg_dump` and `pg_restore` binaries when present, else skip with reason "pg tools missing").
         tests/unit/test_khctl.py: test_backup_restarts_writers_after_failure, test_restore_needs_yes,
         test_backup_retention_keeps_pre_upgrade.
      7. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`.
      Stop with status=blocked if `kh.schema_migrations.name` does not sort in migration order.
    acceptance:
      - "Scenario 'Backup archive contents': test_manifest_lists_every_member passes"
      - "Scenario 'Missing object fails the backup': test_missing_object_fails_backup passes"
      - "Scenario 'Writers restarted after a failure': test_backup_restarts_writers_after_failure passes"
      - "Scenario 'Restore of a newer backup refused': test_verify_rejects_newer_migration passes"
      - "Scenario 'Restore brings back documents and keys': test_restore_round_trip passes"
      - "Scenario 'BI roles recreated without login': test_bi_roles_recreated_without_login passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p6-upgrade
    title: "khctl upgrade and rollback over the release layout"
    depends_on: [p5-backup-restore]
    complexity: S
    touches:
      - src/knowledge_hub/distribution/bundle/khctl
      - tests/unit/test_khctl_upgrade.py
      - tests/support/fake_docker.sh
    brief: |
      Read first: README.md, docs/plans/112/plan.md sections 3.2 and 3.11 (upgrade, rollback)
      1. bundle/khctl: replace the `upgrade` and `rollback` stubs per plan 3.11 with the exact messages; the
         switch of `current` is `ln -s releases/<v> current.new && mv -T current.new current`; the final step is
         `exec "$KHCTL_HOME/current/khctl" setup`.
      2. tests/support/fake_docker.sh: `pull` exit 0; `run ... distribution export` writes a tar of a release
         `$FAKE_EXPORT_VERSION` (khctl copy of the repository file, compose.yaml, examples, VERSIONS.json with
         `postgres_major` from `$FAKE_PG_MAJOR`, default 16).
      3. tests/unit/test_khctl_upgrade.py: test_downgrade_refused, test_same_version_is_noop,
         test_invalid_config_aborts_before_change (render exit 2: `current`, the wrapper `khctl` and `releases/`
         unchanged, no backup call),
         test_postgres_major_change_refused, test_pre_upgrade_backup_before_switch (log order),
         test_current_switched_and_setup_run, test_rollback_without_previous, test_rollback_restores_archive.
      4. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`.
    acceptance:
      - "Scenario 'Downgrade refused': test_downgrade_refused passes"
      - "Scenario 'Invalid configuration aborts before any change': test_invalid_config_aborts_before_change passes"
      - "Scenario 'Backup before the switch': test_pre_upgrade_backup_before_switch passes"
      - "`.venv/bin/python -m pytest -q tests/unit/test_khctl_upgrade.py` passes"

  - id: p7-ci-e2e
    title: "CI job distribution: install, ingest, back up, reset, restore the real stack"
    depends_on: [p6-upgrade]
    complexity: M
    touches:
      - .github/workflows/ci.yml
      - scripts/ci_distribution.sh
      - scripts/ci_distribution_check.py
      - tests/fixtures/distribution/kh.ci.yaml
      - tests/fixtures/distribution/deployment.ci.yaml
    brief: |
      Read first: README.md, docs/guides/governance.md (Example 1), docs/plans/112/plan.md sections 3.2, 3.9 to 3.12 and 6
      1. tests/fixtures/distribution/kh.ci.yaml: deploy/kh.example.yaml plus a record policy `ci-records` (group
         `all`, kind record, sources [ci], authority unverified) copied from Example 1 of docs/guides/governance.md.
         deployment.ci.yaml: defaults (panel disabled, no OIDC, no converter).
      2. scripts/ci_distribution.sh (bash, `set -euo pipefail`): build `knowledge-hub:ci`; `export` into
         `$RUNNER_TEMP/kh`; copy the fixtures to `deployment.yaml` and `config/kh.yaml`; `sudo KHCTL_HOME=...
         KHCTL_IMAGE=knowledge-hub:ci khctl setup` twice (the second must change nothing and end ok);
         `khctl status --json`; create a key in the hub container
         (`docker compose ... exec -T knowledge-hub kh key create --group all --tools ingest_record,search
         --name ci --policy ci-records --out /tmp/ci.key` then `cat`; the key never goes to the log: `::add-mask::`);
         `scripts/ci_distribution_check.py ingest`; `check search` (finds the record); `khctl backup`;
         `khctl reset --yes`; `khctl setup`; `khctl restore <archive> --yes`; `check search` again (same key
         works: hub keys are in the backup); `khctl down`. On failure print `khctl status` and
         `docker compose logs --tail 200`.
      3. scripts/ci_distribution_check.py: uses `mcp.client.streamable_http` from the dev venv against
         `http://127.0.0.1:8080/mcp` with `Authorization: Bearer <key>` (key from a file argument); `ingest` calls
         `ingest_record` (source `ci`, source_ref `ci-1`, a short body), `search` calls `search` for a word of the
         body and exits 1 when no hit has source_ref `ci-1`.
      4. .github/workflows/ci.yml: job `distribution` on ubuntu-24.04, timeout 60, no `if:` and no path filter,
         checkout with persist-credentials false, setup-python 3.12, `pip install -e ".[dev]"`, then
         `bash scripts/ci_distribution.sh`. Do not edit .github/workflows/release.yml. The pull request names
         ci.yml under Security.
      5. The worker cannot run Docker: check `bash -n scripts/ci_distribution.sh`, `python -m py_compile`, ruff,
         and `.venv/bin/python -m pytest -q -m unit`. The job runs on the pull request.
      Stop with status=blocked if `mcp.client.streamable_http` does not exist in the pinned mcp version.
    acceptance:
      - "`bash -n scripts/ci_distribution.sh` exits 0"
      - "`grep -n '^  distribution:' .github/workflows/ci.yml` matches"
      - "`git diff --quiet origin/main -- .github/workflows/release.yml` exits 0"
      - "`.venv/bin/python -m pytest -q -m unit` passes"

  - id: p8-docs
    title: "Product install guide, runbook, configuration, hand-off; remove the old deploy example"
    depends_on: [p6-upgrade]
    complexity: M
    touches:
      - docs/guides/deployment.md
      - docs/guides/runbook.md
      - docs/guides/document-processing.md
      - docs/reference/configuration.md
      - README.md
      - docs/plans/112/compose-handoff.md
      - deploy/compose.example.yaml
      - deploy/backup-kh.sh
      - tests/unit/test_deploy_files.py
    brief: |
      Read first: README.md, docs/README.md, docs/guides/deployment.md, docs/guides/runbook.md, docs/plans/112/plan.md sections 1, 3 and 5
      1. docs/guides/deployment.md: rewrite as the product install: what is inside and what you bring (OIDC,
         reverse proxy, n8n), the install layout, the three bootstrap commands, deployment.yaml (link to
         configuration), secrets (generated and external, ownership), networks and published ports, first setup,
         status, scheduled backups (a host timer calling khctl backup), the converter as optional
         (`converter.image`, build as today), verify. Keep the "Verify" checklist. No compose.example.yaml.
      2. docs/guides/runbook.md: rewrite "Backup and restore" (khctl backup/restore/reset, full backup, the
         archive is sensitive), add "Upgrade" (khctl upgrade, rollback), update "Rotating secrets" (the generated
         files; PostgreSQL superuser rotation needs ALTER ROLE as well) and "Releasing" (the bundle ships in the
         image; release.yml unchanged; wait until the `distribution` CI job on main has finished, because release.yml
         refuses while a check is not completed). docs/guides/document-processing.md: only the lines that name
         compose.example.yaml.
      3. docs/reference/configuration.md: a deployment.yaml section (every key of plan 3.5), `kh distribution`
         commands (plan 3.8), `kh daily --every`, khctl commands (plan 3.11).
      4. README.md: the deployment sentence and the Documentation list point at the product install.
      5. docs/plans/112/compose-handoff.md per plan 3.17 (start with the historical-record line of
         docs/plans/58/compose-handoff.md).
      6. `git rm deploy/compose.example.yaml deploy/backup-kh.sh`; in tests/unit/test_deploy_files.py delete exactly
         `SCRIPT`, `TABLES`, `COMPOSE`, `_compose`, test_backup_script_syntax, test_backup_script_content,
         test_compose_example_has_no_secret_values, test_compose_example_networks,
         test_compose_example_directory_service, test_compose_example_ollama_and_image,
         test_compose_example_convert_service, test_compose_example_config_passes and test_panel_service_is_wired;
         keep the others and drop imports that become unused.
      7. Report `docs-changed: added docs/plans/112/compose-handoff.md`. Do not edit docs/README.md.
      8. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q -m unit`;
         `grep -rn "compose.example.yaml\|backup-kh.sh" docs README.md src tests` prints only lines under docs/plans/.
    acceptance:
      - "`grep -rn 'compose.example.yaml\\|backup-kh.sh' docs README.md src tests | grep -v '^docs/plans/'` prints nothing"
      - "`test -f docs/plans/112/compose-handoff.md` exits 0"
      - "`.venv/bin/python -m pytest -q tests/unit/test_deploy_files.py` passes"

  - id: p9-retirement
    title: "Retire the spec and architecture changes, changelog, docs index"
    depends_on: [p7-ci-e2e, p8-docs]
    complexity: S
    touches:
      - openspec/**
      - sysml/**
      - docs/architecture.md
      - docs/architecture.svg
      - CHANGELOG.md
      - docs/README.md
      - CLAUDE.md
    brief: |
      Read first: README.md, docs/README.md, docs/plans/112/plan.md sections 3.15 and 3.16, docs/plans/112/deviations.md
      1. Reconcile openspec/changes/self-contained-distribution/ with docs/plans/112/deviations.md so the deltas
         describe what was built (edit only scenario texts a deviation changed).
      2. `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs` must exit 0; otherwise
         stop with status=blocked.
      3. `tld ops spec archive --profile .tld/toolkit.yaml self-contained-distribution`, then
         `tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `grep -rn "TBD" openspec/specs` prints
         nothing.
      4. Reconcile sysml/changes/self-contained-distribution/ with the deviations file;
         `tld ops sysml archive --profile .tld/toolkit.yaml self-contained-distribution` (a `changed since` finding:
         stop with status=blocked naming the file); `tld ops sysml check --profile .tld/toolkit.yaml` and
         `tld ops sysml render --check --profile .tld/toolkit.yaml` exit 0 (run `tld ops sysml render --profile
         .tld/toolkit.yaml` first to regenerate docs/architecture.md and docs/architecture.svg; never edit them).
      5. CHANGELOG.md under `## [Unreleased]`: `### Breaking` one bullet: deploy/compose.example.yaml and
         deploy/backup-kh.sh are removed; install the product with khctl (fresh install, re-feed through n8n).
         `### Added` one bullet: the self-contained distribution (khctl setup, up, down, status, backup, restore,
         upgrade, rollback; PostgreSQL 16 with pgvector 0.8.7, Garage v2.6.0, Ollama 0.40.16 with bge-m3:567m
         pinned; `kh distribution`; `kh daily --every` and the jobs service; full backups with documents,
         revisions, audit, keys and objects).
      6. docs/README.md: under "Plan hand-offs" add
         `- [Compose hand-off for plan 112](plans/112/compose-handoff.md) - what the compose repository drops and adds to run the self-contained product; read when you converge the compose repo onto khctl.`
         and change the Deployment guide row's text to
         `- [Deployment guide](guides/deployment.md) - the self-contained product: install layout, khctl setup, deployment.yaml, secrets, ports, status and verify; read when you install or change the distribution.`
         Change the runbook row's text to
         `- [Knowledge hub runbook](guides/runbook.md) - routine tasks, alerts, moves, backup, restore and upgrade with khctl, rotation, releasing, the admin panel and the cut-over to the unified model; read when you operate the hub.`
         and the configuration row's text to
         `- [Knowledge hub configuration](reference/configuration.md) - every \`KH_*\` variable, every \`kh.yaml\` key, deployment.yaml, the \`kh\` commands, \`kh setup\`, \`kh distribution\` and the khctl commands; read when you add or look up a setting.`
      7. CLAUDE.md: replace the line `- \`deploy/\`: compose example and backup script` with
         `- \`deploy/\`: the example governance config and a rollback script; the product bundle is in \`src/knowledge_hub/distribution/bundle/\``.
      8. `tld ops docs-index check --profile .tld/toolkit.yaml` exits 0; commit.
    acceptance:
      - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `test ! -e openspec/changes/self-contained-distribution` exits 0"
      - "`tld ops sysml check --profile .tld/toolkit.yaml` and `tld ops sysml render --check --profile .tld/toolkit.yaml` exit 0"
      - "`grep -n 'Distribution' docs/architecture.md` matches"
      - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
```
