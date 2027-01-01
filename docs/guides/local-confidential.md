# Local confidential consumer guide

How to run the local instance, which is the company's one portal, and an isolated Open WebUI that reads local-only knowledge from the private hub address and has no other way out. For the operator of the hub. The design is in [AI consumption](../architecture/ai-consumption.md), "Two trust zones"; the general Open WebUI steps are in the [Open WebUI guide](open-webui.md).

## What you get

`deploy/open-webui-local/` holds two services:

- `open-webui` (`ghcr.io/open-webui/open-webui:v0.14.3`) sits only on the compose network `inside`, which is `internal: true`: it has no route to the internet or to your LAN. It has its own volume `open-webui-local-data`, so chats and uploads are not shared with a cloud-connected installation.
- `gateway` (`nginx:1.28-alpine`) sits on `inside` and `outside`. It publishes the web UI on `127.0.0.1:${WEBUI_PORT}` (your private TLS proxy serves that at `WEBUI_URL`) and forwards with `stream` to exactly two destinations: `${OLLAMA_HOST}:${OLLAMA_PORT}` and `${HUB_UPSTREAM}:443`. `HUB_PRIVATE_HOST`, the private hub name, is a network alias of the gateway on `inside`, so the application connects to the gateway under the hub's name and TLS (and its certificate) runs end to end.

**`HUB_UPSTREAM` must not be `HUB_PRIVATE_HOST`.** Docker resolves the alias to the gateway itself inside the container, so forwarding to it would loop. Set `HUB_UPSTREAM` to the address of the private hub listener (an IP, or a DNS name that is another name than the alias and that resolves when the gateway starts). `check.sh` refuses to run if they are equal.

The hub has no Open WebUI specific code. A local model that fails is an error: there is no fallback to another model.

## Steps

1. **Register the client.** On the hub host, with the callback URL Open WebUI will show for the server (see step 5; it is built from `WEBUI_URL`):
   `kh client create --name "Open WebUI local" --redirect-uri <callback> --out secret-file`
   The file holds two lines, `client_id: …` and `client_secret: …`. It is shown once; keep it as a file with mode 0600.
