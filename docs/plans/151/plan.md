# Plan #151: one portal on the local instance, interfaces switched per instance

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** In `deployment.yaml` rename `local` to `local_hub`, then set `hub.web_app: false`, `hub.read_page: true` and `hub.mcp: true`. People use one portal, the local instance. Citation links and the MCP endpoint of the public instance keep working. The portal marks each item "Shared" or "Confidential – local only" and can filter the library by that.

**Scope:** `web_app`, `read_page` and `mcp` become separate switches for both instances. The rename is a hard break: the old name is refused. For this one upgrade you write the new file as `deployment.yaml.next`, and the new release's `khctl` upgrades from 0.11.0 or any 0.12 release. A rollback restores the old file. Without the product bundle, set `KH_WEB_APP` yourself; `KH_READ_PAGE` now defaults to false. With the public application off, old public `/reviews/…` links answer 404, old `/doc/<uuid>` links lead to the citation page, and the MCP `url` field is empty. Not covered: merging the two processes, a link from public pages to the portal, and any change of MCP tool contracts or classification.

**Security:** Fixed zones, row-level security, separate keys and cookies stay as they are. A switched-off interface has no route. The private portal address appears only in review links returned to workflow keys. A CI workflow file changes.

**Review focus:** the upgrade with `deployment.yaml.next` (section 3.4); the settings that now refuse to start (section 3.1); no portal link on public pages (section 3.6).

## 1. Goal

One human portal on the local instance, with the public instance able to serve only citation pages and MCP, and no confidential knowledge any closer to the public side than today. Tracking issue: https://github.com/tkcs-lab/knowledge-hub/issues/151.

## 2. Current state

Paths are under `src/knowledge_hub/`.

- `settings.py:230-245`: the browser application is on exactly when OAuth is on and `KH_SESSION_KEY_FILE` is set; the read page needs the application (`read_page`, line 111, default true).
- `deps.py:154-170`: the read page context is built only inside the application's branch.
- `app.py:154-235`: `/mcp` and the MCP session manager are always on.
- `links.py:9` gives MCP `url` fields `<public>/doc/<uuid>`; `tools/sync.py:103` builds `review_url` on the same host.
- `distribution/config.py:80,193,406`: `hub.web_app` is the only interface switch; the second instance is the block `local`.
- `distribution/render.py:288,326`: the local instance always gets the session key and the review login, and no `KH_ADMIN_URL`, so its portal has no Administration entry.
- `distribution/bundle/khctl:437,535`: an upgrade checks `deployment.yaml` with the target release and then lets the installed release render the same file for the backup. One file cannot satisfy both after a rename.
- No browser API answer says whether an item is local-only; only the panel reads that (`panel/masking.py:26`).

## 3. Design

### 3.1 Settings and routes

| Setting | Default | Meaning |
|---|---|---|
| `KH_WEB_APP` | `false` | the browser application, its `/auth/` sign-in and `/api/v1/` |
| `KH_READ_PAGE` | `false` (was `true`) | `/read/…`, independent of the application |
| `KH_MCP` | `true` | `/mcp` and the OAuth authorization server |
| `KH_PORTAL_URL` | none | portal for review links when this instance has no application |

`Settings` alone decides: `web_enabled = oauth_enabled and web_app and session_key_file is not None`; `read_enabled` the same with `read_page`; `review_enabled` unchanged. The existing 32-byte key length check stays first. Then the start-up errors, in this order, with these texts:

1. Key file set and `web_app` not in `model_fields_set`: `KH_SESSION_KEY_FILE is set: set KH_WEB_APP to true or false`.
2. Key file set, both off: `KH_SESSION_KEY_FILE is set but KH_WEB_APP and KH_READ_PAGE are false`.
3. Either on without OAuth: `KH_WEB_APP and KH_READ_PAGE need KH_PUBLIC_URL and the KH_OIDC_ settings`.
4. Either on without the key file: `KH_SESSION_KEY_FILE is required when KH_WEB_APP or KH_READ_PAGE is true`.
5. `web_app` without the cursor key: the existing message.
6. `KH_PORTAL_URL`: empty becomes none; `check_public_url(url, env, "KH_PORTAL_URL")`; in the local zone `KH_PORTAL_URL is only for the public zone`; equal to `KH_PUBLIC_URL`: `KH_PORTAL_URL must differ from KH_PUBLIC_URL`.

`deps.py` builds `ReadContext` when `read_enabled`, beside `WebContext`, with the same session key (signatures are bound to a purpose) and the callback `/read/callback`. With `KH_MCP` false, `build_app` registers neither `/mcp` nor the OAuth routes (metadata, `/authorize`, `/token`, `/register`, `/revoke`, `/oauth/…`) and does not run the MCP session manager. `/ingest/upload`, `/healthz`, `/readyz`, `/metrics` and the workers never depend on a switch. A route that is not registered answers 404. `/readyz` `checks` gains `web`, `read` and `mcp`, each `on` or `off`; the panel's `mcp` health check answers `ok` with the detail `off` when `mcp` is `off`.

