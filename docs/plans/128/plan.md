# Plan 128: confidential knowledge is served only inside a local trust zone

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** An administrator marks a group `local_only: true` in `kh.yaml` and runs `khctl setup`. A second hub instance, reachable only on the private network, then serves that group to Open WebUI (registered once with `kh client create`) and to people's browsers. The public address behaves as before for every other group and treats a marked group as if nobody held it. Nothing changes until a group is marked.

**Scope:** One database, one index, one search implementation. New: the group flag, a `public` or `local` trust zone per hub process enforced in the application and in Postgres, admin-registered confidential OAuth clients, a `local` block in the deployment configuration, an isolated Open WebUI deployment profile with an egress check. Hub keys of a marked group move to the private address. Local OAuth clients are read-only. Ingestion into other groups is unchanged.

**Security:** Reading marked content needs group membership and a credential presented to the local instance. No redirect URI, Host header, IP address or client id grants it. The hub cannot prove which model reads the answer: that depends on the consumer profile and the private network. Compromise of the public process still exposes all content, because one database serves both.

**Performance:** One extra SQL function call per request (about 0.2 ms measured). A second instance adds about 24 database connections.

**Review focus:** every read path obeys the zone, including review queues (3.3); what a move and a classification change do (3.4); client registration and secrets (3.5); the network and consumer profile that the guarantee rests on (3.7, 3.8). Two choices to confirm: marking is opt-in, and people read marked content only through the private address.

## 1. Goal

Deliver [#128](https://github.com/tkcs-lab/knowledge-hub/issues/128): a person's group membership is not enough to read confidential knowledge; the request must also arrive through a path that only a verified local client and the private network can use. Deny by default for marked groups, everywhere the hub returns content or facts about content.

## 2. Current state

Paths are under `src/knowledge_hub/`; line numbers at main `9aa63c4`.

- One `/mcp` resource and one public URL. Membership is recomputed per request (`auth/bearer.py:55-88`, `auth/keys.py:78-106`) and narrowed by the optional per-group `clients` list of redirect hosts (`config.py:481-489`), which `docs/architecture/ai-consumption.md` describes as spoofable.
- OAuth accepts only public clients by dynamic registration (`oauth/provider.py:91-108`, `oauth/routes.py:89-90`). The SDK's client authenticator compares a plain-text secret.
- Row-level security reads the GUC `kh.audiences`, set by `db/caller_tx.py` and `review/auth.py` (`review_tx`).
- Review definers authorise by the **approver** group only, never by the document's audience: `kh.pending_for_reviewer` and `kh.revision_for_decision` (`migrations/0013`), `kh.revision_view` (`migrations/0021:241-275`).
- `kh.move_document` (`migrations/0016:65`) changes a document's audience and leaves no tombstone, so the old policy's next sync recreates it in the old group. Records have one (`record_moves`).
- The HTTP embedding provider has its own audience list (`embed/factory.py`); the panel reads through the indexer pool, which no group filter narrows (`panel/api_read.py`, `panel/stats.py`).
- Unit tests at main: 1912 passed, 2 skipped.

## 3. Design

### 3.1 Policy and zone

- `kh.yaml`: `groups.<g>.local_only: bool`, default `false`. The group is the unit because every document, record, dataset row and chunk already has an audience. It is independent of authority, lifecycle, labels and membership. Items that need different handling go into different groups.
- `GroupConfig` forbids unknown keys, so an older release refuses a file that has the flag instead of ignoring it.
- A policy whose audience group is not local-only may not name a local-only approver group (configuration error).
- Settings: `KH_TRUST_ZONE` = `public` (default) or `local`, read once at start and never derived from a request; `KH_WORKERS` (default `true`). A `local` process refuses to start unless `KH_OAUTH_DCR=false` and, outside dev and test, OAuth is configured. The zone is not part of `KhConfig`, so the config watcher's digest is unaffected.
- `KhConfig.is_served(group, zone)`: the group is active, and is not local-only or the zone is `local`. It replaces `is_active` only where a **caller** is resolved. Directory sync, approver sync, setup and admin validation keep `is_active`.
- `Caller.zone` defaults to `public`; `Caller.withheld` names the groups the zone removed. The trusted command-line callers (`kh move`, `kh records`, dataset import, `kh eval`) pass `local`.

### 3.2 Alternatives

| Alternative | Why not, or why chosen |
|---|---|
| Redirect allowlist or a client id as proof | A public client can register itself or copy either. Rejected. |
| One public endpoint plus an authenticated client | Confidential payload still crosses public TLS termination; a stolen bearer works from anywhere. Rejected. |
| Separate path or hostname in one process | Host and path are request data; one routing fault spans both zones; shared cookies and keys. Rejected. |
| Two listeners in one process | One set of pools and one worker, but one misroute spans both zones and limits are shared. Rejected. |
| **Second hub instance on a private listener, same database** | Own network, issuer, cookies and session key; same code, data and search. **Chosen.** Cost: one more container, about 24 connections, per-process rate limits double. |
| Database role per zone | Survives a wrong zone variable, but adds secrets and grants while the public process still holds `kh_indexer`. Not now. |
| Second database or hub | Doubles ingestion, backups and authorisation. Rejected. |
| mTLS or `private_key_jwt` | Stronger; client support unproven. Later option. |
| Local adapter service | Another identity mapping. Only if the live Open WebUI test fails (new plan). |

### 3.3 Enforcement

Two layers.

1. **Application:** callers are resolved with `is_served`, so the public instance never gives a caller a local-only audience. A person who holds only local-only groups cannot sign in or refresh publicly. A hub key of a local-only group answers 401 publicly, the same as an unknown key.
2. **Database (migration 0026):** `kh.groups.local_only`; `kh.zone_audiences(audiences, zone)` (SECURITY DEFINER) drops local-only and unknown groups unless the zone is exactly `local`; `caller_tx` and `review_tx` set `kh.audiences` through it and set a new GUC `kh.zone`. `kh.zone_allows(audience)` (SECURITY DEFINER; a missing `kh.zone` counts as public) is added to `kh.pending_for_reviewer`, `kh.revision_view` and `kh.revision_for_decision`, and `review/service.py` checks `is_served` on the document's audience too. `kh.bi_group()` returns NULL for a local-only group, so its BI login reads nothing. Row-level security policies themselves do not change.

Other paths:

- **Datasets:** all audiences of a dataset have the same class, and a `ref` column may not point from a non-local to a local-only dataset. Checked in `datasets/ddl.py` and by the setup step that marks a group.
- **Embeddings:** the HTTP provider never embeds a group marked in `kh.yaml` (search falls back to full text). `KH_OLLAMA_URL` is trusted: the product refuses a marked group with an external Ollama unless the deployment states `local.embedding_is_local: true`.
- **Listings:** on the local instance `list_groups` shows a local-only group only to its holders.
- **Panel (public, admins only):** titles, dataset titles, descriptions and column labels, converter diagnostics and job errors of local-only groups are shown as `(local only)` through one helper. Counts, ids and settings stay visible; the Groups page shows the flag in `kh.yaml` and in the database.
- **Audit:** every tool audit line gains `zone` and `withheld`.
- **Non-sensitive by rule:** group, label and authority names and descriptions are company-wide. The guide says to put no secrets in them.

### 3.4 Classification changes and moves

- Marking applies on `kh setup` (run by `khctl setup`), in one transaction, and fails if it would leave a mixed dataset.
- Unmarking needs an explicit step: setup keeps the database flag, prints a `!` line and exits 2 (so `khctl setup` and `upgrade` stop) until `khctl setup --declassify <group>` is run.
- `kh move` out of a local-only group needs `--declassify`. The panel cannot declassify.
- A document moved into a local-only group leaves a tombstone (`kh.document_moves`) that `kh.submit_revision` refuses to recreate (the feed is told the document was withdrawn), and its pending revisions are retired.
- Marking recalls nothing: copies in chats, caches, backups and provider logs from before stay.

### 3.5 Registered clients (migration 0027)

- `kh client create --name N --redirect-uri URI --out FILE`, `list`, `rotate`, `revoke`. Only the migrator role can create one. The secret is 256 random bits, written once to a mode 0600 file; the database stores its SHA-256. `rotate` and `revoke` end all the client's tokens and are audited.
- `kh.oauth_clients` gains `zone`, `registered_by`, `secret_sha256`. A client is returned only in its own zone, and token lookup checks the client's zone, because both instances share the tables. Dynamic registration forces `zone='public'`. Registered clients are exempt from the client limit, the idle purge and the removal of never-authorised clients that every public registration runs.
- The local instance's `/token` and `/revoke` use an authenticator that hashes the presented `client_secret` (`client_secret_post`) and compares in constant time. PKCE S256, the exact redirect URI and the `resource` check stay as today. The redirect allowlist does not apply to registered clients.
- Local instance scopes are `kh:read` only, so a confidential session cannot write into a public group.

### 3.6 Deployment

`deployment.yaml` gains:

```yaml
local:
  enabled: false
  bind_address: 127.0.0.1     # loopback or a private address; never 0.0.0.0
  port: 8082
  public_url: https://kb-local.example.internal   # host differs from hub.public_url
  allowed_hosts: []
  embedding_is_local: false   # required true when a group is local_only and embedding.mode is external
```

It renders `generated/local.env` and starts the compose service `knowledge-hub-local` (profile `local`): same image, `KH_TRUST_ZONE=local`, `KH_WORKERS=false`, `KH_OAUTH_DCR=false`, `KH_OAUTH_SCOPES=kh:read`, the web app on, converter settings as the public hub has them, no migrator password. Its session key `kh_local_session_key` is generated, and is not one of the secrets whose loss blocks an upgrade. n8n feeds of a local-only group use `http://knowledge-hub-local:8080`; the public `/mcp` refuses them.

### 3.7 Private network (operator)

The private name and TLS certificate belong to the operator's own reverse proxy on the private network (the shared-host guide's pattern). The guarantee assumes that only the consumer host and staff devices can reach that listener.