2. **Configure.** Copy `env.example` to `env` and set `WEBUI_URL`, `OLLAMA_HOST`, `OLLAMA_PORT`, `HUB_PRIVATE_HOST`, `HUB_UPSTREAM`, `HUB_PUBLIC_HOST` and `LAN_PROBE_HOST` (a live host of your LAN). If the certificate of `HUB_PRIVATE_HOST` comes from a private CA, set `HUB_CA_FILE` to the CA file on the host and add `SSL_CERT_FILE=/certs/hub-ca.pem` to `env`; otherwise it must be publicly trusted. Put `WEBUI_SECRET_KEY=<random>` in a separate `secrets.env` (mode 0600, never committed). This is the one exception to the rule that secrets are files: Open WebUI 0.14.3 reads `WEBUI_SECRET_KEY` only from its environment (its source has no `_FILE` variant, and the profile uses no Docker secret for it), so `docker inspect` shows it to anyone who can run docker on that host. It only signs Open WebUI's own sessions; keep docker access on the host to administrators. Do not put the client secret in either file or in a variable; you paste it into Open WebUI in step 5.
3. **Start.** `docker compose --env-file env --env-file secrets.env up -d`. Point your private proxy at `127.0.0.1:${WEBUI_PORT}`.
4. **Check the egress.** `bash check.sh` (see below). Do not continue until it prints `check: ok`.
5. **Add the MCP server.** In Admin Settings, Integrations, add an MCP (Streamable HTTP) server with URL `https://<HUB_PRIVATE_HOST>/mcp` and authentication "OAuth 2.1 (static)": the `client_id` and `client_secret` of the file. Copy the callback URL Open WebUI shows and, if it differs from the one you registered, create a new client with it and revoke the first. In the same place turn off Direct Connections and user tool servers: direct connections are made by the person's **browser**, outside this network, so the environment setting alone is not enough.
6. **Move n8n feeds.** Feeds of a local-only group use `http://knowledge-hub-local:8080` (its `local_hub.mcp` must stay `true`); the public `/mcp` refuses them.
7. **Release gate ma4.** Before you mark real groups `local_only`, run the canary test (a synthetic group, the member finds the document in the local Open WebUI and the non-member does not, the public connector finds nothing, stopping Ollama makes the chat fail without sending anything elsewhere, and Ollama's cloud-backed models are off on the Ollama host). `check.sh` again after stopping Ollama.

## The two zones

Nothing changes until a group is marked. Set `groups.<g>.local_only: true` in `kh.yaml` and run `khctl setup`: the mark is written to the database in one transaction (a dataset that would mix local-only and other groups, or a `ref` column pointing from a non-local to a local-only dataset, fails the step and names the dataset). Every hub process has a trust zone, `KH_TRUST_ZONE=public` (default) or `local`, read once at start and never taken from a request:

- The **public** instance gives a caller no local-only group: not in search, `get_doc`, `list_groups`, the browser application, the review queue or the read page. A person who holds only local-only groups cannot sign in or refresh there, and a hub key of such a group answers the same 401 as an unknown key. Postgres removes the groups again (`kh.zone_audiences`, `kh.zone_allows`; a missing zone counts as public), so a code mistake does not leak.
- The **local** instance (`KH_TRUST_ZONE=local`, `KH_WORKERS=false`, `KH_OAUTH_DCR=false`, scope `kh:read` only) serves a local-only group to its members. It refuses to start unless dynamic registration is off and, outside dev and test, OAuth is configured. Its citations and links use `local_hub.public_url`. It runs no indexing or processing worker: the public process indexes the text of local-only groups too, so a compromise of the public process still exposes everything (one database serves both).
- Group, label and authority names and descriptions are company-wide: put no secrets in them.
- Command-line tools (`kh move`, `kh records`, dataset import, `kh eval-search`) run as administrators in the local zone. Every tool audit line names `zone` and `withheld`.

## The local instance is the portal

People use one portal: the local instance (`local_hub`, `knowledge-hub-local`). It serves the browser application, the read page and MCP for the groups its members hold, shared and local-only alike, so approvers review there and see the Administration entry (`KH_ADMIN_URL`, when the panel is enabled with a public URL). The public instance is meant to serve only citation pages and MCP.

```mermaid
flowchart LR
    people["People"] -->|"browser application, reviews, library"| local["Local instance (portal)"]
    claude["Claude"] -->|"MCP endpoint, citation read pages"| pub["Public instance"]
    owui["Open WebUI (isolated)"] -->|"MCP endpoint"| local
    local --> db[("PostgreSQL, one database")]
    pub --> db
    local --> obj[("Object store")]
    pub --> obj
```

**Marks and filter.** On the portal every document, record, dataset, search hit and review shows a gray badge `Shared` or a grape badge `Confidential – local only`, and the library has a filter `Confidentiality` (`All`, `Shared`, `Confidential – local only`; URL parameter `confidentiality`). They appear only when `GET /api/v1/me` answers `zone: local`: on the public instance a person sees no local-only row (Postgres returns none, so that filter gives an empty page) and no badge. The browser makes no access decision; the API fields (`local_only`) are added in the browser API only, and MCP answers do not change.

**Turning the public application off.** Set `hub.web_app: false` and `hub.read_page: true` (and keep `hub.mcp: true`). Then the public instance has no application route: `/`, `/auth/`, `/api/v1/`, `/library` and `/reviews/…` answer 404, so old public review links no longer work (a redirect would publish the private address), an old `/doc/<uuid>` link redirects (307) to the citation page `/read/…`, and Claude's citations keep opening on the public `/read/` pages. The review links that workflow keys get from `sync_document` point to the portal (`KH_PORTAL_URL`, rendered from `local_hub.public_url` when `hub.web_app` is false).

**What stays on the public side.** Citation pages and the MCP endpoint of the public hub; the admin panel (masking local-only text); the workers, the `/ingest/upload` endpoint, `/healthz`, `/readyz` and `/metrics`. Zones, row-level security, separate keys and cookies do not change: a session of one instance is refused by the other. Neither the public citation page nor the panel links to the portal, because that would publish the private host name; the portal address appears only in review links returned to workflow keys. The public container still has the review password file mounted when the application is off; it is unused.

## The `local_hub` block of `deployment.yaml`

```yaml
hub:
  web_app: false
  read_page: true      # null or absent: the value of web_app
  mcp: true
local_hub:
  enabled: false
  bind_address: 127.0.0.1     # loopback or a private address, never 0.0.0.0
  port: 8082
  public_url: https://kb-local.example.internal
  allowed_hosts: []
  embedding_is_local: false
  web_app: true               # these three default to true
  read_page: true
  mcp: true
```

The block was called `local` in earlier releases. The old name is refused, also next to `local_hub`: `local was renamed to local_hub: rename the block; to upgrade, write the new file as deployment.yaml.next and follow "Breaking configuration change" in the runbook`. See the [runbook](runbook.md), "Upgrade", for the steps.

`khctl config check` refuses: `local_hub.enabled` without `hub.oidc`; all three switches off; an unspecified or public `bind_address` (`public_bind` does not relax it); a `port` equal to the hub or panel port; a `public_url` that is not https or whose host equals `hub.public_url` or `panel.public_url`. Rendering refuses a `kh.yaml` with a local-only group when `embedding.mode` is `external` and `local_hub.embedding_is_local` is not `true`, whether or not local is enabled. `khctl status` checks (`capabilities`) that each instance runs the interfaces `deployment.yaml` configures, and warns when MCP is off on an enabled instance: **`mcp: false` stops every feed of that instance** (`sync_document`, `ingest_record` and `upsert_rows` go through `/mcp`; `/ingest/upload` stays up).

Enabled, it renders `generated/local.env` and the compose service `knowledge-hub-local` (profile `local`, same image, no migrator password), published on `KH_LOCAL_BIND_ADDRESS:KH_LOCAL_PORT`. It needs the secret `kh_local_session_key`, which `khctl setup` and `khctl upgrade` generate; an upgrade of an install without it succeeds, and its loss does not block an upgrade. `khctl status` expects `knowledge-hub-local` only when it is enabled. Setting `local_hub.enabled: false` and running `khctl setup`, `up`, `restart` or `down` removes a running `knowledge-hub-local` container, so it stops serving local-only groups. Put your own TLS reverse proxy on the private network in front of `bind_address:port`, with a certificate for the private name. Only the consumer host and staff devices may reach that listener.

**Redirect addresses.** Register these at the identity provider (Google: Authorized redirect URIs; Keycloak: Valid redirect URIs): `<hub.public_url>/oauth/callback`, `<hub.public_url>/read/callback`, `<local_hub.public_url>/oauth/callback`, `<local_hub.public_url>/auth/callback` and `<local_hub.public_url>/read/callback`. The portal's sign-in does not work until its three are saved.

## Enhancement of a local-only group

A model's full-page reading of a document of a local-only group is refused unless every condition holds; the hub decides per document from `kh.yaml` **or** the database mark, the stricter wins, and a missing condition refuses the job with a code before any byte is sent: `converter.enhancement.confidential: true`; the endpoint listed by exact address in `confidential_endpoints`; TLS with a pinned authority (`ca_file`) or `same_host: true` for an endpoint on the same machine; a key; with a router also `router_local_only: true` (your statement) and a passed check of the second hop; a valid conformance probe (`khctl enhancement check`); the group named in `converter.enhancement.groups`; and a policy that asks for it. The local instance never runs the enhancement lane and gets no address or token: readers of such a group still need the local instance, but the lane runs on the public instance. `picture_description` stays refused for local-only groups. Steps and the two-machine arrangement: [document enhancement](document-enhancement.md).

## Registered clients

Only an administrator can register a client of the local instance, with the migrator password: `kh client create --name N --redirect-uri URI --config kh.yaml --out FILE [--by EMAIL]` (https, no userinfo or fragment), `kh client list [--json]`, `kh client rotate ID --out FILE` and `kh client revoke ID`. The secret has 256 random bits and is written once to a new file with mode 0600 (`client: <file> exists` when it is there); the database keeps only its SHA-256, and `list` never shows either. `rotate` and `revoke` end every token of the client, and each command is audited (`client_create`, `client_rotate`, `client_revoke`). The local `/token` and `/revoke` accept `client_secret_post` only, with PKCE S256, the exact registered redirect URI and the `resource` check. A client and its tokens are valid only in their zone, so a dynamically registered client is unknown locally, a registered one is unknown publicly, and a public token is refused locally. Registered clients are not purged and do not count against the client limit.

## Feeds, review, BI and embeddings

- **Feeds.** n8n workflows that feed a local-only group use `http://knowledge-hub-local:8080` (the hub key moves to the private address); the public `/mcp` refuses them. A workflow on an external Docker network cannot reach `knowledge-hub-local`, which joins none (open item): run it on the hub's own network or through the private name.
- **Review.** Approvers of a local-only group review on the portal, the local instance's web application. The public queue, proposal view and decision never show a proposal of a local-only group, even to a public approver group, and a proposal whose document group is archived or missing from the configuration is not listed. A policy for a public group cannot name a local-only approver group.
- **BI.** A BI login (`kh_bi_*`) of a local-only group reads nothing.
- **Panel.** The admin panel is public: it masks titles, dataset titles, descriptions, column labels, converter diagnostics, picture fingerprints (`described_images`) and job errors of local-only groups as `(local only)`, and shows counts, ids and settings. The Groups page marks `Local only` and `Not applied yet`. Without a loadable `kh.yaml` it masks every dataset text. Column choices and source names of local-only datasets are masked too, the `source_ref` in the audit detail of a local-only document is masked, and a local-only group is not offered as a dataset audience.
- **Embeddings.** The HTTP embedding provider never embeds a group marked in `kh.yaml` or in the database (read once when the hub starts); those groups are found by full text there. The local instance never uses the HTTP provider: its searches and similar-item lookups stay on full text, because a chat can carry confidential text into a query. A managed Ollama is trusted.
- **Picture descriptions.** A local-only group is never sent to the picture model: `converter.picture_description.groups` may not name one, and the hub asks for no description of a document whose group is local-only in `kh.yaml` or in the database. See [picture descriptions](picture-descriptions.md).

## Moves and declassifying

- Unmarking is explicit. Remove the mark from `kh.yaml` and `khctl setup` keeps the database flag, prints `! group <g> stays local-only: run khctl setup --declassify <g>` and exits 2 (so `khctl upgrade` stops too) until you run `khctl setup --declassify <g>` (repeatable; `kh setup apply --declassify` and `kh distribution setup --declassify` pass it through). The panel cannot declassify.
- `kh dataset set DATASET --audiences A,B --by EMAIL` on a dataset whose audiences are all local-only (marked in `kh.yaml` or in the database) needs `--declassify` when the new audiences are not all local-only (`dataset <d> is local-only; changing its audiences to ones that are not needs --declassify`); it is audited as `dataset_declassified`. It is a command-line flag only: the panel's `dataset.set` has no such argument. Rows and mirror records keep their own `_audience`, so a declassified dataset's old rows stay unreadable to the new audiences.
- `kh move ID --from G --to H --by EMAIL` out of a local-only group (marked in `kh.yaml` or in the database) needs `--declassify`: `move: <G> is local-only; add --declassify`. The audit row of a document move records `declassify` only for a group already applied in the database.
- A document moved into a local-only group leaves a tombstone: the old policy's next sync of the same source reference is refused as withdrawn, and its pending revisions are retired. Moving it out deletes the tombstone.
- Marking recalls nothing: copies in chats, caches, backups and provider logs from before stay.

## Upgrade, migration and rollback

The release that added local-only groups added migrations 0026 (zone functions, `kh.document_moves`) and 0027 (registered clients; the old OAuth functions stay for the previous release). An older image started by hand refuses both the key and the new migrations, and refuses a `kh.yaml` that has `local_only`. `khctl rollback` restores the pre-upgrade backup, which has no local-only handling: content ingested as local-only since then is lost with the restore, and what existed before is served publicly again. Take the groups out of `kh.yaml` before an older image starts.

The release that renamed `local` to `local_hub` (the portal release) adds no migration. Upgrade with `deployment.yaml.next` as the runbook says; `khctl rollback` restores the old `deployment.yaml` with the archive, because the old release refuses `local_hub`.

## Settings that are confirmed

`env.example` sets, and the names were found in the Open WebUI 0.14.3 source: `ENABLE_PERSISTENT_CONFIG=false`, `ENABLE_SIGNUP=false`, `ENABLE_OPENAI_API=false`, `ENABLE_WEB_SEARCH=false`, `ENABLE_CODE_EXECUTION=false`, `ENABLE_CODE_INTERPRETER=false`, `ENABLE_IMAGE_GENERATION=false`, `ENABLE_COMMUNITY_SHARING=false`, `ENABLE_VERSION_UPDATE_CHECK=false`, `OFFLINE_MODE=true`, `RAG_EMBEDDING_ENGINE=ollama`, `OLLAMA_BASE_URL` through the gateway and `TOOL_SERVER_CONNECTIONS=[]`.

**Unconfirmed:** `ENABLE_DIRECT_CONNECTIONS=false`. Its name was not found in the source, so treat it as a request and turn the setting off in the admin UI as well (step 5). The network isolation does not depend on any of these names; they reduce what the application tries.

## check.sh

Run on the host. It executes inside the `open-webui` container and requires that the gateway (port 11434) and `HUB_PRIVATE_HOST:443` connect, that `GET http://gateway:11434/api/version` answers 200 (so Ollama itself runs behind the gateway), that a verified HTTPS request to `https://<HUB_PRIVATE_HOST>/.well-known/oauth-authorization-server` succeeds (this proves the forward reaches the hub and the certificate is trusted), and that `1.1.1.1:443`, `8.8.8.8:53`, `api.openai.com:443`, `huggingface.co:443`, `github.com:443` and `HUB_PUBLIC_HOST:443` do not connect, that `api.openai.com` does not resolve (no DNS leak), and that neither `LAN_PROBE_HOST:443` nor the Docker host (the bridge gateway of the stack's network, ports 22, 80 and 443) answers. Any other result exits 1.

**Host firewall rule.** An `internal` Docker network has no route out, but the host's own address on the bridge still answers whatever listens on the host. Drop that traffic on the host and make the rule persistent (the rule is yours: the profile cannot install it): `iptables -I INPUT -i br-$(docker network inspect -f '{{printf "%.12s" .Id}}' open-webui-local_inside) -j DROP`. Run the rule again after the network is recreated (`docker compose down` removes it), then run `check.sh`.

## What this does not protect against

- The hub proves the client and the path, not the model behind them. A trusted but misconfigured consumer can leak.
- An Ollama host that offers cloud models defeats the gateway; turn them off there (ma4 step 5). This is not verified here.
- Text a person copies out of a chat, and anything the browser sends elsewhere (direct connections, extensions), is outside this network.
- A stolen token works inside the private network until it expires or is revoked.
- Anyone who can reach the private listener can try to sign in: keep it to the consumer host and staff devices.

## Rotating the secret

`kh client rotate <client_id> --out new-secret-file` writes a new secret; the old one stops working. Paste the new `client_secret` into the MCP server in Open WebUI and delete the file. Revoke a client with `kh client revoke <client_id>`. `WEBUI_SECRET_KEY` is rotated by editing `secrets.env` and restarting; people sign in again.
