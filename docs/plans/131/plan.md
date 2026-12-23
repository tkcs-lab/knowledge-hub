# Plan #131: panel dataset creation and guidance, external Docker networks

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** In the admin panel, an administrator creates a dataset by filling the form, pressing Create dataset and confirming; the form states its rules, counts the description and offers the active groups as audiences. On a shared host, an operator lists pre-created internal Docker networks under `hub.networks` in `deployment.yaml` and runs `khctl up`; the hub is reachable there under the chosen alias after every restart and upgrade.

**Scope:** Panel operations without a real preview lose the Preview button and ask for confirmation instead; this includes Retry, Reclaim and Queue embeddings, which asked nothing before. Stop history works again. Only the hub service can join an external network. Without `hub.networks` the rendered configuration is unchanged. No new dry run, no new daemon, no change to authorization or audit.

**Security:** External networks must be internal. Other containers there reach every listening hub endpoint, not only metrics; tokens, hub keys and OAuth remain the control. The hub uses private names for its database, object store, embedder and converter when attached, so a neighbour cannot take them by accident.

**Review focus:** the raised size cap of `khctl`, 560 to 640 lines (section 3.3); the internal-only rule for external networks (section 3.3); private service names against name shadowing (section 3.3); the server telling the form which operations can be previewed (section 3.1); upgrade and rollback order (section 3.3).

## 1. Goal

An administrator can create and manage datasets from the panel with guidance up front, and an operator can give the hub a declared, upgrade-proof connection to another stack. Tracking issue: https://github.com/tkcs-lab/knowledge-hub/issues/131 (covers #126, #127, #129).

## 2. Current state

- `web/src/admin/components/OpForm.tsx` (line 81) enables Apply only after a successful preview unless the caller passes `previewless`.
- `src/knowledge_hub/panel/ops.py` `validate()` (lines 587-588) refuses `dry_run` unless the operation is a `kh.yaml` edit or has `native_dry_run` (only `documents.reprocess`). No `dataset.*` form passes `previewless`, so none can be applied.
- `web/src/admin/pages/Datasets.tsx` (line 60) "Stop history" sends no `confirm`; `src/knowledge_hub/datasets/cli.py:194` refuses `--no-history` without `--yes`.
- The mock `web/src/shared/mocks/admin/operations.ts` accepts any dry run, so the web tests did not see the fault.
- Name rules: `datasets/model.py:12` `DATASET_RE` and `:78` `check_dataset_name` (no `__`, no trailing `_`); `panel/ops.py` `_dataset` checks only the regex. Title 1 to 200 characters; description at most 200 in the panel (`MAX_DESCRIPTION`).
- `distribution/bundle/khctl` `compose()` (line 41) passes one `-f`; the file has 559 lines and `tests/unit/test_khctl_upgrade.py` `test_khctl_stays_short` caps it at 560. `distribution/config.py` forbids unknown keys. `distribution/render.py` gives the hub the names `postgres`, `garage`, `ollama`, `kh-convert`. `generated/` is replaced as a whole on each render.
- `CHANGELOG.md` has exactly 400 lines and `tests/unit/test_docs_links.py` fails above 400.
- Checked on 2026-12-22 with `docker compose config`: a second `-f` file with a mapping under `services.<name>.networks` adds to the base list and keeps the other networks.
- Checked on 2026-12-22 on Docker 29.10.1 with Compose 5.8.1, a hub-like service on an internal and a normal network plus an external internal network that holds a decoy with the alias `postgres`:
  - the service resolved `postgres` to the decoy, not to its own database; the unique alias `kh-private-postgres` resolved to its own;
  - its default route stayed on the normal network, also after `down` and `up`;
  - the external alias answered again after `--force-recreate`; `down` kept the external network;
  - with a listed network missing, `up` failed with `declared as external, but could not be found`, while `run` of another service and `down` worked.

## 3. Design