With the read page on and the application off, `GET /doc/{ident}` answers 307 to `/read/doc:{ident}` with `Cache-Control: no-store` and `Referrer-Policy: no-referrer`, without any lookup; anything but a canonical lower-case UUID answers 404. This keeps the `url` values MCP answers have given out. `/doc/<uuid>/v/<n>` was only given by the REST API and answers 404.

`review_url` of a pending revision: the instance's own `/reviews/<revision>` when `web_enabled`, else `<KH_PORTAL_URL>/reviews/<revision>`, else empty. The unreachable `/review/` fallback goes. Only workflow keys get this field (`sync_document` refuses every other caller), so cloud AI clients never receive the portal address.

### 3.2 deployment.yaml

```yaml
hub:
  web_app: false
  read_page: true      # null or absent: the value of web_app
  mcp: true
local_hub:
  enabled: true
  web_app: true        # these three default to true
  read_page: true
  mcp: true
```

`bind_address`, `port`, `public_url`, `allowed_hosts` and `embedding_is_local` keep their meaning. Container names, `KH_LOCAL_*` compose variables and zone values do not change. Refusals (each printed as `deployment.yaml: <text>`):

- the key `local`, also next to `local_hub`: `local was renamed to local_hub: rename the block; to upgrade, write the new file as deployment.yaml.next and follow "Breaking configuration change" in the runbook`;
- `hub.read_page needs hub.public_url and hub.oidc`; `hub.web_app needs …` stays;
- `local_hub.enabled needs at least one of web_app, read_page and mcp`;
- every former `local.…` message now says `local_hub.…`.

The renderer always writes `KH_WEB_APP`, `KH_READ_PAGE`, `KH_MCP` to both env files. Session key when the application or the read page is on; review login (`KH_DB_REVIEW_PASSWORD_FILE`) only when the application is on. `KH_ADMIN_URL` on either instance when it serves the application and the panel is enabled with a public URL. `KH_PORTAL_URL` in `hub.env` when `hub.web_app` is false and `local_hub` is enabled with `web_app` true: `local_hub.public_url`. The entry in `required-secrets.txt` for `kh_session_key` names `hub.web_app`, or `hub.read_page` when only the page is on; `kh_local_session_key` stays listed whenever `local_hub.enabled`, with the label `local_hub.enabled`. `init.env` gets `KH_DISTRIBUTION_INTERFACES='web=…,read=…,mcp=…'` and, with `local_hub.enabled`, `KH_DISTRIBUTION_LOCAL_INTERFACES`.

### 3.3 Status

A check `capabilities` after `panel`: it reads `/readyz` of `http://knowledge-hub:8080` and, when enabled, `http://knowledge-hub-local:8080` (whatever the HTTP status), and compares `checks.web`, `checks.read`, `checks.mcp` with the two variables of 3.2. A difference: `fail`, `<hub|local_hub> runs web=… read=… mcp=…, configured web=… read=… mcp=…`. No answer: `fail`, `<hub|local_hub> does not answer /readyz`. MCP off on an enabled instance: `warn`, `MCP is off on <hub|local_hub>: workflows write through /mcp`. Else `ok` with `hub: web=off read=on mcp=on; local_hub: web=on read=on mcp=on`.

### 3.4 Upgrade

`khctl upgrade X.Y.Z`:

1. The new release's host command (`releases/X.Y.Z/khctl`, not in use yet) accepts an installed 0.11.0 or any 0.12 release, with the `hub_image` check as today. The installed release's image does the render, dump and backup; only for 0.11.0 and 0.12.0 does the object step run in the new image.
2. With `deployment.yaml.next` present (a regular file, else refused) it is copied with `config/kh.yaml` into `next.staged/` (root, 0700); the new release checks that copy, and that same copy is installed.
3. The installed release must render the unchanged `deployment.yaml`; else `upgrade: the installed release <cur> cannot read deployment.yaml; restore it and put the new file in deployment.yaml.next`, before any service stops.
4. After the backup and `.previous`: the old file is copied to `deployment.yaml.before-X.Y.Z`, the staged copy becomes `deployment.yaml`, `current` switches, `deployment.yaml.next` is removed. If the switch fails, the exit handler puts the old file back.
5. `khctl rollback` needs no change: the old release refuses `local_hub`, so the archive's `reference/deployment.yaml` is restored.

`deployment.yaml.next` works for every later upgrade too. The line limit of `khctl` in its test goes from 670 to 710.

### 3.5 Shared and Confidential

`zones.py` (new): `async def local_only_groups(conn, config) -> frozenset[str]`, the union of the groups `kh.yaml` marks and those with `kh.groups.local_only`; `panel/masking.py` uses it. `kh_app` can already read `kh.groups`, so no migration. The fields are added in `web/` and `read/documents.py` only, never in `tools/`, so MCP answers do not change:

- `local_only: bool` on `DocumentRow`, `DocumentDetail`, `SearchHit`, `RecordDetail`, `DatasetInfo` (any audience; datasets never mix), `ReviewRow`, `ReviewDetail`;
- `zone: "public" | "local"` on `Me`;
- `confidentiality: "shared" | "local_only" | null` on `DocumentListParams`, part of the cursor's filter string. In the public zone `local_only` gives an empty page, because row-level security returns no such row.

