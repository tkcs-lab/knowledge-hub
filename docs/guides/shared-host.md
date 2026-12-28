# Shared host

How to run Knowledge Hub on a host that also runs other tools, with embeddings served by another machine: the Dell (Ubuntu, amd64, 32 GB, shared with OpenCode, code-server, Bifrost, Grafana and Open WebUI) and the Ollama on the Mac mini.
It gives the topology, the install under `/srv/tkcs/knowledge-hub`, which files you own, the ports, the isolation of the compose project, the egress list, the backup cron, one complete `deployment.yaml` that the test suite loads, and the checks after install.
Embedding details are in the [embedding guide](embedding.md); the general install is in the [deployment guide](deployment.md).

## Topology

```
 internet --> [reverse proxy] --> 127.0.0.1:8480 knowledge-hub      (the Dell)
   n8n (hub key), Claude           127.0.0.1:8481 panel (when enabled)
 Open WebUI, OpenCode, code-server, Bifrost, Grafana: their own projects, untouched

 knowledge-hub, -panel, kh-embed-check --egress--> http://192.168.121.100:11434  (the Mac mini, Ollama, bge-m3)
 knowledge-hub --egress--> the OIDC issuer
```

One Knowledge Hub install runs per host. The compose project name and the volume names are fixed (`knowledge-hub`), so a second install would share the first one's data and its `khctl reset` would wipe it. `khctl setup` refuses a second install with `khctl: another install of project knowledge-hub runs from <dir>; one install per host`.

## Install under `/srv/tkcs/knowledge-hub`

The three bootstrap commands of the [deployment guide](deployment.md), with this path:

```bash
sudo mkdir -p /srv/tkcs/knowledge-hub
docker run --rm ghcr.io/tkcs-lab/knowledge-hub:X.Y.Z distribution export | sudo tar -x -C /srv/tkcs/knowledge-hub
sudo /srv/tkcs/knowledge-hub/khctl setup
```

`khctl` finds its home from its own location: the directory that holds `khctl` and `releases/`. It checks `KHCTL_HOME` first, and falls back to `/opt/knowledge-hub` when it does not sit in a release layout, so run it as `/srv/tkcs/knowledge-hub/khctl` (a symlink to it works too) and you need no variable. The first setup writes `deployment.yaml` and `config/kh.yaml` from the examples and exits 3; edit them, place the secrets, and run `khctl setup` again.

`khctl` refuses to run unless the install directory and every parent (by their physical paths) are owned by root and not writable by others, and a relative `KHCTL_HOME` is refused. **Upgrading:** an install under a parent owned by a user, or writable by group or others, now fails with exit 2 and `khctl: <dir> must be owned by root and not writable by others`. Fix it once with `sudo chown root:root <dir>` and `sudo chmod go-w <dir>` for the install directory and each parent (for example `/srv/tkcs` and `/srv/tkcs/knowledge-hub`), then run `khctl` again. `KHCTL_SKIP_OWNER=1` skips that check and exists for the test suite only: `khctl` ignores it, and `KHCTL_UID` and `KHCTL_CHOWN`, unless `KHCTL_TEST=1` is set too. Never set these in production. `sudo` normally drops the caller's environment; a sudoers rule with the `SETENV` tag, `env_keep` for `KHCTL_*`, or `sudo --preserve-env` would pass them through, so grant none of these for `khctl`.

## Files you own and files `khctl` owns

| Path | Owner | Notes |
|---|---|---|
| `deployment.yaml` | you | Host settings, 0600 root; the example below |
| `config/kh.yaml` | you | Governance; the hub reloads it after a valid change |
| `secrets/` | you, for the external ones | `kh_oidc_client_secret` and the others in the [deployment guide](deployment.md); `khctl` creates the internal ones and never overwrites one |
| `backups/` | `khctl` writes, you copy off the host | Must be on the same filesystem as `config/` (under one `/srv/tkcs/knowledge-hub`) |
| `generated/` | `khctl` | Rendered env files; never edit |
| `current`, `releases/` | `khctl` | The release symlink and the unpacked releases; never edit |
| `khctl` | `khctl` | The wrapper |

## Ports

The product publishes two ports, both on `hub.bind_address`. PostgreSQL, Garage and (in managed mode) Ollama are not published. The defaults, 8080 and 8081, collide with common tools (code-server and Bifrost among them), so the example uses `hub.port: 8480` and `panel.port: 8481` on `127.0.0.1`, behind the reverse proxy. Check them on the host before you start, and change them in `deployment.yaml` when something listens already:

```bash
ss -ltnp | grep -E ':(8480|8481)\b'   # must print nothing
```

## Independent project, volumes and networks

The compose project is `knowledge-hub`. Services have no fixed `container_name`. The volumes are `knowledge-hub_pgdata`, `knowledge-hub_garage-meta` and `knowledge-hub_garage-data` (and `knowledge-hub_ollama-models` in managed mode). The networks are `knowledge-hub_db`, `_s3`, `_kh`, `_convert` and `_egress`. `khctl` always runs `docker compose` with `-f current/compose.yaml` (plus `-f generated/compose.networks.yaml` when `hub.networks` is set, which only adds networks to the hub) and its own project directory, so it cannot start, stop or remove the projects of Bifrost, OpenCode, code-server or Grafana, and `khctl reset --yes` removes only the volumes named above.

## Reaching the hub from other stacks

