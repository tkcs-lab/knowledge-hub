# Knowledge hub configuration

Every `KH_*` environment variable read by `knowledge_hub/settings.py`, every key of the `kh.yaml` file named by `KH_CONFIG_FILE`, the `kh` commands and `kh setup`.
Secrets are never variables: a `*_FILE` setting names a file that holds the secret. In the product install `khctl` renders these variables from `deployment.yaml` and `config/kh.yaml`; the `deployment.yaml` keys, the `kh distribution` commands and the `khctl` commands are in [distribution](distribution.md).

## Environment variables

Unknown `KH_*` variables are ignored. `kh serve` and every other command exit 2 on a settings or config error.

### Runtime and caller verification

| Variable | Default | Meaning |
|---|---|---|
| `KH_ENV` | `prod` | `dev`, `test` or `prod`. `prod` refuses `KH_DEV_IDENTITY` and the fake embedder. |
| `KH_DEV_IDENTITY` | none | JSON `{"sub", "principal_type", "audiences", "email"?}` used for requests with no `Authorization` header (a malformed one is a 401, never the dev identity). `principal_type` is `claude_client` or `n8n_workflow`. Refused when `KH_ENV=prod` and when OAuth is on. `audiences` is ignored for a `claude_client`: its groups come from its `email` through `people` in `kh.yaml`, so a dev identity without a listed email reads nothing. For an `n8n_workflow` the audiences that are configured groups are held. |
| `KH_ALLOWED_HOSTS` | empty | Comma list of `host:port` entries accepted in the `Host` header (DNS-rebinding protection), for example `knowledge-hub:8080`. A bare host gets HTTP 421. |
| `KH_MAX_BODY_BYTES` | `1048576` | Largest `/mcp` request body; larger gets 413. |
| `KH_TRUST_ZONE`, `KH_WORKERS` | `public`, `true` | `public` or `local`, read once at start: only `local` serves a local-only group, and refuses to start unless `KH_OAUTH_DCR=false` and (outside dev and test) OAuth is configured. `KH_WORKERS=false` starts no worker. See [local confidential](../guides/local-confidential.md). |

### Sign-in and OAuth

Secrets only as `*_FILE`. OAuth is on only when `KH_PUBLIC_URL` and all three `KH_OIDC_*` settings are set; some but not all exits 2 with `KH_OIDC_* and KH_PUBLIC_URL must be set together`. With OAuth off only hub keys work. `kh serve` does not print which paths are on (the message is logged at INFO level and no logging is configured); check `/.well-known/oauth-authorization-server`. The old PrivacyFence variables are gone; a leftover one is ignored like any unknown `KH_*` variable.

| Variable | Default | Meaning |
|---|---|---|
| `KH_PUBLIC_URL` | none | `https://host` with no path, userinfo, query, fragment or trailing slash; `http://` only when `KH_ENV` is `dev` or `test` and the host is `localhost`, `127.0.0.1` or `[::1]`. It is the authorization server's issuer; the resource is `<KH_PUBLIC_URL>/mcp`. |
| `KH_OIDC_ISSUER` | none | Issuer of the upstream OIDC provider that checks the password (Google or Keycloak). |
| `KH_OIDC_CLIENT_ID` | none | The hub's client id at that provider. |
| `KH_OIDC_CLIENT_SECRET_FILE` | none | File with the client secret. |
| `KH_OIDC_ALLOWED_DOMAINS` | empty | Comma list of lower-case email domains; required when OAuth is on (`KH_OIDC_ALLOWED_DOMAINS is required when OAuth is on`). |
| `KH_OIDC_HOSTED_DOMAINS` | none | Comma list; when set the ID token's `hd` must be in it. Required for a Google issuer (`accounts.google.com`): `KH_OIDC_HOSTED_DOMAINS is required for a Google issuer`. |
| `KH_OAUTH_DCR` | `true` | Mount dynamic client registration (`/register`). |
| `KH_OAUTH_REDIRECT_ALLOWLIST` | `https://claude.ai/api/mcp/auth_callback,http://localhost,http://127.0.0.1` | Comma list. An `https` entry matches only the identical URI; an `http://localhost` or `http://127.0.0.1` entry matches any port and path on that exact host, with no userinfo or fragment. Checked at registration, at `/authorize` and in the callback. |
| `KH_OAUTH_SCOPES` | `kh:read,kh:write` | Scopes the hub grants and advertises to OAuth clients: a subset of `kh:read,kh:write` that includes `kh:read` (else `KH_OAUTH_SCOPES must be a subset of kh:read,kh:write that includes kh:read`). `kh:read` alone makes every OAuth client read-only, tokens already issued included; the default tool list otherwise shows write tools that are refused at call time. The distribution renders it from `hub.oauth_scopes`. |
| `KH_OAUTH_ACCESS_TTL_SECONDS` | `3600` | 300 to 86400. |
| `KH_OAUTH_REFRESH_TTL_DAYS` | `30` | 1 to 365; also the length of a refresh family counted from the first sign-in. |
| `KH_OAUTH_MAX_CLIENTS` | `200` | Registered clients that were authorised plus unauthorised ones younger than one hour; more is refused. `kh daily` purges old ones. |
| `KH_OAUTH_REGISTER_PER_MIN`, `KH_OAUTH_AUTHORIZE_PER_MIN` | `30`, `600` | Requests per minute for the whole hub: to `/register`, and to `/authorize`, `/oauth/callback` and `/oauth/consent` together (429 above it). |

### Directory

Read by `kh serve` (the view) and by `kh directory` and `kh setup`. The sync is a separate process with its own secret files: `kh serve` never needs the Google key or the Keycloak secret. The hub never holds admin credentials; `kh setup` does.

| Variable | Default | Meaning |
|---|---|---|
| `KH_DIRECTORY_VIEW_SECONDS` | `30` | 5 to 600: how often `kh serve` re-reads the snapshot. |
| `KH_DIRECTORY_GOOGLE_CREDENTIALS_FILE` | none | Service account key (JSON) for domain-wide delegation. |
| `KH_DIRECTORY_GOOGLE_SUBJECT` | none | Admin address the key impersonates (a dedicated reader account with a custom role: Groups read and Users read). |
| `KH_DIRECTORY_KEYCLOAK_URL` | none | Base URL, no trailing slash; `https` unless `KH_ENV` is `dev` or `test` or the host is a single-label name such as `keycloak` on the internal admin network. |
| `KH_DIRECTORY_KEYCLOAK_REALM` | none | Realm name. |
| `KH_DIRECTORY_KEYCLOAK_CLIENT_ID` | none | Service-account client with the realm-management roles `view-users`, `query-users` and `query-groups`. |
| `KH_DIRECTORY_KEYCLOAK_CLIENT_SECRET_FILE` | none | File with that client's secret. |
| `KH_DIRECTORY_KEYCLOAK_SUBGROUPS` | `false` | `true` also reads the members of subgroups. Off by default: anyone who manages a subgroup could otherwise grant access to the parent. |

### Database