The application shows marks and the filter only when `me.zone` is `local`. Badge texts: `Shared` (gray), `Confidential – local only` (grape). Filter label `Confidentiality`, options `All`, `Shared`, `Confidential – local only`, URL parameter `confidentiality`. The frontend makes no access decision.

### 3.6 Portal navigation (evaluated, not built)

No link from the public citation page or the public admin panel to the portal: it would publish the private host name to anyone who can open them, and it would be dead for a reader outside the private network. Claude's citations keep using the public `/read/` pages. The local instance gets the Administration entry. No redirect from public application paths to the portal, and no shared session or credential.

### 3.7 Rejected

- An alias or automatic migration for `local`: the owner accepted the break (issue section 2).
- Deriving the switches from which settings are present: a lost key file would silently drop an interface.
- Editing `deployment.yaml` in place and backing up from the old `generated/`: the archive would hold the new file, which the old release refuses at rollback.
- Counts per confidentiality in the facets: the issue asks for a mark and a filter.

### 3.8 Spec and architecture changes

`openspec/changes/unified-portal/` changes `configuration`, `document-reader-page`, `web-ui`, `distribution` and `knowledge-governance`. `sysml/changes/unified-portal/` changes description texts only:

```
changed part def HubRuntime::AppWiring
changed part def HubRuntime::ReaderPage
changed part def HubRuntime::ReviewPage
changed part def HubRuntime::WebApi
changed part def Operations::Distribution
```

## 4. Manual steps before the implementation

None.

## 5. Manual steps after the last merge

**ma1: register the redirect addresses and prepare the new configuration** (about 20 minutes). The running hub does not change.

1. Open the hub's client at your identity provider. Google: https://console.cloud.google.com/apis/credentials, then the OAuth 2.0 client ID of `hub.oidc.client_id`. Keycloak: `<keycloak URL>/admin/master/console/`, your realm, Clients, your client. You see the list "Authorized redirect URIs" (Google) or "Valid redirect URIs" (Keycloak).
2. Add what is missing and save: `<hub.public_url>/oauth/callback`, `<hub.public_url>/read/callback`, `<local_hub.public_url>/oauth/callback`, `<local_hub.public_url>/auth/callback`, `<local_hub.public_url>/read/callback`. You see all five in the saved list.
3. On the hub host run `sudo cp /opt/knowledge-hub/deployment.yaml /opt/knowledge-hub/deployment.yaml.next`, then edit only the `.next` file as in section 3.2. `sudo grep -n local_hub /opt/knowledge-hub/deployment.yaml.next` prints the renamed block.
4. Ask everyone who approves reviews to open `<local_hub.public_url>`. They see the portal's sign-in; with `hub.web_app: false` they review only there.

Done when: the five addresses are saved, `deployment.yaml.next` exists and the approvers can open the portal. Report back: "ma1 pass", or "ma1 fail" with the step and what you saw. The upgrade itself follows the runbook after the release (`Upgrade`, "Breaking configuration change").

## 6. Risks and open questions

- Old public `/reviews/<revision>` links answer 404 once the public application is off; a redirect would publish the private address.
- A deployment that runs `kh serve` without the product bundle must now set `KH_WEB_APP` (and `KH_READ_PAGE`) itself; the start-up error says so.
- The public container still has the review password file mounted by compose, unused when the application is off. Removing the mount needs a compose profile per combination and is left out.
- The 0.12-to-new upgrade is proven only by the new CI script; no worker can run Docker.
- Open: none that blocks.

## Implementation manifest

