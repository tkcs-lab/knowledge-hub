# knowledge-hub

The trusted core of the company knowledge layer: one MCP interface over knowledge of different authority. Every result carries its authority category and is filtered by the caller's groups inside Postgres (row-level security), not in Python. Agents reach it with OAuth (Claude connectors) or a hub key (n8n), and its tools are `search`, `get_doc`, `ingest_record`, `sync_document` and so on. It also owns structured datasets: typed tables that a workflow keeps in step with a source system (see the [feed guide](docs/guides/feeds.md)), that people find through `search` and that dashboards read with `query`.

It ships as one self-contained product: the release image carries the hub and a compose bundle with PostgreSQL 16 and pgvector, Garage (the S3 store) and Ollama (or the address of your own Ollama), installed with `khctl setup` (see the [deployment guide](docs/guides/deployment.md)); you bring an OIDC provider, a reverse proxy and n8n. There is no Git server and no Git code: n8n is the only way knowledge enters.

## Authority categories

Trust is an attribute of an item, not of its format or its storage. `kh.yaml` defines the categories; these are the defaults:

| Category | Rank | Weight | Typical content |
|---|---|---|---|
| `authoritative` | 3 | 1.0 | documents an approver has read and approved; normative |
| `reference` | 2 | 0.7 | documents from a trusted source, published without review |
| `unverified` | 1 | 0.4 | raw records that n8n puts in with `ingest_record` |

An administrator writes **ingestion policies** in `kh.yaml` (which group, which sources, up to which authority, publish at once or wait for approval) and binds every hub key to one policy with `kh key set-policy`. Nothing reaches the top category without an approver: a document that waits for approval is reviewed in the hub's web application, at `/reviews`, where an approver reads the text and metadata diff and approves, rejects or asks for changes. Approval binds to one exact revision. A key without a policy cannot write. See the [governance guide](docs/guides/governance.md).

## The browser application