Do not run `docker network connect` on the hub container: the attachment is lost when the container is recreated (every `khctl restart` and upgrade). Create an internal network once (`docker network create --internal monitoring`), list it with an alias under `hub.networks` in `deployment.yaml` and run `khctl up`. To migrate, upgrade first, add `hub.networks`, run `khctl up`, then delete your `attach-monitoring` script. If your existing network is not internal, create a new internal one and move the collector to it. The rules and risks are in the [deployment guide](deployment.md), "External networks for the hub".

## Docker address pool

Docker takes a subnet from its address pool for every new network. If one of the networks of this project overlaps `192.168.121.0/24`, traffic to the Mac mini goes to the wrong place and the external check fails at setup. That range is also the default of vagrant-libvirt, so check it before the first setup:

```bash
ip route get 192.168.121.100
docker run --rm --network knowledge-hub_egress alpine ip route
```

The first command, on the host, must show the route that leaves through your LAN interface. The second can run after the first `khctl setup` has created the network (or run `docker network inspect knowledge-hub_egress`): its subnet must not contain `192.168.121.100`. When it does, set `default-address-pools` in `/etc/docker/daemon.json` to ranges that avoid the LAN, restart Docker, run `khctl reset --yes`, and set up again.

## Egress

`egress` is not filtered by the product; allow these destinations at a firewall or proxy for the Docker host:

- `http://192.168.121.100:11434`, the Ollama on the Mac mini (only `GET /api/tags`, `POST /api/embed` and, with `embedding.pull_missing: true`, `POST /api/pull`).
- The issuer of `hub.oidc` (for Google: `accounts.google.com`, `oauth2.googleapis.com`, `www.googleapis.com`).
- Setup and upgrade pull the images from `ghcr.io` and `docker.io`; the converter image is `ghcr.io/tkcs-lab/knowledge-hub-convert`.

Text of the groups that `embedding.groups` lists (all groups by default) crosses the LAN to the Mac mini, and the Mac mini sees every search query that uses vectors. With an `http` URL it travels in clear. See "Plain HTTP on the LAN" in the [embedding guide](embedding.md).

## Backup cron

`khctl backup` stops the writers while it runs, so pick a quiet hour. In `/etc/cron.d/knowledge-hub`:

```
17 2 * * * root /srv/tkcs/knowledge-hub/khctl backup
```

Archives go to `/srv/tkcs/knowledge-hub/backups/` (`backup.keep` of them stay). Copy them off the host: they hold all knowledge. In external mode a backup never contacts the Mac mini, and restore needs no re-embedding. The secrets are not in the archive; keep a copy of `secrets/` elsewhere.

## n8n and sign-in

n8n reaches the hub through the reverse proxy at `hub.public_url` with a hub key (`Authorization: Bearer khk_<id>.<secret>`); add the host n8n uses to `hub.allowed_hosts` only if it calls an internal name. Browser and OAuth sign-in go out through `egress` to the OIDC issuer, and the identity provider needs the redirect URIs of the [deployment guide](deployment.md). To let another OAuth client than Claude connect, add its callback URL to `hub.oauth_redirect_uris`; `hub.oauth_scopes: [kh:read]` limits every OAuth client to the read tools: the tool list still shows every tool, and a write tool is refused when called with `TOOL_NOT_ALLOWED`.

## `deployment.yaml` for the Dell

Every key below is a real key; the converter is on, so the release must pin a published converter image (otherwise setup stops with the error of `converter.enabled`). The test `tests/unit/test_shared_host_doc.py` loads and renders this block, with a sample converter pin.

```yaml deployment-dell
version: 1
hub:
  bind_address: 127.0.0.1
  port: 8480
  public_url: https://kh.example.com
  oidc:
    issuer: https://accounts.google.com
    client_id: example-client-id.apps.googleusercontent.com
    allowed_domains: [example.com]
    hosted_domains: [example.com]
  web_app: true
  metrics: true
panel:
  enabled: false
  port: 8481
converter:
  enabled: true
embedding:
  mode: external
  url: http://192.168.121.100:11434
  model: bge-m3
  pull_missing: false
resources:
  ollama_memory: 3g
  converter_memory: 7g
  hub_memory: 3g
  postgres_memory: 2g
  garage_memory: 512m
  converter_cpus: 4.0
  postgres_shared_buffers: 256MB
backup:
  keep: 7
```

This file runs one instance, so the hub serves the web application (`web_app: true`; `read_page` follows it and `mcp` is on by default). With a local instance as the portal, set `hub.web_app: false`, `hub.read_page: true` and add a `local_hub` block, as the [distribution reference](../reference/distribution.md) shows; the block was called `local` in earlier releases.

Worst case at the limits, the product takes the hub 3 GB, PostgreSQL 2 GB, Garage 0.5 GB and the converter 7 GB (only while it converts), 12.5 GB of the 32 GB. These are starting values, not measurements. `resources.ollama_memory` is ignored in external mode. The secret `secrets/kh_oidc_client_secret` must exist before setup.

## Verify

After `khctl setup` ends:

1. `ss -ltnp` shows the hub on `127.0.0.1:8480`, and `khctl status` shows every line `ok`, including `embedding-external` and `embedding-models`.
2. `khctl setup` a second time changes nothing and ends `ok`.
3. n8n ingests a document through the proxy; approve it in the web application; `search` finds it with its authority.
4. A PDF with text in images (OCR) is converted and found.
5. `khctl backup`, then `khctl reset --yes`, `khctl setup`, `khctl restore <archive> --yes`: the document is back and `search` finds it.
6. Stop Ollama on the Mac mini for two minutes during a search: the answer has `mode: keyword`. Start it again: within about a minute `khctl status` returns to `ok` and search is `hybrid`.
7. When a later release exists, `khctl upgrade X.Y.Z`, then `khctl rollback --yes`.