```yaml
plan_slug: unified-portal
manifest_version: 2
feature_branch: claude/eloquent-newton-cgsqty
tracking_issue: 151
spec_change: unified-portal
sysml_change: unified-portal
max_parallel: 2
manual_before: []
manual_after:
  - id: ma1-redirects-and-next-file
    title: Register the redirect addresses and prepare deployment.yaml.next
    why: The identity provider and the host file are outside CI
    done_when: The five redirect addresses are saved, deployment.yaml.next exists and approvers can open the portal
verify_after_merge:
  - .venv/bin/python -m pytest -q
final_checks:
  - tld plan deviations check --file docs/plans/151/deviations.md --plan docs/plans/151/plan.md --all exits 0
  - CHANGELOG.md has entries under "## [Unreleased]" and no new version heading
  - tld ops docs-index check --profile .tld/toolkit.yaml exits 0
  - tld ops spec validate --profile .tld/toolkit.yaml exits 0 and openspec/changes/unified-portal does not exist
  - tld ops sysml render --check --profile .tld/toolkit.yaml and tld ops sysml check --profile .tld/toolkit.yaml exit 0 and sysml/changes/unified-portal does not exist
  - npm --prefix web run verify exits 0
phases:
  - id: p1-interfaces
    title: Switch the application, read page and MCP endpoint separately
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/app.py
      - src/knowledge_hub/tools/sync.py
      - src/knowledge_hub/panel/health.py
      - src/knowledge_hub/distribution/render.py
      - tests/unit/test_settings.py
      - tests/unit/test_app_healthz.py
      - tests/unit/test_panel_health.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_interfaces.py
      - tests/support/oauth_app.py
      - tests/integration/**
    edit:
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/app.py
      - src/knowledge_hub/tools/sync.py
      - src/knowledge_hub/panel/health.py
      - src/knowledge_hub/distribution/render.py
      - tests/unit/test_settings.py
      - tests/unit/test_app_healthz.py
      - tests/unit/test_panel_health.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_interfaces.py
      - tests/support/oauth_app.py
      - tests/integration/conftest.py
      - tests/integration/test_read_page.py
      - tests/integration/test_sync_document.py
      - tests/integration/test_trust_zone.py
      - tests/integration/test_tool_get_doc.py
      - tests/integration/test_list_stale.py
      - tests/integration/test_search_citations.py
    read:
      - src/knowledge_hub/read/app.py
      - src/knowledge_hub/oauth/routes.py
      - src/knowledge_hub/links.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/reference/configuration.md (section "Web application"), docs/architecture/ai-consumption.md (section "The read page")
      Design: section 3.1 of docs/plans/151/plan.md, with its exact names, defaults, order of checks and error texts.
      1. settings.py: add web_app, mcp, portal_url; change the default of read_page to false; change web_enabled and read_enabled; add the checks of section 3.1 to _check_env_rules, after the existing key length check.
      2. deps.py: build ReadContext when settings.read_enabled, outside the web_enabled branch; read the session key in each branch with settings.read_session_key().
      3. app.py: with settings.mcp false build no MCP server, register no /mcp and no OAuth routes and run no session manager; add the /doc/{ident} redirect route (section 3.1) only when deps.read is set and deps.web is None; add web, read and mcp to the readyz checks.
      4. tools/sync.py: _review_url as section 3.1 says.
      5. panel/health.py: mcp answers ok with detail "off" when readyz checks.mcp is "off".
      6. distribution/render.py: hub.env gets KH_WEB_APP and KH_READ_PAGE equal to hub.web_app and KH_MCP "true"; local env gets all three "true". Change nothing else there.
      7. Tests: set web_app=True and read_page=True wherever a fixture relies on the session key (tests/integration/conftest.py web_settings; tests/support/oauth_app.py _boot when read is true, with extra able to override). Grep tests/ for session_key_file and fix each use, among them test_tool_get_doc.py, test_list_stale.py, test_search_citations.py and, in tests/unit/test_settings.py, test_short_session_key (second half) and test_web_enabled_needs_oauth_and_key, which need the switch and the OAuth settings.
      8. tests/unit/test_interfaces.py: the start-up errors; a matrix over web_app, read_page and mcp that asserts 404 on every switched-off path (each /api/v1 route, /auth/login, /library, /assets/x, /read/x, /mcp, /authorize, /token, /register, both well-known paths) on the public host and on another allowed host; /ingest/upload and /healthz registered in every combination; the redirect cases; the three review_url cases.
      Stop with status=blocked if build_app or a test needs an MCP server object while settings.mcp is false for something other than the routes and session manager named above.
    acceptance:
      - "Named tests cover the scenarios \"Read page without the application\", \"MCP endpoint off\", \"Session key without an interface\", \"Session key without the application switch\", \"Interface without its settings\", \"Portal address in the local zone\", \"Background work with every interface off\", \"Short session key\", \"Defaults\", \"Sign-in then document\", \"Page off\", \"Page without the application\", \"Old link on an instance without the application\", \"Application switched off\", \"Public instance without the application\", \"No portal\", \"Bad client host\", \"Person without a group\", \"Client route served by the hub\", \"No converter interface reachable\" and \"Link opened by a non-member\", \"Review page requires sign-in\", \"Approver sees only own groups' revisions\", \"Cross-site approval is refused\", \"Review body shown as text\", \"Old address redirects\", \"Decision guarded by origin, CSRF token and digest\", \"No review page without the application\" (all existing review and link scenarios stay green)"
      - "docs-changed: none"
  - id: p2-local-hub
    title: Rename local to local_hub and switch interfaces in deployment.yaml
    depends_on: [p1-interfaces]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/status.py
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_status.py
      - tests/unit/test_distribution_bundle.py
    edit:
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/status.py
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_status.py
      - tests/unit/test_distribution_bundle.py
    read:
      - src/knowledge_hub/app.py
    verify:
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/reference/distribution.md (the deployment.yaml table), docs/guides/local-confidential.md (section "The `local` block of `deployment.yaml`")
      Design: sections 3.2 and 3.3 of docs/plans/151/plan.md, with their exact keys, messages and variables.
      1. config.py: rename LocalConfig to LocalHubConfig and the field to local_hub; add web_app, read_page, mcp to HubConfig and LocalHubConfig; a model_validator(mode="before") on DeploymentConfig that refuses the key "local"; the other messages of section 3.2.
      2. render.py: section 3.2. Keep the compose variable names KH_LOCAL_BIND_ADDRESS and KH_LOCAL_PORT and the profile name "local".
      3. status.py: the check "capabilities" of section 3.3, after "panel".
      4. deployment.example.yaml: hub.read_page and hub.mcp, and the commented block as local_hub with its three switches. compose.yaml: the comment above knowledge-hub-local says local_hub.enabled.
      5. Tests: rename in the existing ones; add the refusals, including both keys present; change test_local_on_changes_only_local_parts so that KH_PORTAL_URL is the only new key of hub.env and appears only when hub.web_app is false; a test that the rendered hub.env and local env of the target configuration pass Settings.
      Stop with status=blocked if kh-init and knowledge-hub-local share no network in compose.yaml.
    acceptance:
      - "Named tests cover the scenarios \"Citation pages and MCP only\", \"Read page without sign-in settings\", \"Private portal keeps the administration link\", \"Old name\", \"Both names\", \"Local instance follows the configuration\", \"Unsafe local settings refused\", \"Local instance runs no workers\", \"Local service starts only when enabled\", \"Failing component sets exit 1\", \"Machine-readable status\", \"Chunks of another model\" and \"Interfaces listed\""
      - "grep -rnE '^#? ?local:' src/knowledge_hub/distribution/bundle prints nothing"
      - "docs-changed: none"
  - id: p3-upgrade
    title: Upgrade with deployment.yaml.next and prove it in CI
    depends_on: [p2-local-hub]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/bundle/khctl
      - tests/unit/test_khctl_upgrade.py
      - tests/support/fake_docker.sh
      - scripts/ci_distribution_upgrade_local.sh
      - .github/workflows/ci.yml
    edit:
      - src/knowledge_hub/distribution/bundle/khctl
      - tests/unit/test_khctl_upgrade.py
      - tests/support/fake_docker.sh
      - scripts/ci_distribution_upgrade_local.sh
      - .github/workflows/ci.yml
    read:
      - scripts/ci_distribution_upgrade.sh
      - tests/fixtures/distribution/deployment.ci.yaml
      - src/knowledge_hub/oauth/upstream.py
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_khctl_upgrade.py tests/unit/test_khctl.py
    brief: |
      Read first: docs/guides/runbook.md (section "Upgrade")
      Design: section 3.4 of docs/plans/151/plan.md, with its file names and messages.
      1. khctl render_try: take the input directory from ${RENDER_ROOT:-$H}, for the existence check and the tar.
      2. cmd_upgrade: the bridge pattern accepts "$target/0.11.0" and "$target/0.12."*; its refusal says "upgrades only 0.11.0 and 0.12 releases, and only to <self>".
      3. For every bridged upgrade the installed image renders and backs up: backup_with_target takes an empty image for 0.12.1 and later, sets UPGRADE_IMAGE to the installed image and KHCTL_IMAGE to "" around do_backup, and prints its line only with an image.
      4. deployment.yaml.next: steps 2 to 4 of section 3.4; the exit handler (cleanup) restores the old file when the switch did not happen and removes next.staged. Print "upgrade: checking <path>" and "upgrade: installed deployment.yaml.next; the previous file is deployment.yaml.before-<target>".
      5. fake_docker.sh: FAKE_RENDER_REJECT, space separated <image>=<text> pairs: a render with that image whose deployment.yaml holds that text exits 2. Keep FAKE_RENDER_FAIL_IMAGE as it is.
      6. test_khctl_upgrade.py: update the two refusal texts; add: upgrade from 0.12.3 with a .next file (old image rejects local_hub, new rejects "local:"), then rollback restores the old file; rejected .next changes nothing; deployment.yaml edited in place stops before any stop call; failed backup leaves both files; symlinked .next refused. Raise the line limit to 710. Add a test that "bash -n scripts/ci_distribution_upgrade_local.sh" exits 0.
      7. scripts/ci_distribution_upgrade_local.sh, modelled on ci_distribution_upgrade.sh, with its own H=/var/lib/kh-ci-upgrade-local and SRC=0.12.3: deployment.yaml of the CI fixture plus hub.public_url https://hub.ci.invalid, hub.oidc (issuer https://idp.ci.invalid, client_id ci, allowed_domains [example.com]) and a local block (enabled true, public_url https://hub-local.ci.invalid, port 8082); secrets/kh_oidc_client_secret written as khctl's ensure_secret does (owner 10001, 0400); setup; write deployment.yaml.next with local_hub and hub.read_page true; upgrade with $H/releases/$V/khctl; assert current, "local_hub:" in deployment.yaml, "local:" in deployment.yaml.before-$V, khctl status --json exits 0 and both hub services run; khctl rollback --yes; assert current is $SRC, "local:" in deployment.yaml, status exits 0; reset --yes.
      8. ci.yml: a second step in the job distribution-upgrade, after the existing one, that runs the new script.
      9. In the report, say that the pull request must name the change of .github/workflows/ci.yml under Security.
      Stop with status=blocked if upstream.py fetches the discovery document when the process starts, or if khctl would pass 710 lines.
    acceptance:
      - "Named tests cover the scenarios \"Downgrade refused\", \"Invalid configuration aborts before any change\", \"Backup before the switch\", \"Upgrade of a release whose backup refuses dataset rows\", \"The new release's host command refuses other installations\", \"Configuration the installed release cannot read\", \"Refused next configuration changes nothing\", \"Configuration edited in place\" and \"Rollback restores the old configuration\""
      - "docs-changed: none"
  - id: p4-classification-api
    title: Say in the browser API which items are confidential
    depends_on: [p1-interfaces]
    complexity: M
    touches:
      - src/knowledge_hub/zones.py
      - src/knowledge_hub/panel/masking.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/web/routes.py
      - src/knowledge_hub/web/reads.py
      - src/knowledge_hub/web/content.py
      - src/knowledge_hub/web/reviews.py
      - src/knowledge_hub/read/documents.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - web/src/shared/mocks/hub/**
      - web/src/**/*.test.tsx
      - tests/integration/test_rest_confidentiality.py
    edit:
      - src/knowledge_hub/zones.py
      - src/knowledge_hub/panel/masking.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/web/routes.py
      - src/knowledge_hub/web/reads.py
      - src/knowledge_hub/web/content.py
      - src/knowledge_hub/web/reviews.py
      - src/knowledge_hub/read/documents.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - web/src/shared/mocks/hub/catalog.ts
      - web/src/shared/mocks/hub/datasets.ts
      - web/src/shared/mocks/hub/document.ts
      - web/src/shared/mocks/hub/reviews.ts
      - web/src/shared/mocks/hub/search.ts
      - web/src/shared/mocks/hub/session.ts
      - web/src/reader/components/DecisionForm.test.tsx
      - tests/integration/test_rest_confidentiality.py
    read:
      - tests/integration/test_confidential_matrix.py
      - tests/integration/test_trust_zone.py
    verify:
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/ai-consumption.md (section "Two trust zones")
      Design: section 3.5 of docs/plans/151/plan.md, with its exact field names.
      1. zones.py: local_only_groups as written there. panel/masking.py local_groups calls it.
      2. api/models.py: the fields and the parameter.
      3. web/routes.py: me returns zone = user.zone. web/reads.py, web/content.py (datasets_list) and web/reviews.py: add local_only to the dicts the wrappers return, computed from the group with local_only_groups(call.conn, call.deps.config). Change nothing in tools/ or review/.
      4. read/documents.py: local_only on each row, the filter in _where, "confidentiality" in canonical_filters.
      5. .venv/bin/kh api openapi --which hub --out web/openapi.json; npm --prefix web ci --ignore-scripts; npm --prefix web run gen:api. Commit no lockfile change.
      6. Mocks: local_only on every row (false, true for group hr), zone "public" on the people.
      7. tests/integration/test_rest_confidentiality.py: on a local-zone app a member of both kinds sees both marks on every listed answer kind; the filter both ways over two pages; a cursor of one filter value is refused with another; marked in kh.yaml but not in the database counts as confidential; on the public app the filter local_only returns an empty page; MCP search and get_doc answers hold no local_only key.
      Stop with status=blocked if a caller of list_documents outside web/routes.py exists.
    acceptance:
      - "Named tests cover the scenarios \"Both kinds in one library\" (API), \"Filter by confidentiality\", \"Mark waits for setup\", \"Public instance shows no marks\" (empty page), \"Reader without review rights\" and \"Administrator link only for administrators\""
      - "npm --prefix web run verify exits 0; the worker runs it and pastes the result"
      - "docs-changed: none"
  - id: p5-library-marks
    title: Show the marks and the filter in the library and home page
    depends_on: [p4-classification-api]
    complexity: M
    touches:
      - web/src/reader/components/ConfidentialityBadge.tsx
      - web/src/reader/components/DocumentTable.tsx
      - web/src/reader/components/DocumentPanel.tsx
      - web/src/reader/pages/Library.tsx
      - web/src/reader/pages/Home.tsx
      - web/src/reader/components/ConfidentialityBadge.test.tsx
      - web/src/reader/pages/Library.test.tsx
      - web/src/reader/pages/Home.test.tsx
    edit:
      - web/src/reader/components/ConfidentialityBadge.tsx
      - web/src/reader/components/DocumentTable.tsx
      - web/src/reader/components/DocumentPanel.tsx
      - web/src/reader/pages/Library.tsx
      - web/src/reader/pages/Home.tsx
      - web/src/reader/components/ConfidentialityBadge.test.tsx
      - web/src/reader/pages/Library.test.tsx
      - web/src/reader/pages/Home.test.tsx
    read:
      - web/src/shared/components/AuthorityBadge.tsx
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_api_contract.py
    brief: |
      Read first: docs/architecture/design.md (section on the browser application)
      Design: section 3.5 of docs/plans/151/plan.md (badge texts, colors, filter label and options).
      1. ConfidentialityBadge.tsx: export useIsLocalZone() (the /api/v1/me query with queryKeys.me and staleTime.me) and ConfidentialityBadge({localOnly}), which renders nothing unless the zone is local.
      2. DocumentTable: a column "Confidentiality" before "Group", only in the local zone. DocumentPanel: the badge next to the authority badge.
      3. Library: a Mantine Select "Confidentiality" with the three options, only in the local zone; it sets the URL parameter confidentiality and sends it only in the local zone.
      4. Home: the badge on each listed document.
      5. Run npm --prefix web ci --ignore-scripts before npm --prefix web run verify; commit no lockfile change.
      6. Tests with server.use overriding /api/v1/me to zone "local" and, for the negative case, the default "public".
    acceptance:
      - "Named tests cover the scenarios \"Both kinds in one library\" (marks), \"Filter by confidentiality\" (the request carries the parameter) and \"Public instance shows no marks\""
      - "npm --prefix web run verify exits 0; the worker runs it and pastes the result"
      - "docs-changed: none"
  - id: p6-detail-marks
    title: Show the marks on search, document, record, dataset and review pages
    depends_on: [p5-library-marks]
    complexity: M
    touches:
      - web/src/reader/pages/Search.tsx
      - web/src/reader/pages/Document.tsx
      - web/src/reader/pages/Record.tsx
      - web/src/reader/pages/Datasets.tsx
      - web/src/reader/pages/Dataset.tsx
      - web/src/reader/pages/Reviews.tsx
      - web/src/reader/pages/Review.tsx
      - web/src/reader/pages/*.test.tsx
    edit:
      - web/src/reader/pages/Search.tsx
      - web/src/reader/pages/Document.tsx
      - web/src/reader/pages/Record.tsx
      - web/src/reader/pages/Datasets.tsx
      - web/src/reader/pages/Dataset.tsx
      - web/src/reader/pages/Reviews.tsx
      - web/src/reader/pages/Review.tsx
      - web/src/reader/pages/Search.test.tsx
      - web/src/reader/pages/Document.test.tsx
      - web/src/reader/pages/Dataset.test.tsx
      - web/src/reader/pages/Reviews.test.tsx
      - web/src/reader/pages/Review.test.tsx
      - web/src/reader/pages/Record.test.tsx
      - web/src/reader/pages/Datasets.test.tsx
    read:
      - web/src/reader/components/ConfidentialityBadge.tsx
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_api_contract.py
    brief: |
      Read first: docs/architecture/design.md (section on the browser application)
      1. Put ConfidentialityBadge next to the title or authority badge: both result lists of Search, the header of Document, Record, the Datasets table (name cell), the Dataset title, the Reviews table (title cell) and the Review header.
      2. Document.tsx Details: leave the key local_only out of the raw rows.
      3. Tests: one local-zone case per page listed in edit; create Record.test.tsx and Datasets.test.tsx after the pattern of Dataset.test.tsx.
      4. Run npm --prefix web ci --ignore-scripts before npm --prefix web run verify; commit no lockfile change.
      Stop with status=blocked if a page's data type has no local_only field.
    acceptance:
      - "Each test file in edit has a test that finds \"Confidential – local only\" in the local zone; Search, Document and Reviews also assert it is absent in the public zone"
      - "npm --prefix web run verify exits 0; the worker runs it and pastes the result"
      - "docs-changed: none"
  - id: p7-portal-zone-tests
    title: Prove the citation-only public instance and the portal keep the zones apart
    depends_on: [p4-classification-api]
    complexity: S
    touches:
      - tests/integration/test_portal_zones.py
    edit:
      - tests/integration/test_portal_zones.py
    read:
      - tests/integration/test_confidential_matrix.py
      - tests/integration/test_read_page.py
      - tests/support/oauth_app.py
    verify:
      - run: .venv/bin/python -m pytest -q tests/integration/test_portal_zones.py tests/integration/test_confidential_matrix.py
    brief: |
      Read first: docs/architecture/ai-consumption.md (sections "The read page" and "Two trust zones")
      1. Two apps over one database, built with booted_stack and seed_vault of test_confidential_matrix.py: public with web_app false, read_page true, mcp true, portal_url the local URL; local with all three on.
      2. Tests: a shared document opens on the public read page; a local-only id there answers the same 404 page as an unknown id; it opens on the local read page for a member; /api/v1/me, /library, /auth/login, /reviews and /assets/x answer 404 on public; /doc/<uuid> answers the same 307 for a shared, a local-only and an unknown id; a read-session cookie of one app is not accepted by the other; MCP search and get_doc on public return nothing of the vault; no public answer of these calls holds the local host name, while sync_document's review_url does.
      Stop with status=blocked, naming the test, if a vault canary appears in a public answer.
    acceptance:
      - "Named tests cover the scenarios \"Sign-in then document\" on the public read-only instance, \"Link from another site\", \"Old link on an instance without the application\" and \"No leak through any tool\""
      - "docs-changed: none"
  - id: p8-docs
    title: Document the portal, the switches, local_hub and the upgrade
    depends_on: [p3-upgrade, p6-detail-marks]
    complexity: M
    touches:
      - README.md
      - docs/reference/distribution.md
      - docs/reference/configuration.md
      - docs/guides/local-confidential.md
      - docs/guides/deployment.md
      - docs/guides/shared-host.md
      - docs/guides/open-webui.md
      - docs/guides/governance.md
      - docs/guides/runbook.md
      - docs/guides/runbook-identity.md
      - docs/guides/embedding.md
      - docs/guides/feeds.md
      - docs/architecture/design.md
      - docs/architecture/ai-consumption.md
    edit:
      - README.md
      - docs/reference/distribution.md
      - docs/reference/configuration.md
      - docs/guides/local-confidential.md
      - docs/guides/deployment.md
      - docs/guides/shared-host.md
      - docs/guides/open-webui.md
      - docs/guides/governance.md
      - docs/guides/runbook.md
      - docs/guides/runbook-identity.md
      - docs/guides/embedding.md
      - docs/guides/feeds.md
      - docs/architecture/design.md
      - docs/architecture/ai-consumption.md
    read:
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/bundle/khctl
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_docs_links.py tests/unit/test_shared_host_doc.py
    brief: |
      Read first: docs/README.md
      Design: sections 3.1 to 3.6 of docs/plans/151/plan.md. Describe what the code on this branch does; where it differs from the plan, the code wins and you report it.
      1. distribution.md: the keys hub.read_page, hub.mcp, local_hub.*, the refusals, the check capabilities, the upgrade with deployment.yaml.next, the complete recommended hub and local_hub block of section 3.2, and that mcp: false stops every feed of that instance (sync_document, ingest_record and upsert_rows go through /mcp, although /ingest/upload stays up).
      2. configuration.md: KH_WEB_APP, KH_READ_PAGE, KH_MCP, KH_PORTAL_URL and the start-up errors; the application is no longer turned on by the session key alone; the same note that KH_MCP=false stops feeds.
      3. local-confidential.md: the local instance is the portal; local_hub block; redirect URIs; marks and filter; turning the public application off; what stays on the public side; a Mermaid flowchart of the target: people to the portal (local instance), Claude to the public instance's MCP endpoint and read page, Open WebUI to the local MCP endpoint, both instances on one database and object store.
      4. runbook.md "Upgrade": a paragraph "Breaking configuration change" with the steps: register the redirect addresses of section 5, copy deployment.yaml to deployment.yaml.next, edit, export the new release next to the installed one, run releases/X.Y.Z/khctl upgrade X.Y.Z, khctl status; rollback restores the old file and loses later writes.
      5. The other files: replace every statement that the block is "local", that the application is on because the session key is set, or that the read page needs the application (grep each file for "local.", "web_app", "KH_SESSION_KEY_FILE", "read page").
    acceptance:
      - "grep -rnE '\\blocal\\.(enabled|bind_address|port|public_url|allowed_hosts|embedding_is_local)\\b' README.md docs/reference docs/guides docs/architecture prints nothing"
      - "docs-changed: none (no doc added, moved or deleted)"
  - id: p9-retirement
    title: Changelog, index, specs and architecture model
    depends_on: [p7-portal-zone-tests, p8-docs]
    complexity: S
    touches:
      - CHANGELOG.md
      - docs/README.md
      - openspec/**
      - sysml/**
      - docs/architecture.md
      - docs/architecture.svg
    edit:
      - CHANGELOG.md
      - docs/README.md
      - docs/architecture.md
      - docs/architecture.svg
    read:
      - docs/plans/151/deviations.md
    verify:
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/README.md
      If docs/plans/151/deviations.md does not exist, there are no deviations.
      1. CHANGELOG.md under "## [Unreleased]": Changed (BREAKING: deployment.yaml local is local_hub, upgrade with deployment.yaml.next; KH_WEB_APP must be set with a session key; KH_READ_PAGE defaults to false), Added (hub.read_page, hub.mcp, local_hub switches, KH_MCP, KH_PORTAL_URL, confidentiality marks and filter, status check capabilities).
      2. docs/README.md: in the Distribution reference row write `local_hub` instead of `local`; run tld ops docs-index check --profile .tld/toolkit.yaml until it exits 0.
      3. Reconcile openspec/changes/unified-portal/ with the deviations.
      4. git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs must exit 0, else stop with status=blocked.
      5. tld ops spec archive --profile .tld/toolkit.yaml unified-portal
      6. tld ops spec validate --profile .tld/toolkit.yaml exits 0.
      7. grep -rn "TBD" openspec/specs prints nothing.
      8. Commit.
      9. Reconcile sysml/changes/unified-portal/ with the deviations; tld ops sysml archive --profile .tld/toolkit.yaml unified-portal (a "changed since" finding: stop with status=blocked and name the file); tld ops sysml check and tld ops sysml render --check, each with --profile .tld/toolkit.yaml, exit 0; commit.
    acceptance:
      - "openspec/changes/unified-portal and sysml/changes/unified-portal do not exist"
      - "tld ops docs-index check --profile .tld/toolkit.yaml exits 0"
```
