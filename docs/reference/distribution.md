# Distribution reference

The settings and commands of the self-contained product: `deployment.yaml`, the internal `kh distribution` commands and the `khctl` host command. Install steps are in the [deployment guide](../guides/deployment.md), day-two work in the [runbook](../guides/runbook.md); the `KH_*` variables and `kh.yaml` keys are in [configuration](configuration.md). `khctl` renders `deployment.yaml` and `config/kh.yaml` into `generated/*.env`, so you set no `KH_*` variable by hand.

## deployment.yaml

Host settings of the product install, `/opt/knowledge-hub/deployment.yaml` (0600 root); `khctl` renders it, with `config/kh.yaml`, into `generated/`. Every model refuses unknown keys. `khctl config check` validates both files and prints `config: ok`. The example file of the release is `releases/X.Y.Z/deployment.example.yaml`.

| Key | Default | Meaning |
|---|---|---|
| `version` | required | Must be `1`. |
| `hub.bind_address` | `127.0.0.1` | IPv4 or IPv6 literal the hub and the panel ports are published on. |
| `hub.port` | `8080` | 1 to 65535, the published hub port. |
| `hub.public_url` | `null` | `https` URL without a path; sign-in and the review page need it. Becomes `KH_PUBLIC_URL`. |
| `hub.allowed_hosts` | `[]` | Extra `host[:port]` values for `KH_ALLOWED_HOSTS`; the rendered list also holds `knowledge-hub:8080`, the bind address, `localhost` and the public host. |
| `hub.oidc` | `null` | `{issuer, client_id, allowed_domains, hosted_domains}`; `allowed_domains` must not be empty and `hosted_domains` is required for a Google issuer. The secret is the file `secrets/kh_oidc_client_secret`. |
| `hub.review_page` | `false` | `true` needs `hub.public_url` and `hub.oidc`; mounts `kh_review_key` and `pg_kh_review` into the hub. |
| `hub.metrics` | `false` | `true` mounts `kh_metrics_token` and turns `/metrics` on. |
| `panel.enabled` | `false` | Starts the panel (compose profile `panel`); needs `panel.public_url` and `panel.oidc`. |
| `panel.port` | `8081` | 1 to 65535, the published panel port, on `hub.bind_address`. |
| `panel.public_url`, `panel.oidc` | `null` | As for the hub; the secret is `secrets/kh_panel_oidc_client_secret`. |
| `public_bind` | `false` | `true` allows a `hub.bind_address` that is not loopback. |
| `directory.google_subject` | `null` | Required when `directory.provider` of `kh.yaml` is `google`. |
| `directory.keycloak_url`, `keycloak_realm`, `keycloak_client_id` | `null` | Required together when the provider is `keycloak`. The provider itself is `directory.provider` in `kh.yaml`; `none` leaves the directory service off. |
| `converter.image` | `null` | Image of the converter you built (`kh-convert:X.Y.Z`); `null` means no converter (compose profile `convert`). |
| `resources.ollama_memory` | `3g` | Memory limit of Ollama. |
| `resources.converter_memory` | `7g` | Memory limit of the converter. |
| `resources.postgres_shared_buffers` | `256MB` | PostgreSQL `shared_buffers`. |
| `backup.keep` | `7` | 1 to 365 archives kept in `backups/`; archives ending `-pre-upgrade` are never deleted. |

Errors print as `deployment.yaml: <text>` and exit 2: `hub.bind_address <value> is not loopback; set public_bind: true to publish on it` (the panel shares the address), `hub.review_page needs hub.public_url and hub.oidc`, `panel.enabled needs panel.public_url and panel.oidc`, `<path>.public_url must be an https URL without a path`, `<path>.oidc.hosted_domains is required for a Google issuer`, `<path>.oidc.allowed_domains must not be empty`, the directory messages `directory provider google needs directory.google_subject` and `directory provider keycloak needs directory.keycloak_url, keycloak_realm and keycloak_client_id`, `<path>: characters $ " ' \ and control characters are not allowed` (values end up in env files) and the schema errors as `<dotted location>: <message>` (an unknown key is `<location>: Extra inputs are not permitted`).