### 3.1 Preview capability (#126)

- `Op` gets a property `previewable` = `is_config_op or native_dry_run`; `validate()` uses it. `ops.py` gets `PREVIEWABLE_OPS = sorted(name for name, op in OPS.items() if op.previewable)`.
- `GET /api/me` (model `AdminMe`) gets `previewable_ops: list[str]`.
- `OpForm` reads it with the query key `queryKeys.admin.me`. A previewable operation keeps Preview then Apply. Any other operation has no Preview button and, on submit, `window.confirm`. The `previewless` prop is removed. While the answer is loading, both buttons are disabled. If it fails, both stay disabled and the form shows a red `Alert`: `Could not read the panel's capabilities: <error>`.
- Default confirm text, when the caller passes no `confirmText`: first line `<submitLabel>? This applies at once; there is no preview.`, then one line `<key>: <value>` per argument, lists joined with `, `.
- "Stop history" sends `{history: false, confirm: true}` with `confirmText` `Stop keeping history of <dataset>? The stored history is deleted and cannot be restored.`
- Rejected: a list of operation names in TypeScript (a second copy that drifts); a new dry run for dataset commands (the issue forbids a faked one, and a real one is new behaviour).

### 3.2 Dataset form guidance (#127)

- `datasets/model.py`: `DATASET_NAME_PATTERN = r"^[a-z](?:_?[a-z0-9])*$"`, `DATASET_NAME_MAX = 40`; `check_dataset_name` uses both. `DATASET_RE` stays.
- `GET /api/datasets` (model `DatasetAdminList`) gets `audience_options: list[str]` (groups of `kh.yaml` for which `config.is_active` is true, in file order; `[]` when `kh.yaml` cannot be loaded, so the list itself still answers) and `rules` (model `DatasetRules`): `name_pattern`, `name_max` 40, `title_max` 200, `description_max` 200, `column_pattern` (`COLUMN_RE.pattern`), `column_max` 63.
- Panel messages: `dataset name is not valid: use lower case letters, digits and single underscores, start with a letter, do not end with an underscore, at most 40 characters`; `title must be 1 to 200 characters without control characters`. The description message stays.
- Form: hint under Dataset name `Lower case letters, digits and single underscores; starts with a letter; no underscore at the end; at most 40 characters. It cannot be changed later.`; description counter `<n>/200`; audiences a `MultiSelect` with hint `Active groups from kh.yaml. Their members can read the dataset's rows.`; column name hint `Lower case letters, digits and underscores; starts with a letter; at most 63 characters.`
- Field errors use the input's `error` prop: name `Use the characters and length described above.`, title `Enter 1 to 200 characters.`, description `At most 200 characters.` An error shows only when the field is not empty; the submit button is disabled while any field has one, and while a required group list is empty. No `maxLength` attribute, so nothing is cut silently. Length is counted in code points (`[...value].length`).
- Forms covered: Create a dataset, dataset Settings (empty still means keep) and the column name of Add column. Group, label and people forms stay as they are.

### 3.3 External networks (#129)