| Variable | Default | Meaning |
|---|---|---|
| `KH_DB_HOST` | `postgres` | Postgres host; a directory path means a unix socket. |
| `KH_DB_PORT` | `5432` | Postgres port. |
| `KH_DB_NAME` | `kh` | Database name. |
| `KH_DB_MIGRATOR_PASSWORD_FILE` | none | Password file for `kh_migrator` (`kh migrate`, `kh setup`, the admin commands, `kh key`, `kh directory plan|people|show`, the panel's `migrations` health check). No file means no password. |
| `KH_DB_APP_PASSWORD_FILE` | none | Password file for `kh_app` (the request path). |
| `KH_DB_INDEXER_PASSWORD_FILE` | none | Password file for `kh_indexer` (worker, reindex, daily, requeue, `kh audit list`, `kh directory sync` and the panel). |
| `KH_DB_REVIEW_PASSWORD_FILE` | none | Password file for `kh_review`, the only role that may publish or decide a revision (the review pool of the web application, at most 4 connections). `kh setup` creates the role from it. The pool exists only when the web application is on; see "Web application". |

### Config file

| Variable | Default | Meaning |
|---|---|---|
| `KH_CONFIG_FILE` | none | Path of `kh.yaml`. Without it the built-in defaults apply (no people, no groups, the three default authority categories, no policies). The branding files named in `ui.branding` are read from `KH_BRANDING_DIR` (hub and panel; default `<directory of KH_CONFIG_FILE>/branding`). |
| `KH_CONFIG_WATCH_SECONDS` | `10` | Seconds between two checks of `kh.yaml` by `kh serve` (0 to 3600; 0 switches the watch off). `kh serve` exits with code 75 after a valid change that is still the same at the next check, and the container's restart policy brings it back. For `kh directory sync --every` the value only switches the watch on (above 0): the sync checks once per interval and restarts one to two intervals after the change. |

### Web application, read page and MCP endpoint

Three switches decide which interfaces an instance serves; each is independent of the other two. **The application is no longer turned on by the session key alone**: `KH_SESSION_KEY_FILE` only supplies the signing key, and an instance that has it must say which interface it is for.
- **`KH_WEB_APP`** (default `false`): the browser application at `<KH_PUBLIC_URL>/`, its REST API under `/api/v1/` and the sign-in under `/auth/` (reviewing: see the [governance guide](../guides/governance.md)). On only with OAuth (`KH_PUBLIC_URL` and the `KH_OIDC_*` settings) and `KH_SESSION_KEY_FILE`; off, `/`, `/auth/*`, `/api/v1/*`, `/assets/`, `/library` and `/reviews/…` have no route and answer 404. The `kh_review` pool exists when it is on and `KH_DB_REVIEW_PASSWORD_FILE` is set. Register `<KH_PUBLIC_URL>/auth/callback` at the identity provider. **`KH_CURSOR_KEY_FILE` is required when the application is on**: `GET /api/v1/documents` signs its cursors with it, so `kh serve` refuses to start with `KH_WEB_APP=true` and the cursor key unset (the product always sets both).
- **`KH_READ_PAGE`** (default `false`, it was `true` and needed the application): the read page `GET /read/<id>` that citation links (`hub_url`) point to, independent of the application. Off, `/read/<id>` answers 404 and `hub_url` is empty. It has its own sign-in, so register `<KH_PUBLIC_URL>/read/callback`; its cookie `__Host-kh_read` (HttpOnly, Secure, SameSite Lax) is signed with the key of `KH_SESSION_KEY_FILE` under its own purposes and lives `KH_REVIEW_SESSION_MINUTES`. With the page on and the application off, `GET /doc/<uuid>` answers 307 to `/read/doc:<uuid>` (no lookup, `Cache-Control: no-store`, `Referrer-Policy: no-referrer`; anything but a canonical lower-case UUID answers 404), so the `url` values MCP answers gave out still work. `/doc/<uuid>/v/<n>` answers 404.
- **`KH_MCP`** (default `true`): `/mcp` and the OAuth authorization server (the two well-known documents, `/authorize`, `/token`, `/register`, `/revoke`, `/oauth/…`). `false` registers none of them and runs no MCP session manager; they answer 404. **`KH_MCP=false` stops every feed of that instance**: `sync_document`, `ingest_record` and `upsert_rows` go through `/mcp`. `/ingest/upload`, `/healthz`, `/readyz`, `/metrics` and the workers never depend on a switch.
- **`KH_PORTAL_URL`** (default none): the portal that review links point to when this instance has no application (public zone only). A `review_url` of a pending revision is the instance's own `/reviews/<revision>` with the application on, else `<KH_PORTAL_URL>/reviews/<revision>`, else empty. Only workflow keys get this field.

`/readyz` `checks` holds `web`, `read` and `mcp`, each `on` or `off`; the panel's `mcp` check answers `ok` with the detail `off` when the endpoint is off. Without the product bundle you must set `KH_WEB_APP` (and `KH_READ_PAGE`) yourself. Start-up errors (exit 2), checked in this order after the 32-byte key length check: (1) `KH_SESSION_KEY_FILE is set: set KH_WEB_APP to true or false` (key file set, `KH_WEB_APP` absent); (2) `KH_SESSION_KEY_FILE is set but KH_WEB_APP and KH_READ_PAGE are false`; (3) `KH_WEB_APP and KH_READ_PAGE need KH_PUBLIC_URL and the KH_OIDC_ settings`; (4) `KH_SESSION_KEY_FILE is required when KH_WEB_APP or KH_READ_PAGE is true`; (5) the cursor-key error above; (6) `KH_PORTAL_URL`: empty means none, it must pass the public URL check (`https`, no path), `KH_PORTAL_URL is only for the public zone` in the local zone, `KH_PORTAL_URL must differ from KH_PUBLIC_URL`. Other notes: `GET /api/v1/ui/config` answers `font_family` as an empty string when none is set (the application then uses the system font). The public-host path prefixes (`/assets/`, `/auth/`, `/api/v1/`, `/branding/`, `/library`, `/doc/`, `/rec/`, `/reviews`, `/datasets`, and the exact `/`, `/signin`, `/search`, `/profile`) are plain prefix matches: `/libraryx` passes the host guard and the application answers 404. **`KH_REVIEW_KEY_FILE` is removed**: it is ignored, and `kh serve` logs "KH_REVIEW_KEY_FILE is no longer used" once when it is still set.

| Variable | Default | Meaning |
|---|---|---|
| `KH_SESSION_KEY_FILE` | none | File with the key that signs the session cookie `__Host-kh_session`, the read page cookie, the flow cookie and the CSRF token; at least 32 bytes after stripping (`KH_SESSION_KEY_FILE must hold at least 32 bytes`, exit 2). Required when `KH_WEB_APP` or `KH_READ_PAGE` is true; it does not turn anything on by itself. A file of its own, never the panel's key. |
| `KH_SESSION_MINUTES` | `480` | 15 to 720: lifetime of the session cookie. |
| `KH_REVIEW_SESSION_MINUTES` | `60` | 5 to 60: how old a sign-in may be for a review decision; older answers 401 `reauth` and the application signs the person in again. It is also the lifetime of the read page session (`__Host-kh_read`). |
| `KH_ADMIN_URL` | none | `https://host` with no path: the panel's address, only to draw the "Administration" link (the product renders it from `panel.public_url`). |
| `KH_WEBUI_DIR` | packaged `knowledge_hub/webui/dist` | Directory of the reader build; without a build `/` answers 503 "the web application is not built". |
| `KH_DOWNLOAD_CONCURRENCY` | `4` | 1 to 32: original downloads (`/api/v1/documents/{id}/original`) at once; more answer 429. |

### Setup credentials (`kh setup` only)

| Variable | Default | Meaning |
|---|---|---|
| `KH_SETUP_PG_ADMIN_DSN_FILE` | none | File with a Postgres superuser (or role-creating) DSN. Optional: without it the `postgres` step only checks. The product does not use it. |

The `kh serve` service never mounts these files. The hub never holds admin credentials; `kh setup` does. The directory sync is a separate process with its own secret files (see "Directory").

### Admin panel (`kh panel serve` only)

`kh panel serve` reads `PanelSettings` (prefix `KH_PANEL_`; `KH_ENV` and `KH_CONFIG_FILE` are shared with the hub) and also the ordinary `KH_*` database and setup variables of the other commands. It never needs `KH_PUBLIC_URL` or `KH_OIDC_*`: those belong to the hub's own sign-in, and the panel has a client of its own. The admin build comes from `KH_PANEL_WEBUI_DIR` (default the packaged `panel/webui/dist`). Secrets are files. A mistake exits 2 with one line; the first missing variable is named, in the order of the table, `KH_CONFIG_FILE` first.

| Variable | Default | Meaning |
|---|---|---|
| `KH_CONFIG_FILE` | none | Required. The `kh.yaml` the panel reads for `admins` and edits through the admin commands. |
| `KH_PANEL_PUBLIC_URL` | none | `https://host` with no path; the panel's address and the base of the redirect URI `<url>/auth/callback`. `http://` only when `KH_ENV` is `dev` or `test` and the host is local. Required (`KH_PANEL_PUBLIC_URL must be an https URL without a path` for a bad value). The `Host` header of every request except `/healthz` must equal its host. |
| `KH_PANEL_OIDC_ISSUER` | none | Issuer of the upstream OIDC provider (Google or Keycloak). Required. |
| `KH_PANEL_OIDC_CLIENT_ID` | none | The panel's client id at that provider. Required. |
| `KH_PANEL_OIDC_CLIENT_SECRET_FILE` | none | File with the client secret. Required. |
| `KH_PANEL_OIDC_ALLOWED_DOMAINS` | empty | Comma list of lower-case email domains. Required. |
| `KH_PANEL_OIDC_HOSTED_DOMAINS` | empty | Comma list; the ID token's `hd` must be in it. Required for the issuer host `accounts.google.com` (`KH_PANEL_OIDC_HOSTED_DOMAINS is required for a Google issuer`). |
| `KH_PANEL_SESSION_KEY_FILE` | none | File with the key that signs the sign-in and session cookies; at least 32 bytes after stripping. Required. Not the OIDC client secret. |
| `KH_PANEL_SESSION_HOURS` | `8` | 1 to 24: lifetime of the session cookie. |
| `KH_PANEL_HUB_URL` | `http://knowledge-hub:8080` | Where the Health tab calls `/healthz` of the hub. |
| `KH_PANEL_DEV_ADMIN` | none | An email that is always the administrator, with no sign-in; the other `KH_PANEL_*` sign-in variables become optional. Only with `KH_ENV` `dev` or `test` (`KH_PANEL_DEV_ADMIN is only allowed when KH_ENV is dev or test`). |

The subprocesses of the panel get every `KH_*` variable except `KH_PANEL_*`, so the panel container also carries the credentials `kh check` and `kh setup plan` need; the bundle's `compose.yaml` gives the panel service exactly those.

### Embeddings

| Variable | Default | Meaning |
|---|---|---|
| `KH_EMBED_PROVIDER` | `ollama` | `ollama`, `http` or `fake`. `fake` is allowed only with `KH_ENV` `dev` or `test`. Chosen once per deployment, for documents and queries alike. |
| `KH_OLLAMA_URL` | none | Ollama base URL (`POST /api/embed`). Required for `ollama`. |
| `KH_EMBED_MODEL` | `bge-m3` | Model name. Vectors are compared only with chunks of the same model. |
| `KH_OLLAMA_PULL` | `true` | Read by `kh distribution embed-check` and the model pull of setup: `true` lets `--pull` pull a missing model onto the Ollama at `KH_OLLAMA_URL`. The distribution renders it from `embedding.pull_missing`; do not set it by hand. |
| `KH_EMBED_DIM` | `1024` | Vector size; the provider refuses any other. The column is `vector(1024)`. |
| `KH_EMBED_ALLOWED_AUDIENCES` | unset (all) | Comma list of groups. The `ollama` provider embeds only chunks whose group is in it; others are found by full text only. The distribution renders it from `embedding.groups`. |
| `KH_EMBED_MODEL_DIGEST` | none | Read by `kh distribution embed-check`: the digest the model on the Ollama must have, as `sha256:` plus hex or as the 12 characters `ollama list` shows; a replaced model fails the check. Rendered from `embedding.model_digest`. |
| `KH_EMBED_HTTP_URL`, `KH_EMBED_HTTP_TOKEN_FILE` | none | Endpoint of the `http` provider, which must serve the same model as `KH_EMBED_MODEL`, and its token file. |
| `KH_EMBED_HTTP_ALLOWED_AUDIENCES` | `all` | Comma list of groups. The `http` provider embeds only chunks whose group is in it; others are found by full text only. |

### Blob storage (S3-compatible)

| Variable | Default | Meaning |
|---|---|---|
| `KH_S3_ENDPOINT` | none | Endpoint URL, path-style addressing. |
| `KH_S3_BUCKET` | none | Bucket for record bodies (`records/<uuid>`) and document revisions (`docs/<document uuid>/<revision uuid>/<sha256>` for a published document; a revision of a never-published draft may carry a different uuid in its key, written once and checked against the SHA-256 on every read). |
| `KH_S3_ACCESS_KEY_FILE`, `KH_S3_SECRET_KEY_FILE` | none | Files with the access key and the secret key. |
| `KH_S3_REGION` | `garage` | Region used when signing requests. |

A partial S3 setting is a startup error. With no S3 setting `ingest_record`, `sync_document` and `get_doc` of a record or document are unavailable.

### Search, limits and tools

| Variable | Default | Meaning |
|---|---|---|
| `KH_CURSOR_KEY_FILE` | none | HMAC key for `search` and list cursors. Without it `search` fails with an internal error, and `kh serve` refuses to start when the web application is on. |
| `KH_CHUNKER_VERSION` | `1` | Part of the chunk hash; raising it re-chunks every document on the next sync. |
| `KH_RRF_K` | `60` | Reciprocal-rank-fusion constant. |
| `KH_SEARCH_POOL` | `50` | Candidates per list (vector and full text) before fusion. |
| `KH_SEARCH_MIN_SIMILARITY` | `0` | Smallest cosine similarity (0 to 1) between the query and a chunk for the chunk to enter `search`'s vector list; `0` switches the floor off. A full-text match is kept whatever its similarity. Calibrate it as the runbook says ("Calibrating the search similarity floor"). |
| `KH_STALE_WEIGHT` | `0.5` | Multiplier for a stale hit (while `KH_REVIEW_OVERDUE_HALF_LIFE_DAYS` is 0) or an included outdated or superseded hit. |
| `KH_REVIEW_OVERDUE_HALF_LIFE_DAYS` | `0` | 0 to 36500. Above 0, a search hit on a document past its `review_by` is weighted `floor + (1 - floor) * 0.5^(days overdue / half-life)` instead of `KH_STALE_WEIGHT`; 0 switches this off. Records are not weighted by age; superseded and outdated hits keep `KH_STALE_WEIGHT`. Start with `180`. |
| `KH_REVIEW_OVERDUE_FLOOR` | `0.5` | 0 to 1: the weight an overdue document approaches as it gets further overdue. `0.5` keeps every overdue document at or above today's stale weight. |
| `KH_SIMILAR_LIMIT`, `KH_SIMILAR_MIN_SCORE` | `3`, `0.5` | Most `similar` items `ingest_record` returns, 0 to 10 (0 switches the lookup off), and the smallest `similarity` (0 to 1) an item needs to be listed. |
| `KH_SEARCH_MAX_OFFSET` | `100` | Largest offset a `search` cursor may carry; above it `CURSOR_FOREIGN`. |
| `KH_MAX_RECORD_BYTES` | `1048576` | Largest `ingest_record` body and `sync_document` text (was `KH_MAX_RAW_BYTES`). |
| `KH_RATE_LIMIT_PER_MIN` | `120` | Tool calls per minute per caller `sub`. The bucket is in memory, so the limit is per process. |
| `KH_MCP_MAX_HITS`, `KH_MCP_MAX_BODY_BYTES`, `KH_MCP_OPENS_PER_HOUR` | `50`, `1048576`, `300` | Retrieval limits. Despite the `MCP` in the names, the first two also bound the REST API. `KH_MCP_MAX_HITS` (1 to 200) is the largest `limit` of `search` (MCP and REST search alike); a larger request is cut to it. `KH_MCP_MAX_BODY_BYTES` (1024 to 4194304) is the most bytes of a document, record or section body `get_doc` returns (the REST record and document bodies share it); a longer text is cut and the answer sets `truncated: true`. `KH_MCP_OPENS_PER_HOUR` (0 to 100000) is the `get_doc` calls per hour per caller `sub` made through MCP (the read page is not charged); above it the answer is `read budget exceeded; retry in <n> seconds` and the call counts as outcome `budget`; 0 switches the budget off. Its bucket is in memory, so the limit is per process. |
| `KH_MCP_AUDIT_LOG` | `true` | Write one JSON audit line per tool call on the logger `knowledge_hub.audit` (see the [runbook](../guides/runbook.md#mcp-service)); `false` switches it off. The caller hash needs `KH_CURSOR_KEY_FILE`; without it `caller` is empty. |
| `KH_QUERY_TIMEOUT_MS` | `3000` | 100 to 5000: `statement_timeout` of one `query` call; above it the answer is `query took too long; narrow it with where or limit`. |
| `KH_QUERY_MAX_ROWS` | `1000` | 1 to 5000: the largest `limit` of `query`; more rows set `truncated`. |
| `KH_DATASET_HISTORY_DAYS` | `730` | 1 to 36500: days `kh daily` keeps closed row versions of datasets that have `history` on. |
| `KH_RECORD_PURGE_DAYS` | `30` | 1 to 3650: days `kh daily` keeps records that `delete_records` hid before it deletes the row, the chunks and the S3 body. |
| `KH_DOCUMENT_PURGE_DAYS` | `90` | 1 to 3650: days `kh daily` keeps a withdrawn document before it deletes the row, its revisions, its chunks and its S3 blobs. |
| `KH_BI_ENABLED` | `false` | `true` allows `kh dataset bi-role` (read-only per-group database logins for BI tools; see the runbook, "BI access"). The command also needs `KH_SETUP_PG_ADMIN_DSN_FILE`. |
| `KH_METRICS_TOKEN_FILE` | none | Bearer token for `/metrics`. Without it the route does not exist. The file is read on every request, so the token can be rotated. |

### Document processing

Uploads and the converter ([document processing](../guides/document-processing.md); the enhancement, retention and stage settings, and the `kh processing`, `kh enhancement` and `kh candidates` commands are in the [processing reference](processing.md)). Processing is on only when `KH_CONVERTER_URL` is set, together with the token file (else exit 2: `KH_CONVERTER_URL and KH_CONVERTER_TOKEN_FILE are set together`). `KH_CONVERTER_DESCRIBE_GROUPS` (comma separated groups, default empty = off; the distribution renders it from `converter.picture_description.groups`) names the groups whose pictures get [descriptions](../guides/picture-descriptions.md).

| Variable | Default | Meaning |
|---|---|---|
| `KH_CONVERTER_URL` | none | `http` or `https` URL of `kh-convert`, for example `http://kh-convert:8090`. Unset: uploads answer 503. |
| `KH_CONVERTER_TOKEN_FILE` | none | File with the bearer token (at least 32 bytes); the same file as the converter's `KHC_TOKEN_FILE`. |
| `KH_CONVERTER_TIMEOUT_SECONDS` | `900` | 60 to 7200: time limit of one converter call; above it the rendition fails with `timeout_total`. |
| `KH_CONVERTER_MAX_RESPONSE_BYTES` | `67108864` | 1048576 to 268435456: largest converter answer. |
| `KH_MAX_ORIGINAL_BYTES` | `52428800` | 1 to 209715200: largest upload (413 above it). |
| `KH_UPLOAD_CONCURRENCY` | `2` | 1 to 8: uploads read at the same time (429 after 5 s). |
| `KH_UPLOAD_TTL_HOURS` | `24` | 1 to 168: how long an unused upload lives; `kh daily` deletes it. |
| `KH_UPLOADS_PER_KEY` | `50` | 1 to 1000: open uploads one key may hold. |
| `KH_PROCESSING_OCR_LANG` | `eng+hun` | OCR languages, `^[a-z]{3}(\+[a-z]{3})*$`; the image holds `eng` and `hun` only. |
| `KH_PROCESSING_MAX_PAGES` | `1000` | 1 to 5000: more pages fail with `too_many_pages`. |
| `KH_PROCESSING_MAX_TOKENS` | `512` | 128 to 2048: chunk size in bge-m3 tokens. |
| `KH_PROCESSING_DOCUMENT_TIMEOUT` | `600` | 30 to 7200, sent to the converter; must be below `KH_CONVERTER_TIMEOUT_SECONDS`, else start fails. |
| `KH_PROCESSING_LEASE_SECONDS` | `1200` | 120 to 14400: lease of a conversion job in the processing lane. |

`KH_PROCESSING_OCR_LANG`, `_MAX_PAGES`, `_MAX_TOKENS` and `_DOCUMENT_TIMEOUT` are part of the rendition's configuration hash, with the version of the text check: changing one means `kh reprocess`. Uploads also need `KH_ALLOWED_HOSTS`.

**Converter (`kh-convert`, environment only).**

| Variable | Default | Meaning |
|---|---|---|
| `KHC_TOKEN_FILE` | required | File with the bearer token (at least 32 bytes). |
| `KHC_ARTIFACTS_PATH` | `/opt/kh-convert/models` | Baked-in models and the bge-m3 tokenizer. |
| `KHC_MAX_BYTES` | `52428800` | Largest accepted body. |
| `KHC_MEMORY_BYTES` | `6442450944` | Resident memory limit of one conversion; the child is killed above it. |
| `KHC_PORT` | `8090` | Listening port. |

### Usage log

| Variable | Default | Meaning |
|---|---|---|
| `KH_USAGE_LOG` | `true` | Log people's searches and opens in `kh.usage_events`. `false` switches logging off. Nothing is logged while `KH_CURSOR_KEY_FILE` is unset. |
| `KH_USAGE_RETENTION_DAYS` | `180` | Days to keep usage events, 1 to 3650; `kh daily` deletes older ones, and the `usage` tool never reads past it. |

`KH_CURSOR_KEY_FILE` is also the source of the searcher hash stored with each event, so rotating it resets the distinct-people counts of the usage log. Removed settings (a leftover one is ignored like any unknown `KH_*` variable): every setting of the Git server (URL, tokens, organisation), the push webhook secret, the technical-repo poll, the setup credentials for the Git server and for Slack hooks, `KH_TIER_WEIGHTS` (the weights are the `weight` of each category in `kh.yaml`), `KH_PROPOSE_MAX_BYTES`, `KH_PROPOSE_MAX_OPEN`, `KH_DEFAULT_REVIEW_DAYS` (still read, nothing uses it), `KH_MAX_RAW_BYTES` (renamed), every `KH_AGENT_*`, `KH_CI_STATUS_LOGINS`, `KH_PROMOTION_DAILY_LIMIT`, `KH_SUPERSEDED_WEIGHT`, `KH_DISPUTED_WEIGHT` and `KH_GRIST_*`. The exact names are listed in the [runbook](../guides/runbook.md), "Cut-over to the unified model". New settings: `KH_DB_REVIEW_PASSWORD_FILE`, `KH_REVIEW_SESSION_MINUTES` and `KH_DOCUMENT_PURGE_DAYS`; the web application adds `KH_SESSION_KEY_FILE`, `KH_SESSION_MINUTES`, `KH_ADMIN_URL`, `KH_BRANDING_DIR`, `KH_WEBUI_DIR` and `KH_DOWNLOAD_CONCURRENCY` (see "Web application"), and the panel `KH_PANEL_WEBUI_DIR`. `KH_REVIEW_KEY_FILE` was removed with the review page.

## Commands

| Command | Use |
|---|---|
| `kh serve [--port 8080]` | Run the HTTP app and the job worker. Exits with code 75 when `kh.yaml` changes validly and `KH_CONFIG_WATCH_SECONDS` is above 0: open requests get 10 s to finish and are then cut off, running jobs get up to 60 s, and after 90 s the process leaves in any case; the restart policy of the container starts it again. `/healthz` answers `ok` with the header `X-KH-Config-Digest`. |
| `kh panel serve [--port 8081]` | Run the admin panel: sign-in, the admin application and the write path through the admin commands. One process; see "Admin panel" in the runbook. Exit 2 on a settings error. |
| `kh api openapi --which hub\|admin --out PATH` | Write the OpenAPI 3.1 document of the hub's REST API (`hub`) or of the panel's admin API (`admin`) from the contract models and route lists in `knowledge_hub.api`; the hub's file is committed as `web/openapi.json` and a test fails when it drifts. |
| `kh migrate` | Apply the pending migrations as `kh_migrator`. Refuses a database that predates the baseline. |
| `kh setup plan\|apply --config kh.yaml` | Check or build the environment; see below. |
| `kh label add\|rename\|archive\|unarchive\|remove\|list` | Edit the labels of `kh.yaml` and apply the change; see `kh admin commands`. |
| `kh group add\|remove\|archive\|unarchive\|member\|approver\|list` | Edit the groups of `kh.yaml` and apply the change. |
| `kh person add\|remove\|list` | Edit `people` (and with `--from-groups` the group lists) and apply the change. |
| `kh key create --group G [--tools t1,t2] --name N [--policy P] [--expires-days D] [--out FILE]` | Create a hub key (`khk_<id>.<secret>`) for one active group. Default tools `search,ingest_record`; the write tools (`ingest_record`, `sync_document`, ...) are for hub keys only (a Claude connector cannot call them); `--tools move_item` gives `key: unknown tool move_item`, because moves are `kh move`. `--policy P` binds the key to an ingestion policy of its group (`key: policy <p> does not exist (run kh setup apply)`, `key: policy <p> belongs to group <g>, not <k>`); without a policy no document or record write works. The key is shown once (or written to FILE, mode 0600). With `--out FILE` the file holds the line `key: khk_<id>.<secret>`; the bearer value is the part after `key: `. Errors, exit 1: `key: group <G> is not an active group`, `key: unknown tool <t>`, `key: tool <t> cannot be given to a key`, `key: name <N> is not valid`. |
| `kh key list [--json]` | Tab-separated `id name group policy tools expires last_used status` (`active`, `expired` or `revoked`); never a secret. |
| `kh key set-policy ID POLICY` | Bind an existing key to a policy of its group (the same checks as `--policy`). |
| `kh key revoke ID` | Revoke a key and retire its pending revisions; `key: <id> not found` exits 1. |
| `kh directory sync [--once \| --every N] [--accept-change]` | Fetch the groups of the provider and store the snapshot. Exit 0, 1 (`directory: <provider>: <reason>`) or 3 (refused change: rerun with `--accept-change`). `--every` loops and logs errors; the previous snapshot stays; it also reads `kh.yaml` after each sleep and exits with code 75 on a valid change (see `KH_CONFIG_WATCH_SECONDS`). Run it as a separate service with its own secret files. |
| `kh directory plan`, `people [--json]`, `show` | `plan`: group, person and skip counts and one `skip <group> <role> <who>: <reason>` line per skip; exit 1 when the snapshot is missing or stale. `people`: the effective people with `login`, `email`, `source` (`static` or `directory`), `groups` and `approver_of`. `show`: the provider and the snapshot's age and size, or `snapshot: none`. |
| `kh client create\|list\|rotate\|revoke` | Register and manage the confidential OAuth clients of the local instance; the secret is written once to a 0600 file. See [local confidential](../guides/local-confidential.md). |
| `kh dataset create\|add-column\|rename-column\|drop-column\|set-flags\|set-choices\|set\|import\|list\|show\|delete\|bi-role` | Define and change datasets and their columns, load a CSV file, and manage BI logins; administrators only (`--by` must be in `admins`; `list`, `show` and `bi-role list` need no `--by`). `--config` defaults to `KH_CONFIG_FILE`. Prints `dataset: <done>` or `dataset: <reason>`; exit 0 done, 1 refused, 2 bad arguments (a `drop-column` or history removal without `--yes`, `--finish` without `--sync-id`, a malformed `--sync-id`). `set --audiences` that takes a local-only dataset to audiences that are not all local-only needs `--declassify` (audited as `dataset_declassified`). Details are in the runbook, "Datasets" and "BI access", and in [feeds](../guides/feeds.md). |
| `kh document list [--audience G] [--source S] [--policy P] [--state published\|draft\|withdrawn]... [--limit N] [--after doc:<uuid>] [--json] [--config FILE]` | List documents ordered by id; default state `published`, `--limit` 1 to 500 (default 100). `--json` prints `{"items": [...], "next": "doc:<uuid>" \| null}`; otherwise one tab-separated line of id, group, state, source, source reference and policy. No body or excerpt. Needs no `--by`. |
| `kh document withdraw ID... --by EMAIL [--config FILE] (--dry-run \| --confirm DIGEST)` | Withdraw 1 to 500 documents (`doc:<uuid>`), drafts included, whatever their policy says. Prints one JSON line (`digest`, `operation`, `dry_run`, `count`, `withdrawn`, `already_withdrawn`, `warnings`, `items`). Exit 0 done; 1 refused; 2 bad arguments, neither or both of the flags, or a changed preview. |
| `kh document purge ID... --by EMAIL [--config FILE] (--dry-run \| --confirm DIGEST)` and `kh document purge --resume --by EMAIL` | Delete the content and files of withdrawn documents, keeping the empty row until retention ends. The line adds `purged`, `already_purged`, `objects_deleted` and `objects_pending` after an apply, and `blocked_until` per item. A failed file delete exits 0 with `objects_pending` above 0. `--resume` (no ids, no other flag) retries the queued files and prints `{"objects_deleted": n, "objects_pending": m}`. Exit 2 without a blob store. |
| `kh dataset delete NAME --by EMAIL [--config FILE] (--dry-run \| --confirm DIGEST) [--delete-saved-queries] [--max-rows N]` | Delete a dataset with its rows, history, columns, sync records, mirrored records and queued jobs; audited as `dataset_deleted`. Refused while another dataset's column references it, while saved queries use it without `--delete-saved-queries`, while a refresh runs, or above `--max-rows`. |
| `kh move ID --from G --to H --by EMAIL [--declassify] [--config FILE]` | Move a record (`rec:<uuid>`) or a document (`doc:<uuid>`) from group G to group H at once; both keep their id, a document keeps its revisions. `--by` must be in `admins` of `kh.yaml` and is attribution only; the administrator need not hold either group. Prints one JSON line. Exit 0 moved; 1 refused (`move: <email> is not an administrator` or the refusal text); 2 bad arguments or config. Audited as `moved`. Out of a local-only group it needs `--declassify` (`move: <G> is local-only; add --declassify`). |
| `kh authority set ID CATEGORY --by EMAIL [--config FILE]` | Set the authority of `doc:<uuid>` or `rec:<uuid>` to a category of `kh.yaml`. `--by` must be in `admins`. Prints `{"authority": ..., "id": ...}`; exit 0 done, 1 refused (`authority: not found`, `authority: <email> is not an administrator`, a dataset mirror record), 2 bad arguments or config. Audited as `authority_changed`. |
| `kh audit list [--since YYYY-MM-DD] [--action A] [--target ID] [--limit N]` | Print audit events as JSON lines, newest first (default `--limit` 1000), as `kh_indexer`. Actions: `policy_denied`, `submitted`, `published`, `rejected`, `changes_requested`, `stale`, `withdrawn`, `authority_changed`, `moved`, `purged`, `dataset_deleted`, `dataset_declassified`, `admin_op`, `retired`, `rendition_held`, `rendition_failed`, `rendition_activated`. Exit 2 on an error. |
| `kh reindex [--doc doc:<uuid>] [--check]` | Queue one `index_document` job per published document (or one document), which the hub's worker runs; prints `queued N`. `--check` queues nothing and lists published documents without chunks of their published revision (`doc:<id>: no chunks of its published revision`); exit 1 when it lists any. Replaces `kh rebuild` and `kh check`. |
| `kh records restore --audience G --source S [--prefix P] [--since ISO] --by EMAIL [--config FILE]` | Undo a wrong removal: make the records that `delete_records` hid in group G and source S live again (only those hidden by `delete_records`, never one that the purge has claimed). `--prefix` limits it to `source_ref` values that start with P, `--since` (ISO 8601 with a time zone) to records hidden at or after that time. `--by` must be in `admins` of `kh.yaml`. Prints `{"restored": N}`. Exit 0 done; 1 refused; 2 bad arguments or config. |
| `kh daily [--every SECONDS]` | With `--every` (60 to 604800, else exit 2) it loops: run, wait, run again until SIGTERM or SIGINT (exit 0); a failed run prints `daily: <ExceptionName>: <message>` and the loop continues; the product's jobs service runs `--every 86400`. One run: recompute the `stale` flags, purge expired OAuth rows, delete usage events past `KH_USAGE_RETENTION_DAYS` and dataset history versions past `KH_DATASET_HISTORY_DAYS`, delete the records that `delete_records` hid more than `KH_RECORD_PURGE_DAYS` ago (row, chunks and S3 body), the documents withdrawn more than `KH_DOCUMENT_PURGE_DAYS` ago (rows, revisions, blobs, derived artifacts) and the uploads that no revision consumed within `KH_UPLOAD_TTL_HOURS` (prints `uploads purged: N expired, M consumed`). It prints `stale flags changed: N; identity rows purged: N; usage events purged: N; dataset history rows purged: N; records purged: N` (ending `; records purged: skipped (no blob store)` without an S3 store, and gaining `; record blobs failed: M` when M is above 0) and a second line `documents purged: N` (with `; document blobs failed: M` likewise, and `; objects pending deletion: N` while queued files remain). After the document purge it deletes the queued files of deleted documents and revisions. |
| `kh requeue-embeddings` | Queue an `embed_record` job for every record without chunks. |
| `kh reprocess (--doc doc:<uuid> \| --content-type T \| --all) [--limit N] [--dry-run] [--retry-failed \| --retry-incomplete]` and `kh reprocess --cancel-queued` | Queue a conversion for each processed document whose original (and each pending update) has no rendition with the current configuration; prints `queued N` (`would queue N` with `--dry-run`; `--limit` default 1000). `--retry-failed` first deletes the failed renditions of the selection; `--retry-incomplete` queues the documents whose picture descriptions failed (not with `--retry-failed`). `--cancel-queued` deletes every queued conversion job and prints `cancelled N`. Needs `KH_CONVERTER_URL` (not for `--cancel-queued`). Exit 2 on an error. |
| `kh renditions list [--doc ID] [--state S] [--limit 100]` and `kh renditions show RENDITION` | Print rendition rows as JSON lines (state, quality, diagnostics, versions, artifact keys; no content). |
| `kh bench-processing DIR --out FILE` | Convert each processed file of a folder once and write JSON lines plus a summary line: pages, characters, tables, chunks, seconds, peak memory, state, reasons, and the figures `text_integrity`, `text_repair`, `table_structure` and `converter_document_chars` where present. File names become 12 hex characters of an HMAC-SHA256 under a random key of the run; no content. Needs `KH_CONVERTER_URL`. |
| `kh eval-search QUERIES.yaml --group G --out FILE` | Run `search` as a development caller of group G for a list of `{query, expect, lang}` and write recall@5, recall@10 and MRR, overall and per language. |

Exit 2 means a settings or config error. Exit 75 of `kh serve` and `kh directory sync --every` is not an error: `kh.yaml` changed validly and the process leaves so that the container restarts it with the new file. The comparison ignores comments, formatting and `admins`, and a change must be seen on two polls in a row. Without a restart policy (`restart: unless-stopped` in the product bundle) the process stays down.

## kh.yaml

One file for the hub and for `kh setup`. Unknown keys are refused and every error text starts with `config:`. `KhConfig()` with no file is valid: no people, no groups, no labels, the three default authority categories and no policies.

| Key | Default | Validation and meaning |
|---|---|---|
| `org`, `hub_url` | `kh`, null | Accepted for old files; nothing reads them (`hub_url` must be null or an http(s) URL without a path). |
| `people` | `{}` | Map of login to the email the sign-in verifies for that person. Logins match `^[A-Za-z0-9][A-Za-z0-9_.-]{0,38}$` and are unique case-folded; `kh-bot` and `kh-indexer` are refused; an email has exactly one `@`, at most 254 characters, is stored lower-case and is unique (`config: email <e> belongs to two people`). |
| `groups` | `{}` | Map of group name to `{members, approvers, directory, archived, clients, local_only}`. `local_only` (default `false`) marks a group served only in the local zone; an older release refuses the key, and a policy of a non-local-only group may not name a local-only approver group (`policy <name>: a local-only group cannot approve for a public group`). Applied by `kh setup`; see [local confidential](../guides/local-confidential.md). |
| `groups.<g>.clients` | `[]` | Lower-case host names of the OAuth clients that may read the group, for example `[owui.example.com]`. A token reads the group only when the host of the redirect URI it was issued through (stored on the token, kept through refresh) is listed; a group without `clients` is open to every client, and a token without a stored host (issued before migration 0025) reads no limited group. Each entry must match `[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?` and must not be `localhost`, `127.0.0.1`, `::1` or end in `.localhost` (`config: group <g>: client host <x> is not valid`). Hub keys, the development identity and the read page are not limited. The limit guards against unapproved frontends; it does not stop a signed-in person who redeems their own authorization code through a self-registered client with an allowlisted redirect. See the [governance guide](../guides/governance.md#limiting-a-group-to-approved-ai-clients). |
| `groups.<g>.directory` | `{}` | Map of provider name (`^[a-z][a-z0-9_]{0,30}$`, else `config: directory provider name <x> is not valid`) to `{members, approvers}`: group references of that provider (Google group addresses; Keycloak group names or `/paths`). Entries are non-empty strings of at most 254 characters, unique in a list (`config: directory reference <x> is not valid`, `config: directory reference <x> is listed twice`). Both providers' references can sit side by side; `directory.provider` picks the one in use. Only the shape is checked here. |
| `directory` | see below | Directory sync policy. |
| `directory.provider` | `none` | `none`, `google` or `keycloak` (`config: directory.provider <x> is not valid` for a malformed name; an unknown name is refused by `kh directory sync` with `directory: unknown provider <x>` and exit 2; `plan`, `people` and `show` print normally, and `kh serve` treats a snapshot of another provider as missing (static membership only)). |
| `directory.domains` | `[]` | Lower-case email domains a person may have; required when the provider is not `none` (`config: directory.domains is required when directory.provider is set`; `config: directory.domains entry <x> is not valid`; `config: directory.domains lists <x> twice`). |
| `directory.refresh_seconds` | `300` | 60 to 3600. It does not set the sync interval (the argument of `kh directory sync --every N` does); it bounds `max_stale_seconds` and feeds the panel's `directory` health check. |
| `directory.max_stale_seconds` | `21600` | At most 604800 and at least twice `refresh_seconds` (`config: directory.max_stale_seconds must be at least twice refresh_seconds`). A snapshot older than this is ignored: directory-derived groups and approvers disappear and static entries stay. |
| `directory.shrink_guard_percent` | `50` | 1 to 99: `kh directory sync` refuses a snapshot with fewer than `100 - n` percent of the stored user count, or more than double it (from 10 users), unless `--accept-change`. |
| `admins` | `[]` | Lower-cased emails of the people who may sign in to the admin panel and run the administrator commands (`kh move`, `kh authority set`, `kh records restore`, `kh document`, `kh dataset`): each has one `@` and at most 254 characters, no duplicates, at most 50 (`admins has more than 50 entries`, `admins entry '<x>' is not a valid email`, `admins lists <x> twice`). Not editable through the panel or the admin commands: edit the file by hand. Ignored by the restart check, so an edit of `admins` alone never restarts `kh serve`. An image without this key refuses the file, so every kh container needs the same image tag. |
| `groups.<g>.members` | `[]` | Logins; each must be in `people` (`config: group <g> member <login> is not in people`). Members read. |
| `groups.<g>.approvers` | required | Non-empty subset of `members` (`config: group <g> approver <login> is not a member`); may be empty only when some `directory.<p>.approvers` of the group is non-empty (otherwise `config: group <g> needs at least one approver`). With a `directory.<p>.members` list the check is made on the effective membership instead. Approvers decide the revisions of the policies that name the group. |
| `groups.<g>.archived` | `false` | An archived group is held by nobody: its documents and records are hidden and writes into it are refused (`audience is not held by this caller or not configured`). Nothing is deleted. A policy cannot name an archived group. |
| `labels` | `{}` | Map of label name (`^[a-z0-9][a-z0-9_.:-]{0,62}$`) to a description of at most 200 characters; at most 500 labels. |
| `archived_labels` | `[]` | Label names, each a key of `labels` (`config: archived_labels entry '<x>' is not in labels`, `config: archived_labels lists '<x>' twice`). An archived label is hidden from `list_labels`, from the `labels` of results and from search filters; writes using it fail with `unknown label`. The label and its rows stay. |
| `authority` | three defaults | Map of category name (`^[a-z][a-z0-9_-]{0,30}$`) to `{rank, weight, description}`; at most 10; absent means `authoritative {rank 3, weight 1.0}`, `reference {rank 2, weight 0.7}`, `unverified {rank 1, weight 0.4}`. See below. |
| `policies` | `{}` | Map of policy name (`^[a-z0-9][a-z0-9_-]{0,62}$`) to an ingestion policy. See below. |
| `ui` | see below | `ui.branding` is the look of the web application: `name` (1-60 printable characters, default `Knowledge Hub`), `short_name` (1-20, default `name`), `primary_color` (default `#285B86`) and `secondary_color` (default `#176958`), both `#RRGGBB` (`config: ui.branding.primary_color: must be #RRGGBB`), `default_theme` (`light`, `dark` or `auto`, default `auto`), `welcome_title` (0-120), `welcome_text` (0-500, plain text), `logo`, `icon`, `favicon` and `font_file` (empty or a file name `^[a-z0-9][a-z0-9._-]{0,62}\.(svg\|png\|ico\|woff2)$`, else `config: ui.branding.<key>: not a safe branding file name`), `font_family` (empty or `^[A-Za-z0-9 -]{1,60}$`). The files live in `KH_BRANDING_DIR`. `ui.facets`: at most 8 entries `{prefix, title}` (prefix `^[a-z0-9][a-z0-9_.-]{0,30}:$`, unique, starts at least one key of `labels`, else `config: ui.facets[<i>].prefix: no label starts with <prefix>`; title 1-40 printable characters). An image without the `ui` key refuses the file, so every kh container needs the same image tag. |

Removed keys, refused with `Extra inputs are not permitted` when a file still has them: the two service logins of the Git server, its web URL, `tech_org`, `tech_repos` and, per group, `repo` and `slack_channel` (exact names in the [runbook](../guides/runbook.md), "Cut-over to the unified model"). A hub that finds them in `kh.yaml` does not start: remove them before the upgrade.

### authority

| Field | Meaning |
|---|---|
| `rank` | integer 1 to 100, unique (`config: authority rank <n> is used twice`); the highest rank is the top category |
| `weight` | above 0, at most 10; multiplies the search score |
| `description` | at most 200 characters |

An empty section is refused (`config: authority needs at least one category`), as are more than 10 categories and a bad name. A category that items use cannot be removed (`authority <name> is in use` at `kh setup apply`).

### policies

| Field | Default | Meaning |
|---|---|---|
| `group` | required | active group; the audience of what the policy writes |
| `kind` | required | `record` or `document` |
| `sources` | required | list of source names (`^[a-z0-9][a-z0-9:._-]{0,99}$`); no two policies share `(group, source)` |
| `scope` | `[]` (any) | allowed `source_ref` prefixes |
| `content_types` | `[text/plain, text/markdown]` | allowed content types |
| `authority` | lowest category | default authority |
| `max_authority` | `authority` | highest authority a caller may request or an approver may grant |
| `labels` | `[]` | labels added to every item; each must exist |
| `operations` | `[create, update, withdraw]` | permitted operations |
| `publish` | `approval` | `auto` or `approval` (new documents; a record policy must be `auto`) |
| `on_update` | `approval` | `publish`, `publish_reduced` or `approval` (documents only) |
| `reduced_authority` | none | required with `publish_reduced`, and only then |
| `on_source_delete` | `withdraw` | `withdraw` or `keep` |
| `approvers` | the policy's group | an active group with at least one approver |

Errors start `config: policy <name> `: `authority is above max_authority`, `record policies need publish auto`, `record policies cannot set on_update`, `record policies cannot reach the top authority`, `publishes automatically at the top authority`, `needs a source`, `shares group and source with <other>`, `on_update publish_reduced needs reduced_authority`, `reduced_authority needs on_update publish_reduced`, `approvers <g> has no approver`. The hub reads the applied copy of authority and policies from the database at every write, so a change takes effect at `kh setup apply`, not at the restart. Details and examples: [governance guide](../guides/governance.md).

Group names match `^[a-z0-9][a-z0-9_-]{0,62}$`, are not `owners` in any case, and `<name>-approve` may not itself be a group name.

```yaml
admins: [alice@example.com]
people:
  alice: alice@example.com
  bob: bob@example.com
groups:
  all: {members: [alice, bob], approvers: [alice]}
  mgmt: {members: [alice], approvers: [alice]}
labels:
  product:ember: Ember product
authority:
  authoritative: {rank: 3, weight: 1.0}
  reference: {rank: 2, weight: 0.7}
  unverified: {rank: 1, weight: 0.4}
policies:
  drive-handbook: {group: all, kind: document, sources: [drive:handbook], authority: reference, publish: auto, on_update: publish}
  policy-repo: {group: mgmt, kind: document, sources: ["git:company-policies"], authority: authoritative, max_authority: authoritative, approvers: mgmt}
```

The hub reads `kh.yaml` when `kh serve` starts, and `kh serve` exits with code 75 within `KH_CONFIG_WATCH_SECONDS` plus the debounce after a valid change to any key except `admins` (comments and formatting restart nothing) so that the container restarts it (set `KH_CONFIG_WATCH_SECONDS=0` to restart by hand instead); directory changes need no restart (the snapshot is re-read every `KH_DIRECTORY_VIEW_SECONDS`). `deploy/kh.example.yaml` is the maintained example.

## kh setup

`kh setup plan|apply --config kh.yaml [--only postgres|labels|governance|ollama|s3] [--prune] [--create-bucket] [--declassify GROUP]`. `plan` is strictly read-only. `apply` performs every possible change, prints the same lines and is idempotent. `--create-bucket` matters only for `apply`. `--prune` removes objects the config no longer lists.

Steps run in this order: `postgres`, `labels`, `governance`, `ollama`, `s3`. A step that fails prints `setup: <step>: <message>` and the later steps are skipped.

**Lines.** `<prefix> <object kind> <name>[: <detail>]`:

| Prefix | Meaning |
|---|---|
| `+` | create |
| `~` | update |
| `-` | remove (with `--prune`, or by `kh label remove` and `kh group remove`; the governance step removes categories and policies that left `kh.yaml` without `--prune`) |
| `!` | refused: a change the script will not make (a group still local-only in the database until `--declassify GROUP`) |
| `?` | unmanaged object |
| `i` | information |

Drift is any `+`, `~`, `-` or `!` line. `?` and `i` lines never change an exit code. **Exit codes.** `plan`: 0 no drift, 1 drift, 2 error. `apply`: 0, or 2 when an error occurred or any `!` line remains. **Credential files.** Never in the YAML: `KH_SETUP_PG_ADMIN_DSN_FILE` (optional), and the existing `KH_DB_*_PASSWORD_FILE`, `KH_OLLAMA_URL`, `KH_EMBED_MODEL`, `KH_S3_*`. A missing required file prints `setup: <name> is not set` and exits 2.

**Steps.**

1. `postgres`. With an admin DSN: create the roles `kh_migrator`, `kh_app`, `kh_indexer` and `kh_review` (passwords from the `KH_DB_*_PASSWORD_FILE` files, re-set on every apply because they cannot be read back), the database owned by `kh_migrator`, `CREATE EXTENSION vector`, then run pending migrations (migration 0012 grants to `kh_review`, so the role must exist first). Without an admin DSN it only checks, and pending migrations count as drift. It then syncs `kh.groups`: groups are added; a removed group goes only with `--prune`, is refused when records exist, and its documents are deleted.
2. `labels`. Inserts new labels and updates descriptions. A removed label is deleted only with `--prune` and only when unused (`! label <x>: in use`).
3. `governance`. Makes the database copy follow `kh.yaml`: the authority categories (`governance: authority <name>`), the policies (`governance: policy <name>`), the digest of both (`governance: digest`) and the effective approvers, static plus the fresh directory snapshot (`governance: approver <group> <email>`). A key whose policy vanished loses it and its pending revisions are retired. A category still in use cannot be removed (`setup: governance: authority <name> is in use`). `plan` reports drift and exits 1.
4. `ollama`. `plan` checks that the model is listed and that one embedding has length `KH_EMBED_DIM`; `apply` pulls it.
5. `s3`. Checks that the bucket exists and takes a put, get and delete of `kh-setup-probe/<uuid>`. `apply --create-bucket` also creates a missing bucket (Garage often forbids this to ordinary keys).

The setup steps for the Git server and for technical repos no longer exist, and the argument parser refuses their names.

## kh admin commands

`kh label`, `kh group` and `kh person` edit `kh.yaml` (comments are kept) and then apply the change to the database. A group cannot be renamed: its name is the audience of every document and record.

| Command | Edit of `kh.yaml` | Effect applied |
|---|---|---|
| `kh label add NAME [-d TEXT]` | `labels[NAME] = TEXT` (default empty); error if it exists | runs the labels step |
| `kh label rename NAME TEXT` | new description; the key never changes | runs the labels step |
| `kh label archive NAME` / `unarchive NAME` | add to / remove from `archived_labels` | none (`kh serve` restarts itself) |
| `kh label remove NAME` | delete from `labels` and `archived_labels`; refused while a policy lists the label | runs the labels step, then removes the label |
| `kh label list [--json]` | none | none |
| `kh group add NAME --members A,B --approvers A` | new group | runs the postgres step for that group |
| `kh group remove NAME --yes` | delete the group | runs the postgres step for that group (refused while records exist; its documents are deleted). Without `--yes` the command prints the document count and exits 2; `--yes` is required also with `--no-apply` |
| `kh group archive NAME` / `unarchive NAME` | set / delete `archived` | none |
| `kh group member add\|remove GROUP LOGIN [--with-approver]` | edit `members` | none |
| `kh group approver add\|remove GROUP LOGIN` | edit `approvers` | none (`kh setup apply` updates the stored approvers) |
| `kh group list [--json]` | none | none |
| `kh person add LOGIN EMAIL` | `people[LOGIN] = EMAIL` (lower case) | none |
| `kh person remove LOGIN [--from-groups]` | delete from `people`; with the flag also from every group's `members` and `approvers` | none |
| `kh person list [--json]` | none | none |

The commands do not edit `authority`, `policies` or `directory`: edit the file by hand, then run `kh setup apply`. There is no `group rename` and no email change for a person.

**Common flags.** `--config FILE` (default: the environment variable `KH_CONFIG_FILE`; with neither the command exits 2), `--dry-run` (print the diff and the planned lines, write nothing) and `--no-apply` (edit the file only; then run `kh setup apply`) on every mutating command. `list` commands take `--config` and `--json` and read only the file. A command whose edit changes nothing prints `nothing to change` and exits 0.

**Exit codes.** 0 done, 2 error, refusal or a remaining `!` line.

**`--if-sha256 HEX`** (mutating commands; 64 lower-case hex digits, the SHA-256 of the file text). The command refuses with exit 2 and `admin: kh.yaml changed since the preview; preview again` when the file no longer has that hash. Whatever the flag, the file is read again right before the commit, and a command whose file changed in between stops with `admin: kh.yaml changed while the command ran; run it again`. The panel sends the hash it showed with Preview.

**Stage, apply, commit.** A command stages the new text, validates it as `kh.yaml` and prints the diff. It then applies the change to the database while the old file is still in place, so a refusal at apply time (for example a group that still has records) leaves `kh.yaml` unchanged. Only then is the file replaced; if a later step fails, the file is already changed and `kh setup apply` repairs the rest.

The commands run where `kh setup` runs and `kh.yaml` must sit in a writable directory (the file is replaced atomically, so the directory must be writable, not only the file). `kh serve` restarts itself within `KH_CONFIG_WATCH_SECONDS` plus the debounce when the restart policy allows it; with the watch off, restart it by hand, because the hub reads `kh.yaml` at start.