### 3.8 Consumer profile

`deploy/open-webui-local/`, two services:

- `open-webui` (`ghcr.io/open-webui/open-webui:v0.14.3`) only on network `inside` (`internal: true`), with its own named volume, so chats and uploads are not shared with a cloud-connected installation.
- `gateway` (`nginx:1.28-alpine`) on `inside` and `outside`: publishes the web UI on loopback (the operator's TLS proxy serves it at `WEBUI_URL`), and forwards with `stream` to exactly `${OLLAMA_HOST}:${OLLAMA_PORT}` and `${HUB_PRIVATE_HOST}:443`; the private hub name is a network alias of the gateway, so TLS verifies.

`env.example`: `WEBUI_URL=https://...`, `ENABLE_PERSISTENT_CONFIG=false`, `ENABLE_SIGNUP=false`, `ENABLE_OPENAI_API=false`, `ENABLE_WEB_SEARCH=false`, `ENABLE_CODE_EXECUTION=false`, `ENABLE_CODE_INTERPRETER=false`, `ENABLE_IMAGE_GENERATION=false`, `ENABLE_COMMUNITY_SHARING=false`, `ENABLE_VERSION_UPDATE_CHECK=false`, `OFFLINE_MODE=true`, `RAG_EMBEDDING_ENGINE=ollama`, `OLLAMA_BASE_URL` through the gateway, `TOOL_SERVER_CONNECTIONS=[]`, `ENABLE_DIRECT_CONNECTIONS=false`. The names were found in the 0.14.3 source except the last, which is unconfirmed: direct connections are made by the **browser**, outside this network, so ma3 also turns them off in the admin UI. `WEBUI_SECRET_KEY` is in a separate mode 0600 env file that is never committed.

`check.sh`, run on the host, executes in the `open-webui` container: the two destinations connect, and `1.1.1.1:443`, `8.8.8.8:53`, `api.openai.com:443`, `huggingface.co:443`, `github.com:443` and the public hub host do not; otherwise it exits 1. A failed local model is an error; there is no fallback. The hub has no Open WebUI specific code.

### 3.9 What was tried

At `9aa63c4`, in a scratch copy:

- The real hub app with a directly inserted client, a digest-only secret and a replaced authenticator, driven by Authlib 1.9.11 configured as Open WebUI 0.14.3's source does it: sign-in, consent, code exchange with PKCE and `resource`, and refresh succeed; a wrong or missing secret and an unregistered redirect URI are refused.
- `kh.zone_audiences` hid a marked group for `public`, unset and wrong-case zones and showed it for `local`, at 0.2 ms.
- Not tried: a running Open WebUI with a real Ollama. That is the release gate ma4.

### 3.10 Spec and architecture model

`openspec/changes/kh-confidentiality/` adds the capability `trust-zones` and changes `oauth-server`, `admin-cli` and `distribution`. `sysml/changes/kh-confidentiality/` changes the model as `tld ops sysml check --change kh-confidentiality` prints:

```text
changed part def HubRuntime::AuthOAuth
added part def HubRuntime::TrustZone
added dependency HubRuntime::dependency(AuthOAuth->TrustZone)
added dependency HubRuntime::dependency(McpTools->TrustZone)
added dependency HubRuntime::dependency(ReviewPage->TrustZone)
added dependency HubRuntime::dependency(TrustZone->Adapters::Persistence)
added dependency HubRuntime::dependency(WebSession->TrustZone)
changed part def Operations::Distribution
added part def Operations::LocalConsumer
added dependency Operations::dependency(LocalConsumer->HubRuntime::AuthOAuth)
added dependency Operations::dependency(LocalConsumer->HubRuntime::McpTools)
sysml: ok (28 elements)
```

## 4. ADRs

Not used in this repository.

## 5. Manual steps

Nothing is needed before implementation.

**ma1: Release and prepare the private name (about 1 hour).**

1. Release the version with this change with `/tld:release`.
2. Choose a private DNS name, for example `kb-local.<your domain>`, that resolves only on your private network, and give your private reverse proxy a certificate for it.
3. In [Google Cloud Credentials](https://console.cloud.google.com/apis/credentials), open the hub's OAuth client and add `https://<private name>/oauth/callback`, `https://<private name>/auth/callback` and `https://<private name>/read/callback` as authorised redirect URIs.
4. Report: `ma1: pass` with the name.

**ma2: Start the local instance (about 30 minutes).**

1. In the install directory, `khctl upgrade <version>`.
2. Add the `local:` block of 3.6 to `deployment.yaml` with `enabled: true`, your port and `public_url`.
3. `khctl setup`, then `khctl status`: every line is `ok`.
4. Point your private proxy at `127.0.0.1:8082`, and check that the name does not resolve or answer from outside your network.
5. Report: `ma2: pass` or the failing status line.

**ma3: Deploy the isolated Open WebUI (about 1 hour).** Follow [the guide](https://github.com/tkcs-lab/knowledge-hub/blob/feature/kh-confidentiality/docs/guides/local-confidential.md): register the client with `kh client create`, store the secret file, start the profile, add the MCP connection with "OAuth 2.1 (static)", turn off Direct Connections and user tool servers in the admin settings, and run `check.sh`. Report: `ma3: pass` or the output of `check.sh`.

**ma4: Release gate, then mark real groups (about 1 hour).**

1. Add a synthetic group `canary` with `local_only: true` and two test people, run `khctl setup`, and ingest a canary document through the private address.
2. In the local Open WebUI with a local model, the member finds it and the non-member does not; the citation opens in the private reader.
3. In Claude on the public connector, neither finds it by search, id or listing.
4. Stop Ollama: the chat errors and nothing is sent elsewhere (`check.sh` again, and your gateway log).
5. On the Ollama host, turn off Ollama's cloud-backed models and confirm no cloud model is listed.
6. Only then set `local_only: true` on real groups and run `khctl setup`.
7. Report: `ma4: pass`, or the step that failed. A failure means: do not mark real groups.

## 6. Risks and open questions

- The hub proves the client and the path, not the model behind them. A trusted but misconfigured consumer can leak.
- An Ollama host that offers cloud models defeats the gateway; ma4 step 5 covers it, and its setting is not verified here.
- A stolen token works inside the private network until it expires or is revoked.
- The public process holds `kh_indexer` and object-store credentials and indexes local-only text: a compromise there exposes everything.
- Public panel and review traffic passes the public TLS proxy; the panel masks content, admins still see counts.
- With the HTTP embedding provider, removing a mark from `kh.yaml` re-allows remote embedding before `--declassify` is run (the bundle always uses Ollama).
- Membership can lag by the directory sync interval, and falls back to static members after 6 hours of stale data.
- Rate limits and read budgets are per process.
- `kh.yaml` that fails validation keeps the old configuration, so a new mark may not apply until fixed; `khctl setup` shows the error.
- Rollback: `khctl rollback` restores the pre-upgrade backup, which has no local-only data handling; content ingested as local-only since then is lost with the restore, and what existed before is served publicly again. An older image started by hand refuses both the key and the new migrations.
- A worker finding that a `clients`-list or existing test depends on unknown groups staying in `kh.audiences` stops with status=blocked.
- Early warnings: the live Open WebUI test needs an adapter, or a canary test needs a per-route exception. Either one means: stop and re-plan.

## Implementation manifest

```yaml
manifest_version: 2
plan_slug: kh-confidentiality
feature_branch: feature/kh-confidentiality
tracking_issue: 128
spec_change: kh-confidentiality
sysml_change: kh-confidentiality
max_parallel: 2
manual_before: []
manual_after:
  - id: ma1-release-and-private-name
    title: Release, choose the private name with a certificate, and add its three redirect URIs at Google
    why: the release environment approval, private DNS and the identity provider console are yours alone
  - id: ma2-start-local-instance
    title: Upgrade, enable the local block, run khctl setup and publish the listener on the private network only
    why: it changes your host and your private proxy
  - id: ma3-deploy-local-open-webui
    title: Register the local client, deploy the isolated Open WebUI and run check.sh
    why: it needs your host, your Ollama and the client secret
  - id: ma4-release-gate-and-mark-groups
    title: Run the canary test with a real local model, then mark the real groups local-only
    why: only your deployment has Open WebUI, Ollama and Claude together, and marking real groups is your decision
verify_after_merge:
  - .venv/bin/python -m pytest -q -m unit
final_checks:
  - "`tld plan deviations check --file docs/plans/128/deviations.md --plan docs/plans/128/plan.md --all` exits 0"
  - "CHANGELOG.md has entries under ## [Unreleased] and no new version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and openspec/changes/kh-confidentiality does not exist"
  - "`tld ops sysml check --profile .tld/toolkit.yaml` exits 0 and sysml/changes/kh-confidentiality does not exist"
phases:
  - id: p1-zone-config
    title: "The local_only flag, the served-group rule and the zone settings"
    depends_on: []
    complexity: S
    touches:
      - src/knowledge_hub/config.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/auth/claims.py
      - tests/unit/test_config.py
      - tests/unit/test_settings.py
    edit:
      - src/knowledge_hub/config.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/auth/claims.py
      - tests/unit/test_config.py
      - tests/unit/test_settings.py
    read: []
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
    brief: |
      Read first: README.md, docs/plans/128/plan.md section 3.1
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      1. config.py: `GroupConfig.local_only: bool = False`; `KhConfig.is_served(name: str, zone: str) -> bool` (active, and not local_only or zone == "local") and `KhConfig.split_served(names, zone) -> tuple[frozenset[str], frozenset[str]]` returning (served, withheld), where withheld are the active local_only names the zone removed. Give `audiences_for_email` a `zone: str = "public"` argument that filters with is_served. Do not change is_active or active_groups.
      2. config.py validation: a policy whose audience group is not local_only may not have a local_only approver group: `policy <name>: a local-only group cannot approve for a public group`.
      3. settings.py: `trust_zone: Literal["public","local"] = "public"`, `workers: bool = True`. In zone local, `oauth_dcr` must be false in every env (`KH_TRUST_ZONE=local needs KH_OAUTH_DCR=false`) and OAuth must be configured unless env is dev or test (`KH_TRUST_ZONE=local needs OAuth`).
      4. auth/claims.py: `Caller.zone: str = "public"`, `Caller.withheld: frozenset[str] = frozenset()`.
      Do not put the zone into KhConfig: config_watch digests that model.
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/unit/test_config.py proves the default, that unknown group keys are still refused, is_served and split_served for both zones and an archived group, and the approver rule both ways"
      - "tests/unit/test_settings.py proves the two startup errors and the defaults"
  - id: p2-zone-database
    title: "Migration 0026: database zone backstop and move tombstones"
    depends_on: [p1-zone-config]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0026_trust_zone.sql
      - tests/integration/test_migration_0026.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/integration/test_schema_tables.py
      - tests/integration/test_rls_policies.py
    edit:
      - src/knowledge_hub/migrations/0026_trust_zone.sql
      - tests/integration/test_migration_0026.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/integration/test_schema_tables.py
      - tests/integration/test_rls_policies.py
    read:
      - src/knowledge_hub/migrations/0005_move_record.sql
      - src/knowledge_hub/migrations/0013_publish_definers.sql
      - src/knowledge_hub/migrations/0016_admin_definers.sql
      - src/knowledge_hub/migrations/0020_submit_processing.sql
      - src/knowledge_hub/migrations/0021_rendition_definers.sql
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
      - run: ".venv/bin/python -m pytest -q"
    brief: |
      Read first: README.md, docs/plans/128/plan.md sections 3.3 and 3.4
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      1. `kh.groups.local_only boolean NOT NULL DEFAULT false`.
      2. `kh.zone_audiences(p_audiences text, p_zone text) RETURNS text` (SQL, STABLE, SECURITY DEFINER, search_path kh, pg_temp): comma list of the names that exist in kh.groups and are not local_only, or all existing ones when p_zone = 'local'; '' (never NULL) when none is left. `kh.zone_allows(p_audience text) RETURNS boolean` (same attributes): the group exists and (not local_only or current_setting('kh.zone', true) = 'local'). Revoke both from PUBLIC, grant to kh_app and kh_review.
      3. CREATE OR REPLACE kh.pending_for_reviewer, kh.revision_view and kh.revision_for_decision from their latest bodies, adding `kh.zone_allows(d.audience)` (revision_for_decision raises its existing not-found when false). kh.bi_group() returns NULL for a local_only group.
      4. Table kh.document_moves(audience, source, source_ref, moved_at; primary key of the first three), FORCE RLS with a kh_migrator policy, like kh.record_moves.
      5. CREATE OR REPLACE kh.move_document (from 0016): a local_only source adds `"declassify": true` to the audit detail; a local_only target inserts the tombstone (p_from, source, source_ref) and sets the document's pending revisions to 'retired'; a target that is not local_only deletes a tombstone for (p_to, source, source_ref).
      6. CREATE OR REPLACE kh.submit_revision (copy the whole latest body, 0020): when no document exists for (pol.audience, source, source_ref) and a tombstone does, raise 'document was moved' with ERRCODE P0K12. The sync tool reports P0K12 as withdrawn; leave that.
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/integration/test_migration_0026.py proves: zone_audiences and zone_allows for zone public, unset, LOCAL and local; the three review definers return nothing for a local-only document outside zone local even with a public approver group; kh.bi_group is NULL; a move into a local-only group blocks submit_revision for the old policy and retires pending revisions; a move out records declassify"
      - "tests/integration/test_rls_policies.py lists the new definers and kh.document_moves"
  - id: p3-zone-setup
    title: "Setup applies the mark, declassify, and the dataset rules"
    depends_on: [p2-zone-database]
    complexity: M
    touches:
      - src/knowledge_hub/setup/postgres.py
      - src/knowledge_hub/setup/cli.py
      - src/knowledge_hub/distribution/cli.py
      - src/knowledge_hub/datasets/ddl.py
      - tests/integration/test_setup_postgres.py
      - tests/integration/test_dataset_ddl.py
      - tests/unit/test_setup_cli.py
      - tests/unit/test_distribution_cli.py
    edit:
      - src/knowledge_hub/setup/postgres.py
      - src/knowledge_hub/setup/cli.py
      - src/knowledge_hub/distribution/cli.py
      - src/knowledge_hub/datasets/ddl.py
      - tests/integration/test_setup_postgres.py
      - tests/integration/test_dataset_ddl.py
      - tests/unit/test_setup_cli.py
      - tests/unit/test_distribution_cli.py
    read:
      - src/knowledge_hub/setup/steps.py
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
      - run: ".venv/bin/python -m pytest -q"
    brief: |
      Read first: README.md, docs/plans/128/plan.md sections 3.3 and 3.4
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      1. setup/postgres.py groups step: write local_only from the config, all group updates in one transaction. In plan mode a missing column reads as false. A flag true in the database and false in the config stays true and yields the `!` change `group <g> stays local-only: run khctl setup --declassify <g>` (the run then exits 2).
      2. `--declassify GROUP` (repeatable) on `kh setup apply` (setup/cli.py) and on `kh distribution setup` (distribution/cli.py), passed to the step.
      3. Marking fails, naming the dataset, when a dataset would mix local-only and other groups or a ref column would point from a non-local to a local-only dataset.
      4. datasets/ddl.py: the same two rules on create, set audiences and column changes (`DatasetError`).
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/integration/test_setup_postgres.py proves marking, the `!` line, --declassify and the mixed-dataset refusal (scenarios: Marking is applied by setup, Unmarking needs declassify)"
      - "tests/integration/test_dataset_ddl.py proves both rules (scenario: Mixed dataset refused)"
  - id: p4-zone-callers
    title: "Every caller is resolved with the zone"
    depends_on: [p2-zone-database]
    complexity: M
    touches:
      - src/knowledge_hub/oauth/provider.py
      - src/knowledge_hub/oauth/flow.py
      - src/knowledge_hub/auth/middleware.py
      - src/knowledge_hub/auth/bearer.py
      - src/knowledge_hub/auth/keys.py
      - src/knowledge_hub/ingest/upload.py
      - src/knowledge_hub/web/people.py
      - src/knowledge_hub/web/guard.py
      - src/knowledge_hub/web/session.py
      - src/knowledge_hub/read/app.py
      - src/knowledge_hub/deps.py
      - tests/support/oauth_app.py
      - tests/unit/_web_fakes.py
      - tests/unit/test_web_people.py
      - tests/unit/test_oauth_flow.py
      - tests/integration/test_oauth_flow_db.py
      - tests/unit/test_bearer_middleware.py
      - tests/unit/test_catalog.py
      - tests/integration/test_trust_zone.py
    edit:
      - src/knowledge_hub/oauth/provider.py
      - src/knowledge_hub/oauth/flow.py
      - src/knowledge_hub/auth/middleware.py
      - src/knowledge_hub/auth/bearer.py
      - src/knowledge_hub/auth/keys.py
      - src/knowledge_hub/ingest/upload.py
      - src/knowledge_hub/web/people.py
      - src/knowledge_hub/web/guard.py
      - src/knowledge_hub/web/session.py
      - src/knowledge_hub/read/app.py
      - src/knowledge_hub/deps.py
      - tests/support/oauth_app.py
      - tests/unit/_web_fakes.py
      - tests/unit/test_web_people.py
      - tests/unit/test_oauth_flow.py
      - tests/integration/test_oauth_flow_db.py
      - tests/unit/test_bearer_middleware.py
      - tests/unit/test_catalog.py
      - tests/integration/test_trust_zone.py
    read:
      - src/knowledge_hub/config.py
      - src/knowledge_hub/auth/claims.py
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
      - run: ".venv/bin/python -m pytest -q"
    brief: |
      Read first: README.md, docs/plans/128/plan.md sections 3.1 and 3.3
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      1. Every place that computes a caller's or approver's groups uses `config.split_served(..., zone)` or `is_served`, instead of is_active: provider.py, flow.py, middleware.py, bearer.py, keys.py, web/people.py (groups and approver_groups), read/app.py. Every Caller built there and in web/guard.py and web/session.py gets `zone` and `withheld`.
      2. Signatures: `verify_key(pool, config, text, zone="public")`, `BearerResolver(..., zone="public")`; ingest/upload.py passes `self.settings.trust_zone`; deps.py passes `settings.trust_zone` to what it builds. A key of a withheld group gets the same 401 as an unknown key.
      3. tests/support/oauth_app.py: let booted_stack and OAuthStack take the public URL, the resource and the scope (today hard-coded), with the present values as defaults, so a second app can run over the same database.
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/integration/test_trust_zone.py proves with a public and a local app over one database, using hub keys and the browser session (not dynamic registration): the public app gives a local-only group to nobody, the local app gives it to its members only (scenarios: Public instance serves no local-only group, Non-member gets nothing, Key of a local-only group is refused publicly)"
  - id: p5-zone-transactions
    title: "Transactions, review, listings, embeddings and the command line obey the zone"
    depends_on: [p4-zone-callers]
    complexity: M
    touches:
      - src/knowledge_hub/db/caller_tx.py
      - src/knowledge_hub/review/auth.py
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/tools/catalog.py
      - src/knowledge_hub/embed/factory.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/admin/move_cmd.py
      - src/knowledge_hub/admin/records_cmd.py
      - src/knowledge_hub/admin/eval_cmd.py
      - src/knowledge_hub/datasets/importer.py
      - tests/unit/test_embed_providers.py
      - tests/unit/test_catalog.py
      - tests/integration/test_trust_zone.py
    edit:
      - src/knowledge_hub/db/caller_tx.py
      - src/knowledge_hub/review/auth.py
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/tools/catalog.py
      - src/knowledge_hub/embed/factory.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/admin/move_cmd.py
      - src/knowledge_hub/admin/records_cmd.py
      - src/knowledge_hub/admin/eval_cmd.py
      - src/knowledge_hub/datasets/importer.py
      - tests/unit/test_embed_providers.py
      - tests/unit/test_catalog.py
      - tests/integration/test_trust_zone.py
    read:
      - src/knowledge_hub/config.py
      - src/knowledge_hub/auth/claims.py
      - tests/unit/_web_fakes.py
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
      - run: ".venv/bin/python -m pytest -q"
    brief: |
      Read first: README.md, docs/plans/128/plan.md sections 3.1 and 3.3
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      1. db/caller_tx.py and review/auth.py review_tx: `set_config('kh.audiences', kh.zone_audiences(<list>, <zone>), true)` and `set_config('kh.zone', <zone>, true)`.
      2. review/auth.py approver_groups uses is_served; review/service.py: every approver check also requires is_served(document audience, zone).
      3. tools/catalog.py `build_groups(config, membership, caller=None, zone="public")`: a local_only group is listed only in the local zone and only to a caller who holds it.
      4. `make_embedder(settings, config: KhConfig | None = None)`: with a config the http provider's allowed audiences never include a local_only group. deps.py passes the config; eval_cmd passes `load_config(settings.config_file)` when that is set.
      5. The command-line callers in admin/move_cmd.py, records_cmd.py, eval_cmd.py and datasets/importer.py build `zone="local"`.
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/integration/test_trust_zone.py also proves the review routes and kh.audiences under each zone (scenarios: Missing zone counts as public, Review queue hides local-only proposals)"
      - "tests/unit/test_embed_providers.py proves the http provider refuses a local-only audience (scenario: Remote embedding never receives local-only text)"
      - "the model part HubRuntime::TrustZone of sysml/changes/kh-confidentiality matches the built zone rule; record any difference as a deviation"
  - id: p6-local-clients
    title: "Registered confidential OAuth clients bound to the local zone"
    depends_on: [p5-zone-transactions]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0027_oauth_local_clients.sql
      - src/knowledge_hub/oauth/store.py
      - src/knowledge_hub/oauth/provider.py
      - src/knowledge_hub/oauth/routes.py
      - src/knowledge_hub/oauth/flow.py
      - src/knowledge_hub/oauth/client_auth.py
      - tests/support/oauth_app.py
      - tests/integration/test_local_clients.py
      - tests/integration/test_migration_0006.py
      - tests/integration/test_oauth_store.py
      - tests/integration/test_oauth_flow_db.py
      - tests/integration/test_oauth_provider_db.py
      - tests/unit/test_oauth_flow.py
      - tests/unit/test_oauth_routes.py
      - tests/unit/test_oauth_provider.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/integration/test_schema_tables.py
      - tests/integration/test_rls_policies.py
    edit:
      - src/knowledge_hub/migrations/0027_oauth_local_clients.sql
      - src/knowledge_hub/oauth/store.py
      - src/knowledge_hub/oauth/provider.py
      - src/knowledge_hub/oauth/routes.py
      - src/knowledge_hub/oauth/flow.py
      - src/knowledge_hub/oauth/client_auth.py
      - tests/support/oauth_app.py
      - tests/integration/test_local_clients.py
      - tests/integration/test_migration_0006.py
      - tests/integration/test_oauth_store.py
      - tests/integration/test_oauth_flow_db.py
      - tests/integration/test_oauth_provider_db.py
      - tests/unit/test_oauth_flow.py
      - tests/unit/test_oauth_routes.py
      - tests/unit/test_oauth_provider.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/integration/test_schema_tables.py
      - tests/integration/test_rls_policies.py
    read:
      - src/knowledge_hub/migrations/0006_identity.sql
      - src/knowledge_hub/migrations/0025_oauth_client_host.sql
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
      - run: ".venv/bin/python -m pytest -q"
    brief: |
      Read first: README.md, docs/plans/128/plan.md sections 3.5 and 3.9
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      1. 0027: kh.oauth_clients gains zone text NOT NULL DEFAULT 'public', registered_by text, secret_sha256 text. New functions (the old ones stay for the previous release, as 0025 did): `kh.oauth_client_get_v2(p_id text, p_zone text) RETURNS TABLE(info jsonb, registered boolean, secret_sha256 text)` and `kh.oauth_token_get_v3(p_token bytea, p_kind text, p_zone text)` shaped like the current token getter and also requiring the client's zone. CREATE OR REPLACE kh.oauth_client_put: forces zone 'public', and BOTH its own delete of never-authorised clients and the client limit skip registered_by IS NOT NULL; kh.oauth_purge skips them too.
      2. The zone is passed on each call from `settings.trust_zone` (provider and flow); deps.py does not change.
      3. oauth/client_auth.py: `HashedSecretAuthenticator(ClientAuthenticator)`: client_secret_post only; SHA-256 of the presented secret against the digest from oauth_client_get_v2 with hmac.compare_digest; no digest means refused.
      4. oauth/routes.py: in zone local build /token and /revoke with that authenticator (wrap TokenHandler and RevocationHandler as mcp create_auth_routes does) and advertise client_secret_post; the public zone is unchanged.
      5. provider.py and flow.py skip the redirect allowlist for a registered client (the SDK enforces its exact URI); flow looks the client up by the pending row's client_id.
      6. A registered client's info keys: client_id, client_name, redirect_uris, token_endpoint_auth_method "client_secret_post", grant_types ["authorization_code","refresh_token"], response_types ["code"], scope "kh:read".
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/integration/test_local_clients.py proves: sign-in, exchange and refresh with the secret (scenarios: Registered client signs in, Local instance serves members); wrong and missing secret give 401 (scenario: Wrong secret); a DCR client is unknown locally and a local client publicly (scenario: Clients do not cross zones); /register is 404 locally; a public token is refused locally (scenario: Token from the other zone); a registered, never-authorised client older than an hour survives a public registration and the purge (scenario: Registered client is not purged)"
      - "tests/unit/test_oauth_routes.py and tests/unit/test_oauth_provider.py still prove the public behaviour (scenarios: Metadata fetch, Loopback any port, Lookalike host, Wrong resource, Upstream redirect)"
  - id: p7-client-cli
    title: "kh client create, list, rotate and revoke"
    depends_on: [p6-local-clients]
    complexity: S
    touches:
      - src/knowledge_hub/admin/client_cmd.py
      - src/knowledge_hub/cli.py
      - tests/unit/test_client_cmd.py
      - tests/integration/test_client_cmd_db.py
    edit:
      - src/knowledge_hub/admin/client_cmd.py
      - src/knowledge_hub/cli.py
      - tests/unit/test_client_cmd.py
      - tests/integration/test_client_cmd_db.py
    read:
      - src/knowledge_hub/auth/keys_cli.py
      - src/knowledge_hub/oauth/store.py
      - src/knowledge_hub/migrations/0027_oauth_local_clients.sql
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
      - run: ".venv/bin/python -m pytest -q"
    brief: |
      Read first: README.md, docs/plans/128/plan.md section 3.5
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      Like auth/keys_cli.py (migrator DSN). `kh client create --name N --redirect-uri URI --out FILE [--by EMAIL] --config kh.yaml` inserts client id `khc_<hex>`, zone local, registered_by (--by or the OS user), secret_sha256 and the info keys of 0027's client shape (scope kh:read, client_secret_post). The URI must be https without userinfo or fragment. --out is required; open it with O_CREAT|O_EXCL, mode 0600, and refuse with `client: <file> exists`; print `shown once: store it as a secret`. `list [--json]` never shows a secret or digest. `rotate ID --out FILE` and `revoke ID` delete every token of the client. Audit events client_create, client_rotate, client_revoke.
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/unit/test_client_cmd.py and tests/integration/test_client_cmd_db.py prove the file mode, that only the digest is stored, that rotate and revoke end tokens, and the audit events (scenarios: Client is registered by an administrator, Rotation ends tokens)"
  - id: p8-move-and-audit
    title: "Declassifying move and zone fields in the audit line"
    depends_on: [p5-zone-transactions]
    complexity: S
    touches:
      - src/knowledge_hub/admin/move.py
      - src/knowledge_hub/admin/move_cmd.py
      - src/knowledge_hub/mcp/audit.py
      - tests/unit/test_admin_move_cmd.py
      - tests/unit/test_audit.py
      - tests/integration/test_admin_move_doc.py
      - tests/integration/test_admin_move_record.py
    edit:
      - src/knowledge_hub/admin/move.py
      - src/knowledge_hub/admin/move_cmd.py
      - src/knowledge_hub/mcp/audit.py
      - tests/unit/test_admin_move_cmd.py
      - tests/unit/test_audit.py
      - tests/integration/test_admin_move_doc.py
      - tests/integration/test_admin_move_record.py
    read: []
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
      - run: ".venv/bin/python -m pytest -q"
    brief: |
      Read first: README.md, docs/plans/128/plan.md sections 3.3 and 3.4
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      1. `kh move` gets `--declassify`. A move from a group that is local_only in kh.yaml OR in kh.groups to one that is not is refused without it: `move: <from> is local-only; add --declassify`. A record move's audit detail says declassify true (documents get it from kh.move_document). The panel does not pass the flag.
      2. mcp/audit.py write_line adds `zone` and `withheld` (sorted group names).
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/integration/test_admin_move_doc.py and tests/integration/test_admin_move_record.py prove refusal and success (scenarios: Move out of a local-only group needs declassify, Document move keeps its id) and that the old key cannot recreate a moved document (scenario: Old feed cannot republish a moved document)"
      - "tests/unit/test_audit.py proves the two fields (scenario: Audit names the zone)"
  - id: p9-panel-visibility
    title: "The panel shows the flag and masks local-only content"
    depends_on: [p3-zone-setup]
    complexity: M
    touches:
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/panel/masking.py
      - src/knowledge_hub/api/admin_models.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - web/src/shared/mocks/admin/directory.ts
      - web/src/admin/pages/Groups.tsx
      - web/src/admin/pages/Groups.test.tsx
      - tests/unit/test_panel_read_api.py
      - tests/unit/test_admin_api_contract.py
      - tests/integration/test_panel_reads.py
    edit:
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/panel/masking.py
      - src/knowledge_hub/api/admin_models.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - web/src/shared/mocks/admin/directory.ts
      - web/src/admin/pages/Groups.tsx
      - web/src/admin/pages/Groups.test.tsx
      - tests/unit/test_panel_read_api.py
      - tests/unit/test_admin_api_contract.py
      - tests/integration/test_panel_reads.py
    read:
      - src/knowledge_hub/api/openapi.py
      - src/knowledge_hub/panel/stats.py
      - src/knowledge_hub/panel/health.py
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
      - run: ".venv/bin/python -m pytest -q"
      - run: "npm --prefix web run verify"
    brief: |
      Read first: README.md, docs/plans/128/plan.md section 3.3 (Panel)
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      1. panel/masking.py: `async local_groups(pool, config) -> frozenset[str]` (local_only in kh.yaml or in kh.groups) and `mask(value, audiences, local) -> value or "(local only)"`. Apply them in panel/api_read.py to the answers it returns (stats.py stays as it is): rendition and usage titles, dataset titles, descriptions and column labels, converter diagnostics, job last_error (masked when any group is local-only).
      2. Group answers gain `local_only` (kh.yaml) and `local_only_applied` (database). Regenerate web/openapi-admin.json with `kh api openapi --which admin` and the types with `npm --prefix web run gen:api`.
      3. Groups.tsx: a `Local only` badge, and `Not applied yet` when the two differ.
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/integration/test_panel_reads.py proves that no canary title, description, diagnostic or error of a local-only group appears in any admin read (scenario: Panel masks local-only content)"
      - "npm --prefix web run verify passes (scenario: Panel shows the classification)"
  - id: p10-local-instance
    title: "Worker switch and the local block of the deployment configuration"
    depends_on: [p6-local-clients]
    complexity: M
    touches:
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/status.py
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_status.py
      - tests/unit/test_wiring_workers.py
    edit:
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/status.py
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_status.py
      - tests/unit/test_wiring_workers.py
    read:
      - src/knowledge_hub/app.py
      - src/knowledge_hub/settings.py
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
    brief: |
      Read first: README.md, docs/plans/128/plan.md section 3.6, docs/reference/distribution.md
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      1. deps.py: with `settings.workers` false build no Worker.
      2. distribution/config.py: `local: LocalConfig` with exactly the keys of 3.6. Enabled requires hub.oidc; bind_address loopback or private, never unspecified (public_bind does not relax it); port differs from hub and panel; public_url https with a host that differs from hub.public_url and panel.public_url. Error messages name the key.
      3. render.py: refuse when any kh.yaml group is local_only, embedding.mode is external and local.embedding_is_local is not true (whether or not local is enabled). Always render KH_LOCAL_BIND_ADDRESS (default 127.0.0.1) and KH_LOCAL_PORT (8082) and generated/local.env. Only when enabled: profile `local`, KH_DISTRIBUTION_LOCAL=true, kh_local_session_key in required-secrets.txt, and local.env filled with the hub's app, indexer and review database secrets, S3, cursor key, OIDC, config file, embedding and converter settings, KH_TRUST_ZONE=local, KH_WORKERS=false, KH_OAUTH_DCR=false, KH_OAUTH_SCOPES=kh:read, KH_PUBLIC_URL=local.public_url, KH_ALLOWED_HOSTS including knowledge-hub-local:8080, KH_SESSION_KEY_FILE=/run/secrets/kh_local_session_key.
      4. status.py: add knowledge-hub-local to KH_SERVICES, and to the expected services when KH_DISTRIBUTION_LOCAL is true.
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/unit/test_distribution_config.py and tests/unit/test_distribution_render.py prove each refusal (scenario: Unsafe local settings refused), local.env and the profile, and that no other value changes with local off (scenario: Local instance follows the configuration)"
      - "tests/unit/test_wiring_workers.py proves no worker with KH_WORKERS=false (scenario: Local instance runs no workers)"
  - id: p11-bundle
    title: "The compose service and khctl support"
    depends_on: [p10-local-instance, p3-zone-setup]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/khctl
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - tests/support/fake_docker.sh
      - tests/unit/test_khctl.py
      - tests/unit/test_khctl_upgrade.py
      - tests/unit/test_distribution_bundle.py
    edit:
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/khctl
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - tests/support/fake_docker.sh
      - tests/unit/test_khctl.py
      - tests/unit/test_khctl_upgrade.py
      - tests/unit/test_distribution_bundle.py
    read:
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/cli.py
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
    brief: |
      Read first: README.md, docs/plans/128/plan.md sections 3.4 and 3.6
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      1. compose.yaml: service knowledge-hub-local, profile local, image and command as knowledge-hub, env_file ./generated/local.env, port ${KH_LOCAL_BIND_ADDRESS}:${KH_LOCAL_PORT}:8080, networks db, s3, kh, convert, egress, the hub's secrets without pg_kh_migrator and with kh_local_session_key instead of kh_session_key; declare that secret; kh-init mounts it.
      2. khctl: generate kh_local_session_key (kind token) with the others but keep it out of check_lost_secrets; writers() and stop_writers include the service; `khctl setup --declassify G` (repeatable) passes to `distribution setup`.
      3. deployment.example.yaml: the local block, disabled, commented.
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/unit/test_khctl.py proves setup with local on and off and the --declassify pass-through (scenario: Local service starts only when enabled)"
      - "tests/unit/test_khctl_upgrade.py proves an upgrade of an install without the new secret succeeds"
      - "tests/unit/test_distribution_bundle.py proves the service mounts no migrator password"
  - id: p12-canary-matrix
    title: "Authorization matrix with canary data"
    depends_on: [p7-client-cli, p8-move-and-audit, p9-panel-visibility]
    complexity: M
    touches:
      - tests/integration/test_confidential_matrix.py
    edit:
      - tests/integration/test_confidential_matrix.py
    read:
      - tests/support/oauth_app.py
      - tests/integration/test_consumers_openwebui.py
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
      - run: ".venv/bin/python -m pytest -q"
    brief: |
      Read first: README.md, docs/plans/128/plan.md sections 1 and 3.3
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      One database, a public and a local app. A local-only group `vault` with a canary string in a document, a section, an old revision, an uploaded original, a record, a dataset row and title, a saved query, a pending proposal (on a policy whose approver is vault itself) and a usage event; two members (one also in a public group), one non-member, a public DCR client, a registered local client, a hub key of each group. Enumerate from the code, so that a new entry fails until classified: the MCP tool registry, the /api/v1 routes, the review routes, /read and /ingest/upload. Assert the canary, its ids, titles and counts never appear on the public app nor to the non-member, a hidden id answers like an unknown one, and members see it locally. Do not change product code: a failure is status=blocked naming the path that leaked; the orchestrator reopens the phase that owns it.
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/integration/test_confidential_matrix.py passes (scenarios: No leak through any tool, Hidden id looks unknown, Citations point at the private address)"
  - id: p13-consumer-profile
    title: "Isolated Open WebUI profile, egress check and guide"
    depends_on: [p11-bundle, p7-client-cli]
    complexity: M
    touches:
      - deploy/open-webui-local/compose.yaml
      - deploy/open-webui-local/gateway.conf.template
      - deploy/open-webui-local/env.example
      - deploy/open-webui-local/check.sh
      - docs/guides/local-confidential.md
      - tests/unit/test_local_profile.py
    edit:
      - deploy/open-webui-local/compose.yaml
      - deploy/open-webui-local/gateway.conf.template
      - deploy/open-webui-local/env.example
      - deploy/open-webui-local/check.sh
      - docs/guides/local-confidential.md
      - tests/unit/test_local_profile.py
    read:
      - docs/guides/open-webui.md
      - docs/guides/deployment.md
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
    brief: |
      Read first: README.md, docs/plans/128/plan.md sections 3.7, 3.8 and 5
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      Write exactly what 3.8 lists: the two services with those image tags and networks, the env file, check.sh with its probe list, and `bash -n` of check.sh asserted by the test. Guide: register the client, the secret file, start, add the MCP server with OAuth 2.1 (static), move n8n feeds to http://knowledge-hub-local:8080, check.sh, the release gate ma4, what the setup does not protect against, secret rotation. Do not research setting names; 3.8 says which are confirmed and the guide must say the same.
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tests/unit/test_local_profile.py proves the application is only on an internal network, the gateway forwards to exactly two destinations, the env values of 3.8, and `bash -n check.sh` (scenario: Consumer profile has no other way out)"
      - "the model part Operations::LocalConsumer of sysml/changes/kh-confidentiality matches the profile; record any difference as a deviation"
  - id: p14-retirement
    title: "Documentation, spec and model archive"
    depends_on: [p12-canary-matrix, p13-consumer-profile]
    complexity: M
    touches:
      - README.md
      - CHANGELOG.md
      - docs/README.md
      - docs/reference/changelog-archive.md
      - docs/reference/configuration.md
      - docs/reference/distribution.md
      - docs/architecture/ai-consumption.md
      - docs/architecture/design.md
      - docs/guides/local-confidential.md
      - docs/guides/deployment.md
      - docs/guides/open-webui.md
      - docs/guides/governance.md
      - docs/guides/feeds.md
      - docs/guides/embedding.md
      - docs/guides/runbook.md
      - docs/guides/runbook-identity.md
      - docs/architecture.md
      - docs/architecture.svg
      - openspec/**
      - sysml/**
    edit:
      - README.md
      - CHANGELOG.md
      - docs/README.md
      - docs/reference/changelog-archive.md
      - docs/reference/configuration.md
      - docs/reference/distribution.md
      - docs/architecture/ai-consumption.md
      - docs/architecture/design.md
      - docs/guides/local-confidential.md
      - docs/guides/deployment.md
      - docs/guides/open-webui.md
      - docs/guides/governance.md
      - docs/guides/feeds.md
      - docs/guides/embedding.md
      - docs/guides/runbook.md
      - docs/guides/runbook-identity.md
      - docs/architecture.md
      - docs/architecture.svg
    read: []
    verify:
      - run: ".venv/bin/python -m ruff check ."
      - run: ".venv/bin/python -m pytest -q -m unit"
      - run: ".venv/bin/python -m pytest -q"
    brief: |
      Read first: README.md, docs/plans/128/plan.md, docs/plans/128/deviations.md, docs/README.md
      Verify with `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; create the venv as the tld python stack guide says if it is missing. Write the failing tests first.
      Spec, in this order: (1) reconcile openspec/changes/kh-confidentiality/ with the deviations file; (2) `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs`, else stop with status=blocked; (3) `tld ops spec archive --profile .tld/toolkit.yaml kh-confidentiality`; (4) `tld ops spec validate --profile .tld/toolkit.yaml`, and `grep -rn "TBD" openspec/specs` prints nothing; commit.
      Model, in this order: (1) reconcile sysml/changes/kh-confidentiality/ with the deviations file; (2) `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- sysml/model`, else stop; (3) `tld ops sysml archive --profile .tld/toolkit.yaml kh-confidentiality` (a `changed since` finding means stop); (4) `tld ops sysml check --profile .tld/toolkit.yaml` and `tld ops sysml render --check --profile .tld/toolkit.yaml`; commit. docs/architecture.md and .svg are only regenerated by these tools.
      Docs: ai-consumption.md and design.md get the two-zone design and drop "a separate instance is rejected" and "confidential clients are a follow-up"; configuration.md, distribution.md and the guides get local_only, KH_TRUST_ZONE, KH_WORKERS, kh client, feed cut-over, review, BI, embeddings, move, declassify, migration and rollback notes. CHANGELOG.md and configuration.md are at the 400-line limit: move the changelog sections [0.5.1] and older into docs/reference/changelog-archive.md with a link from CHANGELOG.md, then add the Unreleased entry; move configuration.md detail into docs/guides/local-confidential.md. docs/README.md gets rows for the two new docs and any a phase report names. Run `tld ops docs-index check --profile .tld/toolkit.yaml`.
      Adding new names, migrations, tables, columns or settings attributes to the lists, fakes and stubs of a test in your edit list is expected, not weakening. Stop with status=blocked if a test has to lose an assertion or a file outside your edit list must change (name it).
    acceptance:
      - "tld ops spec validate --profile .tld/toolkit.yaml exits 0 and openspec/changes/kh-confidentiality does not exist"
      - "tld ops sysml check and render --check exit 0 and sysml/changes/kh-confidentiality does not exist"
      - "tld ops docs-index check --profile .tld/toolkit.yaml exits 0"
```
