# Plan 109: unified knowledge model and policy-controlled ingestion

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** Administrators define authority categories (authoritative, reference, unverified by default, with retrieval weights) and ingestion policies in `kh.yaml`, run `kh setup apply`, and bind every hub key to one policy with `kh key set-policy`. Agents search with `min_authority` and get `authority` and a revision number on every hit; `propose_doc` stores a pending revision and answers a review link. Approvers open `/review` on the hub, sign in, read the text and metadata diff, and approve, reject or ask for changes; n8n and a Git push script feed documents through `sync_document` under their policy.

**Scope:** Forgejo, the webhook, technical-repo polling and `kh repo`, `kh lint`, `kh rebuild`, `kh check` (replaced by `kh reindex`) are removed; `kh audit list`, `kh authority set` and `kh knowledge migrate` are new. Documents become immutable revisions in S3 with a lifecycle in Postgres; records gain authority and policy. Breaking (owner chose a clean break): tiers and `KH_TIER_WEIGHTS` go, `list_authority` replaces `list_repos`, `propose_withdrawal` replaces `propose_doc_deletion`, the panel loses its Repos tab, and a `kh.yaml` group with `repo:` or `slack_channel:` no longer loads. Datasets, OAuth, the directory and one-audience row-level security stay. Out of scope: a knowledge browser, an editor, new connectors, reranking.

**Security:** A new review database role alone may publish, bound to a digest over the exact content and metadata; policies deny by default, enforced in Python and again in definer functions; only the migrator role writes the policy table; every blob read is checked against its SHA-256; the public review page has its own cookie, CSRF and content security policy; audit events are append-only.

**Performance:** Search reads category weights from a small table instead of a setting; publication queues one indexing job per revision. No new service.

**Review focus:** the publish, reject and withdraw definers and the `kh_review` role (3.5, 3.6); the policy rules that stop automatic publication at the top authority and stop source hijacking (3.3); the review page's session and CSRF design (3.9); the knowledge migration and the deny-by-default cut-over of existing hub keys (3.12).

## 1. Goal

