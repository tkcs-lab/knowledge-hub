# Deployment guide

How to install Knowledge Hub as one product: what is inside and what you bring, the install layout, the three bootstrap commands, the two configuration files, secrets, networks and published ports, the first setup, status, scheduled backups, the optional converter and the checks.
Embeddings from your own Ollama are in the [embedding guide](embedding.md), a host that runs other tools in the [shared-host guide](shared-host.md). Day-two work (backup, restore, upgrade, rotation) is in the [runbook](runbook.md); sign-in, directory and hub keys are in the [identity runbook](runbook-identity.md); every setting is in [configuration](../reference/configuration.md).

## What is inside and what you bring

The release image `ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z` carries the hub and a compose bundle with the host command `khctl`. One product version pins every component:

- `knowledge-hub`: `kh serve`, the HTTP app (MCP and OAuth unless `hub.mcp` is false, the web application with its REST API when `hub.web_app` is on, the citation read page when `hub.read_page` is on, `/healthz`) and the job worker.
- `knowledge-hub-jobs`: `kh daily --every 86400`, the scheduled maintenance, so you need no timer for it.
- `knowledge-hub-panel`: `kh panel serve`, the admin panel (`panel.enabled`).
- `knowledge-hub-directory`: `kh directory sync --every 300`, the only container that holds a directory credential (on when `directory.provider` in `kh.yaml` is not `none`).
- `postgres` (PostgreSQL 16 with pgvector), `garage` (the S3 store) and `ollama` (embeddings with `bge-m3`, managed mode only), pinned by tag and digest. With `embedding.mode: external` no Ollama starts and the hub uses yours (see the [embedding guide](embedding.md)).
- `kh-convert`, the document converter, only when you set `converter.enabled: true` or `converter.image` (see "The converter").
- One-off tools, `kh-init`, `kh-embed-check` (external mode) and `ollama-pull` (managed mode), which `khctl` runs and `up` never starts.

You bring: Docker with the compose plugin (2.24 or newer, not rootless, no user-namespace remapping), an OIDC provider, a reverse proxy or edge in front of the public paths, and n8n as the only ingress. The hub has no Git server, no Git code and no webhook.

The host needs nothing else: the logic of setup, status, backup and restore runs in containers. This repository tests `khctl` with a fake `docker` and, in the CI job `distribution`, with the real stack on amd64 without sign-in; sign-in, the reverse proxy and arm64 are yours to check (see "Verify").

```
 internet --> [your proxy] --> 127.0.0.1:8080 knowledge-hub --+--> postgres   (db, internal)
   n8n (hub key), Claude        127.0.0.1:8081 panel ---------+--> garage     (s3, internal)
                                                              +--> ollama     (kh, internal; managed mode)
                                                                   or your Ollama (egress; external mode)
 knowledge-hub-jobs --> postgres, garage
 knowledge-hub-directory --> postgres and the directory provider (egress)
 sign-in issuer (OIDC) <-- egress -- knowledge-hub, knowledge-hub-panel
```

## Install layout

`khctl` takes its home from `KHCTL_HOME`, else the directory that holds `khctl` and `releases/`, else `/opt/knowledge-hub`; the examples use the default. For another path, such as `/srv/tkcs/knowledge-hub`, see the [shared-host guide](shared-host.md). One install runs per host.

```
/opt/knowledge-hub/
  khctl                  wrapper that runs current/khctl
  current -> releases/X.Y.Z
  releases/X.Y.Z/        compose.yaml, khctl, deployment.example.yaml, kh.example.yaml, VERSIONS.json
  deployment.yaml        host settings (0600 root)
  config/kh.yaml         governance (owner 10001, 0640)
  secrets/               one file per secret (0400, owner 10001)
  generated/             rendered env files, garage.toml; never edit
  backups/               kh-<version>-<UTC stamp>[-pre-upgrade].tar.gz (0600 root)
```

`VERSIONS.json` lists every component version of the release; `khctl version` prints it.

## Bootstrap

Three commands, on the host, as a user that may use `sudo`:

```bash
sudo mkdir -p /opt/knowledge-hub
docker run --rm ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z distribution export | sudo tar -x -C /opt/knowledge-hub
sudo /opt/knowledge-hub/khctl setup
```

The first `khctl setup` finds no `deployment.yaml` and no `config/kh.yaml`, writes both from the examples and exits 3. Edit them (next section), place the external secrets, and run `khctl setup` again.

`khctl` needs root (Docker access is root-equivalent and secret files are chowned). It stops with a one-line message when Docker is rootless or remaps user namespaces.

## The two configuration files

**`deployment.yaml`** holds host settings: the published address and ports, the public URLs and OIDC settings of the hub and the panel, which interfaces each instance serves (the web application `hub.web_app`, the citation pages `hub.read_page` and `hub.mcp`; the same three for `local_hub`), the metrics endpoint, the panel and the converter are on, resource limits and how many backups to keep. Every key and its default is in [distribution reference](../reference/distribution.md), "deployment.yaml"; `khctl config check` validates it and `config/kh.yaml` together and prints `config: ok`. Unknown keys are refused, so a typo is an error, not a silent default.

**`config/kh.yaml`** is the governance file of the [governance guide](governance.md): groups, people, authority categories and policies. Start from `kh.example.yaml` of the release (the same file as `deploy/kh.example.yaml`). The hub restarts itself within `KH_CONFIG_WATCH_SECONDS` after a valid change; the jobs service re-reads it at `khctl restart`.

Settings that used to be `KH_*` variables of your compose file (`KH_PUBLIC_URL`, `KH_OIDC_*`, `KH_ALLOWED_HOSTS`, the ports) now come from `deployment.yaml`; `khctl` renders them into `generated/`. Never edit those files and never put a secret into a variable.

## Secrets

Every secret is a file in `secrets/`, mounted at `/run/secrets/<name>`. `khctl setup` creates the internal ones when they are missing and never overwrites one: the five PostgreSQL passwords (`pg_superuser_password`, `pg_kh_migrator`, `pg_kh_app`, `pg_kh_indexer`, `pg_kh_review`), `garage_rpc_secret`, `garage_admin_token`, the S3 key pair (`kh_s3_access_key`, `kh_s3_secret_key`), `kh_cursor_key`, `kh_session_key` (the browser session of the web application), `kh_panel_session_key`, `kh_metrics_token` and `kh_convert_token`. Each file is 0400, owned by uid 10001.

You place the external secrets yourself (`sudo install -m 0400 -o 10001 -g 10001 <file> /opt/knowledge-hub/secrets/<name>`); `khctl` names the one it misses and the setting that needs it, for example `khctl: secrets/kh_oidc_client_secret is missing or empty (needed by hub.oidc)`:

| File | Needed when | For |
|---|---|---|
| `kh_oidc_client_secret` | `hub.oidc` is set | the hub's OAuth sign-in and the web application's browser sign-in |
| `kh_panel_oidc_client_secret` | `panel.enabled` | the panel's sign-in |
| `kh_directory_google_key` | `directory.provider: google` | the Google directory provider |
| `kh_directory_keycloak_secret` | `directory.provider: keycloak` | the Keycloak directory provider |

For an external secret that is not needed, `khctl` creates an empty placeholder so that compose can mount every declared secret.

**Who mounts what.** The PostgreSQL superuser password and the Garage admin token are mounted only into the one-off `kh-init` tool and their own component (PostgreSQL, Garage); the hub and the panel never see them. `kh-init` builds the superuser connection in memory, so no admin DSN file exists. The panel's `kh setup plan` uses the migrator password only.

**The interfaces are separate switches.** `hub.web_app: true` (renamed from `hub.review_page`, which is refused with `hub.review_page was renamed to hub.web_app`) needs `hub.public_url` and `hub.oidc`; it turns on `KH_WEB_APP` and mounts `kh_session_key` and `pg_kh_review` into the hub (`hub.read_page: true` alone mounts only `kh_session_key`; `hub.read_page` follows `hub.web_app` when null; the secret is not what turns the application on), and `khctl setup` and `khctl upgrade` generate `secrets/kh_session_key` when it is missing. The old `kh_review_key` is not mounted any more; an existing file stays in `secrets/` and is harmless. Register `<hub.public_url>/auth/callback` at the identity provider by hand (see the [governance guide](governance.md), "Reviewing in the application"). The REST list of documents (`GET /api/v1/documents`) signs its paging cursors with `kh_cursor_key`, which the distribution always mounts into the hub. With `hub.mcp: false` the hub serves no `/mcp` and no OAuth endpoints, and every feed of it stops (`sync_document`, `ingest_record` and `upsert_rows` go through `/mcp`).