- `deployment.yaml`: `hub.networks`, a list of at most 8 of `{name, aliases}`; default `[]`.
- `name` matches `^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$`; refused: `bridge`, `host`, `none`, `default`, a name starting `knowledge-hub_`, a repeated name.
- `aliases`: 1 to 8, each matching `^[a-z0-9][a-z0-9-]{0,62}$`; refused: `localhost`, `postgres`, `garage`, `ollama`, `kh-convert`, `knowledge-hub-panel`, `kh-private-postgres`, `kh-private-garage`, `kh-private-ollama`, `kh-private-convert`.
- Error texts: `hub.networks[<i>].name <name> is reserved`; `hub.networks[<i>].aliases: <alias> is reserved`; `hub.networks: <name> is listed twice`.
- `render()` returns two more files only when the list is not empty: `compose.networks.yaml` (header, then `services.knowledge-hub.networks.ext<i>.aliases` and `networks.ext<i>: {name, external: true}`) and `networks.txt` (one network name per line).
- With a non-empty list the hub's env only uses the private names: `KH_DB_HOST=kh-private-postgres`, `KH_S3_ENDPOINT=http://kh-private-garage:3900`, managed `KH_OLLAMA_URL=http://kh-private-ollama:11434`, `KH_CONVERTER_URL=http://kh-private-convert:8090`. `compose.yaml` declares these aliases on the private networks. Reason: the hub resolves names on all its networks, so another stack's `postgres` can answer for ours (seen in the check of section 2). A hostile neighbour can still claim a private name; docs say the network's members are trusted not to.
- No alias is added to `KH_ALLOWED_HOSTS`. `/metrics` checks only its token. `knowledge-hub:8080` is already allowed and Compose also publishes the service name on the external network; docs say hub keys and OAuth are the control for `/mcp`.
- The network must be internal (`docker network create --internal <name>`). Reason: it then adds no route out and cannot become the hub's default gateway. Rejected: allowing any network (changes egress), `gw_priority` (needs a newer Docker than khctl supports), arbitrary Compose overrides, a proxy sidecar.
- `khctl`: `compose()` adds `-f "$H/generated/compose.networks.yaml"` when the file exists. `preflight_networks <generated dir>` reads `networks.txt` and for each name runs `docker network inspect --format '{{.Name}}|{{.Internal}}|{{index .Labels "com.docker.compose.project"}}' <name>`. Failures exit 2:
  - `khctl: external network <name> does not exist; create it with: docker network create --internal <name>`
  - `khctl: external network <name> is not internal; hub.networks needs a network created with --internal`
  - `khctl: network <name> belongs to the knowledge-hub project; use a network you own`
- Preflight runs before anything stops or switches: `up` (render to `generated.check`, preflight, then render and `up`), `setup` (after render), `restart` (render to `generated.check` and preflight, then `down` with the old `generated/`, then `up`), `backup` and `restore` (before writers stop), `upgrade` (on `generated.check`, before the release is moved), `rollback` (on `generated.check`, of the current file or, when the previous release refuses it, of the restored pre-upgrade file, before `current` moves; a refused preflight puts the current `deployment.yaml` back). `down`, `reset`, `logs`, `status` skip it.
- `khctl` grows past 560 lines: the cap in `test_khctl_stays_short` is raised to 640, and no further.
- Upgrade first, then add `hub.networks`: the old release rejects the key. Rolling back to a release without it restores the pre-upgrade `deployment.yaml`; when `generated/networks.txt` existed and the render of the restored file has none, khctl prints `khctl: release <version> has no hub.networks; the hub is no longer attached to external networks`.

### 3.4 Specs and architecture

Spec change `panel-datasets-and-hub-networks` (section 3.5). No architecture change: no component, port or dependency is added.

### 3.5 Spec deltas

`proposal.md`: Why (the panel cannot create datasets; shared hosts need a lasting network attachment), What Changes (sections 3.1 to 3.3 in plain words), Capabilities (`admin-panel-and-ops`, `distribution`), Impact (admin API gains fields; `deployment.yaml` gains `hub.networks`).

`specs/admin-panel-and-ops/spec.md`:

```markdown
## ADDED Requirements

### Requirement: Preview only where it exists
The admin application SHALL offer a preview only for operations the panel reports as previewable, and SHALL ask for confirmation before it applies any other operation.

#### Scenario: Creating a dataset
- **WHEN** an administrator submits a valid new dataset and confirms
- **THEN** the dataset is created, and nothing is created when the confirmation is declined

#### Scenario: Stopping history
- **WHEN** an administrator stops the history of a dataset and confirms the loss
- **THEN** the history is dropped

### Requirement: Dataset forms state the rules
The dataset forms SHALL show the rules the panel reports, flag input that breaks them before it is sent, keep the entered values after a refusal and offer only active groups as audiences.

#### Scenario: Description too long
- **WHEN** a description has 201 characters
- **THEN** the form says so and does not submit, and 200 characters are accepted

#### Scenario: Invalid dataset name
- **WHEN** a name has a hyphen, two underscores in a row or a trailing underscore
- **THEN** the form says so and the panel refuses it with the rule
```