The owner asked (issue [#109](https://github.com/tkcs-lab/knowledge-hub/issues/109)) to drop Git and Forgejo as the mandatory store and approval system, to replace the hardcoded tiers T0, T0a and T3 by configurable authority categories, and to put one ingestion policy engine in front of every way information enters the hub. After this plan the hub needs PostgreSQL, S3, Ollama and the OIDC provider only. Trust is a controlled attribute (authority) set under a policy and by approvers, independent of format, storage and ingestion path; approval binds to an exact revision; and the existing security guarantees (row-level security by audience, scoped hub keys, no existence leaks) hold or get stronger.

Owner decisions on 2026-12-07 (board ask a-5ff418785d87797c): the review screen is a small page served by `kh serve` under the hub's own sign-in; an approver may publish their own proposal; external Git repositories reach the hub through a push connector, the hub has no git code; only the current text of each Forgejo document is migrated, with the commit as provenance; the MCP contract changes at once, with skills and workflows updated in the same rollout.

Classification of the request's items, as the request asked:

- **Confirmed requirements:** sections 2-9 of the request, with the five owner decisions above.
- **Existing constraints kept:** one audience per item under row-level security (design.md "Access model"), hub keys with one group and a tool allowlist, `kh.yaml` as the administrator's source of truth with the exit-75 restart, the panel never mounted in `kh serve`, datasets unchanged.
- **Proposed decisions:** section 3 of this plan.
- **Optional future capabilities:** a knowledge browser, a rich editor, multi-group grants, independent (four-eyes) approval, more connectors, a physical merge of records and documents (3.1).
- **Open questions:** section 6.

## 2. Current state

- **Storage.** `kh.documents` (`src/knowledge_hub/migrations/0001_baseline.sql:41-55`) is git-shaped: `repo`, `path`, `commit_sha`, `blob_sha` are NOT NULL and unique per repo; the body is a text column filled by the indexer from Forgejo. `kh.groups.repo` is NOT NULL UNIQUE (`0001:30`), and the config defaults it to `kb-<group>` (`src/knowledge_hub/config.py:253-259`). Records keep their body in S3 (`src/knowledge_hub/tools/records.py:102-122`).
- **Tiers.** `documents.tier` (`0004_tech_tier.sql:2`), `chunks.tier` with triggers that hardcode `T0`/`T3` (`0001:312-345`, `0004:10-40`), `usage_events.min_tier` (`0002:12`), `TIERS` and `parse_tier_weights` (`src/knowledge_hub/search/sql.py:15-80`), `KH_TIER_WEIGHTS` (`src/knowledge_hub/settings.py:65`), the normative errors (`src/knowledge_hub/mcp/errors.py:36-37`), and 42 test files.
- **Approval.** `propose_doc` (`src/knowledge_hub/tools/propose.py:35-145`) and `propose_doc_deletion` (`tools/propose_deletion.py`) open pull requests through `ForgejoBot` (`src/knowledge_hub/forgejo/bot.py`); trust is branch protection set by `kh setup` (`src/knowledge_hub/setup/forgejo.py:43-53`, `485-507`), approvers merge, required approvals 0 (design.md "Trust: Forgejo is the control").
- **Indexing.** The webhook (`src/knowledge_hub/indexer/webhook.py`) and the tech poll (`indexer/worker.py:206-225`) queue `git_push` jobs; `sync_repo` (`indexer/sync.py:156-186`) diffs the Forgejo tree against `kh.documents`. The worker is built only when `KH_FORGEJO_URL` is set (`src/knowledge_hub/deps.py:97-108`), although it also runs `embed_record` and `dataset_refresh` (`indexer/worker.py:78-142`): removing Forgejo naively would stop record embedding.
- **Keys.** `kh.api_keys` holds one audience and a tool list (`0006_identity.sql:7-15`); `kh.api_key_get` returns exactly those columns (`0006:54-58`). Any key with `ingest_record` may write any source name into its group at tier T3.
- **Search.** One statement fuses vector and full-text lists and multiplies by `tier_weights ->> c.tier` (`search/sql.py:127-145`); overdue decay applies to `c.tier = 'T0'` only (`sql.py:135`).
- **Admin.** `kh repo`, `kh rebuild`, `kh check`, `kh lint`, the panel's Repos tab and `repo.rebuild`, and the Forgejo part of `kh group`, `kh person` and `kh move` (`src/knowledge_hub/admin/move.py:69-223`).
- **Specs and model.** `openspec/specs/document-indexing` and `document-proposals` describe the git flow; `sysml/model/adapters.sysml` has `ForgejoClient`.

## 3. Design

### 3.1 Alternatives and the choice

| Question | Options | Chosen and why |
|---|---|---|
| One table for records and documents? | (a) keep two tables; (b) merge into `kh.items`; (c) two tables plus a view | (a). About ten definer functions and the dataset mirror (`0005`-`0008`, `0007:142-172`) are written against `kh.records`; merging rewrites them for no visible gain. Both tables get the same governance columns (`authority`, `policy`) and chunks already serve both. Records are raw captures without revisions; documents are revisioned. A merge stays an option. |
| Where policies live | (a) only `kh.yaml`; (b) only the database, edited by commands; (c) `kh.yaml` as source, a database copy as the only runtime copy | (c). `kh.yaml` stays the administrator's file (labels and groups work the same way); the definer functions need the policies in the database; reading the copy at run time avoids the gap between a restart (config watch) and `kh setup apply`. The copy stores the kh.yaml digest; `kh setup plan` and the panel report drift; a missing row means deny. |
| Approve, then publish? | (a) one call; (b) approve and a later publish step; (c) one call that publishes and queues indexing | (c). Publication is one definer call; chunks follow through an `index_document` job that swaps them; withdrawal deletes chunks in the same transaction. |
| Where policy is enforced | (a) Python only; (b) definers only; (c) both | (c). Python evaluates the whole policy and gives good errors; definers re-check the invariants (policy row, authority rank, approver, base revision, digest, same audience, state transitions). |
| Approver identity | (a) a GUC set by `kh_app`; (b) a separate `kh_review` database role and pool used only by `/review` | (b). `kh_app` sets its own GUCs (`src/knowledge_hub/db/caller_tx.py:31-33`), so a GUC is no boundary. This protects against code bugs in the MCP path, not against a compromised process (accepted residual, 3.13). |
| Multiple group grants per item | (a) keep one audience; (b) grant lists with read/write/approve per item | (a). No requirement needs more: read = group members, contribute = members (people policy) or a key (key policy), approve = approvers of the policy's approver group, administer = `admins`. Derived knowledge is held to the same audience (3.7). |
| Formal four-eyes approval | required / per policy / not required | Not required (owner): publication right is enough, as with Forgejo today. Agents and keys never approve (3.6). |
| Git sources | built-in reader / push connector | Push connector (owner): `scripts/kh_git_sync.py` calls `sync_document`; no git in the hub. |
| Revision content | Postgres text / S3 | S3, as the request requires, with the SHA-256 in an immutable row and a check on every read (3.5). |
| New frameworks (RAG, policy engine, workflow engine) | — | None. The search statement already weights by a per-owner key (`search/sql.py:127`); a table join replaces the setting. |

### 3.2 Authority categories

- `kh.yaml` gains `authority:`, a mapping of name to `{rank: int 1..100, weight: float > 0 and <= 10, description: str <= 200}`; name matches `^[a-z][a-z0-9_-]{0,30}$`; at most 10; ranks unique (error `config: authority rank <n> is used twice`). Absent section means the defaults `authoritative {rank 3, weight 1.0}`, `reference {rank 2, weight 0.7}`, `unverified {rank 1, weight 0.4}`. The top category is the one with the highest rank.
- Table `kh.authority (name text PK CHECK (name ~ '^[a-z][a-z0-9_-]{0,30}$'), rank int NOT NULL UNIQUE, weight float8 NOT NULL CHECK (weight > 0), description text NOT NULL DEFAULT '')`, FORCE RLS; `kh_migrator` writes; `kh_app` and `kh_indexer` SELECT (`kh_review` from 0012). Migration 0009 seeds the three defaults.
- `documents.authority`, `records.authority` and `chunks.authority` are `text NOT NULL REFERENCES kh.authority(name)`. The chunk triggers copy the owner's authority and propagate `UPDATE OF authority`. Deleting a category in use fails `authority <name> is in use` (FK, message mapped by the governance step).
- Tier mapping in migration 0009: T0 -> authoritative, T0a -> reference, T3 -> unverified. `kh.records` has no tier column (record chunks get `'T3'` from the trigger of 0004): records get `authority DEFAULT 'unverified'`. On `kh.documents` a trigger `kh.tier_authority_sync` keeps `tier` and `authority` in step and fills `authority` from `tier` on INSERT when it is NULL (`tier` defaults to `'T0'`), so existing writers keep working. Until phase p23 the old `tier` columns stay; no code reads `tier` after p7, p8, p10 and p17.

### 3.3 Ingestion policies

`kh.yaml` gains `policies:`, a mapping of name (`^[a-z0-9][a-z0-9_-]{0,62}$`) to:

| Key | Type, default | Meaning |
|---|---|---|
| `group` | group name, required | target audience; must be an active group |
| `kind` | `record` or `document`, required | which table |
| `submitters` | `keys` or `people`, required | hub keys bound to the policy, or people through `propose_doc` / `propose_withdrawal` |
| `sources` | list of source names, required for keys | allowed `source`; `^[a-z0-9][a-z0-9:._-]{0,99}$`; a key policy may not list `hub` or a name starting `hub:`; people policies have the implicit source `hub` |
| `scope` | list of source_ref prefixes, default `[]` (any) | allowed source_ref prefixes |
| `content_types` | list, default `["text/plain", "text/markdown"]` | allowed content types |
| `authority` | category, default the lowest-ranked | default authority |
| `max_authority` | category, default = `authority` | highest authority a submitter may request or an approver may grant |
| `labels` | list of labels, default `[]` | added to every item |
| `operations` | subset of `create, update, withdraw`, default all | permitted operations |
| `publish` | `auto` or `approval`, default `approval` | new content |
| `on_update` | `publish`, `publish_reduced`, `approval`; default `approval` | changed content of a published document |
| `reduced_authority` | category, required with `publish_reduced` | authority while the update waits |
| `on_source_delete` | `withdraw` or `keep`, default `withdraw` | `withdraw_documents` |
| `approvers` | group name, default `group` | whose approvers approve |

Validation (in `KhConfig`, error prefix `config: policy <name> `): `authority` ranks <= `max_authority`; `submitters: people` requires `kind: document` and `publish: approval` and `on_update: approval` (`... of people must require approval`); `kind: record` requires `publish: auto`, `on_update` absent and `max_authority` below the top rank (`... record policies cannot reach the top authority`); `kind: document` with `publish: auto` or `on_update` in `publish`, `publish_reduced` requires `max_authority` below the top rank (`... publishes automatically at the top authority`); a key policy must list at least one source and none may be `hub`/`hub:*` (`... may not use the hub source`); no two policies share `(group, source)`, people policies counting as source `hub` (`... shares group and source with <other>`); each group has at most one people policy; labels and categories must exist; `approvers` must be an active group with at least one approver.

Database copy: `kh.policies (name text PK, audience text NOT NULL, kind text, submitters text, sources text[], scope text[], content_types text[], authority text REFERENCES kh.authority, max_authority text REFERENCES kh.authority, labels text[], operations text[], publish text, on_update text, reduced_authority text, on_source_delete text, approver_group text NOT NULL)` and `kh.governance_state (id int PK CHECK (id = 1), config_digest text NOT NULL, applied_at timestamptz NOT NULL)`; FORCE RLS, written only by `kh_migrator` (the governance step), SELECT for `kh_app`, `kh_indexer`, `kh_review`. The digest is the SHA-256 of the canonical JSON of the `authority` and `policies` sections.

Evaluation (`knowledge_hub/policy/engine.py`, pure): `evaluate(policy: PolicyRow | None, request: WriteRequest, ranks: dict[str, int]) -> Decision` where `WriteRequest(operation: Literal["create","update","withdraw"], submitter_type: Literal["keys","people"], source: str, source_ref: str, content_type: str, authority: str | None, labels: list[str])` and `Decision(allowed: bool, reason: str, authority: str, labels: list[str], publish: Literal["now","reduced","pending"])`. Order: no policy -> deny `no_policy`; submitter type, operation, source, scope prefix, content type -> deny with that reason; requested authority above max -> deny `authority_above_max` (the only refusal with its own error text, `authority above the policy maximum`); otherwise allow with labels = policy labels union request labels and publish from the policy (create: `auto`->now, `approval`->pending; update: `publish`->now, `publish_reduced`->reduced, `approval`->pending). Every denial is answered `no ingestion policy permits this write` (except the authority one) and audited as `policy_denied` with the reason in `detail`.

The hub reads policies from `kh.policies` at every write (one indexed SELECT in the caller's transaction), never from the loaded config.

### 3.4 Data model (after p23)

- `kh.documents`: `id uuid PK` (the `doc:` id, unchanged by migration), `audience`, `doc_key text NOT NULL` (unique per audience), `source text NOT NULL` (`hub` for authored, otherwise the policy source), `source_ref text NOT NULL` (`doc_key` for `hub`), `UNIQUE (audience, source, source_ref)`, `title`, `labels`, `authority`, `policy text NOT NULL`, `state text NOT NULL DEFAULT 'published' CHECK (state IN ('draft','published','withdrawn'))` (the default exists only from 0011 to 0017, so writers of the Git path keep working; 0017 drops it), `published_revision uuid`, `review_by date NULL`, `stale`, `supersedes text[]`, `superseded_by uuid`, `source_url text NOT NULL DEFAULT ''`, `created_at`, `updated_at`, `withdrawn_at`.
- `kh.document_revisions`: `id uuid PK`, `document_id uuid NOT NULL REFERENCES kh.documents ON DELETE CASCADE`, `number int NOT NULL` (`UNIQUE (document_id, number)`), `kind text CHECK (kind IN ('content','withdraw'))`, `blob_key text` (NULL for withdraw), `sha256 text` (hex), `size int`, `content_type`, `title`, `labels text[]`, `review_by date`, `supersedes text[]`, `derived_from text[]`, `authority text` (requested), `base_revision uuid NULL`, `source_revision text NOT NULL DEFAULT ''`, `source_url text NOT NULL DEFAULT ''`, `policy text NOT NULL`, `digest text NOT NULL` (3.6), `submitted_by_sub`, `submitted_by_type`, `summary text NOT NULL DEFAULT ''`, `created_at`, plus the mutable decision fields `state text CHECK (state IN ('pending','changes_requested','rejected','stale','published','retired'))`, `decided_by text`, `decided_at`, `decision_note text`, `published_authority text`. A BEFORE UPDATE trigger refuses any change except to the decision fields; nobody but `kh_migrator`'s purge deletes rows.
- `kh.records`: gains `authority` and `policy text NOT NULL DEFAULT ''` (`''` only for dataset mirror rows, CHECK `(policy = '') = (dataset_row <> '')` after migration of existing rows to their key's policy, enforced from p23).
- `kh.chunks`: `authority` replaces `tier`; gains `revision_id uuid NULL` (documents only).
- `kh.api_keys`: gains `policy text NULL REFERENCES kh.policies(name) ON DELETE SET NULL` (NULL means no ingestion tool works).
- `kh.approvers (audience text, email text, PRIMARY KEY (audience, email))`: effective approvers (static `kh.yaml` approvers, which are logins, mapped to their email through `people` — `KhConfig` already requires every approver to be in `people` — plus the directory's approvers, already emails), replaced as a whole by the definer `kh.approvers_put(jsonb)` (EXECUTE for `kh_indexer` and `kh_migrator`), called by `kh setup apply` (governance step) and after every snapshot by `kh directory sync`. SELECT for `kh_review` only (granted in 0012, where the role is created; 0010 grants nothing to `kh_review`). Phase p18 makes `kh directory sync` call it.
- `kh.audit_events (id bigint identity PK, at timestamptz DEFAULT now(), actor_sub text, actor_type text, action text, target text, policy text, detail jsonb)`; no UPDATE or DELETE grant for any role; inserts only inside definer functions (`kh.audit_put(action, target, policy, detail)` takes the actor from `kh.caller_sub()` / `kh.caller_type()`, EXECUTE for `kh_app`, `kh_indexer`, `kh_review`); SELECT for `kh_indexer` (`kh audit list`). Actions: `policy_denied`, `submitted`, `published`, `rejected`, `changes_requested`, `stale`, `withdrawn`, `authority_changed`, `moved`, `purged`, `retired`. `detail` never holds content.
- Dropped in p23: `documents.repo`, `path`, `body`, `commit_sha`, `blob_sha`, `tier`; `chunks.tier`; `groups.repo`; `kh.repo_state`; `kh.index_alerts`; job kind `git_push`.

### 3.5 Revision store

- S3 key `docs/<document uuid>/<revision uuid>/<sha256>`; written with `If-None-Match: *` (a new `put_new` method on `BlobStore` in `src/knowledge_hub/blobs/s3.py`, failing on 412); max size `KH_PROPOSE_MAX_BYTES` for people and `KH_MAX_RECORD_BYTES` for keys.
- `knowledge_hub/revisions/store.py`: `async def submit(call, doc_fields, rev_fields, body: bytes) -> SubmitResult` writes the blob, then calls the definer `kh.submit_revision`; on any database error it deletes the blob. `async def read_verified(blobs, blob_key, sha256) -> bytes` raises `BlobIntegrityError` when the SHA-256 differs; every content read goes through it.
- Text rules (`knowledge_hub/revisions/text.py`, moved from `propose_render.check_text`): UTF-8 only; no control characters other than tab and newline; no bidirectional controls (U+202A-202E, U+2066-2069); no HTML comment or tag; applied to propose_doc and sync_document.

### 3.6 Definer functions and roles

Migration 0012 creates `submit_revision`, `withdraw_source_documents`, `revision_view`, `published_revision`, `retire_pending`, `caller_policy` and the `kh_review` grants; 0013 creates `publish_revision`, `decide_revision`, `pending_for_reviewer` and the `index_document` job kind; 0016 the admin definers. All `SECURITY DEFINER`, `SET search_path = kh, pg_temp`, EXECUTE revoked from PUBLIC. Errors use SQLSTATE `P0K1x` and the Python layer maps them to fixed texts.

| Function | Granted to | Does |
|---|---|---|
| `kh.submit_revision(doc jsonb, rev jsonb) RETURNS jsonb` | `kh_app` | Loads the policy row named in `rev.policy` (missing -> `P0K10` deny); re-checks audience held (`kh.can_read`), submitter type vs `kh.caller_type()` (`n8n_workflow` = keys, `claude_client` = people), source and scope, authority rank <= max, every `supersedes`/`derived_from` target readable by the caller, in the same audience and (supersedes) the same policy (`P0K11` uniform); for an existing document requires `documents.policy = rev.policy` and `base_revision = published_revision` (`P0K12` when not); refuses when the content sha, metadata and authority equal the published revision (answers `{"unchanged": true}`); computes `digest`; inserts the revision (state `pending`); applies the policy's publish rule: `now` publishes in the same call, `reduced` publishes with `reduced_authority` and inserts a second pending revision row that restores the requested authority (same content, `base_revision` = the new one), `pending` leaves it; writes `submitted` (and `published`) audit events. Returns `{document_id, revision_id, number, state}`. |
| `kh.publish_revision(rev uuid, digest text, authority text) RETURNS jsonb` | `kh_review` | `SELECT ... FOR UPDATE` on the document; the caller (`kh.caller_sub()` = `u:<email>`) must be in `kh.approvers` for the policy's `approver_group` (else `P0K13`, answered not found); state must be `pending`; digest must equal; `base_revision` must equal `published_revision` (else the revision becomes `stale`, `P0K12`); authority rank <= policy max; sets the revision `published`, the previous published revision `retired`, other pending revisions on the same base `stale`, the document's `published_revision`, `title`, `labels`, `review_by`, `supersedes`, `authority`, `state = 'published'`; for kind `withdraw` sets the document `withdrawn`, `withdrawn_at`, deletes its chunks; queues `index_document` (content); audits `published`/`withdrawn` with submitter and approver. |
| `kh.decide_revision(rev uuid, digest text, decision text, note text)` | `kh_review` | `rejected` or `changes_requested`, same approver and digest checks; audits. |
| `kh.withdraw_source_documents(source text, refs text[]) RETURNS int` | `kh_app` | For the caller's key policy (`kh.caller_policy()` GUC set from the key row by the server — see below) with `on_source_delete = withdraw`; only documents with `policy` = that policy; withdraws and deletes chunks; audits each. |
| `kh.revision_view(rev uuid) RETURNS jsonb` | `kh_app`, `kh_review` | Submitter's own revision (`submitted_by_sub = caller_sub`) or, for `kh_review`, a revision whose approver group lists the caller; else NULL. |
| `kh.pending_for_reviewer() RETURNS SETOF jsonb` | `kh_review` | Pending revisions of approver groups that list the caller. |
| `kh.set_authority(id text, authority text)` | `kh_migrator` | Admin command (3.11); audits `authority_changed`. |
| `kh.move_document(doc uuid, from_aud text, to_aud text)` | `kh_migrator` | Admin move; refuses linked documents; moves revisions and chunks with the row; audits `moved`. |
| `kh.documents_purge(days int) RETURNS SETOF text` | `kh_indexer` | Deletes withdrawn documents older than `days` (revisions cascade), clears `records.replaced_by = 'doc:<id>'`, returns the blob keys to delete, audits `purged`. |

- **Policy of a key.** `kh.api_key_get` is dropped and recreated returning `policy` too; `caller_tx` sets the GUC `kh.policy` for key callers. A key's policy is trusted for routing only; `kh.submit_revision` and `kh.withdraw_source_documents` re-check that `kh.caller_type() = 'n8n_workflow'`, the policy's `submitters = 'keys'` and its audience is held.
- **`kh_review`.** A LOGIN role created like the others (`tests/support/pg.py`, `src/knowledge_hub/setup/postgres.py`), not superuser, no BYPASSRLS, password from `KH_DB_REVIEW_PASSWORD_FILE` (setting `db_review_password_file`, mapped in `Settings` like `db_indexer_password_file`, `src/knowledge_hub/settings.py:34-36,182-185`); its pool (`max_size 4`) is created only when the review page is configured and is used only by `knowledge_hub/review/`. It has USAGE on schema `kh`, SELECT on `kh.authority`, `kh.policies`, `kh.approvers`, and EXECUTE on `publish_revision`, `decide_revision`, `revision_view`, `pending_for_reviewer`, `audit_put`, `can_read`, `caller_*`. No table write grant.
- **Row-level security.** `kh_app` SELECT on `kh.documents` becomes `kh.can_read(audience) AND state = 'published'`; no `kh_app` grant on `document_revisions` (reads through `revision_view` and the published text through `get_doc`, which reads the published revision row in the definer `kh.published_revision(doc uuid)` granted to `kh_app`, returning NULL unless the document is published and readable). `kh_indexer` ALL on documents, revisions and chunks. `0008_record_delete.sql:210` (successor lookup) gains `AND state = 'published'` in a `CREATE OR REPLACE` in migration 0011.

### 3.7 Lifecycle

- Document states: `draft` (no published revision), `published`, `withdrawn` (terminal; purge after `KH_DOCUMENT_PURGE_DAYS`, default 90, range 1-3650). Superseded stays the existing `superseded_by` pointer, set when a revision with `supersedes` is published; it is shown with `include_outdated=true` as today.
- Revision states and transitions: `pending` -> `published` | `rejected` | `changes_requested` | `stale` | `retired`; `published` -> `retired` when a later one is published or the document is withdrawn. A resubmission after `changes_requested` is a new revision.
- Access revocation is independent of revisions: removing a member, archiving a group or `kh move` takes effect at the next request; revoking a key or removing its policy marks the key's pending revisions `retired` (`kh key revoke` and the governance step call `kh.retire_pending(sub text)` granted to `kh_migrator`).
- Review dates: documents keep `review_by` and `stale`; overdue decay applies to every document with a `review_by` (3.8). `list_stale` lists published documents only.
- Derived knowledge: `derived_from` targets must be readable by the submitter and in the document's audience; `get_doc` returns `derived_from` filtered by the reader's row-level security.

### 3.8 Search and read changes (MCP clean break)

- `search(query, min_authority="", authority=[], labels=[], audience="", limit=10, cursor="", include_outdated=false)`. Empty `min_authority` means the lowest rank. The SQL takes `authorities` (names at or above the minimum, intersected with `authority` when given) and `low_authorities` (the rest), joins `kh.authority` for the weight (`m.rrf * a.weight * ...`) and applies the overdue decay to `c.document_id IS NOT NULL` instead of `c.tier = 'T0'`. Meta columns become `total`, `top_hits` (hits at the top rank), `low_hits` (lower-ranked matches outside the searched set), `top_fts_hits`, `record_fts_hits`. Error when only lower items match: `only items below <min_authority> match; repeat with a lower min_authority to see them` (new constant `BELOW_MIN_AUTHORITY` in `mcp/errors.py`, replacing `NORMATIVE` and `NORMATIVE_T0A`).
- Hit fields: `id, authority, title, audience, labels, source, source_url, revision (documents), occurred_at (records), dataset_row, score, similarity, stale, outdated, replaced_by`. `tier`, `repo`, `path`, `blob_sha` are gone.
- `get_doc` for documents: `id, authority, state, audience, labels, title, body, revision, revision_id, review_by, stale, source, source_ref, source_url, policy, submitted_by_type, published_at, supersedes, superseded_by, derived_from`; the body comes from `read_verified`.
- `list_groups` drops `repo` and `slack_channel`; `list_repos` is deleted; new `list_authority` (kh:read) returns `[{name, rank, weight, description}]`.
- Usage: `usage_events.min_tier` becomes `min_authority text` (migration 0014 renames the column, drops the tier CHECK, maps T0->authoritative, T0a->reference, T3->unverified), `t0_fts_hits`/`t3_fts_hits` become `top_fts_hits`/`record_fts_hits`; the usage tool fields `outranked_t0`, `asked_for_t0`, `t3_matches` become `outranked_authoritative`, `asked_for_authoritative`, `record_matches`.

### 3.9 Review page

- Package `knowledge_hub/review/`: `session.py` (the `Signer` class moves from `panel/session.py` to `knowledge_hub/websession.py`, imported by both; purposes `review-flow` and `review-session`; key from `KH_REVIEW_KEY_FILE`, at least 32 bytes), `auth.py` (login, callback, logout: the upstream OIDC flow with PKCE, state and nonce, using `oauth/upstream.py`'s `UpstreamClient` and the hub's `KH_OIDC_*` client with the redirect URI `<KH_PUBLIC_URL>/review/callback`; no `next` parameter; the callback answers 200 with a meta refresh like `panel/auth.py:103-155`), `app.py` (routes), `render.py` (escaped line diff with `difflib`, control and format characters shown as `⟨U+XXXX⟩`, at most 2000 lines, then "diff truncated"), `actions.py` (POST handlers).
- Routes (all on the public host): `GET /review`, `GET /review/{rev}`, `POST /review/{rev}/decision` (form fields `decision` in `approve|reject|changes`, `authority`, `digest`, `csrf`, `note`), `GET /review/login`, `GET /review/callback`, `POST /review/logout`. In `src/knowledge_hub/auth/hostguard.py` `"/review/"` is added to `PREFIXES` (line 19) and `"/review"` to the exact public paths; nothing else.
- Cookie `__Host-kh_review` (HttpOnly, Secure, SameSite Strict, Path `/`, TTL `KH_REVIEW_SESSION_MINUTES`, default 60, range 5-60) holding `{email, iat}` signed; the flow cookie `__Host-kh_review_flow` (600 s, SameSite Lax). Every request re-resolves the person's approver groups from the effective membership (config plus directory snapshot, failing closed when the snapshot is stale as in design.md "Directory"); the database re-checks with `kh.approvers`.
- POST rules: `Origin` must equal the origin of `KH_PUBLIC_URL`; `Sec-Fetch-Site`, when sent, must be `same-origin`; `Content-Type: application/x-www-form-urlencoded`; `csrf` = HMAC(review key, `csrf|<session iat>|<email>|<rev>|<digest>`), compared in constant time; any failure answers 403 with an empty body and changes nothing.
- Headers on every review response: `Content-Security-Policy: default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`, `X-Frame-Options: DENY`, `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`. HTML is built with an escaping helper only; no script; one static CSS file `review/static/review.css` served at `/review/static/review.css`.
- The decision calls the definers through the `kh_review` pool in a transaction that sets `kh.sub = u:<email>`, `kh.principal_type = 'reviewer'` and the person's audiences.
- Enabled only when `KH_PUBLIC_URL`, the `KH_OIDC_*` settings, `KH_REVIEW_KEY_FILE` and `KH_DB_REVIEW_PASSWORD_FILE` are set; partly set fails start (`KH_REVIEW_KEY_FILE and KH_DB_REVIEW_PASSWORD_FILE are set together`). `propose_doc` answers `review_url` = `<KH_PUBLIC_URL>/review/<rev>` or `""` when the page is off.

### 3.10 MCP tool changes

| Tool | Who | Change |
|---|---|---|
| `search`, `get_doc`, `list_stale`, `list_groups`, `usage` | kh:read | 3.8 |
| `list_authority` | kh:read | new, 3.8 |
| `list_repos` | — | deleted |
| `propose_doc(group, id, title, body, review_by="", labels=[], supersedes=[], derived_from=[], authority="", base_revision="", summary="")` | kh:write | Under the group's people policy: `base_revision` empty and `id` unused in the group -> new draft document (`source = 'hub'`, `source_ref = id`); `base_revision` given -> revision of the published document with that `doc_key`. Answers `{"id": "doc:<uuid>", "revision": "<uuid>", "number": n, "state": "pending", "review_url": ..., "similar": [...]}`. Errors: `the document changed since base_revision` (`P0K12`), `derived_from or supersedes is invalid` (`P0K11`), the existing bad-text, bad-label, too-large and id errors, `too many open proposals` at `KH_PROPOSE_MAX_OPEN` pending revisions of the caller in the group. |
| `propose_withdrawal(id, summary="")` | kh:write | replaces `propose_doc_deletion`; keeps its guards (`another item names this document as its replacement or successor; clear that first`, `a withdrawal of this document is already pending`). |
| `ingest_record(..., authority="")` | keys | 3.3 evaluation with kind `record`; stores `authority` and `policy`; dataset mirror records keep the lowest-ranked category and `policy ''`. |
| `sync_document(source, source_ref, title, body, content_type="text/markdown", labels=[], source_revision="", source_url="", review_by="")` | keys | creates the document (operation create) or a revision (update) under the key's policy; `{"id", "revision", "number", "state", "unchanged"}`. |
| `withdraw_documents(source, source_refs)` | keys | at most 500 refs; answers `{"withdrawn": n, "not_found": [refs]}`. |
| `list_source_documents(source, cursor="", limit=500)` | keys | `{"items": [{"source_ref", "id", "state", "sha256", "source_revision"}], "cursor"}` of the key's own policy only. |
| `mark_record_outdated`, `delete_records`, dataset tools | unchanged | — |

`auth/bearer.py` `WRITE_TOOLS` and `auth/keys.py` `KEY_TOOLS` follow; `propose_doc_deletion` and `list_repos` leave every allowlist (existing keys that list them keep working for the other tools; `kh key list` shows the stale names).

### 3.11 Admin commands and panel

- `kh setup` steps: `postgres` (creates `kh_review` too), `labels`, `governance` (new: authority rows, policy rows, governance digest, static approvers through `kh.approvers_put`, `kh.retire_pending` for keys whose policy vanished; plan reports drift and exits 1), `ollama`, `s3`. `forgejo` and `tech` are deleted.
- `kh key create ... --policy P`, `kh key set-policy KEY P` (P must be a key policy of the key's group), `kh key list` shows the policy.
- `kh authority set ID CATEGORY --by EMAIL` (`--by` in `admins`; runs as `kh_migrator` through `kh.set_authority`).
- `kh audit list [--since YYYY-MM-DD] [--action A] [--target ID] [--limit 1000]` (as `kh_indexer`), JSON lines.
- `kh move` keeps its arguments; documents move through `kh.move_document`.
- `kh reindex [--doc ID] [--check]` replaces `kh rebuild` and `kh check`; `kh lint` and `kh repo` are deleted.
- `kh daily` adds the document purge (`kh.documents_purge`, then blob deletes) after the record purge.
- `kh knowledge migrate --plan|--apply` (3.12).
- Panel: the Repos tab, `repo.*` operations and `repo.rebuild` are deleted; new read endpoints `/api/authority` and `/api/policies` (with `in_sync`); `documents.reindex` operation; group view drops repo and Slack channel. The panel still never imports hub modules (`tests/unit/test_import_boundary.py`).

### 3.12 Migration and cut-over

Order on the production host (also in Manual steps):

1. Back up with `deploy/backup-kh.sh` (database and bucket).
2. Deploy the new image with Forgejo still running (it is no longer read). Create the `kh_review` password file (`KH_DB_REVIEW_PASSWORD_FILE`) first, then run `kh setup apply --only postgres`: it creates the roles, `kh_review` included, and applies migrations 0009-0016 (0012 grants to `kh_review`, so `kh migrate` alone before the role exists would fail). Migration 0017 (drop git columns) refuses to run while any document has no published revision: it checks `NOT EXISTS (SELECT 1 FROM kh.documents WHERE published_revision IS NULL AND state <> 'withdrawn')` and raises `run kh knowledge migrate --apply before this migration`, so this first run ends with that message and exit 1, after 0009-0016 are committed (each migration is its own transaction). Then step 3, then `kh migrate` again.
3. `kh knowledge migrate --plan` prints: documents per group and tier, the people policy each T0 group needs, the key policy each tech repo needs (`git:<repo>`), and for each hub key a suggested key record policy (`kind: record`, `sources` = the distinct sources of its records, `authority`/`max_authority: unverified`, `publish: auto`). The administrator puts them in `kh.yaml`, runs `kh setup apply` and `kh key set-policy` for each key. `--apply` refuses while anything is missing and then, per document in one transaction each: writes `body` to S3 as revision 1 (`source_revision` = commit sha, provenance in `summary` as `migrated from <repo>/<path>@<commit> blob <blob_sha>`), sets `source`/`source_ref` (T0: `hub`/`doc_key`; T0a: `git:<repo>`/`path`), `policy`, `state = 'published'`, `published_revision`, keeps `id`, `doc_key`, labels, review_by, supersede links and chunks (setting `revision_id`); records get the policy of the key that created them (`created_by_sub = key:<id>`), others `unverified` under the group's suggested policy. Idempotent: a document with `published_revision` is skipped. Prints `migrated <n> documents, <m> records`.
4. `kh migrate` again (0017 drops the old columns), `kh reindex --check`.
5. Update the n8n workflows and skills to the new contract (min_authority, authority, propose_doc answer, sync_document for Drive feeds); set up the Git push job for each former tech repo.
6. Verify (Manual steps, after), then stop Forgejo and remove its secrets.

Rollback: before step 4, restore the image and `kh migrate` cannot go back, so rollback is the backup of step 1 (database and bucket) and the old image; Forgejo was never changed. After step 4 the same backup applies plus re-proposing documents created since. The plan never deletes Forgejo data.

Security is not weakened during migration: T0a documents land at `reference` under a key policy that, by 3.3, cannot auto-publish to the top rank; T0 documents keep `authoritative` because a Forgejo approver merged them; keys without a policy are refused from the moment p9 is deployed, so the cut-over must follow step 3 before n8n runs again (release note).

### 3.13 Accepted residuals (new)

- A compromised `kh serve` holds the `kh_app`, `kh_indexer`, `kh_review` passwords and the S3 keys; it can publish and write approvers. The `kh_review` role guards against code bugs in the MCP path only.
- `kh_app` still sets its own audiences, subject, type and key policy GUCs (as today); the definers trust them for routing and re-check the rest.
- Self-approval: a prompt-injected approver session can propose; the approver's click on the review page is the only human check.
- The review cookie cannot be revoked server-side inside its lifetime (at most 60 minutes); removing an approver takes effect at the next request because rights are re-checked.
- Old chunks of a document stay searchable until the `index_document` job after a publication swaps them (seconds); hits carry the revision number of the chunk.
- Hidden is not secret: a withdrawn document's blobs stay in S3 until the purge, and in backups after it.

### 3.14 Tests that prove the security invariants

- `tests/integration/test_governance_rls.py`: `kh_app` cannot SELECT `document_revisions`, cannot write `kh.policies`/`kh.authority`/`kh.audit_events`, sees no draft or withdrawn document, cannot EXECUTE `publish_revision`; `kh_review` cannot write any table.
- `tests/integration/test_publish_definers.py`: digest mismatch, stale base, non-approver (answers not found), authority above max, self-approval allowed, withdrawal deletes chunks, other pending revisions become stale, audit rows written with the right actor.
- `tests/integration/test_submit_definer.py`: source hijack (a key policy cannot touch a `hub` document or another policy's document), cross-audience `derived_from`/`supersedes` answer the same error as a missing id, unchanged content, publish_reduced creates the restore revision.
- `tests/integration/test_review_page.py`: no cookie -> redirect, wrong Origin -> 403, wrong CSRF -> 403, approver of another group sees nothing, HTML in a body is escaped, headers present, guard prefix does not admit `/reviewx`.
- `tests/unit/test_policy_model.py`, `tests/unit/test_policy_engine.py`: every validation rule and every evaluation branch.

### 3.15 The spec change

`openspec/changes/unified-knowledge-model/` (validated with `tld ops spec validate --change unified-knowledge-model`): a new capability `knowledge-governance` (authority, policies, revisions, approval, review page, lifecycle, audit) and deltas for access-control, admin-cli, admin-panel-and-ops, caller-authentication, configuration, document-indexing, document-proposals, mcp-search-and-read and record-ingest-and-lifecycle. Requirements whose wording names tiers, repositories or Forgejo are REMOVED with Reason and Migration and replaced by ADDED requirements under new names. The 69 scenarios are named in the acceptance of the phases below.

### 3.16 The architecture change

`sysml/changes/unified-knowledge-model/` replaces the four model files. `tld ops sysml check --change unified-knowledge-model` reports:

```
removed part def Adapters::ForgejoClient
added part def HubRuntime::Governance
added part def HubRuntime::ReviewPage
changed part def Adapters::EmbedBlobs, Adapters::Persistence, HubRuntime::McpTools, Ingestion::Indexer, Ingestion::DirectorySync, Operations::AdminPanel, Operations::AdminSetup
removed dependency AppWiring->Adapters::ForgejoClient, McpTools->Adapters::ForgejoClient, Indexer->Adapters::ForgejoClient, AdminSetup->Adapters::ForgejoClient, Indexer->HubRuntime::McpTools
added dependency AppWiring->ReviewPage, McpTools->Governance, Governance->Adapters::Persistence, Governance->Adapters::EmbedBlobs, ReviewPage->Governance, ReviewPage->AuthOAuth, ReviewPage->Ingestion::DirectorySync, ReviewPage->Adapters::Persistence, Indexer->HubRuntime::Governance, Indexer->Adapters::Persistence, Indexer->Adapters::EmbedBlobs, AdminSetup->HubRuntime::Governance, AdminSetup->Adapters::EmbedBlobs
```

New code maps to the model: `policy/`, `revisions/`, `audit/` are `HubRuntime::Governance`; `review/` is `HubRuntime::ReviewPage`.

## 5. Manual steps

No step is needed before implementation: every phase runs against the test PostgreSQL of `scripts/ensure_test_pg.sh` and fakes for S3 and the OIDC provider.

### After implementation

**ma1-review-redirect: register the review callback (about 10 minutes)**
1. Open the OAuth client the hub uses for sign-in: for Google, [Google Cloud console, Credentials](https://console.cloud.google.com/apis/credentials), click the client named in `KH_OIDC_CLIENT_ID`; for Keycloak, the realm's **Clients** page, then the hub client, **Settings**.
2. Under **Authorized redirect URIs** (Google) or **Valid redirect URIs** (Keycloak) add `<KH_PUBLIC_URL>/review/callback` of the staging hub, exactly, and save. You see the new URI in the list.
3. Report in the pull request: `ma1: redirect added for <host>` or what failed.

**ma2-staging-cutover: rehearse the migration on a copy of production (about 60 minutes)**
1. Restore last night's production backup (database and bucket, [runbook, restore](https://github.com/tkcs-lab/knowledge-hub/blob/feature/unified-knowledge-model/docs/guides/runbook.md)) into the staging stack.
2. Create the review key and the `kh_review` password as files in the staging secrets (names `kh_review_key`, `kh_review_password`; the [deployment guide](https://github.com/tkcs-lab/knowledge-hub/blob/feature/unified-knowledge-model/docs/guides/deployment.md) of this branch lists them); never paste them anywhere else.
3. Deploy the image of this branch to staging, create the `kh_review` password file, run `kh setup apply --only postgres` (it creates the `kh_review` role and stops before migration 0017 with `run kh knowledge migrate --apply before this migration`), `kh knowledge migrate --plan`, add the printed policies to `kh.yaml`, `kh setup apply`, `kh key set-policy` for each key, `kh knowledge migrate --apply`, `kh migrate`, `kh reindex --check`.
4. Run three searches you know answers for, with Claude connected to staging; each hit shows `authority`.
5. Report: document and record counts before and after, the `kh reindex --check` exit code, pass/fail.

**ma3-review-page: approve a proposal on staging (about 15 minutes)**
1. As a group member in Claude (staging connector), ask Claude to propose a small test document for your group; it answers a review link.
2. Open the link, sign in, check the diff and the digest, choose an authority, approve. The page says "published".
3. Search for the document in Claude; it is found with that authority. Then propose its withdrawal and reject it on the page.
4. Report pass/fail per step.

**ma4-workflows-and-skills: prepare the clean break (about 60 minutes)**
1. In n8n, list the workflows that call `ingest_record`, `search` with `min_tier`, or `propose_doc`; change them to the new arguments (plan section 3.10) on staging.
2. Update the skills `knowledge-hub-t0-feed`, `n8n-drive-to-kh-t3-feed` and `n8n-source-to-kh-dataset-feed` in the skill catalogue to the new contract (the Drive feed uses `sync_document` for documents).
3. Set up `scripts/kh_git_sync.py` as a scheduled CI job in each former technical repository with a staging hub key bound to its `git:<repo>` policy.
4. Report the list of workflows and skills changed.

After the release (not part of this pull request): run ma2's steps on production, then stop Forgejo and delete its tokens and the webhook secret.

## 6. Risks and open questions

- **Deny by default stops existing n8n feeds** on deploy until every key has a policy. A worker sees this as failing `test_ingest_record.py` cases after p9; the brief of p9 updates the fixtures, and the release note and ma2 cover production.
- **Chunk swap timing**: if a worker finds search returning chunks of two revisions of one document after the job ran, stop with `status=blocked`: the delete of other revisions' chunks must be in the job's transaction.
- **Migration numbering**: phases add 0009-0017 in dependency order; a worker who finds a migration number taken stops with `status=blocked`.
- **Settings and fixtures shared by many tests** (`tests/support/seed.py`, `tests/support/pg.py`, `tests/conftest.py`): only the phases that list them in `touches` change them; another phase that needs a change there stops with `status=blocked`.
- **Panel import boundary**: moving `Signer` to `knowledge_hub/websession.py` must keep `tests/unit/test_import_boundary.py` and `test_panel_app.py` green; if not, stop.
- **Security reviewer at implement_final is blocking** (profile): the review page and the definers are the expected focus.
- **Open (owner, not blocking the plan):** whether `KH_DOCUMENT_PURGE_DAYS` 90 suits retention; whether records should later merge into documents (3.1); whether four-eyes approval is wanted per policy later.
- Non-blocking reviewer notes kept here: approval cookie revocation and self-approval are residuals (3.13).

## Implementation manifest

```yaml
plan_slug: unified-knowledge-model
feature_branch: feature/unified-knowledge-model
tracking_issue: 109
spec_change: unified-knowledge-model
sysml_change: unified-knowledge-model
max_parallel: 2
manual_before: []
manual_after:
  - id: ma1-review-redirect
    title: "Register <KH_PUBLIC_URL>/review/callback at the OIDC provider of staging"
    why: "The review sign-in is tested against a fake provider; only the real provider proves the redirect URI"
  - id: ma2-staging-cutover
    title: "Rehearse the cut-over of plan 3.12 on a copy of production in staging"
    why: "Only real data proves kh knowledge migrate, the policy suggestions and 0017 end to end"
  - id: ma3-review-page
    title: "Approve and reject a real proposal on the staging review page"
    why: "Only a real browser and provider prove the cookie, CSRF and sign-in flow together"
  - id: ma4-workflows-and-skills
    title: "Move the n8n workflows, the skills and the Git push jobs to the new contract on staging"
    why: "The clean break stops the old arguments; CI cannot see n8n or the skill catalogue"
verify_after_merge:
  - .venv/bin/python -m pytest -q -m unit
  - .venv/bin/python -m pytest -q -m integration
final_checks:
  - "`tld plan deviations check --file docs/plans/109/deviations.md --plan docs/plans/109/plan.md --all` exits 0"
  - "CHANGELOG.md has entries under `## [Unreleased]` and no new version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `openspec/changes/unified-knowledge-model` does not exist"
  - "`tld ops sysml render --check --profile .tld/toolkit.yaml` and `tld ops sysml check --profile .tld/toolkit.yaml` exit 0 and `sysml/changes/unified-knowledge-model` does not exist"
  - "`grep -rniE 'forgejo|\\bT0a?\\b|\\bT3\\b' src/knowledge_hub` prints only lines in src/knowledge_hub/migrations/00(0[1-9]|1[0-7])_*.sql and src/knowledge_hub/knowledge/migrate.py"
  - "`.venv/bin/python -m pytest -q` passes with Postgres from scripts/ensure_test_pg.sh"
phases:
  - id: p1-authority-schema
    title: "Migration 0009: kh.authority, authority columns kept in step with tier"
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0009_authority.sql
      - tests/integration/test_migration_0009.py
    brief: |
      Read first: README.md, docs/architecture/design.md, docs/plans/109/plan.md sections 3.2 and 3.4
      1. Create src/knowledge_hub/migrations/0009_authority.sql. Copy the header and grant style of
         src/knowledge_hub/migrations/0008_record_delete.sql.
      2. Create table kh.authority exactly as plan 3.2 (CHECK on name, rank UNIQUE, weight > 0), ENABLE and FORCE
         row-level security, SELECT for kh_app and kh_indexer, ALL for kh_migrator (nothing for kh_review: that
         role is created in 0012); seed authoritative (3, 1.0), reference (2, 0.7), unverified (1, 0.4).
      3. kh.documents: add `authority text REFERENCES kh.authority(name)`, fill it from tier (T0 -> authoritative,
         T0a -> reference), SET NOT NULL. kh.records (it has no tier column): add `authority text NOT NULL DEFAULT
         'unverified' REFERENCES kh.authority(name)`. kh.chunks: add `authority`, fill it from tier (T3 ->
         unverified), SET NOT NULL.
      4. Add the trigger function and BEFORE INSERT OR UPDATE trigger `kh.tier_authority_sync` on kh.documents only:
         on INSERT with authority NULL set it from tier; on UPDATE set authority from tier when only tier changed and
         tier from authority when only authority changed (mapping of step 3). CREATE OR REPLACE the chunk trigger
         functions `chunks_inherit_owner` and `owner_propagate_to_chunks` (0001, about line 300-330; the version in
         force is the last CREATE OR REPLACE in 0001-0008: grep for it) so chunks also copy `authority` and
         `UPDATE OF authority` propagates. If you cannot find the function in force, stop with status=blocked.
      5. ALTER kh.groups ALTER COLUMN repo DROP NOT NULL (keep UNIQUE).
      6. tests/integration/test_migration_0009.py (copy the fixtures of tests/integration/test_migration_0007.py):
         test_chunk_carries_owner_authority, test_authority_change_propagates, test_tier_and_authority_stay_in_step,
         test_insert_without_authority_gets_it_from_tier, test_invalid_group_name_rejected (insert group 'Sales' as
         kh_migrator, expect a check violation), test_authority_table_readonly_for_app.
      7. `.venv/bin/python -m ruff check .` and `.venv/bin/python -m pytest -q`; the existing suite stays green
         unchanged. If an existing test fails because of a new NOT NULL column, stop with status=blocked.
    acceptance:
      - "Scenario 'Chunk carries the owner's authority': test_chunk_carries_owner_authority passes"
      - "Scenario 'Authority change propagates': test_authority_change_propagates passes"
      - "Scenario 'Invalid group name in the database': test_invalid_group_name_rejected passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p2-policy-config
    title: "kh.yaml authority and policies sections, the pure policy engine"
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/config.py
      - src/knowledge_hub/policy/__init__.py
      - src/knowledge_hub/policy/model.py
      - src/knowledge_hub/policy/engine.py
      - tests/unit/test_policy_model.py
      - tests/unit/test_policy_engine.py
      - tests/unit/test_config.py
    brief: |
      Read first: README.md, docs/reference/configuration.md, docs/plans/109/plan.md sections 3.2 and 3.3
      1. src/knowledge_hub/policy/model.py: pydantic models `AuthorityCategory(rank, weight, description)` and
         `PolicyConfig` with every key, type and default of the table in plan 3.3; frozen dataclass `PolicyRow` with
         `name` and the columns of kh.policies (plan 3.3).
      2. src/knowledge_hub/config.py: `authority: dict[str, AuthorityCategory]` (default the three categories of plan
         3.2) and `policies: dict[str, PolicyConfig] = {}` on KhConfig, and a model validator implementing every
         validation rule of plans 3.2 and 3.3 with the exact error texts there. Add
         `def governance_digest(cfg: KhConfig) -> str`: SHA-256 hex of `json.dumps({"authority": ..., "policies":
         ...}, sort_keys=True, separators=(",", ":"))` of the two sections' `model_dump(mode="json")`.
      3. src/knowledge_hub/policy/engine.py: `WriteRequest`, `Decision` and
         `evaluate(policy, request, ranks)` exactly as plan 3.3, with the reasons `no_policy`, `submitter`,
         `operation`, `source`, `scope`, `content_type`, `authority_above_max`, and the constants
         `DENIED = "no ingestion policy permits this write"` and `AUTHORITY_ABOVE_MAX = "authority above the policy maximum"`.
      4. tests/unit/test_policy_model.py: one test per validation rule, including test_default_categories,
         test_duplicate_authority_rank, test_auto_publication_cannot_reach_top, test_people_policies_require_approval,
         test_key_policy_hub_source_refused, test_group_source_shared_refused. tests/unit/test_policy_engine.py: one
         test per branch, including test_source_outside_scope_refused and test_authority_above_max_refused. Change
         tests/unit/test_config.py only where an existing test breaks.
      5. Nothing reads the new sections yet. `.venv/bin/python -m pytest -q -m unit`.
    acceptance:
      - "Scenario 'Default categories': test_default_categories passes"
      - "Scenario 'Duplicate authority rank': test_duplicate_authority_rank passes"
      - "Scenario 'Automatic publication cannot reach the top authority': test_auto_publication_cannot_reach_top passes"
      - "Scenario 'People policies require approval': test_people_policies_require_approval passes"
      - "Scenario 'Source outside the policy scope is refused': test_source_outside_scope_refused passes"
      - "Scenario 'Authority above the policy maximum is refused': test_authority_above_max_refused passes"
      - "`.venv/bin/python -m pytest -q -m unit` passes"

  - id: p3-governance-tables
    title: "Migration 0010 (policies, governance state, approvers, audit) and the setup governance step"
    depends_on: [p1-authority-schema, p2-policy-config]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0010_governance.sql
      - src/knowledge_hub/setup/governance.py
      - src/knowledge_hub/setup/steps.py
      - src/knowledge_hub/audit/__init__.py
      - src/knowledge_hub/audit/cli.py
      - src/knowledge_hub/cli.py
      - tests/integration/test_governance_setup.py
      - tests/integration/test_audit_events.py
      - tests/unit/test_setup_steps.py
    brief: |
      Read first: README.md, docs/guides/runbook.md, docs/plans/109/plan.md sections 3.3, 3.4 and 3.11
      1. 0010_governance.sql: tables kh.policies, kh.governance_state, kh.approvers, kh.audit_events exactly as plan
         3.3 and 3.4, FORCE row-level security, grants of plan 3.3 and 3.4 for kh_migrator, kh_app and kh_indexer
         only (no kh_review grant: that role arrives in 0012); definers `kh.audit_put` and `kh.approvers_put(jsonb)`
         with the conventions of plan 3.6 (SECURITY DEFINER, `SET search_path = kh, pg_temp`, EXECUTE revoked from PUBLIC).
      2. src/knowledge_hub/setup/governance.py: a step `governance` following the step protocol of
         src/knowledge_hub/setup/labels.py. Plan compares kh.authority, kh.policies, the governance digest and
         kh.approvers with KhConfig and prints each difference as `governance: <what>`; apply writes them as
         kh_migrator in one transaction (upsert, delete removed rows; a delete of a category in use fails with
         `authority <name> is in use`). The approvers it writes are each group's `approvers` logins mapped to their
         `people` email (KhConfig guarantees every approver is in people); directory approvers are added by p18.
         Register the step in setup/steps.py after `labels`.
      3. `kh audit list [--since YYYY-MM-DD] [--action A] [--target ID] [--limit 1000]` in src/knowledge_hub/audit/cli.py,
         routed in src/knowledge_hub/cli.py, runs as kh_indexer, prints JSON lines.
      4. tests/integration/test_governance_setup.py: test_category_in_use_cannot_be_removed,
         test_policy_copy_out_of_date_reported (plan exits 1), test_apply_writes_digest, test_approvers_mapped_to_email.
         tests/integration/test_audit_events.py: test_audit_rows_cannot_be_changed (UPDATE and DELETE as kh_app and
         kh_indexer fail), test_audit_list_filters_by_action. Extend tests/unit/test_setup_steps.py for the order.
    acceptance:
      - "Scenario 'Category in use cannot be removed': test_category_in_use_cannot_be_removed passes"
      - "Scenario 'Policy copy out of date is reported': test_policy_copy_out_of_date_reported passes"
      - "Scenario 'Audit rows cannot be changed': test_audit_rows_cannot_be_changed passes"
      - "Scenario 'Audit list filters by action': test_audit_list_filters_by_action passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p4-revisions-schema
    title: "Migration 0011: document identity, states and document_revisions"
    depends_on: [p3-governance-tables]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0011_revisions.sql
      - tests/integration/test_migration_0011.py
    brief: |
      Read first: README.md, docs/architecture/design.md, docs/plans/109/plan.md sections 3.4, 3.6 (row-level security) and 3.7
      1. 0011_revisions.sql: add to kh.documents `source`, `source_ref`, `policy`, `published_revision`, `source_url`,
         `withdrawn_at` (plan 3.4) as NULLable, and `state text NOT NULL DEFAULT 'published'` with the CHECK of plan
         3.4 (the default keeps the Git path's inserts visible until 0017); make `repo`, `path`, `commit_sha`,
         `blob_sha` NULLable; existing rows get `source = 'legacy'`, `source_ref = id::text`; add
         `UNIQUE (audience, source, source_ref)`.
      2. Create kh.document_revisions exactly as plan 3.4, with the BEFORE UPDATE trigger `document_revisions_immutable`
         raising `revision content cannot change` (SQLSTATE P0K14) when a non-decision column changes; FORCE row-level
         security; kh_indexer ALL, no kh_app grant.
      3. `chunks.revision_id uuid NULL REFERENCES kh.document_revisions ON DELETE CASCADE`.
      4. Replace the kh_app SELECT policy on kh.documents with `kh.can_read(audience) AND state = 'published'`;
         CREATE OR REPLACE the successor lookup of 0008_record_delete.sql (about line 210) adding
         `AND d.state = 'published'`. If that function is not there, stop with status=blocked.
      5. tests/integration/test_migration_0011.py: test_revision_content_cannot_change, test_app_cannot_select_revisions,
         test_existing_documents_stay_visible, test_draft_document_hidden_from_app, test_insert_without_state_is_published.
    acceptance:
      - "Scenario 'Revision content cannot change': test_revision_content_cannot_change passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p5-review-role-submit
    title: "Migration 0012: the kh_review role, its grants and the submit-side definers"
    depends_on: [p4-revisions-schema]
    complexity: M
    worker_level: strong
    worker_level_reason: "Security definer functions are the authorization boundary for ingestion; a wrong check lets a key write another policy's documents"
    touches:
      - src/knowledge_hub/migrations/0012_submit_definers.sql
      - src/knowledge_hub/setup/postgres.py
      - src/knowledge_hub/settings.py
      - tests/support/pg.py
      - tests/integration/test_submit_definer.py
      - tests/integration/test_governance_rls.py
      - tests/unit/test_settings.py
      - tests/integration/test_setup_postgres.py
    brief: |
      Read first: README.md, docs/guides/deployment.md, docs/plans/109/plan.md sections 3.6, 3.7 and 3.14
      1. settings.py: `db_review_password_file: Path | None = None` (KH_DB_REVIEW_PASSWORD_FILE) next to
         `db_indexer_password_file` (lines 34-36) and the "review" entry of the DSN map (lines 182-185).
      2. Create the role kh_review (LOGIN, NOSUPERUSER, NOBYPASSRLS) in tests/support/pg.py and in
         src/knowledge_hub/setup/postgres.py exactly as kh_indexer is created there (`db_<role>_password_file`, line 33).
      3. 0012_submit_definers.sql: the kh_review grants of plan 3.6 on the objects of 0009 and 0010 (SELECT on
         kh.authority, kh.policies, kh.approvers; EXECUTE on kh.audit_put, kh.can_read, kh.caller_*); `kh.caller_policy()`
         reading the GUC `kh.policy` (missing_ok) like `kh.caller_sub()`; and kh.submit_revision,
         kh.withdraw_source_documents, kh.revision_view, kh.published_revision, kh.retire_pending with the exact checks,
         SQLSTATEs (P0K10-P0K12) and audit actions of plan 3.6 and 3.7. kh.submit_revision publishes with the policy
         rule `now` or `reduced` by setting the document row as kh.publish_revision will (plan 3.6), without queuing a job
         yet (p6 adds the job). The digest is `encode(sha256(convert_to(jsonb_build_object('sha256', sha256, 'kind', kind,
         'title', title, 'labels', labels, 'review_by', review_by, 'supersedes', supersedes, 'derived_from',
         derived_from, 'authority', authority, 'base_revision', base_revision, 'policy', policy, 'document_id',
         document_id)::text, 'UTF8')), 'hex')`.
      4. Tests (copy fixtures from tests/integration/test_rls_policies.py): tests/integration/test_submit_definer.py:
         test_derived_from_other_group_refused (same error as a missing id), test_key_policy_cannot_touch_hub_document,
         test_unchanged_content, test_publish_reduced_restore_revision, test_withdraw_source_documents_own_policy_only.
         tests/integration/test_governance_rls.py: the kh_app and kh_review grant checks of plan 3.14 that apply to
         0009-0012. tests/integration/test_setup_postgres.py: kh_review is created. tests/unit/test_settings.py: the setting.
    acceptance:
      - "Scenario 'Derived from another group is refused': test_derived_from_other_group_refused passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p6-publish-definers
    title: "Migration 0013: publish, decide and reviewer definers, index_document job kind"
    depends_on: [p5-review-role-submit]
    complexity: M
    worker_level: strong
    worker_level_reason: "kh.publish_revision is the only path to publication; approver, digest and base checks must be exact"
    touches:
      - src/knowledge_hub/migrations/0013_publish_definers.sql
      - tests/integration/test_publish_definers.py
      - tests/integration/test_governance_rls.py
    brief: |
      Read first: README.md, docs/architecture/design.md, docs/plans/109/plan.md sections 3.6, 3.7 and 3.14
      1. 0013_publish_definers.sql: extend the kind CHECK of kh.index_jobs (last set in 0007_datasets.sql:76-78) with
         'index_document'; kh.publish_revision, kh.decide_revision, kh.pending_for_reviewer exactly as plan 3.6
         (P0K12, P0K13, audit actions), EXECUTE for kh_review only. kh.publish_revision queues
         `index_document` with payload `{"revision_id": ...}`; CREATE OR REPLACE kh.submit_revision of 0012 so its
         `now` and `reduced` paths queue the same job.
      2. tests/integration/test_publish_definers.py: test_approval_with_stale_base_refused,
         test_approval_digest_mismatch_refused, test_approver_may_publish_own_proposal, test_non_approver_cannot_publish
         (answers not found), test_previous_revision_stays_published, test_withdrawn_document_disappears,
         test_other_pending_become_stale, test_audit_actor, test_publish_queues_index_document.
         tests/integration/test_governance_rls.py: test_application_role_cannot_publish.
      3. If kh_app can EXECUTE kh.publish_revision after the migration for any reason, stop with status=blocked.
    acceptance:
      - "Scenario 'Approval with a stale base is refused': test_approval_with_stale_base_refused passes"
      - "Scenario 'Approval digest mismatch is refused': test_approval_digest_mismatch_refused passes"
      - "Scenario 'Approver may publish own proposal': test_approver_may_publish_own_proposal passes"
      - "Scenario 'Application role cannot publish': test_application_role_cannot_publish passes"
      - "Scenario 'Non-approver cannot publish': test_non_approver_cannot_publish passes"
      - "Scenario 'Previous revision stays published during review': test_previous_revision_stays_published passes"
      - "Scenario 'Withdrawn document disappears': test_withdrawn_document_disappears passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p7-search-authority
    title: "Search and similar items by authority"
    depends_on: [p6-publish-definers]
    complexity: M
    touches:
      - src/knowledge_hub/search/sql.py
      - src/knowledge_hub/search/similar.py
      - src/knowledge_hub/tools/search.py
      - src/knowledge_hub/mcp/errors.py
      - src/knowledge_hub/settings.py
      - tests/support/seed.py
      - tests/integration/test_search_*.py
      - tests/integration/test_similar_items.py
      - tests/integration/test_http_e2e.py
      - tests/unit/test_search_sql.py
      - tests/unit/test_settings.py
    brief: |
      Read first: README.md, docs/guides/feeds.md, docs/plans/109/plan.md sections 3.8 and 3.10
      1. search/sql.py: remove TIERS and parse_tier_weights; SearchFilters takes `authorities: list[str]` and
         `low_authorities: list[str]`; the weight comes from a join on kh.authority (`a.weight`) instead of
         `%(tier_weights)s::jsonb ->> c.tier` (line 127); the overdue decay condition becomes `c.document_id IS NOT NULL`;
         the meta columns are renamed as plan 3.8. settings.py: remove `tier_weights` (KH_TIER_WEIGHTS).
      2. tools/search.py: the signature and hit fields of plan 3.8 (`revision` is the chunk's revision number, NULL
         until p10 fills revision_id); drop the import of tech_source_link and the tier branches (lines 17, 43-56)
         and the tier sentence of the tool description (line 156); `BELOW_MIN_AUTHORITY` in mcp/errors.py replaces
         NORMATIVE and NORMATIVE_T0A. search/similar.py answers `authority` instead of `tier`.
      3. tests/support/seed.py: seeded documents take `authority=` (default from tier), records `authority=`
         (default 'unverified'). Update the listed tests from tier to authority. New
         tests/integration/test_search_authority.py: test_default_search_ranks_by_authority_weight,
         test_only_lower_authority_items_match, test_hit_carries_authority, test_overdue_document_demoted.
      4. `grep -nw "tier" src/knowledge_hub/search src/knowledge_hub/tools/search.py` prints nothing. A test outside
         `touches` that fails on the renamed fields: stop with status=blocked and name it.
    acceptance:
      - "Scenario 'Default search ranks by authority weight': test_default_search_ranks_by_authority_weight passes"
      - "Scenario 'Only lower-authority items match': test_only_lower_authority_items_match passes"
      - "Scenario 'Hit carries authority': test_hit_carries_authority passes"
      - "Scenario 'Overdue document demoted': test_overdue_document_demoted passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p8-catalog-usage
    title: "Catalogue and usage by authority (migration 0014)"
    depends_on: [p7-search-authority]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0014_usage_authority.sql
      - src/knowledge_hub/tools/catalog.py
      - src/knowledge_hub/tools/usage.py
      - src/knowledge_hub/usage.py
      - src/knowledge_hub/mcp/server.py
      - tests/integration/test_catalog_tools.py
      - tests/integration/test_tool_usage.py
      - tests/integration/test_usage_*.py
      - tests/unit/test_usage_events.py
      - tests/unit/test_tool_schemas.py
    brief: |
      Read first: README.md, docs/plans/109/plan.md sections 3.8 and 3.10
      1. 0014_usage_authority.sql, usage.py, tools/usage.py: the renames of plan 3.8; the outranked queries
         (tools/usage.py:37,59) compare `authority = <top category>` instead of `tier = 'T0'`, the top category read
         from kh.authority (highest rank).
      2. tools/catalog.py: list_groups drops `repo` and `slack_channel`; list_repos is deleted (with its kh.repo_state
         read); new list_authority (kh:read). Register in mcp/server.py.
      3. New tests: tests/integration/test_usage_authority.py (test_search_event_stores_minimum_authority,
         test_record_outranking_authoritative_documents); test_list_groups_without_repositories in
         tests/integration/test_catalog_tools.py; update tests/unit/test_tool_schemas.py.
    acceptance:
      - "Scenario 'Search event stores minimum authority': test_search_event_stores_minimum_authority passes"
      - "Scenario 'Record outranking authoritative documents': test_record_outranking_authoritative_documents passes"
      - "Scenario 'list_groups without repositories': test_list_groups_without_repositories passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p9-key-policies
    title: "Hub keys bound to policies (migration 0015), ingest_record through the engine"
    depends_on: [p8-catalog-usage]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0015_key_policy.sql
      - src/knowledge_hub/auth/keys.py
      - src/knowledge_hub/auth/keys_cli.py
      - src/knowledge_hub/db/caller_tx.py
      - src/knowledge_hub/tools/records.py
      - src/knowledge_hub/policy/store.py
      - src/knowledge_hub/setup/governance.py
      - tests/support/seed.py
      - tests/support/principals.py
      - tests/integration/test_ingest_record.py
      - tests/integration/test_hub_keys_db.py
      - tests/integration/test_key_policies.py
      - tests/integration/test_governance_setup.py
      - tests/unit/test_hub_keys.py
      - tests/unit/test_tool_schemas.py
    brief: |
      Read first: README.md, docs/guides/feeds.md, docs/plans/109/plan.md sections 3.3, 3.6 (policy of a key), 3.7 and 3.10
      1. 0015_key_policy.sql: `api_keys.policy` (plan 3.4); drop and recreate kh.api_key_get (0006) returning policy;
         `records.policy text NOT NULL DEFAULT ''`.
      2. auth/keys.py carries `policy` on the key principal; db/caller_tx.py sets the GUC `kh.policy` for key callers.
      3. policy/store.py: `async def load_policy(conn, name) -> PolicyRow | None` and `async def load_ranks(conn) ->
         dict[str, int]`, reading kh.policies and kh.authority in the caller's transaction (never the loaded config).
      4. tools/records.py: ingest_record gains `authority=""`; evaluate with kind record; on deny call kh.audit_put
         `policy_denied` and answer the texts of plan 3.3; store authority and policy; fix the module docstring (no
         tier). Dataset mirror records keep policy '' and the lowest category.
      5. keys_cli.py: `kh key create ... --policy P`, `kh key set-policy KEY P`, `kh key list` shows the policy;
         `kh key revoke` calls kh.retire_pending. setup/governance.py: apply calls kh.retire_pending for each key whose
         policy is removed (plan 3.11).
      6. seed.py and principals.py: seeded keys get a record policy; fix the fixtures of test_ingest_record.py. New
         tests/integration/test_key_policies.py: test_key_without_policy_refused, test_key_created_with_policy,
         test_record_gets_policy_authority, test_removed_policy_denied_after_apply, test_policy_refusal_audited.
    acceptance:
      - "Scenario 'Key without a policy is refused': test_key_without_policy_refused passes"
      - "Scenario 'Key created with a policy': test_key_created_with_policy passes"
      - "Scenario 'Record gets the policy's authority': test_record_gets_policy_authority passes"
      - "Scenario 'Removed policy is denied after apply': test_removed_policy_denied_after_apply passes"
      - "Scenario 'Policy refusal is audited': test_policy_refusal_audited passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p10-revision-store-indexing
    title: "Revision blobs with verified reads, index_document job, worker without Forgejo, get_doc"
    depends_on: [p7-search-authority]
    complexity: M
    touches:
      - src/knowledge_hub/blobs/s3.py
      - src/knowledge_hub/revisions/__init__.py
      - src/knowledge_hub/revisions/store.py
      - src/knowledge_hub/revisions/text.py
      - src/knowledge_hub/propose_render.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/indexer/index_document.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/tools/docs.py
      - tests/support/blobs.py
      - tests/unit/test_blobs.py
      - tests/unit/test_revision_text.py
      - tests/integration/test_revision_store.py
      - tests/integration/test_index_document.py
      - tests/integration/test_tool_get_doc.py
      - tests/integration/test_dataset_get_doc.py
      - tests/integration/test_dataset_mirror.py
    brief: |
      Read first: README.md, docs/architecture/design.md, docs/plans/109/plan.md sections 3.5, 3.6 and 3.8
      1. blobs/s3.py: `put_new(key, data)` with `If-None-Match: *`, raising `BlobExistsError` on 412; the fake in
         tests/support/blobs.py gets the same method and a `tamper(key, data)` helper.
      2. revisions/text.py: move `check_text` from propose_render.py and add the bidirectional-control rule of plan
         3.5; propose_render.py imports it from there (keep the name importable). revisions/store.py: `submit` and
         `read_verified` with `BlobIntegrityError` as plan 3.5.
      3. indexer/index_document.py: the `index_document` handler: read the revision blob verified, chunk with
         indexer/chunker.py, insert chunks with `revision_id`, delete the document's chunks of other revisions in the
         same transaction. Register it in indexer/worker.py.
      4. deps.py: build the Worker whenever the database is configured, not only with KH_FORGEJO_URL (lines 97-108);
         the Forgejo handlers stay registered only when Forgejo is configured.
      5. tools/docs.py: get_doc of a document returns the fields of plan 3.8 (body through read_verified when the
         document has a published revision; legacy rows keep `body` until p16); delete `source_link` and
         `tech_source_link` (lines 68-80; tools/search.py stopped importing it in p7); records and dataset rows answer
         `authority` instead of `"tier": "T3"` (lines 159, 208). Update test_dataset_get_doc.py and test_dataset_mirror.py.
      6. Tests: test_tampered_blob_fails_closed (tests/integration/test_revision_store.py), test_publication_replaces_chunks
         and test_pending_revision_not_searchable (tests/integration/test_index_document.py),
         test_get_doc_returns_authority_and_revision (tests/integration/test_tool_get_doc.py), unit tests for put_new and
         the text rules.
      7. Do not edit tests/support/seed.py (p8 and p9 may run beside you); build revision fixtures inside the new test
         files. If you cannot, stop with status=blocked.
    acceptance:
      - "Scenario 'Tampered blob fails closed': test_tampered_blob_fails_closed passes"
      - "Scenario 'Publication replaces chunks': test_publication_replaces_chunks passes"
      - "Scenario 'Pending revision is not searchable': test_pending_revision_not_searchable passes"
      - "Scenario 'get_doc of a document returns authority and revision': test_get_doc_returns_authority_and_revision passes"
      - "`grep -n \"forgejo\" src/knowledge_hub/tools/docs.py` prints nothing"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p11-source-sync-tools
    title: "sync_document, withdraw_documents, list_source_documents for keys"
    depends_on: [p9-key-policies, p10-revision-store-indexing]
    complexity: M
    touches:
      - src/knowledge_hub/tools/sync.py
      - src/knowledge_hub/mcp/server.py
      - src/knowledge_hub/auth/keys.py
      - tests/integration/test_sync_document.py
      - tests/unit/test_tool_schemas.py
    brief: |
      Read first: README.md, docs/guides/feeds.md, docs/plans/109/plan.md sections 3.3, 3.5, 3.6 and 3.10
      1. tools/sync.py: the three tools of plan 3.10. sync_document: revisions.text.check_text, the policy engine with
         kind document (operation create when no document has (audience, source, source_ref), else update), then
         revisions.store.submit. withdraw_documents calls kh.withdraw_source_documents; list_source_documents reads only
         the key's policy.
      2. Register them in mcp/server.py; add them to KEY_TOOLS in auth/keys.py.
      3. tests/integration/test_sync_document.py: test_sync_unchanged_creates_no_revision,
         test_key_lists_only_own_source_documents, test_update_published_automatically,
         test_update_published_with_reduced_authority, test_update_waits_for_approval,
         test_source_deletion_withdraws_document, test_sync_source_outside_scope_refused.
    acceptance:
      - "Scenario 'Sync of an unchanged document creates no revision': test_sync_unchanged_creates_no_revision passes"
      - "Scenario 'Key lists only its own source documents': test_key_lists_only_own_source_documents passes"
      - "Scenario 'Update published automatically': test_update_published_automatically passes"
      - "Scenario 'Update published with reduced authority': test_update_published_with_reduced_authority passes"
      - "Scenario 'Update waits for approval': test_update_waits_for_approval passes"
      - "Scenario 'Source deletion withdraws the document': test_source_deletion_withdraws_document passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p12-review-foundation
    title: "Review settings, the kh_review pool and the shared Signer"
    depends_on: [p9-key-policies, p10-revision-store-indexing]
    complexity: S
    touches:
      - src/knowledge_hub/websession.py
      - src/knowledge_hub/panel/session.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/db/pool.py
      - tests/unit/test_settings.py
      - tests/unit/test_panel_session.py
      - tests/unit/test_websession.py
    brief: |
      Read first: README.md, docs/guides/deployment.md, docs/plans/109/plan.md section 3.9
      1. Move the Signer class from panel/session.py to src/knowledge_hub/websession.py; panel/session.py imports it.
         tests/unit/test_import_boundary.py must stay green unchanged; if not, stop with status=blocked.
      2. settings.py: `review_key_file` (KH_REVIEW_KEY_FILE), `review_session_minutes` (KH_REVIEW_SESSION_MINUTES,
         default 60, range 5-60), the property `review_enabled`, and the start-up rule and error text of plan 3.9
         (with `db_review_password_file` from p5).
      3. db/pool.py: a `review` pool (max_size 4) opened only when `review_enabled`.
      4. Tests: test_review_page_partly_configured (tests/unit/test_settings.py), tests/unit/test_websession.py
         (sign and verify per purpose, expiry), tests/unit/test_panel_session.py stays green.
    acceptance:
      - "Scenario 'Review page partly configured': test_review_page_partly_configured passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p13-review-page-read
    title: "Review page: sign-in, list and detail (read only)"
    depends_on: [p12-review-foundation]
    complexity: M
    worker_level: strong
    worker_level_reason: "A new authenticated surface on the public host; session, cookie and escaping mistakes are security bugs"
    touches:
      - src/knowledge_hub/review/__init__.py
      - src/knowledge_hub/review/auth.py
      - src/knowledge_hub/review/app.py
      - src/knowledge_hub/review/render.py
      - src/knowledge_hub/review/static/review.css
      - src/knowledge_hub/auth/hostguard.py
      - src/knowledge_hub/app.py
      - src/knowledge_hub/deps.py
      - tests/unit/test_review_render.py
      - tests/integration/test_review_page.py
    brief: |
      Read first: README.md, docs/guides/deployment.md, docs/plans/109/plan.md section 3.9
      1. review/auth.py, review/app.py (GET routes only), review/render.py and review/static/review.css exactly as plan
         3.9; the decision form is rendered with its csrf field (the POST arrives in p14).
      2. auth/hostguard.py: add "/review/" to PREFIXES (line 19) and "/review" to the exact public paths.
      3. app.py mounts the routes and deps.py holds the review pool and directory snapshot reader, only when
         `settings.review_enabled`.
      4. tests/integration/test_review_page.py: test_review_page_requires_sign_in, test_approver_sees_only_own_groups,
         test_review_body_shown_as_text, test_review_headers, test_guard_does_not_admit_reviewx;
         tests/unit/test_review_render.py for escaping, shown control characters and truncation.
    acceptance:
      - "Scenario 'Review page requires sign-in': test_review_page_requires_sign_in passes"
      - "Scenario 'Approver sees only own groups' proposals': test_approver_sees_only_own_groups passes"
      - "Scenario 'Review body shown as text': test_review_body_shown_as_text passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p14-review-page-actions
    title: "Review page decisions: approve, reject, request changes"
    depends_on: [p13-review-page-read]
    complexity: S
    worker_level: strong
    worker_level_reason: "The POST path publishes knowledge; Origin, CSRF and digest binding must be exact"
    touches:
      - src/knowledge_hub/review/actions.py
      - src/knowledge_hub/review/app.py
      - tests/integration/test_review_actions.py
    brief: |
      Read first: README.md, docs/plans/109/plan.md sections 3.6 and 3.9
      1. review/actions.py: `POST /review/{rev}/decision` with every POST rule of plan 3.9, calling kh.publish_revision
         or kh.decide_revision through the review pool with the GUCs of plan 3.9; P0K12 answers
         "this proposal changed or is outdated; reload", P0K13 answers 404. `POST /review/logout`. Route both in review/app.py.
      2. tests/integration/test_review_actions.py: test_cross_site_approval_refused (wrong Origin, wrong Sec-Fetch-Site,
         wrong csrf: 403, nothing changes), test_approve_publishes, test_reject, test_request_changes, test_stale_digest_reloads.
    acceptance:
      - "Scenario 'Cross-site approval is refused': test_cross_site_approval_refused passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p15-propose-revisions
    title: "propose_doc and propose_withdrawal create revisions"
    depends_on: [p11-source-sync-tools, p14-review-page-actions]
    complexity: M
    touches:
      - src/knowledge_hub/tools/propose.py
      - src/knowledge_hub/tools/propose_deletion.py
      - src/knowledge_hub/tools/propose_withdrawal.py
      - src/knowledge_hub/propose_render.py
      - src/knowledge_hub/mcp/server.py
      - src/knowledge_hub/auth/bearer.py
      - src/knowledge_hub/auth/keys.py
      - tests/integration/test_propose_doc.py
      - tests/integration/test_propose_doc_deletion.py
      - tests/integration/test_propose_withdrawal.py
      - tests/integration/test_archive_tools.py
      - tests/unit/test_bearer_middleware.py
      - tests/unit/test_propose_render.py
      - tests/unit/test_tool_schemas.py
    brief: |
      Read first: README.md, docs/plans/109/plan.md sections 3.3, 3.6, 3.9 and 3.10
      1. tools/propose.py: the signature and answers of plan 3.10 under the group's people policy, through
         revisions.store.submit; no Forgejo call and no import of knowledge_hub.forgejo. `review_url` is
         `<KH_PUBLIC_URL>/review/<rev>` when `settings.review_enabled`, else "".
      2. Delete tools/propose_deletion.py; tools/propose_withdrawal.py keeps its guards (plan 3.10) and submits a
         revision of kind `withdraw`.
      3. auth/bearer.py WRITE_TOOLS and auth/keys.py KEY_TOOLS per plan 3.10. propose_render.py keeps only what
         admin/move.py imports (grep it); tests/unit/test_propose_render.py follows.
      4. Rewrite tests/integration/test_propose_doc.py; delete test_propose_doc_deletion.py; write
         test_propose_withdrawal.py. Tests: test_proposal_creates_pending_revision,
         test_proposal_with_outdated_base_refused, test_withdrawal_proposal, test_proposal_with_control_characters_refused,
         test_read_only_token_cannot_propose (tests/unit/test_bearer_middleware.py), test_archived_group_documents_hidden
         (tests/integration/test_archive_tools.py).
    acceptance:
      - "Scenario 'Proposal creates a pending revision': test_proposal_creates_pending_revision passes"
      - "Scenario 'Proposal with outdated base is refused': test_proposal_with_outdated_base_refused passes"
      - "Scenario 'Withdrawal proposal': test_withdrawal_proposal passes"
      - "Scenario 'Proposal with control characters is refused': test_proposal_with_control_characters_refused passes"
      - "Scenario 'Read-only token cannot propose': test_read_only_token_cannot_propose passes"
      - "Scenario 'Archived group's documents are hidden': test_archived_group_documents_hidden passes"
      - "`grep -rln \"forgejo\" src/knowledge_hub/tools` prints nothing"

  - id: p16-knowledge-migrate
    title: "kh knowledge migrate --plan and --apply"
    depends_on: [p15-propose-revisions]
    complexity: M
    touches:
      - src/knowledge_hub/knowledge/__init__.py
      - src/knowledge_hub/knowledge/migrate.py
      - src/knowledge_hub/knowledge/cli.py
      - src/knowledge_hub/cli.py
      - tests/integration/test_knowledge_migrate.py
    brief: |
      Read first: README.md, docs/guides/runbook.md, docs/plans/109/plan.md section 3.12
      1. knowledge/migrate.py: `plan(conn, cfg) -> MigrationPlan` and `apply(conn, blobs, cfg) -> tuple[int, int]` exactly
         as plan 3.12 step 3, one transaction per document, idempotent, with the printed texts of 3.12.
      2. knowledge/cli.py, routed as `kh knowledge migrate --plan|--apply` in cli.py; it connects as kh_indexer.
      3. tests/integration/test_knowledge_migrate.py: test_migration_imports_documents_as_revision_1 (T0 and T0a rows,
         body in S3 with the SHA-256 verified, chunks kept with revision_id set), test_migration_is_idempotent,
         test_apply_refuses_missing_policy.
    acceptance:
      - "Scenario 'Migration imports documents as revision 1': test_migration_imports_documents_as_revision_1 passes"
      - "Scenario 'Migration is idempotent': test_migration_is_idempotent passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p17-admin-governance
    title: "kh authority set, kh reindex, kh move through definers, document purge (migration 0016)"
    depends_on: [p16-knowledge-migrate]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0016_admin_definers.sql
      - src/knowledge_hub/admin/authority_cmd.py
      - src/knowledge_hub/admin/reindex_cmd.py
      - src/knowledge_hub/admin/move.py
      - src/knowledge_hub/admin/cli.py
      - src/knowledge_hub/cli.py
      - src/knowledge_hub/jobs/daily.py
      - src/knowledge_hub/settings.py
      - tests/integration/test_admin_authority.py
      - tests/integration/test_admin_move_doc.py
      - tests/integration/test_admin_move_record.py
      - tests/integration/test_daily.py
      - tests/integration/test_reindex.py
      - tests/unit/test_admin_move_cmd.py
      - tests/unit/test_settings.py
    brief: |
      Read first: README.md, docs/guides/runbook.md, docs/plans/109/plan.md sections 3.6, 3.7 and 3.11
      1. 0016_admin_definers.sql: kh.set_authority, kh.move_document, kh.documents_purge exactly as plan 3.6.
      2. admin/move.py: documents move through kh.move_document; remove the Forgejo path (`deps.forgejo_bot` at about
         line 71, `ForgejoError` at about lines 10, 198 and 220) and the tier fields (lines 53, 76-136): answers carry
         `authority`.
      3. admin/authority_cmd.py (`kh authority set ID CATEGORY --by EMAIL`) and admin/reindex_cmd.py
         (`kh reindex [--doc ID] [--check]`, printing `queued <n>`; an invalid kh.yaml prints the config error and exits
         2), wired in admin/cli.py and in the command tuple of cli.py (about line 171).
      4. settings.py: `document_purge_days` (KH_DOCUMENT_PURGE_DAYS, default 90, 1-3650); jobs/daily.py runs
         kh.documents_purge after the record purge and deletes the returned blob keys.
      5. Tests: test_administrator_sets_authority (tests/integration/test_admin_authority.py),
         test_document_move_keeps_its_id (tests/integration/test_admin_move_doc.py), test_withdrawn_document_purged_by_daily
         (tests/integration/test_daily.py), test_reindex_of_a_document and test_reindex_with_invalid_settings
         (tests/integration/test_reindex.py).
    acceptance:
      - "Scenario 'Administrator sets authority': test_administrator_sets_authority passes"
      - "Scenario 'Document move keeps its id': test_document_move_keeps_its_id passes"
      - "Scenario 'Withdrawn document purged by kh daily': test_withdrawn_document_purged_by_daily passes"
      - "Scenario 'Reindex of a document': test_reindex_of_a_document passes"
      - "Scenario 'Reindex with invalid settings': test_reindex_with_invalid_settings passes"
      - "`grep -n \"forgejo\" src/knowledge_hub/admin/move.py` prints nothing"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p18-approvers-sync-panel-api
    title: "Directory approvers in kh.approvers, panel /api/authority and /api/policies"
    depends_on: [p16-knowledge-migrate]
    complexity: S
    touches:
      - src/knowledge_hub/policy/approvers.py
      - src/knowledge_hub/setup/governance.py
      - src/knowledge_hub/directory/sync.py
      - src/knowledge_hub/panel/api_read.py
      - tests/unit/test_policy_approvers.py
      - tests/integration/test_directory_sync_db.py
      - tests/unit/test_panel_read_api.py
    brief: |
      Read first: README.md, docs/guides/runbook-identity.md, docs/plans/109/plan.md sections 3.4 and 3.11
      1. policy/approvers.py: `effective_approvers(cfg, snapshot) -> dict[str, set[str]]` (audience -> emails): the
         group's static approvers mapped through `people`, plus the snapshot's directory approvers of the group (the
         same source the review page uses, plan 3.9). setup/governance.py uses it with the stored snapshot (or none).
      2. directory/sync.py: after a snapshot is stored, call kh.approvers_put with `effective_approvers` (as
         kh_indexer). A stale snapshot writes static approvers only.
      3. panel/api_read.py: `/api/authority` and `/api/policies` (with `in_sync` from kh.governance_state vs the
         digest of the loaded kh.yaml); the panel reads the database only.
      4. Tests: tests/unit/test_policy_approvers.py; test_directory_approver_can_publish in
         tests/integration/test_directory_sync_db.py; test_policies_api_reports_drift in tests/unit/test_panel_read_api.py.
    acceptance:
      - "Scenario 'Policies API reports drift': test_policies_api_reports_drift passes"
      - "`.venv/bin/python -m pytest -q -k approver` passes"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p19-remove-git-indexing
    title: "Remove the webhook, Git sync, tech indexing and rebuild from kh serve and kh"
    depends_on: [p17-admin-governance, p18-approvers-sync-panel-api]
    complexity: M
    touches:
      - src/knowledge_hub/indexer/sync.py
      - src/knowledge_hub/indexer/sync_plan.py
      - src/knowledge_hub/indexer/sync_chunks.py
      - src/knowledge_hub/indexer/webhook.py
      - src/knowledge_hub/indexer/tech_docs.py
      - src/knowledge_hub/indexer/supersede.py
      - src/knowledge_hub/indexer/rebuild.py
      - src/knowledge_hub/indexer/frontmatter.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/auth/webhook_hmac.py
      - src/knowledge_hub/jobs/rebuild_queue.py
      - src/knowledge_hub/jobs/requeue.py
      - src/knowledge_hub/panel/pipeline_ops.py
      - src/knowledge_hub/metrics.py
      - src/knowledge_hub/app.py
      - src/knowledge_hub/cli.py
      - src/knowledge_hub/deps.py
      - tests/unit/test_webhook_hmac.py
      - tests/unit/test_sync_plan.py
      - tests/unit/test_tech_docs.py
      - tests/unit/test_frontmatter.py
      - tests/unit/test_supersede.py
      - tests/unit/test_cli_lint.py
      - tests/unit/test_cli_rebuild.py
      - tests/unit/test_panel_inproc_ops.py
      - tests/integration/test_sync.py
      - tests/integration/test_sync_chunks.py
      - tests/integration/test_sync_regroup.py
      - tests/integration/test_sync_tech.py
      - tests/integration/test_webhook_worker.py
      - tests/integration/test_tech_poll.py
      - tests/integration/test_rebuild.py
      - tests/integration/test_rebuild_queue.py
      - tests/integration/test_panel_pipeline_ops.py
      - tests/integration/test_wiring.py
      - tests/integration/test_archive_indexing.py
      - tests/support/tech.py
    brief: |
      Read first: README.md, docs/architecture/design.md, docs/plans/109/plan.md sections 2 and 3.16
      1. Delete indexer/sync.py, sync_plan.py, sync_chunks.py, webhook.py, tech_docs.py, supersede.py, rebuild.py,
         auth/webhook_hmac.py, jobs/rebuild_queue.py and the tests that exist only for them. Delete
         indexer/frontmatter.py only if `grep -rn "indexer.frontmatter" src` shows no importer outside the deleted set
         after step 3; otherwise keep it and say so in the report.
      2. app.py: remove `/webhooks/forgejo` and its PUBLIC_PATHS entry. deps.py: remove the webhook and sync handlers
         (the Forgejo client itself goes in p20). indexer/worker.py and jobs/requeue.py: remove the `git_push` job kind.
         metrics.py: remove the webhook and forgejo_error metrics (lines 19, 61, 104).
      3. cli.py: remove `kh lint`, `kh rebuild`, `kh check` (lines 79-144) and their imports.
         panel/pipeline_ops.py: remove `repo.rebuild` and the rebuild_queue import; keep requeue operations that remain.
      4. tests/integration/test_wiring.py: the app starts with no KH_FORGEJO_* or webhook setting. Fix
         test_archive_indexing.py and test_panel_*ops tests that used the deleted paths.
      5. A remaining importer of a deleted module outside `touches`: stop with status=blocked and name it.
    acceptance:
      - "`grep -rln \"webhook\\|rebuild_queue\\|indexer.sync\" src/knowledge_hub` prints nothing"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p20-remove-forgejo-admin
    title: "Remove the forgejo package, forge setup steps and kh repo"
    depends_on: [p19-remove-git-indexing]
    complexity: M
    touches:
      - src/knowledge_hub/forgejo/**
      - src/knowledge_hub/setup/forgejo.py
      - src/knowledge_hub/setup/tech.py
      - src/knowledge_hub/setup/steps.py
      - src/knowledge_hub/setup/cli.py
      - src/knowledge_hub/admin/repos_cmd.py
      - src/knowledge_hub/admin/apply.py
      - src/knowledge_hub/admin/persons_cmd.py
      - src/knowledge_hub/admin/groups_cmd.py
      - src/knowledge_hub/admin/cli.py
      - src/knowledge_hub/mcp/server.py
      - src/knowledge_hub/deps.py
      - tests/unit/test_forgejo_*.py
      - tests/unit/test_setup_forgejo.py
      - tests/unit/test_admin_repos_cmd.py
      - tests/unit/test_admin_apply.py
      - tests/unit/test_setup_steps.py
      - tests/unit/test_setup_cli.py
      - tests/unit/test_setup_membership.py
      - tests/unit/test_admin_groups_cmd.py
      - tests/unit/test_import_boundary.py
      - tests/integration/test_setup_tech.py
      - tests/integration/test_setup_labels_tech.py
      - tests/integration/test_admin_groups.py
      - tests/support/forgejo_fake.py
      - tests/support/forgejo_admin_fake.py
    brief: |
      Read first: README.md, docs/guides/runbook.md, docs/plans/109/plan.md section 3.11
      1. Delete src/knowledge_hub/forgejo/ (all of it), setup/forgejo.py, setup/tech.py, admin/repos_cmd.py and their
         tests and fakes; remove `kh repo` from admin/cli.py.
      2. setup/steps.py and setup/cli.py: the steps postgres, labels, governance, ollama, s3.
      3. admin/apply.py: remove ForgejoStep and `Steps.forgejo` (lines 18, 59-60). admin/persons_cmd.py: remove the
         `steps.forgejo().sync_group` call (line 37). admin/groups_cmd.py: `kh group add` creates no repository or
         forge team. mcp/server.py: remove `forgejo_bot` (line 29). deps.py: remove the Forgejo client.
      4. tests/unit/test_import_boundary.py: drop the forgejo.admin entry only.
      5. Tests: test_setup_has_no_forgejo_step (tests/unit/test_setup_steps.py), test_group_add_without_forge_account
         (tests/integration/test_admin_groups.py).
    acceptance:
      - "Scenario 'Setup has no forgejo step': test_setup_has_no_forgejo_step passes"
      - "Scenario 'Group add without a forge account': test_group_add_without_forge_account passes"
      - "`test ! -e src/knowledge_hub/forgejo` succeeds"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p21-remove-forgejo-config-panel
    title: "Remove Forgejo settings, repo config keys and the panel Repos tab"
    depends_on: [p20-remove-forgejo-admin]
    complexity: M
    touches:
      - src/knowledge_hub/config.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/admin/yamledit.py
      - src/knowledge_hub/admin/ops.py
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/panel/api_ops.py
      - src/knowledge_hub/panel/ops.py
      - src/knowledge_hub/panel/health.py
      - src/knowledge_hub/panel/static/**
      - deploy/kh.example.yaml
      - deploy/compose.example.yaml
      - tests/unit/test_config.py
      - tests/unit/test_settings.py
      - tests/unit/test_admin_yamledit.py
      - tests/unit/test_admin_ops.py
      - tests/unit/test_panel_*.py
      - tests/unit/test_deploy_files.py
      - tests/integration/test_panel_health_db.py
      - tests/integration/test_panel_datasets.py
    brief: |
      Read first: README.md, docs/reference/configuration.md, docs/plans/109/plan.md sections 3.11 and 3.12
      1. config.py: delete forgejo_web_url, bot_login, indexer_login, tech_org, tech_repos, GroupConfig.repo and
         slack_channel; a group with a `repo` key fails with a config error naming repo (extra=forbid as today).
         settings.py: delete every KH_FORGEJO_* and KH_WEBHOOK_* setting. admin/yamledit.py and admin/ops.py: no repo.
      2. Panel: remove the Repos tab (static files), `repo.*` operations; add the operation `documents.reindex` (runs
         `kh reindex`); the groups view drops repo and Slack channel; panel/health.py drops kh.index_alerts and
         kh.repo_state checks.
      3. deploy files: remove the Forgejo service, variables and secrets; add KH_DB_REVIEW_PASSWORD_FILE and
         KH_REVIEW_KEY_FILE as commented secrets.
      4. Tests: test_removed_key_refused (tests/unit/test_config.py), test_defaults_without_forgejo
         (tests/unit/test_settings.py), test_repo_rebuild_is_unknown (tests/unit/test_panel_ops.py).
    acceptance:
      - "Scenario 'Removed key is refused': test_removed_key_refused passes"
      - "Scenario 'Defaults without Forgejo': test_defaults_without_forgejo passes"
      - "Scenario 'repo.rebuild is unknown': test_repo_rebuild_is_unknown passes"
      - "`grep -rni \"forgejo\" src/knowledge_hub/config.py src/knowledge_hub/settings.py src/knowledge_hub/panel deploy` prints nothing"

  - id: p22-git-connector
    title: "scripts/kh_git_sync.py push connector"
    depends_on: [p11-source-sync-tools]
    complexity: S
    touches:
      - scripts/kh_git_sync.py
      - tests/unit/test_kh_git_sync.py
    brief: |
      Read first: README.md, docs/guides/feeds.md, docs/plans/109/plan.md sections 3.1 (Git sources) and 3.10
      1. scripts/kh_git_sync.py: standard library only (urllib, json, subprocess); arguments `--hub URL --repo NAME
         --dir DIR [--dir DIR] --key-file PATH`; reads the key from the file (never an argument or variable);
         `git rev-parse HEAD`; calls list_source_documents, sync_document for each Markdown file whose SHA-256 differs,
         withdraw_documents for refs whose file is gone; source `git:<repo>`; exits 1 on any refused call.
      2. tests/unit/test_kh_git_sync.py with a fake MCP endpoint (http.server in a thread):
         test_git_connector_withdraws_deleted_files, test_unchanged_file_not_sent, test_key_read_from_file.
    acceptance:
      - "Scenario 'Git connector withdraws deleted files': test_git_connector_withdraws_deleted_files passes"
      - "`.venv/bin/python -m pytest -q -m unit` passes"

  - id: p23-drop-git
    title: "Migration 0017: drop git columns, tier and repo state; governance columns NOT NULL"
    depends_on: [p21-remove-forgejo-config-panel, p22-git-connector]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0017_drop_git.sql
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/panel/stats.py
      - src/knowledge_hub/setup/postgres.py
      - tests/**
    brief: |
      Read first: README.md, docs/plans/109/plan.md sections 3.4 and 3.12
      1. 0017_drop_git.sql: first the guard of plan 3.12 step 2 with its exact error text; then drop the columns,
         tables and job kind listed in plan 3.4 "Dropped in p23", the tier_authority_sync trigger of 0009 and the
         `state` default of 0011; set documents.source, source_ref, policy NOT NULL and the records policy CHECK of plan
         3.4; recreate the chunk trigger functions without tier.
      2. indexer/worker.py: the record chunk insert (about line 125) stops writing tier. panel/stats.py: group by
         authority instead of tier. setup/postgres.py: drop grants on kh.repo_state and kh.index_alerts.
      3. tests: tests/support/seed.py stops writing tier, repo, path, commit_sha, blob_sha; fix every test that uses
         them. tests/integration/test_migration_0017.py: test_guard_refuses_unmigrated_documents, test_columns_dropped.
      4. `grep -rnwE "tier|commit_sha|blob_sha|repo_state|index_alerts" src/knowledge_hub --include=*.py` must print
         nothing; a hit in a file outside `touches`: stop with status=blocked and name it.
    acceptance:
      - "`.venv/bin/python -m pytest -q -k migration_0017` passes"
      - "`grep -rnw \"tier\" src/knowledge_hub --include=*.py` prints nothing"
      - "`.venv/bin/python -m pytest -q` passes"

  - id: p24-docs
    title: "Guides and reference for the new model"
    depends_on: [p23-drop-git]
    complexity: M
    touches:
      - README.md
      - docs/architecture/design.md
      - docs/guides/deployment.md
      - docs/guides/feeds.md
      - docs/guides/runbook.md
      - docs/guides/runbook-identity.md
      - docs/guides/governance.md
      - docs/reference/configuration.md
      - tests/unit/test_docs_links.py
    brief: |
      Read first: README.md, docs/README.md, docs/plans/109/plan.md sections 3 and 5
      1. docs/guides/governance.md (new): authority categories, policies with one example per publication mode
         (automatic records from n8n, a trusted Drive folder, people with approval), the review page, kh audit list.
      2. docs/guides/feeds.md: the new tool contract (min_authority, authority, sync_document, withdraw_documents,
         scripts/kh_git_sync.py). docs/guides/deployment.md: KH_DB_REVIEW_PASSWORD_FILE, KH_REVIEW_KEY_FILE, the kh_review
         role, no Forgejo. docs/guides/runbook.md: the cut-over of plan 3.12, kh reindex, kh audit list, kh authority set.
         docs/guides/runbook-identity.md: approvers come from kh.yaml and the directory, no forge accounts.
         docs/reference/configuration.md: every new and removed key and setting. docs/architecture/design.md: replace
         the Forgejo, tier and webhook sections; add the rejected options of plan 3.1 to "Rejected alternatives".
      3. README.md: rewrite the sections "The three tiers" (as authority categories), "Tools" (plan 3.10) and
         "The `kh` commands" (plan 3.11).
      4. Do not edit docs/README.md, docs/architecture.md or docs/architecture.svg. Report
         `docs-changed: added docs/guides/governance.md`.
    acceptance:
      - "`.venv/bin/python -m pytest -q -k docs_links` passes"
      - "`test -f docs/guides/governance.md` succeeds"
      - "`grep -rniE \"forgejo|T0a\" docs/guides docs/reference README.md` prints only lines in docs/guides/runbook.md"

  - id: p25-retirement
    title: "Archive the spec and architecture changes, index row, changelog"
    depends_on: [p24-docs]
    complexity: S
    touches:
      - openspec/**
      - sysml/**
      - docs/architecture.md
      - docs/architecture.svg
      - docs/README.md
      - CHANGELOG.md
    brief: |
      Read first: README.md, docs/README.md, docs/plans/109/deviations.md
      Spec (in this order):
      1. Reconcile openspec/changes/unified-knowledge-model/ with docs/plans/109/deviations.md so the deltas describe
         what was built.
      2. `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs` must exit 0; otherwise
         stop with status=blocked (main changed the specs, so a MODIFIED block may be stale).
      3. `tld ops spec archive --profile .tld/toolkit.yaml unified-knowledge-model`.
      4. `tld ops spec validate --profile .tld/toolkit.yaml` must exit 0.
      5. `grep -rn "TBD" openspec/specs` must print nothing.
      6. Commit the moved change and the updated specs.
      Architecture (in this order):
      7. Reconcile sysml/changes/unified-knowledge-model/ with the deviations file.
      8. `tld ops sysml archive --profile .tld/toolkit.yaml unified-knowledge-model`; a `changed since` finding means
         another plan changed a file this change replaces: stop with status=blocked and name the file.
      9. `tld ops sysml check --profile .tld/toolkit.yaml` and `tld ops sysml render --check --profile .tld/toolkit.yaml`
         must exit 0.
      10. Commit the moved change, the model and the drawn docs. A conflict in docs/architecture.md or
          docs/architecture.svg after a merge of origin/main is resolved by `tld ops sysml render --profile
          .tld/toolkit.yaml`, never by hand.
      Index and changelog:
      11. docs/README.md: add the row for docs/guides/governance.md; fix rows that name Forgejo, tiers or repositories;
          run `tld ops docs-index check --profile .tld/toolkit.yaml` until it exits 0.
      12. CHANGELOG.md under `## [Unreleased]`: Added (authority categories, ingestion policies, revisions, review
          page, sync tools, kh audit/authority/reindex/knowledge migrate), Changed (search min_authority, hit fields,
          propose_doc answer), Removed (Forgejo, tiers, list_repos, propose_doc_deletion, kh lint/rebuild/check/repo),
          a Breaking note pointing at docs/guides/runbook.md for the cut-over.
    acceptance:
      - "Archived change: `test ! -e openspec/changes/unified-knowledge-model` and `test ! -e sysml/changes/unified-knowledge-model` succeed"
      - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0"
      - "`tld ops sysml check --profile .tld/toolkit.yaml` exits 0"
      - "Added part def HubRuntime::Governance and HubRuntime::ReviewPage, removed part def Adapters::ForgejoClient: `grep -n \"part def Governance\\|part def ReviewPage\" sysml/model/*.sysml` prints two lines and `grep -rn \"ForgejoClient\" sysml/model` prints nothing"
      - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
```