Environment of `khctl` itself (never secrets): `KHCTL_HOME` (install directory, default `/opt/knowledge-hub`) and `KHCTL_IMAGE` (a hub image that replaces the release image; for CI and tests, and `khctl` prints `khctl: using image <ref> from KHCTL_IMAGE` on every run).

## kh distribution

The internal commands of the product, dispatched like `kh setup`; `khctl` runs them, you rarely do. Exit codes: 0 ok, 1 not ready or drift, 2 usage, settings or configuration error.

| Command | Where | What |
|---|---|---|
| `kh distribution export` | any | The release layout as an uncompressed tar on stdout: the wrapper `khctl` and `releases/<version>/` with `compose.yaml`, `khctl`, `deployment.example.yaml`, `kh.example.yaml`, `VERSIONS.json`. |
| `kh distribution version` | any | The component versions as sorted JSON (the content of `VERSIONS.json`). |
| `kh distribution gen-secret <kind>` | `--network none` | Prints a new secret and a newline: `password`, `token`, `hex32`, `garage-key-id`, `garage-secret`. |
| `kh distribution render` | `--network none`, tar on stdin | Validates `deployment.yaml` and `config/kh.yaml` and writes the files of `generated/` as a tar. |
| `kh distribution bootstrap` | `kh-init` | Creates the Garage layout, the key and the bucket `kh-blobs`; repeatable. |
| `kh distribution setup [--only postgres]` | `kh-init` | The `kh setup apply` steps as the PostgreSQL superuser. |
| `kh distribution status [--json]` | `kh-init`, `docker compose ps --all --format json` on stdin | One line per check, `ok\|warn\|fail <check>: <detail>`; exit 1 when any is `fail`. |
| `kh distribution backup --dir D`, `verify --dir D`, `restore-prepare --dir D`, `restore-objects --dir D` | `kh-init` | The steps of `khctl backup` and `khctl restore` that need the database and the object store. |

## khctl

The host command, POSIX `sh`, root only (`khctl: run as root (sudo)`). It needs GNU coreutils on the host (`mv -T`, `stat -c`, `mktemp`): Linux with Docker. `backups/` and `config/` must be on one filesystem (the config swap is an atomic rename); `khctl setup` and `khctl restore` check it first and refuse with `khctl: <home>/backups and <home>/config are on different filesystems; the atomic rename needs one`. Docker compose 2.24 or newer; rootless Docker and user-namespace remapping are refused. One run at a time: a held lock is `khctl: another khctl run holds <home>/.khctl.lock (pid <pid>); remove it if no khctl runs`, exit 2.

| Command | What |
|---|---|
| `khctl setup` | Render, create secrets, pull, bootstrap, migrate, start, status. Exit 3 after writing the example files; exit 1 when the final status is not ok. Idempotent. |
| `khctl up` / `down` / `restart` | Render and start every enabled service / stop them (volumes stay) / both. |
| `khctl status [--json]` | The checks of `kh distribution status`: `containers`, `images`, `database`, `migrations`, `setup`, `embedding`, `garage`, `hub`, `panel`, `exposure`. |
| `khctl logs [service]` | The last 200 log lines. |
| `khctl config check` | Validate `deployment.yaml` and `config/kh.yaml`; prints `config: ok`. |
| `khctl backup [--pre-upgrade]` | A full archive into `backups/`; stops the writers meanwhile. |
| `khctl restore <archive> --yes` | Replace the database, the objects and `config/kh.yaml` with the archive. Without `--yes`: exit 2. |
| `khctl reset --yes` | `down -v`: remove every volume; `secrets/`, `config/`, `deployment.yaml` and `backups/` stay. |
| `khctl upgrade <X.Y.Z>` | Pull, check, take a pre-upgrade backup, switch `current`, run setup. |
| `khctl rollback --yes` | Switch back to the previous release and restore its pre-upgrade backup. |
| `khctl version` / `help` | The installed release and its component versions / the usage. |