**The admin host name.** The panel serves the admin application on `panel.public_url`. Publish it on a separate host name that only your VPN or an allowlist can reach; it must not share the hub's host name, because the public process never holds a key that can mint an administrator session. With the panel enabled the hub also gets `KH_ADMIN_URL` (rendered from `panel.public_url`), only to draw a link to it.

**Lost secrets.** If a generated secret is missing but the PostgreSQL or Garage volume holds data, `khctl setup` stops with `khctl: secret <name> is missing but volume <volume> holds data; restore secrets/ from your copy, or run khctl reset --yes and restore a backup`. Keep a copy of `secrets/` off the host: a backup holds no secret.

## Networks and published ports

The bundle has five networks: `db`, `s3`, `kh` and `convert` are internal (no internet), `egress` is not internal.

| Service | Networks |
|---|---|
| `knowledge-hub` | `db`, `s3`, `kh`, `convert`, `egress` (sign-in) |
| `knowledge-hub-panel` | `db`, `s3`, `kh`, `egress` (the sign-in issuer) |
| `knowledge-hub-directory` | `db`, `egress` |
| `knowledge-hub-jobs` | `db`, `s3` |
| `postgres` / `garage` / `ollama` (managed) | `db` / `s3` / `kh` |
| `kh-embed-check` (external, one-off) | `egress` only, no secret |
| `kh-convert` | `convert` only: no database, no blob store, no internet |

The hub and the panel are published on `hub.bind_address` at `hub.port` (default `127.0.0.1:8080`) and `panel.port` (default `127.0.0.1:8081`); point your reverse proxy at those. A bind address that is not loopback needs `public_bind: true`, and `khctl status` then shows `warn exposure`. The panel is never published on the internet: put it on a private network or behind an access proxy.

`egress` is not filtered by the product: allow only the hosts below at a proxy or firewall.

- Hub sign-in with Google: `accounts.google.com`, `oauth2.googleapis.com`, `www.googleapis.com`.
- Directory sync with Google: `oauth2.googleapis.com` and `admin.googleapis.com`. With Keycloak: only the internal admin URL.
- The panel needs egress to the issuer of its own sign-in.
- Setup pulls the images and, in managed mode, the 1.2 GB model once (`ghcr.io`, `docker.io`, `registry.ollama.ai` and their blob hosts). In external mode the hub, the jobs service and the check reach your Ollama's address.

The paths that may be reachable from the internet are listed in the [identity runbook](runbook-identity.md), "Public paths". Do not copy that list into a proxy rule set from here.