People who do not use Claude read the same knowledge in a browser in the portal, which in the recommended set-up is the local instance (`local_hub`; with no local instance, the hub's public address): Home, Library (with facets from the `ui` section of `kh.yaml`), Search, documents with a preview of the original, the stored text (as Markdown source or formatted), history and processing details, datasets, and Reviews for approvers. It signs in with the same company account (`/auth/callback`), reads through a REST API under `/api/v1/` as the signed-in person, so row-level security applies, and carries the name, colours and logo of your organisation (`ui.branding`). It is on when `KH_WEB_APP` is true, OAuth is configured and the session key `KH_SESSION_KEY_FILE` is set (`hub.web_app: true` in the product); the key alone turns nothing on, and a key without `KH_WEB_APP` stops start-up. Administrators use the admin application the panel serves on its own host name. See the [deployment guide](docs/guides/deployment.md), the [governance guide](docs/guides/governance.md) and [design](docs/architecture/design.md).

## Groups

A group is a name such as `all` or `mgmt`. Each group has a list of members and approvers (static or from the directory). A person reads the groups that `kh.yaml` lists for their verified email plus those of the directory (Google or Keycloak groups), so a joiner or leaver is one change in one place. Every document and record belongs to one group, and a hub key holds one group. Documents and records may also carry labels, defined in `kh.yaml`. A group marked `local_only: true` is served only by a second hub instance on a private address, to registered clients: see [local confidential knowledge](docs/guides/local-confidential.md).

## Tools

| Tool | Use |
|---|---|
| `search` | Hybrid search over documents, records and dataset rows; `min_authority` sets the lowest category searched (empty means all), `authority` lists categories, filtered by labels and group. Every hit carries its `authority` and the citation fields `citation`, `hub_url`, `revision`, `authority_rank`, `lifecycle`, `published_at` and `updated_at`. Superseded documents and outdated records are hidden unless `include_outdated=true`. |
| `get_doc` | One document (`doc:<uuid>`), record (`rec:<uuid>`) or dataset row (`row:<dataset>:<uuid>`), with its authority, revision and source, the same citation fields, and `section` (a hit's `heading_path` or `page:<n>`) to read one part of a document. |
| `list_stale` | Published documents past their `review_by` date. |
| `list_labels` | The labels of `kh.yaml`. |
| `list_groups` | The groups with their approvers (login and email) and the directory groups the approvers come from. Any signed-in caller, also one in no group. |
| `list_authority` | The authority categories with rank, weight and description. |
| `usage` | Which records people find and open most, and which queries no authoritative document answers; for the promotion agent. |
| `ingest_record` | Store a raw record readable by one group under the key's record policy, with an optional `authority`; hub keys only. The answer lists up to three `similar` items of that group. |
| `sync_document` | Create a document or add a revision from a source (`source`, `source_ref`, `title`, `body`, optional `authority`, `labels`, `supersedes`, `derived_from`, and `upload` for a PDF, Office, HTML or image original sent to `POST /ingest/upload` first); published or pending under the key's document policy; hub keys only. The answer carries `review_url` for a pending revision. |
| `withdraw_documents` | Withdraw the documents of a source that the source no longer has (hub keys only, at most 500). |
| `list_source_documents` | The key's own documents of a source with their `source_ref` and hash, so a workflow can find what the source lost (hub keys only). |
| `mark_record_outdated` | Mark a raw record outdated (hidden from search) or current again. |
| `delete_records` | Hide the records of a source that the source no longer has, by source_ref or prefix (hub keys only); they are deleted after KH_RECORD_PURGE_DAYS. |
| `list_datasets` | The datasets you may see with their columns, the watermark and the last syncs. |
| `query` | Read a dataset for a table or chart: select, filter, group, metrics, time bucket, `as_of` for history, or a saved query. |
| `save_query` | Save a query under a name for one group you hold. |
| `upsert_rows` | Insert or update up to 500 dataset rows (hub keys only); see the [feed guide](docs/guides/feeds.md). |
| `delete_rows` | Mark dataset rows outdated by key (hub keys only). |
| `finish_sync` | End a full sync: rows not sent since it started are marked outdated (hub keys only). |

## Quick start

```bash
bash scripts/ensure_test_pg.sh        # PostgreSQL 16 with pgvector for the tests
python3 -m venv .venv && .venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m ruff check .
.venv/bin/python -m pytest -q
```

## CI

The `ci` workflow (`.github/workflows/ci.yml`) runs on every pull request and every push to `main`: `lint` (ruff), `test (3.12)` and `test (3.13)` (the whole pytest suite against a throwaway PostgreSQL 16 with pgvector) and `image` (builds the Dockerfile on arm64 and runs `kh --help` in it). The commands are the ones in Quick start. A release dry run requires these four checks green on its commit by name (`.github/workflows/release.yml`), so a job renamed in `ci.yml` must be renamed there and in the `main` ruleset too.

## The `kh` commands

| Command | Use |
|---|---|
| `kh serve` | Run the HTTP app (the web application and its REST API when `KH_WEB_APP` is on, the read page `/read/<id>` behind citation links when `KH_READ_PAGE` is on, `/mcp` and the OAuth paths unless `KH_MCP` is off, `/healthz`, `/readyz` (internal) and `/metrics` when `KH_METRICS_TOKEN_FILE` is set) and the job worker. |
| `kh panel serve` | Run the admin panel and its admin application (sign-in with `admins` in `kh.yaml`; labels, groups, people, datasets, pipeline and health, plus the Processing, Hub keys, Audit and Usage views). |
| `kh migrate` | Apply the pending SQL migrations as `kh_migrator`. |
| `kh setup plan` / `kh setup apply` | Check or build the environment from `kh.yaml`: Postgres roles and tables, labels, the authority categories, policies and approvers, the Ollama model, S3. |
| `kh label`, `kh group`, `kh person` | Manage `kh.yaml` and apply the change. |
| `kh key` | Create, list, revoke hub keys for workflows and bind them to a policy (`create --policy`, `list`, `revoke`, `set-policy`). |
| `kh authority set ID CATEGORY --by EMAIL` | Change the authority of one document or record; administrators only. |
| `kh audit list` | Print the append-only audit log as JSON lines (`--since`, `--action`, `--target`, `--limit`). |
| `kh directory` | Sync the directory snapshot and inspect it (`sync`, `plan`, `people`, `show`). |
| `kh dataset` | Define datasets and columns, import a CSV file, and manage read-only BI logins (`create`, `add-column`, `set`, `import`, `bi-role`, `list`, `show` and more); administrators only. |
| `kh move` | Move a record or document between groups; administrators only (--by must be in admins in kh.yaml). |
| `kh records` | Undo a wrong removal: `kh records restore` makes records that `delete_records` hid live again; administrators only. |
| `kh reindex` | Queue indexing of the published documents (`--doc ID` for one); `--check` lists documents without chunks and exits 1 if any. |
| `kh daily` | Recompute stale flags, purge expired OAuth rows, delete usage events past the retention, purge old dataset history, the records that `delete_records` hid more than `KH_RECORD_PURGE_DAYS` ago and the documents withdrawn more than `KH_DOCUMENT_PURGE_DAYS` ago. |
| `kh requeue-embeddings` | Queue embedding jobs for records without chunks. |
| `kh reprocess` | Queue the conversion of uploaded originals again after an upgrade or a changed setting (`--doc`, `--content-type` or `--all`; `--dry-run`, `--limit`, `--retry-failed`, `--cancel-queued`). |
| `kh renditions` | Show the processing results of originals: state, quality, diagnostics (`list`, `show`). |
| `kh bench-processing` | Convert a folder once and write timings, states and reasons (no content) to check the go-live thresholds. |
| `kh eval-search` | Measure recall@5, recall@10 and MRR of `search` for a list of queries. |

## Documentation

- [Deployment guide](docs/guides/deployment.md): the product install with `khctl`: what is inside, the install layout, `deployment.yaml`, secrets, ports, first setup, status, scheduled backups, the converter and verify.
- [Governance guide](docs/guides/governance.md): authority categories, ingestion policies with one example per publication mode, reviewing in the application and the audit log.
- [Feed guide](docs/guides/feeds.md): feed datasets, records and documents from n8n, with the Git repository pattern and the Salesforce reference recipe.
- [Design](docs/architecture/design.md): authority and policies, revisions, the access model, schema, search and rejected alternatives.
- [Configuration](docs/reference/configuration.md): every `KH_*` variable, every `kh.yaml` key, `kh setup`.
- [Open WebUI guide](docs/guides/open-webui.md): connect Open WebUI to the hub, citations, permissions, limits and troubleshooting.
- [AI consumption architecture](docs/architecture/ai-consumption.md): current state, tool contracts, sequence diagrams, security and governance of AI consumers.
- [Local confidential knowledge](docs/guides/local-confidential.md): mark groups `local_only`, run the private local instance and the isolated Open WebUI profile.
- [Runbook](docs/guides/runbook.md): routine tasks, alerts, moves, restore, rotation and releasing.
- [Admin panel](docs/guides/runbook.md#admin-panel): first start, the admin application on its own host name, how a change reaches the hub and what to do when something fails.
- [Document processing](docs/guides/document-processing.md): PDFs, Office files, HTML and images: formats, pipeline, quality rules, citations, reprocessing and limits.
- [Identity runbook](docs/guides/runbook-identity.md): sign-in, the directory, hub keys and the move to them.