`specs/distribution/spec.md`:

```markdown
## ADDED Requirements

### Requirement: External networks for the hub
The deployment configuration SHALL allow the hub service, and no other service, to join operator-owned internal Docker networks under stable aliases, and the product SHALL never create or delete those networks.

#### Scenario: Attachment survives recreation
- **WHEN** the hub container is recreated
- **THEN** it is reachable again under the alias with no manual step

#### Scenario: Unusable network
- **WHEN** a listed network is missing or not internal
- **THEN** the command fails with a message that names it, before any service stops

#### Scenario: No networks listed
- **WHEN** no external network is listed
- **THEN** the rendered configuration is as before

#### Scenario: Metrics stay protected
- **WHEN** a neighbour on the network reads the metrics without the token
- **THEN** the answer is 401

#### Scenario: Neighbour with the same service name
- **WHEN** a container on the external network carries the name of one of the hub's own services
- **THEN** the hub still uses its own service
```

## 5. Manual steps

### Before implementation

None.

### After implementation

**ma1: check the panel in the built release (10 minutes).**
1. In a checkout of the feature branch run `docker build -t knowledge-hub:check .`, then install it as "Bootstrap" and "First setup" of the [deployment guide](https://github.com/tkcs-lab/knowledge-hub/blob/claude/blissful-albattani-dponv2/docs/guides/deployment.md) say, on a test host, with `KHCTL_IMAGE=knowledge-hub:check` set for every `khctl` call and `panel.enabled: true`. `khctl setup` ends with the status, all lines ok.
2. Sign in to the admin application, open Datasets. You see the name rule, the description counter and a group picker.
3. Type `tkcs-engineering` as name: the field shows an error and Create dataset is disabled.
4. Enter `tkcs_engineering`, a title, audience `all`, press Create dataset, press Cancel in the dialog: no dataset appears.
5. Press Create dataset again and confirm: the output says `created tkcs_engineering`.
6. Report pass or fail.

**ma2: move your monitoring attachment (10 minutes).**
1. Upgrade first, without `hub.networks`.
2. `docker network inspect <your network> --format '{{.Internal}}'` must print `true`; if not, create a new one with `--internal` and move the collector to it.
3. Add the network and the alias `kh-metrics` (keys: [distribution reference](https://github.com/tkcs-lab/knowledge-hub/blob/claude/blissful-albattani-dponv2/docs/reference/distribution.md)) under `hub.networks` in `deployment.yaml`, run `sudo khctl up`.
4. Remove your `attach-monitoring` script, run `sudo khctl restart`.
5. Prometheus shows `up=1` for the hub. Report pass or fail.

## 6. Risks and open questions

- The converter or Garage could refuse requests under a new host name. No such check was found; p3 stops if there is one, and the CI job `distribution` (p4) runs the real stack.
- Routing and name lookup were checked on one Docker version only; the CI job `distribution` repeats them on its own.
- An external embedding host given by name in `embedding.url` can be shadowed in the same way; the docs advise an IP address there.
- The npm, grep, shell-syntax and `tld` acceptance items cannot be verify entries: the profile allows only ruff and pytest there.
- A backup fails while a listed network is missing; the message says how to create it.
- Peers on a shared network can reach every hub endpoint that listens.

## Implementation manifest

```yaml
plan_slug: panel-datasets-and-hub-networks
manifest_version: 2
feature_branch: claude/blissful-albattani-dponv2
tracking_issue: 131
closes: [126, 127, 129]
spec_change: panel-datasets-and-hub-networks
max_parallel: 2
manual_before: []
manual_after:
  - id: ma1-packaged-panel
    title: Create a dataset in the built release panel
    why: CI cannot sign in to the packaged panel
  - id: ma2-monitoring-network
    title: Replace the manual network attach on the evaluation host
    why: Only the real shared host proves the collector scrape survives an upgrade
verify_after_merge:
  - .venv/bin/python -m pytest -q -m unit
final_checks:
  - tld plan deviations check --file docs/plans/131/deviations.md --plan docs/plans/131/plan.md --all exits 0
  - CHANGELOG.md has entries under "## [Unreleased]", no new version heading, at most 400 lines
  - tld ops docs-index check --profile .tld/toolkit.yaml exits 0
  - tld ops spec validate --profile .tld/toolkit.yaml exits 0 and openspec/changes/panel-datasets-and-hub-networks does not exist
  - npm --prefix web run verify exits 0
phases:
  - id: p1-preview-capability
    title: Offer preview only where the panel has one
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/panel/ops.py
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/api/admin_models.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - web/src/admin/components/OpForm.tsx
      - web/src/admin/components/OpForm.test.tsx
      - web/src/admin/pages/Datasets.tsx
      - web/src/admin/pages/Datasets.test.tsx
      - web/src/admin/pages/Pipeline.tsx
      - web/src/admin/pages/Pipeline.test.tsx
      - web/src/admin/pages/Keys.tsx
      - web/src/admin/pages/Keys.test.tsx
      - web/src/admin/pages/People.test.tsx
      - web/src/shared/mocks/admin/session.ts
      - web/src/shared/mocks/admin/operations.ts
      - web/src/shared/mocks/admin/previewableOps.json
      - web/e2e/admin.spec.ts
      - tests/unit/test_panel_ops.py
      - tests/unit/test_panel_read_api.py
      - tests/integration/test_panel_datasets.py
    edit:
      - src/knowledge_hub/panel/ops.py
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/api/admin_models.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - web/src/admin/components/OpForm.tsx
      - web/src/admin/components/OpForm.test.tsx
      - web/src/admin/pages/Datasets.tsx
      - web/src/admin/pages/Datasets.test.tsx
      - web/src/admin/pages/Pipeline.tsx
      - web/src/admin/pages/Pipeline.test.tsx
      - web/src/admin/pages/Keys.tsx
      - web/src/admin/pages/Keys.test.tsx
      - web/src/admin/pages/People.test.tsx
      - web/src/shared/mocks/admin/session.ts
      - web/src/shared/mocks/admin/operations.ts
      - web/src/shared/mocks/admin/previewableOps.json
      - web/e2e/admin.spec.ts
      - tests/unit/test_panel_ops.py
      - tests/unit/test_panel_read_api.py
      - tests/integration/test_panel_datasets.py
    read:
      - src/knowledge_hub/panel/runner.py
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_panel_ops.py tests/unit/test_panel_read_api.py tests/unit/test_admin_api_contract.py tests/unit/test_api_contract.py tests/integration/test_panel_datasets.py
    brief: |
      Read first: docs/architecture/design.md (section "Admin panel")
      Design: section 3.1.
      1. ops.py: add Op.previewable and PREVIEWABLE_OPS; validate() uses spec.previewable.
      2. admin_models.py: AdminMe.previewable_ops; api_read.py me(): return PREVIEWABLE_OPS.
      3. Regenerate: `.venv/bin/kh api openapi --which admin --out web/openapi-admin.json`, then `npm --prefix web ci` and `npm --prefix web run gen:api`.
      4. Create previewableOps.json (a JSON array equal to PREVIEWABLE_OPS); session.ts adminMe.previewable_ops imports it; operations.ts answers 400 {"error":"bad_args","detail":"dry_run is not available for this operation"} for a dry run of any other op.
      5. OpForm.tsx: derive preview from the me query, with the failure Alert of section 3.1; remove the previewless prop and its uses in Pipeline.tsx and Keys.tsx; add the default confirm text.
      6. Datasets.tsx: Stop history sends confirm true with the confirmText of section 3.1.
      7. Tests: test_panel_ops.py asserts the JSON file equals PREVIEWABLE_OPS; OpForm.test.tsx covers both kinds and a declined confirm; Datasets.test.tsx creates a dataset (declined: no POST; accepted: one POST with dry_run false) and Stop history sends confirm true; fix Pipeline and Keys tests by mocking window.confirm. Every test that clicks Preview or submits first waits for the button to be enabled (People.test.tsx "applies member.add only after a preview", OpForm.test.tsx). Replace Datasets.test.tsx "previews set_choices" (no preview now) with a confirm test; OpForm.test.tsx "disables Apply again" switches from item.move to member.add; test_panel_read_api.py test_me expects previewable_ops.
      8. test_panel_datasets.py: POST /api/ops dataset.create through the panel app with the real Runner creates the dataset and writes the audit event; a duplicate name, an archived audience and a request without an admin session create nothing.
      9. e2e admin.spec.ts: a journey that creates a dataset and accepts the dialog.
      Stop with status=blocked if the panel app cannot run the real Runner against the test database.
    acceptance:
      - "npm --prefix web run verify exits 0; npm --prefix web run e2e exits 0"
      - "grep -rn previewless web/src prints nothing"
      - "Scenarios \"Creating a dataset\" and \"Stopping history\" are covered by named tests"
  - id: p2-dataset-guidance
    title: State the dataset rules in the forms
    depends_on: [p1-preview-capability]
    complexity: M
    touches:
      - src/knowledge_hub/datasets/model.py
      - src/knowledge_hub/panel/ops.py
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/api/admin_models.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - web/src/admin/components/OpForm.tsx
      - web/src/admin/components/OpForm.test.tsx
      - web/src/admin/pages/Datasets.tsx
      - web/src/admin/pages/Datasets.test.tsx
      - web/src/shared/mocks/admin/directory.ts
      - web/e2e/admin.spec.ts
      - tests/unit/test_dataset_model.py
      - tests/unit/test_panel_ops.py
      - tests/unit/test_panel_read_api.py
    edit:
      - src/knowledge_hub/datasets/model.py
      - src/knowledge_hub/panel/ops.py
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/api/admin_models.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - web/src/admin/components/OpForm.tsx
      - web/src/admin/components/OpForm.test.tsx
      - web/src/admin/pages/Datasets.tsx
      - web/src/admin/pages/Datasets.test.tsx
      - web/src/shared/mocks/admin/directory.ts
      - web/e2e/admin.spec.ts
      - tests/unit/test_dataset_model.py
      - tests/unit/test_panel_ops.py
      - tests/unit/test_panel_read_api.py
    read: []
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_dataset_model.py tests/unit/test_panel_ops.py tests/unit/test_panel_read_api.py tests/unit/test_admin_api_contract.py
    brief: |
      Read first: docs/guides/runbook.md (section "Datasets")
      Design: section 3.2, with its exact strings.
      1. model.py: DATASET_NAME_PATTERN, DATASET_NAME_MAX, used by check_dataset_name.
      2. ops.py: the dataset rule calls check_dataset_name and raises the new message; the title rule raises the new message.
      3. admin_models.py: DatasetRules and the two new DatasetAdminList fields; api_read.py datasets(): load the config with _load and fill them, audience_options [] when it cannot be loaded (no 503). Add both fields to the fixture in mocks/admin/directory.ts and to the empty-state answer in Datasets.test.tsx.
      4. Regenerate openapi-admin.json and admin-schema.d.ts as in p1.
      5. OpForm.tsx: OpField gets hint, pattern, maxLength, counter, errorText and options (MultiSelect, value sent as a list).
      6. Datasets.tsx: use rules and audience_options in Create, Settings and the column name of Add column.
      7. Tests: names a, a_b, a1, a-b, a__b, a_, 1a, 40 and 41 characters; descriptions of 199, 200, 201; an emoji counts as one; values stay after a server refusal; only active groups are offered; the field error is linked to the input (aria-invalid).
    acceptance:
      - "npm --prefix web run verify exits 0; npm --prefix web run e2e exits 0"
      - "Scenarios \"Description too long\" and \"Invalid dataset name\" are covered by named tests"
  - id: p3-network-config
    title: Declare and render the hub's external networks
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_bundle.py
    edit:
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_bundle.py
    read:
      - src/kh_convert/server.py
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_distribution_config.py tests/unit/test_distribution_render.py tests/unit/test_distribution_bundle.py tests/unit/test_distribution_cli.py tests/unit/test_distribution_fixtures.py tests/unit/test_shared_host_doc.py
    brief: |
      Read first: docs/reference/distribution.md, docs/guides/deployment.md (section "Networks and published ports")
      Design: section 3.3, with its exact names and error texts.
      1. config.py: HubNetwork model and HubConfig.networks with the rules.
      2. compose.yaml: add the four kh-private-* aliases (postgres on db, garage on s3, ollama on kh, kh-convert on convert).
      3. render.py: the two new files and the private names in hub.env, only when hub.networks is not empty.
      4. deployment.example.yaml: a commented hub.networks example.
      5. Tests: each refusal; empty list renders the same file set and hub.env as before; with a list only knowledge-hub is in compose.networks.yaml.
      Stop with status=blocked if the converter or the object store client checks the host name it is called by.
    acceptance:
      - "Scenario \"No networks listed\" is covered by a named test"
      - "tests show compose.networks.yaml names no service other than knowledge-hub"
  - id: p4-khctl-networks
    title: khctl uses and checks the external networks
    depends_on: [p3-network-config]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/bundle/khctl
      - tests/support/fake_docker.sh
      - tests/unit/test_khctl.py
      - tests/unit/test_khctl_upgrade.py
      - scripts/ci_distribution.sh
    edit:
      - src/knowledge_hub/distribution/bundle/khctl
      - tests/support/fake_docker.sh
      - tests/unit/test_khctl.py
      - tests/unit/test_khctl_upgrade.py
      - scripts/ci_distribution.sh
    read:
      - tests/fixtures/distribution/deployment.ci.yaml
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_khctl.py tests/unit/test_khctl_upgrade.py
    brief: |
      Read first: docs/guides/deployment.md (sections "Upgrade" and "Networks and published ports")
      Design: section 3.3, with its exact messages and the list of commands.
      1. khctl: compose() adds the second -f when the file exists; add preflight_networks and call it where section 3.3 says; order up, restart and rollback exactly as section 3.3 says, with its rollback message.
         Raise the cap in test_khctl_stays_short from 560 to 640.
      2. fake_docker.sh: a `network inspect` case (FAKE_NETWORKS) and, with FAKE_HUB_NETWORKS, a render that writes compose.networks.yaml and networks.txt.
      3. Tests: per command, a missing and a non-internal network fail before any `stop` or `down` call and before `current` moves; down and reset never call `network rm`; without networks the compose argv is unchanged; after upgrade and after rollback between two releases that know hub.networks, compose calls carry both -f files; rollback to a release that refuses the key prints the message.
      4. ci_distribution.sh: dcompose() adds `-f "$H/generated/compose.networks.yaml"` when that file exists. After the restore check:
         a. `docker network create --internal kh-ci-mon`.
         b. With sudo "$PY" and yaml, set hub.metrics true and hub.networks [{name: kh-ci-mon, aliases: [kh-metrics]}] in $H/deployment.yaml; run khctl up.
         c. Start a decoy: the image $KHCTL_IMAGE, entrypoint sleep, on kh-ci-mon with network alias postgres.
         d. From a container of $KHCTL_IMAGE on kh-ci-mon (entrypoint python, --user 0, $H/secrets/kh_metrics_token mounted read only) GET http://kh-metrics:8080/metrics with the bearer token read from the file (expect 200) and without (expect 401). The token is never printed.
         e. khctl restart, repeat d; then /readyz of the hub (from inside its container) answers 200, and the gateway of its default route (/proc/net/route, hexadecimal, low byte first) equals the gateway `docker network inspect knowledge-hub_egress` prints.
         f. Add a second network kh-ci-missing, run khctl restart, expect exit 2 with that name in the message and the hub container still running; remove the entry.
         g. khctl reset --yes; `docker network inspect kh-ci-mon` succeeds. Remove the decoy and the network.
      Stop with status=blocked if khctl cannot stay within 640 lines.
    acceptance:
      - "Scenarios \"Attachment survives recreation\", \"Unusable network\", \"Metrics stay protected\" and \"Neighbour with the same service name\" are covered by a khctl test or the CI script"
      - "sh -n src/knowledge_hub/distribution/bundle/khctl and bash -n scripts/ci_distribution.sh exit 0"
  - id: p5-docs-and-retirement
    title: Documents, changelog and specs
    depends_on: [p2-dataset-guidance, p4-khctl-networks]
    complexity: S
    touches:
      - docs/guides/deployment.md
      - docs/guides/shared-host.md
      - docs/guides/runbook.md
      - docs/reference/distribution.md
      - docs/architecture/design.md
      - docs/README.md
      - docs/archive/changelog-0.1-to-0.3.md
      - CHANGELOG.md
      - openspec/**
    edit:
      - docs/guides/deployment.md
      - docs/guides/shared-host.md
      - docs/guides/runbook.md
      - docs/reference/distribution.md
      - docs/architecture/design.md
      - docs/README.md
      - docs/archive/changelog-0.1-to-0.3.md
      - CHANGELOG.md
      - openspec/specs/admin-panel-and-ops/spec.md
      - openspec/specs/distribution/spec.md
    read: []
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_docs_links.py tests/unit/test_shared_host_doc.py
    brief: |
      Read first: docs/guides/shared-host.md, docs/guides/deployment.md, docs/reference/distribution.md
      1. distribution.md: hub.networks keys and rules. deployment.md: the networks section (create --internal, trust of network members, name shadowing and an IP address in embedding.url, endpoints reachable, allowed_hosts for MCP consumers, separate networks for monitoring and ingestion, upgrade first, rollback). shared-host.md: line about the single -f, and migration from `docker network connect`.
      2. runbook.md Datasets and design.md Admin panel: preview only where it exists, confirmation otherwise.
      3. CHANGELOG.md: move the sections 0.3.1 and older verbatim to docs/archive/changelog-0.1-to-0.3.md, end the changelog with a link to it, add under "## [Unreleased]" an Added entry (hub.networks, form guidance) and a Fixed entry (dataset operations in the panel).
      4. Specs, in this order: (a) reconcile openspec/changes/panel-datasets-and-hub-networks with the deviations file; (b) `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs` must exit 0, otherwise stop with status=blocked; (c) `tld ops spec archive --profile .tld/toolkit.yaml panel-datasets-and-hub-networks`; (d) `tld ops spec validate --profile .tld/toolkit.yaml` exits 0; (e) `grep -rn "TBD" openspec/specs` prints nothing; (f) commit.
      5. docs/README.md: update the rows of the deployment guide, shared host and distribution reference to mention external networks. The archive file gets no row (archive directories are not indexed).
      6. Run `tld ops docs-index check --profile .tld/toolkit.yaml` until it exits 0.
    acceptance:
      - "tld ops docs-index check and tld ops spec validate exit 0"
      - "CHANGELOG.md has at most 400 lines"
```