**Read page.** Citation links (`hub_url`) point to `<KH_PUBLIC_URL>/read/<id>`, so the proxy must also forward the path prefix `/read/` to the hub (the page, `/read/login`, `/read/callback` and its stylesheet), and the identity provider's client for the hub needs the redirect URI `<KH_PUBLIC_URL>/read/callback` next to `<KH_PUBLIC_URL>/auth/callback` (Keycloak: Clients, the hub client, Valid redirect URIs; Google: the OAuth client's Authorized redirect URIs). The page exists while `hub.read_page` is on (`KH_READ_PAGE`), with or without the web application. `/readyz` (readiness, used by the panel's `mcp` health check) stays internal like `/healthz` and `/metrics`: do not forward it; the hub answers 404 for it on the public name.

### External networks for the hub

To let another stack (a metrics collector, a workflow engine) reach the hub, list pre-created Docker networks under `hub.networks` instead of attaching the container by hand (`docker network connect` is lost when the container is recreated):

```yaml
hub:
  networks:
    - name: monitoring
      aliases: [kh-metrics]
```

```bash
docker network create --internal monitoring   # once, by you
sudo khctl up
```

- **Internal only.** The network must be created with `--internal`; it then adds no route out and cannot become the hub's default gateway. `khctl` refuses a network that is missing, not internal or owned by the `knowledge-hub` project, with a message that names it, before any service stops. It never creates or deletes the network, and `down` and `reset` leave it.
- **Only the hub joins.** No other service is attached. After every `up`, `restart` and upgrade the hub answers under its alias on that network.
- **Members are trusted.** Every container on the network reaches every endpoint the hub listens on, not only `/metrics`. Tokens, hub keys and OAuth stay the control for `/mcp`; `/metrics` still needs its token (401 without it). Give a network only to stacks you trust.
- **Name shadowing.** While networks are attached the hub reaches its own services under the private names `kh-private-postgres`, `kh-private-garage`, `kh-private-ollama` and `kh-private-convert`, so another stack's `postgres` cannot answer in their place. The local instance (`knowledge-hub-local`) joins no external network but uses the same private names. The converter reaches the picture gate under `kh-private-vlm-gate` on the internal network `vlm`, which neither hub instance joins; the gate joins no external network. A hostile member can still claim a private name, which is another reason to trust the members. An external Ollama in `embedding.url` can be shadowed the same way when it is given by name: use its IP address.
- **Allowed hosts.** An MCP consumer on the network that calls the hub under its alias needs that alias (with the port) in `hub.allowed_hosts`; `/metrics` does not. The service name `knowledge-hub:8080` is allowed already.
- **Separate networks.** Use one network per purpose (monitoring, ingestion), so the members of one cannot reach the other's peers.
- **Upgrade first.** The old release rejects the key: run `khctl upgrade X.Y.Z`, then add `hub.networks` and run `khctl up`.
- **Rollback.** `khctl rollback --yes` restores the pre-upgrade `deployment.yaml`. A release without `hub.networks` leaves the hub detached, and `khctl` says so (`khctl: release <version> has no hub.networks; ...`); attach by hand again only for that period.

## Components

| Component | Version | Where pinned | How verified |
|---|---|---|---|
| Hub image | `ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z` for `linux/arm64` and `linux/amd64`, Python 3.13, no `latest` tag | `src/knowledge_hub/__init__.py`, `Dockerfile`, `.github/workflows/release.yml` | the release workflow smoke-tests both platforms |
| PostgreSQL | 16 with pgvector; roles `kh_migrator`, `kh_app`, `kh_indexer`, `kh_review`, none superuser, none `BYPASSRLS`; vector search is exact, no index | `versions.py` (tag and digest) | `khctl status`: `database`, `migrations`, `setup` |
| Garage | one node, layout, key and bucket `kh-blobs` created by setup, region `garage` | `versions.py` (tag and digest) | `khctl status`: `garage` |
| Ollama | managed: model `bge-m3:567m`, 1024 dimensions, `resources.ollama_memory` (default 3g); external: your Ollama, a bge-m3 model | `versions.py` (tag and digest; the model by tag) | `khctl status`: `embedding` or `embedding-external`, and `embedding-models` |
| OIDC provider | Google (`hosted_domains` is mandatory; the directory needs the Admin SDK and domain-wide delegation) or Keycloak; ID tokens must be RS256 or ES256 | yours | by hand, see the [identity runbook](runbook-identity.md) |
| Reverse proxy or edge | yours, in front of the public paths | yours | by hand |
| n8n (the only ingress) | feeds records, documents and datasets with a hub key (`Authorization: Bearer khk_<id>.<secret>`); support for the hub's streamable HTTP endpoint is not confirmed | yours | by hand |
| Converter image | `ghcr.io/tkcs-lab/knowledge-hub-convert`, built or reused and pinned by digest by the release operation (see [Release architecture](../architecture/release.md); Docling 2.156.0 pinned in `convert/requirements.txt`, Tesseract `eng` and `hun`, models baked in); `converter.image` takes a custom build | `components.json`, `Dockerfile.convert`, `convert/requirements.txt`; the digest and fingerprint are generated by the release | the CI job `convert-image` runs its self-test; `khctl version` shows the digest |

The image is the supported artefact. A wheel install takes the current versions of every dependency that `pyproject.toml` does not pin and is not part of the product.

## Where each command runs

Run a `kh` command in the service that holds what it needs, from the install directory:

```bash
cd /opt/knowledge-hub
sudo docker compose --project-directory . -f current/compose.yaml --env-file generated/compose.env \
  exec knowledge-hub kh key list
```

| Command | Service | Database role |
|---|---|---|
| `kh serve`, `kh reindex`, `kh requeue-embeddings`, `kh audit list` | `knowledge-hub` | app and indexer |
| `kh daily` | `knowledge-hub-jobs` (every 86400 s) | app and indexer |
| `kh key ...`, `kh directory plan\|people\|show`, `kh group\|person\|label ...`, `kh setup plan` | `knowledge-hub` (it has the migrator password) | migrator |
| `kh reprocess`, `kh renditions`, `kh bench-processing` | `knowledge-hub` (needs the converter, except `kh renditions` and `reprocess --cancel-queued`) | indexer |
| `kh move`, `kh authority set`, `kh records restore`, `kh document list\|withdraw\|purge`, `kh dataset delete` | `knowledge-hub` or the panel; `--by` must be in `admins` (`list` needs none) | migrator |
| `kh directory sync` | `knowledge-hub-directory` | indexer |
| `kh panel serve` | `knowledge-hub-panel` | indexer and migrator |
| `kh setup apply`, `kh migrate` | `khctl setup` runs them for you in the one-off `kh-init` tool; run them by hand only to repair, from `knowledge-hub` | migrator |

## The converter

Processing of PDFs, Office files, HTML and images is optional ([document processing](document-processing.md)). Without a converter the upload answers 503 and nothing else changes. The release pins a published converter image by digest, so you build nothing.

1. **Turn it on.** Set `converter.enabled: true` in `deployment.yaml` (and `resources.converter_memory` and `resources.converter_cpus` for your host, next to the other services), then `khctl setup` or `khctl up`. `khctl` pulls the image, renders `KH_CONVERTER_URL`, the token and the compose profile `convert`, and waits for the container's health check (it asks `/v1/info` with the token); `khctl status` fails `containers` for an unhealthy converter. The token is the generated `kh_convert_token`, shared by both sides; rotate it by replacing the file and `khctl restart`. A build without release metadata (a source build) refuses `converter.enabled` with `converter.enabled needs a published converter image; this build carries no release metadata: install a released version or set converter.image`.
2. **A custom build.** `converter.image: kh-convert:X.Y.Z` stays for an image you build yourself (`converter.enabled` and `converter.image` exclude each other): from a checkout of the tag, `docker build -f Dockerfile.convert -t kh-convert:X.Y.Z .` (10 to 20 minutes). The models are downloaded at build time and never at run time (`HF_HUB_OFFLINE=1`). Check it without the network: `docker run --rm --network none --entrypoint python kh-convert:X.Y.Z -m kh_convert.selftest` prints `selftest: ok`.
3. **Network and limits.** `kh-convert` sits only on the internal network `convert`, which only `knowledge-hub` shares. It runs read-only with all capabilities dropped and `pids_limit: 256`, with `resources.converter_cpus` CPUs (default 4) and `resources.converter_memory` (default 7g); one conversion at a time, each in a child process killed one GiB below the memory limit.
4. **Hub settings.** Uploads are refused on the public host and when `KH_ALLOWED_HOSTS` is empty; add the internal host n8n uses to `hub.allowed_hosts`.
5. **Policy and key.** Add a processed content type to a document policy ([governance](governance.md)), apply it, and give the workflow's key the tool `upload` (`kh key create ... --tools upload,sync_document,...`).

Upgrade of the converter: [runbook](runbook.md), "Document processing".

## First setup

`khctl setup` runs, in order: render and validate the two files; create the generated secrets and check the external ones; pull the pinned images; in managed mode pull the embedding model once (Ollama sits on an internal network, so a one-off container does it) and start PostgreSQL, Garage and Ollama, in external mode check your Ollama first and start PostgreSQL and Garage; create the Garage layout, key and bucket; create the database roles and the `vector` extension and apply the migrations; with a directory provider run `kh directory sync --once` and then the rest of `kh setup apply` (the governance step needs the snapshot); start every service; print the status. It is idempotent: a second run on a running product changes nothing and ends `ok`.

Exit codes: 0 done, 1 finished but the status is not ok (read the lines above it), 2 a precondition or configuration error, 3 the example files were written. After it:

1. `khctl status` prints one line per check; every line must be `ok` (the `exposure` line is `warn` only when you published on a non-loopback address).
2. Create the hub keys, `kh key create ... --policy P` for every workflow, as the [governance guide](governance.md) says.
3. Set up sign-in, the directory and the keys as the [identity runbook](runbook-identity.md) says. For the web application also register `<hub.public_url>/auth/callback` at the identity provider (on the portal, `<local_hub.public_url>/auth/callback`; the read page needs `/read/callback` on each instance that serves it). For the panel see [runbook](runbook.md), "Admin panel".

## Status

`khctl status [--json]` checks `containers`, `images` (every kh service runs the release image), `database`, `migrations`, `setup` (the drift alarm of `kh setup plan`), `embedding` (the model answers 1024 dimensions; `embedding-external` in external mode), `embedding-models` (no chunk was embedded with another model), `garage`, `hub`, `panel` and `exposure`, and exits 1 when any is `fail`. Use it as the alarm of a monitor; `khctl logs [service]` shows the last 200 lines.

## Scheduled backups

The product ships no host timer. Run `khctl backup` from root's cron or a systemd timer, for example daily:

```
17 2 * * * root /opt/knowledge-hub/khctl backup
```

A backup stops the hub, the panel, the directory service and the jobs service while it runs and starts them again afterwards, so pick a quiet hour. `backup.keep` (default 7) archives are kept in `backups/`. The archive holds all knowledge and the hash of every hub key; copy it off the host and treat it as sensitive. What it holds and how to restore it: [runbook](runbook.md), "Backup and restore".

## Verify

After the first setup:

- `khctl status` shows every check `ok`, and a second `khctl setup` changes nothing.
- A second `kh setup plan` shows only `i` lines.
- Run a workflow that calls `sync_document` under a policy with `publish: approval`; its answer carries a `review_url`. Open it, sign in as an approver, approve, and find the document with `search`.
- Send a changed version, reject it, and check that `search` still shows the first version.
- `kh audit list --limit 20` shows `submitted`, `published` and `rejected` rows.
- A listed person reads only their groups, and a person whose sign-in email is in neither `people` nor the directory reads nothing.
- A key without a policy is refused with `no ingestion policy permits this write`.
- Any `+`, `~` or `!` line after apply is a bug.
- Take a backup, `khctl reset --yes`, `khctl setup`, `khctl restore <archive> --yes` on a staging host once: the approved document is back with its approval history.

The search similarity floor is calibrated once after the first setup: see [runbook](runbook.md), "Calibrating the search similarity floor".

## The local instance

With `local_hub.enabled: true` in `deployment.yaml` (the block was called `local` before; renaming it needs `deployment.yaml.next`, see the [runbook](runbook.md), "Upgrade"), `khctl setup` also starts `knowledge-hub-local`, a second hub in the local trust zone on a private address that serves groups marked `local_only` in `kh.yaml`; it is the portal, the one place people use the browser application (`hub.web_app: false` turns the application off on the public hub). It needs `hub.oidc`, its own private name and port, and your own TLS proxy in front. The keys, the checks, the secret `kh_local_session_key` and the rules are in [local confidential](local-confidential.md) and the [distribution reference](../reference/distribution.md).

## Upgrade

`khctl upgrade X.Y.Z` backs up, switches to the new release and runs setup; `khctl rollback --yes` returns. The steps, the checks and the notes of earlier releases are in the [runbook](runbook.md), "Upgrade". There is no `latest` tag.

## Moving from the old compose example

This product replaces the compose example and the backup script of earlier releases, which are removed. There is no migration of an existing stack: install fresh and let n8n feed again. The hand-off for the compose repository is in [the plan 112 hand-off](../plans/112/compose-handoff.md).
