# Knowledge hub design

The hub gives agents one MCP interface over knowledge of different authority: documents with revisions, raw records and datasets.
Every result carries its authority category and is filtered by the caller's groups inside Postgres, by row-level security, not in Python.
n8n is the only way knowledge enters; trust is an attribute set by an ingestion policy and by approvers, never by format or path.
This document records the decisions as built, the alternatives that were rejected and the residuals the owner accepted.

## Authority, groups and sources

| Item | Stored in | Written by | Published |
|---|---|---|---|
| Document | `kh.documents` and immutable revisions `kh.document_revisions`, text in S3 | `sync_document` under the key's policy | at once (`publish: auto`) or when an approver approves |
| Record | `kh.records`, body in S3 | `ingest_record` under the key's policy | at once, never at the top authority |
| Dataset row | `kh_data.<dataset>` and a mirror record | `upsert_rows` | at once, lowest authority |

- A **group** is a name matching `^[a-z0-9][a-z0-9_-]{0,62}$`. It is the audience stored on rows and the audience name a hub key carries.
- An **authority category** is a name, a rank (1 to 100, unique) and a weight; `kh.yaml` defines up to 10 and the defaults are `authoritative` (3, 1.0), `reference` (2, 0.7) and `unverified` (1, 0.4). The category with the highest rank is the top one. The applied copy is `kh.authority`; documents, records and chunks reference it by name.
- A **label** matches `^[a-z0-9][a-z0-9_.:-]{0,62}$` (`product:ember` is legal), is defined in `kh.yaml` and stored in `kh.labels`. Label names are visible to every caller; do not put secrets in them.
- An **archived group** (`archived: true` in `kh.yaml`) acts as removed without deleting data: nobody holds it, so its documents and records are hidden, writes into it are refused and a policy cannot name it. The state lives in `kh.yaml` and the hub reads it at start.
- An **archived label** (a name under `archived_labels`) vanishes from `list_labels`, from result labels and from search filters, and writes using it fail with `unknown label`. The label stays in `kh.labels`.
- Tools return the ids `doc:<uuid>` and `rec:<uuid>`. `search` takes `min_authority` (empty means the lowest rank) and `authority` (a list); a hit's score is multiplied by its category's weight.

## Authority and policies

- **Policies.** `policies:` in `kh.yaml` binds a group, a kind (`record` or `document`), sources, scope prefixes, content types, a default and a maximum authority, labels, operations, and the publication mode: `publish` (`auto` or `approval`) for new documents, `on_update` (`publish`, `publish_reduced`, `approval`) for changed ones, `on_source_delete`, and the approver group. Every hub key is bound to at most one policy (`kh.api_keys.policy`). A key without a policy writes nothing: deny by default.
- **Hard rules at load time.** A record policy publishes automatically and its maximum is below the top rank; a document policy that publishes automatically (new or changed) has a maximum below the top rank; no two policies share `(group, source)`. So nothing reaches the top authority without a person, and a policy cannot take over another policy's source.
- **Database copy.** `kh.yaml` is the administrator's file; `kh setup apply` (governance step) writes `kh.authority`, `kh.policies`, the digest in `kh.governance_state` and the effective approvers `kh.approvers`, as `kh_migrator` only. The hub reads the policy from the table at every write, never from the loaded file, so a missing row means deny and there is no gap between a restart and an apply. `kh setup plan` and the panel's `/api/policies` report drift.
- **Enforcement twice.** Python (`policy/engine.py`, pure) evaluates the whole policy and answers a fixed text (`no ingestion policy permits this write`, or `authority above the policy maximum`), and audits `policy_denied` with the reason. The definer functions re-check the invariants: the policy row, the caller type, source and scope, authority rank, supersede and derive links, state transitions, approver and digest.
- **Revisions.** A document is a row plus immutable revisions. `kh.submit_revision` stores a revision as `pending` with a digest over the exact content, metadata and requested authority, and the policy's rule publishes it in the same call or leaves it. An identical resubmission answers `unchanged`. `publish_reduced` publishes a changed document at `reduced_authority` and queues a second revision that restores the requested one.
- **Approval.** `kh.publish_revision` and `kh.decide_revision` are granted to the database role `kh_review` only. The caller (`u:<email>`) must be in `kh.approvers` for the policy's approver group, the digest must equal the one shown, and the revision must still sit on the published base; otherwise it is refused (a stale proposal answers P0K12 and is not marked stale by that refusal). Publishing retires the previous revision, marks other pending revisions on the same base stale, swaps the document's fields and queues an `index_document` job. Submitters are keys and approvers are people, so they are never the same actor; there is no four-eyes rule.
- **Integrity.** A revision blob is stored once under `docs/<document uuid>/<revision uuid>/<sha256>` for a published document; a revision of a never-published draft may carry a different uuid in its key (`If-None-Match: *`), and every read goes through `read_verified`, which refuses bytes whose SHA-256 differs from the row. The blob key is built by the hub; the definer does not tie it to the document and revision.
- **Withdrawal and purge.** `withdraw_documents` (and `on_source_delete: withdraw`) marks a document `withdrawn` and deletes its chunks in the same transaction; a withdrawn document cannot be synced again. `kh daily` deletes withdrawn documents after `KH_DOCUMENT_PURGE_DAYS` with their revisions and blobs.
- **Audit.** `kh.audit_events` is append-only: no role has UPDATE or DELETE, and rows are inserted only inside definer functions, with the actor taken from the session. `detail` never holds content. `kh audit list` reads it as `kh_indexer`.
- **Setting authority by hand.** `kh authority set` changes one document or record as an administrator through `kh.set_authority`; it is audited. A record that mirrors a dataset row is fixed at the lowest category.

### The review page

- **Where.** `kh serve` serves `/review` on the public host, only when the sign-in settings, `KH_REVIEW_KEY_FILE` and `KH_DB_REVIEW_PASSWORD_FILE` are all set. Setting the key file without the password file stops start-up; the password file alone leaves the page off.
- **Sign-in.** The same upstream OIDC flow as the panel (PKCE, state, nonce, no `next` parameter, the callback answers 200 with a meta refresh), with the hub's `KH_OIDC_*` client and the redirect URI `<KH_PUBLIC_URL>/review/callback`, which the operator registers at the provider. The flow cookie lasts 600 seconds; the session cookie `__Host-kh_review` (HttpOnly, Secure, SameSite Strict) holds the email and issue time and lives `KH_REVIEW_SESSION_MINUTES`.
- **Authorisation.** Every request re-resolves the person's approver groups from the effective membership (static `kh.yaml` plus a fresh directory snapshot, failing closed as in "Directory"), and the database checks `kh.approvers` again. A revision outside the person's groups answers 404.
- **Requests.** A POST needs `Origin` equal to the origin of `KH_PUBLIC_URL`, `Sec-Fetch-Site: same-origin` when sent, a form content type and a token bound to the session, the person, the revision and the digest, compared in constant time; any failure answers 403 with an empty body. Responses carry a content security policy with no script and no inline style, `X-Frame-Options: DENY`, `no-store`, no referrer and `nosniff`. HTML is built with an escaping helper only, and control and format characters in the text are shown as marks.
- **Roles.** The page decides through a separate pool as `kh_review`, because `kh_app` sets its own GUCs and a GUC is no boundary. This protects against defects in the MCP path, not against a compromised process.

## Access model

- **Credentials.** Two credential types reach `/mcp`: a hub key (`khk_`, for n8n and other workflows) and an OAuth access token (`kha_`, for people through Claude). In development `KH_DEV_IDENTITY` stands in when no `Authorization` header is sent. The verified email of the hub's own sign-in is the identity of a person; PrivacyFence plays no part (see "Sign-in, OAuth and keys").
- **Resolution.** `CallerMiddleware` resolves the caller's groups at every request. A `claude_client` holds the groups of the effective membership in which a member's email equals the token's, in lower case. The effective membership is the static `people` and group lists of `kh.yaml` plus the directory snapshot, so a joiner or leaver in Google or Keycloak takes effect without a restart. An `n8n_workflow` holds the one group of its key, if that group is active.
- **The rule.** `kh.can_read(a)` is `a = ANY(kh.caller_audiences())`. A document, record or chunk is visible when its audience is held; inserting a record needs the audience too.
- **One list for people.** `kh.yaml` and the directory together decide both what the hub lets a person read and who may approve (`kh.approvers`), so a joiner or leaver changes one place. A person whose sign-in email differs from their `people` email reads nothing.

### Accepted residuals

- `list_groups` is not limited by group: every `kh:read` caller, also one in no group, gets the approvers' logins and emails. This was the owner's decision for signed-in staff. An existing hub key keeps its tool allowlist.
- A caller holding two groups can `mark_record_outdated` records of either; a prompt-injected Claude session can still call it and `save_query`, since no popup gates any caller. Documents and records are written by hub keys only, and `kh move` is an administrator command, so neither is reachable from Claude. `--by` of the administrator commands is attribution only: anyone with the container's secrets can pass any admin email.
- A compromised `kh serve` holds the `kh_app`, `kh_indexer` and `kh_review` passwords and the S3 keys; it can publish revisions and write approvers. `kh_app` still sets its own audiences, subject, type and key-policy GUCs, which the definers trust for routing and re-check for the rest.
- The review cookie cannot be revoked inside its lifetime (at most 60 minutes); removing an approver takes effect at the next request.
- Old chunks of a document stay searchable for seconds after a publication until the `index_document` job swaps them; hits carry the revision number of the chunk.
- A withdrawn document is hidden, not secret: its blobs stay in S3 until the purge, and in backups after it.
- The verified email is the identity: a Workspace email that is reassigned gives its new holder the old person's groups until `people` is edited. Remove a leaver from `people` first.
- A person who is suspended in Google keeps a token until the next sync, and a person who is moved out of a directory group loses it within about six minutes.
- Registered OAuth clients are anonymous public clients; the consent page is the only phishing guard.
- A person who signs in with a different upstream `sub` but the same verified email is the same person: the email is the identity.
- Domain-wide delegation lets the Google service-account key impersonate any user of the domain; the two read-only scopes, not the reader account's role, are the limit.
- `kh serve` holds the `kh_indexer` password, so a compromised hub could write the directory snapshot (a separate `kh_directory` role is a follow-up), and `kh_app` can mint codes and tokens through its definer functions.
- The owners and managers of a Google or Keycloak group decide who gets access and approver rights.
- A reassigned email inherits the old person's groups, bounded by the refresh family lifetime (30 days by default).
- A move is not a purge: past usage queries and backups keep the old copy.
- Exact vector scans take time in proportion to the number of hidden rows; this timing is the accepted residual of the no-existence-leak rule.
- The `http` embedder receives the text of every group in `KH_EMBED_HTTP_ALLOWED_AUDIENCES`.
- A record may be marked `replaced_by` a document: it is a pointer, not a promotion.
- BI logins (off by default) see the catalog names, `reltuples`/`n_live_tup` and planner statistics of every group's datasets; the session can lift its own `default_transaction_read_only` and `statement_timeout` (only `SELECT` is granted, so this changes nothing it may read); an open session survives a drop or rotate until the role's backends are terminated, and `CREATE ROLE ... PASSWORD` reaches the server log when `log_statement` is `ddl` or higher.
- `save_query` overwrites a stored query of the same name and group, so a prompt-injected Claude session holding `kh:write` can replace one that a dashboard reads.
- A dataset row's mirror record is a search hit (lowest authority) but its opens are not counted in `usage`.
- Hidden is not secret: until the purge, `get_doc` and `search` with `include_outdated=true` still return the content of a record that `delete_records` hid. Lower `KH_RECORD_PURGE_DAYS` to `1` and run `kh daily` to purge sooner.
- The purge is not a backup purge: backups, past usage history and, when the bucket keeps versions, old S3 object versions of the body keep their copies.
- `delete_records` overwrites the note of a record that a person had hidden, and a person's later `mark_record_outdated` cancels the purge of a record. A record that named a purged record as its replacement loses that pointer.
- One converter serves every group. A conversion that escaped its child process could tamper with later conversions of other groups; the child process per conversion and the read-only container are the mitigation. A converter per audience is a later option.
- Picture text in images is extracted with OCR, so text hidden in a screenshot becomes searchable to the document's audience, exactly as if typed.
- An accepted degraded rendition is published with `extraction: degraded` on every hit; it still carries its policy's authority, because quality is not authority.
- `english` full-text search on Hungarian text: recall relies on the vector list until a configuration change is measured with `kh eval-search`.
- Uploaded but unused originals stay in S3 for up to `KH_UPLOAD_TTL_HOURS`; the time between a publication or activation and the `index_document` swap keeps the old chunks searchable for seconds.
- Stored query text can hold sensitive words. Readers are limited by the subset rule, retention is `KH_USAGE_RETENTION_DAYS`, and `KH_USAGE_LOG=false` switches logging off.

## Roles and RLS matrix

- Four roles, none superuser, none BYPASSRLS: `kh_migrator` (owns schema `kh`, migrations, backups, the governance tables and the administrator commands), `kh_app` (request path), `kh_indexer` (worker, reindex, daily, requeue, audit, `kh directory sync` and the panel's pipeline operations) and `kh_review` (the review page only; SELECT on `kh.authority`, `kh.policies`, `kh.approvers`, EXECUTE on the publish, decide, view and audit definers, no table write).
- Roles are created outside the migrations (tests: `tests/support/pg.py`; production: `kh setup apply` with an admin DSN, or the operator). The migrations only grant and create tables and functions; 0012 grants to `kh_review`, so the role must exist before they run (`kh setup apply` creates it first). `kh migrate` refuses a database whose `kh.schema_migrations` holds a name the package does not ship: a fresh install is required.
- Every table has `ENABLE` and `FORCE ROW LEVEL SECURITY` and an explicit `kh_migrator_all` policy (`USING (true)`), because FORCE also binds the owner.
- Per request `caller_tx` opens a transaction on the `kh_app` pool and sets the audiences, principal type and `sub` with `set_config(..., true)` plus `statement_timeout = 5s`.

| Table | kh_app | kh_indexer |
|---|---|---|
| `schema_migrations` | none | none |
| `api_keys`, `oauth_*`, `directory_snapshot` | through definer functions only | `directory_snapshot_put` and `oauth_purge` |
| `groups`, `labels`, `authority`, `policies`, `governance_state` | SELECT | SELECT (`kh_review` SELECT on `authority`, `policies` and `approvers`) |
| `documents` | SELECT where `can_read(audience)` and `state = 'published'`; no write | ALL |
| `document_revisions` | none: reads go through the definers `kh.revision_view` and `kh.published_revision`; written only by definers | ALL |
| `audit_events` | none; inserts only inside definers | SELECT |
| `records` | SELECT where `can_read(audience)`; INSERT with check `can_read(audience) AND created_by_sub = kh.caller_sub()`; UPDATE only through the definer functions `kh.mark_record_outdated`, `kh.move_record`, `kh.delete_records` and `kh.restore_records`; no DELETE | SELECT, and DELETE only through the purge functions `kh.records_purge_claim` and `kh.records_purge_delete`, which are `kh_indexer`'s only |
| `chunks` | SELECT where `can_read(audience)` | ALL |
| `renditions` | SELECT where the document is readable (`kh.documents` RLS); no write | ALL |
| `uploads` | SELECT where `key_sub = kh.caller_sub()`; INSERT with check `key_sub = kh.caller_sub() AND can_read(audience) AND caller_type = 'n8n_workflow'`; no UPDATE, no DELETE (a definer consumes) | SELECT, DELETE (the purge) |
| `index_jobs` | none | ALL |
| `record_moves` | none (read only through the definer function `kh.record_moved`, which answers only for a group the caller holds) | none |
| `usage_events` | INSERT for the caller's own group set (people only); SELECT where every group of the searcher is held | SELECT, DELETE |
| `datasets`, `columns` | SELECT of the datasets whose audiences overlap the caller's groups (columns follow their dataset); changed only by `kh_migrator` (DDL) | SELECT |
| `saved_queries` | SELECT where `can_read(audience)`; INSERT and UPDATE for a group the caller holds; no DELETE | none |
| `dataset_syncs` | SELECT, INSERT and UPDATE where `can_read(audience)` | none |
| `bi_roles` | none | none |
| `kh_data.<dataset>` | SELECT, INSERT and UPDATE where `_audience` is held and listed in the dataset's `audiences`; no DELETE, no DDL; `_id`, `_key` and `_audience` frozen by a trigger | EXECUTE on the refresh and purge definer functions only |
| `kh_data.<dataset>__h` (history) | SELECT, same condition | none |

- `usage_events` is read under the subset rule: an event is visible when `audiences <@ kh.caller_audiences()`, that is, when the reader holds every group of the searcher. This leaks nothing, because each key in an event's `owner_keys` is a hit the searcher could read, so its audience is one of the searcher's groups, and the searcher's groups are a subset of the reader's. A key whose record or document left the reader's groups is dropped by the row-level join in `usage`, and a moved record keeps its id, so no reader learns of an item they cannot read. The searcher's hash (`who`) and `audiences` are never returned by any tool.

- The role `kh_bi` is NOLOGIN, with no `kh` tables except the catalog, `SELECT` on `kh_data` and the function `kh.bi_group()`; each BI login (`kh_bi_<10 base32 characters>`) is a member of it. See "Datasets".
- Triggers: `chunks_inherit_owner` copies authority, audience, labels, stale, owner key and created time from the owner row; `owner_propagate_to_chunks` pushes later changes of a document down; a trigger refuses any change to a revision except its decision fields; `records_enqueue_embed` is a definer function (`kh_app` has no grant on `index_jobs`) that queues an `embed_record` job; `kh.assert_labels_exist` raises SQLSTATE `P0K05` for an unknown label; a BEFORE DELETE trigger on `labels` raises `P0K06` while a document or record uses the label.
- Dedupe: re-ingesting the same `(audience, source, source_ref)` returns the existing row's id through a SELECT under RLS. This is safe because inserting already requires the audience, so it never reveals a record of another audience. A concurrent duplicate is caught as a unique violation and answered by the same SELECT.
- Caller-path inserts use application-generated UUIDs.
- No existence leaks: `get_doc` runs one RLS query and answers `not found` for a missing and a hidden row alike.

## Caller middleware and call binding

- `CallerMiddleware` is pure ASGI around `/mcp` only. An `Authorization` header that is not a well-formed `Bearer <token>` is a 401 and never gets the dev identity; otherwise the token is resolved before the body is read. A `khk_` token is a hub key, a `kha_` token an OAuth access token; both are looked up in Postgres on every request, so a revocation takes effect at the next call. The body is buffered (413 past `KH_MAX_BODY_BYTES`) only to check the `kh_call` consistency below. A 401 has an empty body, only the rejection code is logged, and `WWW-Authenticate` carries `resource_metadata` with OAuth on.
- Two credential types, plus the dev identity. A hub key is a `n8n_workflow` caller with `sub` `key:<id>`, one group and an allowlist of tools; it is refused when its group is not active. An OAuth token is a `claude_client` caller with `sub` `u:<lower email>`, whose groups come from the effective membership at every call, and a tool allowlist from its scopes: `kh:read` gives the nine reads (`search`, `get_doc`, `list_stale`, `list_labels`, `list_groups`, `list_authority`, `usage`, `list_datasets`, `query`), `kh:write` gives `mark_record_outdated` and `save_query`, and the write tools of feeds (`ingest_record`, `sync_document`, `withdraw_documents`, `list_source_documents`, `delete_records`, `upsert_rows`, `delete_rows`, `finish_sync`) are for hub keys only (each also refuses any caller that is not a workflow, `this tool is available to workflows only`). The token's `resource` must equal `<KH_PUBLIC_URL>/mcp`. The verified email of the hub's own sign-in is the identity.
- **Groups.** The effective membership is the static `people` and group lists of `kh.yaml` plus the directory snapshot (see "Directory"). A person holds the groups in which an entry of `people` has their email, compared in lower case; a caller without an email holds none. A change in the directory reaches the hub within `refresh_seconds` plus `KH_DIRECTORY_VIEW_SECONDS` with no restart. A valid change to `kh.yaml` itself makes `kh serve` exit with code 75 and the container restart it (see "Admin panel", the exit-75 restart).
- `kh_call` is the parsed name and arguments of a `tools/call` body. `tool_guard` refuses a dispatch whose tool name differs from it, or whose keyword arguments are not exactly the stored arguments over the declared defaults, and a tool outside the caller's allowlist (`this credential may not call this tool`). A bearer caller is not bound to a body hash. Any refusal answers `internal error (ref ...)`.
- An unauthenticated `GET` or `DELETE` on `/mcp` is a 401; an authenticated one is answered 405: the server is stateless.
- Errors are fixed texts (`mcp/errors.py`). Any other exception becomes `internal error (ref <uuid>)` with the detail logged server-side only.
- Tool schemas are flat (`str`, bounded `int`, `bool`, `list[str]`, `Literal`), and a unit test checks that every registered schema is flat.
- `KH_DEV_IDENTITY` is refused when `KH_ENV=prod` or when OAuth is on, and is used only for requests with no `Authorization` header. Its `audiences` are ignored for a `claude_client`, whose groups come from its `email`.
- `/metrics` exists only when `KH_METRICS_TOKEN_FILE` is set. The rate limiter (`KH_RATE_LIMIT_PER_MIN` per caller) is per process, so a second replica doubles the allowance.

## Sign-in, OAuth and keys

- **The hub is its own authorization server.** It mounts the SDK's OAuth routes (`/authorize`, `/token`, `/register`, `/revoke` and the two metadata documents) and delegates only the password step to one upstream OIDC provider chosen by config (`KH_OIDC_ISSUER`). OAuth is on only when `KH_PUBLIC_URL` and the three `KH_OIDC_*` settings are set; with it off only keys work.
- **Upstream ID token.** Every check refuses on failure and nothing comes from userinfo: discovery whose `issuer` matches exactly and whose endpoints are `https` on the issuer's host, the signature (RS256 or ES256 only, key chosen by `kid`), `iss`, `aud` and `azp`, `exp` and `iat`, the stored `nonce`, `email` with `email_verified` the boolean `true`, the email domain in `KH_OIDC_ALLOWED_DOMAINS` and, for Google, `hd` in `KH_OIDC_HOSTED_DOMAINS`.
- **Clients and consent.** Dynamic registration is limited to an allowlist of redirect URIs and a cap on clients; clients are anonymous public clients (`token_endpoint_auth_method` `none`). A person who signs in for a client the first time sees a consent page (client name, redirect host, email) behind a one-time ticket cookie and a CSRF field, with a strict content-security policy. A person with no group is refused at the callback.
- **Tokens.** Access tokens (`kha_`, default one hour) and refresh tokens (`khr_`, default 30 days) are stored as SHA-256 with a family id. Refresh rotates; a reuse outside a 10-second grace revokes the family; a family ends after the refresh lifetime from the first sign-in, and a refresh by a person who holds no group is refused. Access tokens read the effective membership at every call.
- **Hub keys.** `khk_<id>.<secret>` for n8n and other workflows: one group, a tool allowlist, an optional expiry, stored as `id` and SHA-256 of a 256-bit secret. `kh key create`, `list` and `revoke` manage them; the secret is shown once. A key whose group is archived or unknown is refused.
- **Public surface.** Only the OAuth paths and `/mcp` answer on the public host; a small guard answers 404 for `/metrics` and `/healthz` there even if the proxy forwards them. With the review page on, `/review` and `/review/...` are public too. `kh daily` purges expired OAuth rows and recomputes the stale flags.
- **Records written before the change** carry the old `sub` in `created_by_sub`; they stay readable, and a person's cursors and usage hash restart.

## Directory

- **Groups come from a directory lookup**, not a token claim: Google (Directory API, domain-wide delegation of a dedicated reader account with two read-only scopes) or Keycloak (admin API, a service-account client), chosen by `directory.provider`. Per-group references sit under `groups.<g>.directory.<provider>`, so switching is one key.
- **A separate process.** `kh directory sync` fetches whole groups with its own credentials and stores one snapshot row (raw users, so rule changes need no refetch); `kh serve` only reads it, every `KH_DIRECTORY_VIEW_SECONDS`. This keeps admin credentials out of the internet-facing process. A change guard refuses a snapshot whose user count shrank below `100 - shrink_guard_percent` percent or more than doubled, unless `--accept-change`.
- **Rules** (`directory/rules.py`, no I/O): a user is skipped when disabled, unverified, without a valid email, outside `directory.domains`, without a valid login, or a reserved login (`kh-bot`, `kh-indexer`, `owners`). A login shared by several emails is skipped, a static `people` entry wins, and an approver who is not a member is skipped. Skips are logged and listed by `kh directory plan`.
- **Fail closed.** A snapshot older than `max_stale_seconds`, missing, of another provider or of another version gives the static membership: a directory outage over that limit removes directory-derived access, while static entries and keys keep working. `kh setup` applies the same rule, so its timer never grants more than the hub serves.
- **Revocation.** Keys and tokens: the next request. A person removed or suspended in the directory: about six minutes (sync interval plus view interval); `kh directory sync --once` forces it. Approvers on the review page: the same sync writes `kh.approvers`, and every review request re-checks the membership.

## Indexer

- **Jobs.** One table, `kh.index_jobs`, and one worker inside `kh serve`; it always runs. Job kinds are `index_document` (queued by publication, `kh reindex` and a group move) and `embed_record` (queued by the records trigger); a dataset refresh runs as `dataset_refresh`, and a conversion as `process_revision` in its own lane (see "Document processing"). Failed jobs retry five times with a growing delay.
- **`index_document`.** Does nothing unless the revision is still the document's published one. It reads the revision blob through `read_verified`, parses and chunks the text, embeds it outside the transaction, then replaces the document's chunks in one transaction under an advisory lock, so search never returns chunks of two revisions of one document after the job ran. A withdrawal deletes the chunks in the withdrawing transaction.
- **Text rules.** Revisions are UTF-8 with no control characters other than tab and newline, no bidirectional controls and no HTML comments or tags (`revisions/text.py`), at most `KH_MAX_RECORD_BYTES`.
- **Supersedes.** A revision's `supersedes` list names documents of the same group and policy; when the revision is published, `superseded_by` is set on the targets, and `include_outdated=true` shows them. Targets the submitter cannot read, or of another group, answer like a missing id.
- **Stale flag.** `stale` is `review_by < today`, recomputed by `kh daily`; a document without a `review_by` is never stale.
- Embedding providers are `ollama`, `http` and `fake`; the `http` provider embeds only audiences in `KH_EMBED_HTTP_ALLOWED_AUDIENCES`. Record bodies are read from S3 by `embed_record` jobs, which remove NUL characters before chunking and log a warning with the record id.

## Document processing

Binary originals (PDF, Office, HTML, images) enter as documents through an upload and are turned into text by a separate converter. The guide for operators is [document processing](../guides/document-processing.md); this section records the decisions.

- **The original is the revision.** `POST /ingest/upload` stores the bytes at `docs/_in/<upload>/<sha256>` and a row in `kh.uploads` (single use, bound to the key, expiring after `KH_UPLOAD_TTL_HOURS`). `sync_document(upload=...)` makes it a revision whose blob is that object. The revision digest includes the content type. Uploads are for hub keys only (`upload` in the key's tools), refused on the public host, and checked for host, key, policy, size, magic bytes and archive limits before anything is stored.
- **Renditions.** `kh.renditions` holds one processing result per `(document, original sha256, configuration hash)`, not per revision, so a metadata-only or restore revision does not convert again. The configuration hash covers the `KH_PROCESSING_*` settings and the converter's `/v1/info` (Docling, models, Tesseract, tokenizer). The extracted Markdown, the Docling document and the chunks are derived artifacts under `derived/<document>/<sha256>/<config hash>/`; chunks of a processed document carry `rendition_id`, pages and a locator.
- **The gate.** `kh.submit_revision` never publishes a processed revision: it stores the policy's decision in `publish_rule` and `publish_authority`, consumes the upload and queues a `process_revision` job. `kh.rendition_ready` (granted to `kh_indexer` only) applies the stored rule when the rendition passed, after re-checking that the policy and group still allow it; a degraded rendition is held, a failed one audited. An approver publishes through the five-argument `kh.publish_revision`, which needs a rendition of the same original in state `passed`, or `degraded` when accepted on purpose; the three-argument form refuses a processed revision (`P0K15`). Approval binds the digest and the rendition the approver saw.
- **Activation.** `documents.active_rendition` is mutable and lives on the document. A passed rendition of the published original (a reprocessing) becomes active at once, with no new approval, and the previous one is `superseded`. A failed or degraded rendition never touches the published revision, its active rendition or its chunks. Only the newest pending revision of a document publishes, so an older conversion that finishes last cannot replace a newer upload.
- **Job lanes and leases.** `process_revision` runs in its own lane (concurrency 1, lease `KH_PROCESSING_LEASE_SECONDS`), the main lane excludes it. A claimed job holds a lease that a heartbeat extends; a job whose lease expired is taken again, so no admin action is needed after a crash.
- **The converter.** `kh-convert` (`src/kh_convert/`, `Dockerfile.convert`) is a stateless Starlette service with two routes, bearer-token protected, on the internal network `convert` shared only with `knowledge-hub`. It has no database, blob-store or internet access, runs one conversion at a time, each in a fresh child process that a watcher kills above `KHC_MEMORY_BYTES` of resident memory or after the time limit, and loads models baked into the image (nothing is downloaded at run time). The hub validates its answer strictly (`extra="forbid"`, bounds on chunks, sizes and errors) and normalizes extracted text (control and bidirectional characters, image comments). Trust stays in Postgres: the converter cannot publish anything.
- **Chunks and search.** Processed documents use Docling's `HybridChunker` with the bge-m3 tokenizer (`KH_PROCESSING_MAX_TOKENS`, default 512), repeating table headers; authored Markdown and plain text keep the heading chunker. The search statement is unchanged apart from the citation fields. Full-text search stays `english`.
- **Roles.** `kh_app` reads renditions only through readable documents and inserts its own uploads; `kh_indexer` writes renditions and calls `kh.rendition_ready`; `kh_review` reaches renditions through definers only.

## Search

One statement inside `caller_tx`: an exact vector order (no ANN index) fused by RRF with a full-text list, each limited to `KH_SEARCH_POOL`, weighted by the category's weight (a join on `kh.authority`) and by how long a document is past its `review_by` (or by the stale flag while `KH_REVIEW_OVERDUE_HALF_LIFE_DAYS` is 0), one best chunk per owner. `min_authority` names the lowest category searched and `authority` an explicit list; the SQL takes the names at or above the minimum (intersected with the list) and the rest as the lower set. When only lower-ranked items match, the call fails with `only items below <min_authority> match; repeat with a lower min_authority to see them`.

With `KH_SEARCH_MIN_SIMILARITY` above 0, vector candidates whose cosine similarity to the query is below it are dropped after the pool is cut, in both lists, so a query with no real match returns no hits; full-text matches are kept. A query is embedded only when every group the search covers may be embedded; otherwise the search is full text only: every `similarity` is null and the query is not sent to the embedder. The mode and the floor are server configuration and outside the cursor scope. Each hit carries `authority`, `revision` (documents), `similarity` and the RRF `score`.

A `hidden` CTE lists superseded documents and outdated records under the caller's row-level security; the filter drops their chunks before the pool is cut, so recall is kept. `include_outdated=true` keeps them, marks each hit `outdated` with `replaced_by`, and weights them by `KH_STALE_WEIGHT`. With `KH_REVIEW_OVERDUE_HALF_LIFE_DAYS` above 0 a document hit that is not hidden is weighted `floor + (1 - floor) * 0.5^(days overdue / half-life)`, days overdue being the days from `review_by` to the search's reference date (UTC, fixed on the first page and carried in the cursor), capped at 64 half-lives; the weight reads `review_by` directly, so it does not wait for `kh daily`. Records are not weighted by age. Cursors are HMAC-bound to the caller, the query and the filters, with a bounded offset and the reference date.

## Usage log

`kh.usage_events` records what people search and open, so an n8n promotion agent can find records worth promoting to documents and queries no authoritative document answers.

- **What is stored.** One row per event: the time, the kind (`search` or `open`), the searcher as a keyed hash, the searcher's group set, and the ids (`doc:` or `rec:`) of the hits returned or the one document opened. A search row also holds the query text (at most 500 characters, NUL removed; a normalised form is generated from it), the `min_authority` asked for and two counts of documents whose chunks match the full-text query, one for the top category and one for records. An open row holds no query and no tier.
- **Who is logged.** Only `claude_client` callers, so n8n workflows and the promotion agent's own calls stay out of the signal and out of the table. Only searches at offset 0 are logged, because paging would inflate counts, and `get_doc` is logged only when it finds the row. A search that fails with `only items below ... match` is logged too. Nothing is logged when `KH_USAGE_LOG` is `false` or `KH_CURSOR_KEY_FILE` is unset.
- **Searcher hash.** HMAC-SHA256 of the `sub`, keyed with a sub-key derived from the content of `KH_CURSOR_KEY_FILE`; no name, email or `sub` is stored. Rotating that file resets the distinct-people counts.
- **Write after the transaction.** `tool_guard` writes the events after the tool's own transaction has closed, on success and on a refused call, never on another exception or on cancellation. The write takes one pooled connection and waits at most 0.25 s for it. A failure of any kind, a timeout included, drops the events, logs a warning and adds to `kh_usage_events_dropped_total`; it never fails the tool. A second connection is not opened inside the tool's transaction, which could exhaust the pool of 10.
- **Two signals.** A record is worth promoting when many distinct people find or open it (`usage` with `view=records`, ranked by distinct people because searches and opens inflate when Claude searches on its own), and `outranked_authoritative` counts the searches in which it ranked above every authoritative hit. A query is a gap when no authoritative document matches its full-text query (`view=queries`); `record_matches` above 0 means records exist, 0 means nothing exists. Both views list only what at least two distinct people did, so what one person alone did never produces an item.
- **Why not pool counts.** The search statement's pool counts (top and low hits) count owners in the fused pool, whose vector list returns the nearest chunks however unrelated while `KH_SEARCH_MIN_SIMILARITY` is 0, so they are above 0 whenever the caller sees any embedded document. The log stores counts of documents that match the full-text query (all terms), whatever labels or group filter the search carried, and compares the rank of a record with the first authoritative key.
- **Retention.** `kh daily` deletes events older than `KH_USAGE_RETENTION_DAYS` (default 180), and `usage` never reads past that window.

## Tools

Twenty tools, all with flat arguments: `search`, `get_doc`, `list_stale`, `list_labels`, `list_groups`, `list_authority`, `usage`, `list_datasets`, `query` (reads, scope `kh:read`), `mark_record_outdated`, `save_query` (writes, scope `kh:write`) and `ingest_record`, `sync_document`, `withdraw_documents`, `list_source_documents`, `delete_records`, `upsert_rows`, `delete_rows`, `finish_sync` (hub keys only). A hub key may be given any of them. `get_doc` also opens `row:<dataset>:<uuid>`; any other malformed id answers `id must be doc:<uuid>, rec:<uuid> or row:<dataset>:<uuid>`. There is no tool that proposes or deletes a document: documents enter only through `sync_document`.

- `ingest_record` refuses unless the key has a record policy of its group that the engine allows (source, content type, authority), the caller holds `audience` and it is a configured group, the body is within `KH_MAX_RECORD_BYTES`, labels are known, and no text argument contains a NUL character (`argument <name> is invalid`). It stores the body at `records/<uuid>`, keeps the first 2000 characters as excerpt and records the policy and authority. A dataset mirror record keeps the lowest category and an empty policy.
- `sync_document(source, source_ref, title, body, content_type, labels, source_revision, source_url, review_by, supersedes, derived_from, authority, upload)` (`upload` instead of `body` for a processed original) evaluates the policy (operation create or update), stores the blob, then calls `kh.submit_revision`; the answer is `{id, revision, number, state, unchanged, review_url}`. A refusal is `no ingestion policy permits this write` and an audit row. `get_doc` for a document returns the published revision (authority, state, revision, source, policy, submitter type, approver, `derived_from` filtered by the reader's row-level security) and answers `not found` while none is published.
- `withdraw_documents(source, source_refs)` (at most 500) and `list_source_documents(source, cursor, limit)` act on the key's own policy only.
- `mark_record_outdated(id, outdated=true, replaced_by="", note="")` takes record ids only and calls the definer function `kh.mark_record_outdated`, which checks the caller can read the record and that `replaced_by` (a `doc:` or `rec:` id; a document must be published) belongs to the same group; a missing or unreadable record answers `NOT_FOUND`. A person's mark, on or off, sets `outdated_reason` to `''`, so it takes the record out of the purge; a record that the purge has already claimed answers `this record is being deleted; send it again after the next kh daily`.
- **Removal of records.** `delete_records(audience, source, source_refs, prefix=false, force=false)` (hub keys only) hides the records of one `(audience, source)` by exact `source_ref`, or by literal prefix, through the definer function `kh.delete_records`; it never touches a dataset mirror record. `kh.records.outdated_reason` has three states: `''` (live, or hidden by a person), `'delete'` (hidden by `delete_records`, restorable) and `'purge'` (claimed by the purge; nothing can restore it). A call changes only live rows, so a re-sent call hides nothing and does not restart the clock. A guard of 24 hours refuses a call that would bring the records hidden by `delete_records` in the last 24 hours above the larger of 50 and a fifth of the source, unless `force=true`; more than 500 records in one call is always refused. `kh daily` purges rows in state `'delete'` older than `KH_RECORD_PURGE_DAYS`: it claims a batch, deletes the S3 body, then deletes the row and its chunks, so a record restored in between never loses its body. `ingest_record` of a hidden `source_ref` restores it; `kh records restore` restores in bulk.
- **Moving items (`kh move`).** `kh move <id> --from G --to H --by <email>` and the panel's "Move an item" form move a record or a document. `--by` must be in `admins`; an administrator need not hold either group. The groups must differ and be active, and `--from` must be the group the item is in now. A record moves through `kh.move_record`, a document through `kh.move_document`; both keep their id, a document keeps its revisions and blobs and is queued for indexing again. Refusals: the target group already holds the same `(source, source_ref)` (`MOVE_CONFLICT`), another item links to this one (`MOVE_LINKED`), a withdrawn document. The move is audited as `moved`.
- Similar items (`search/similar.py`): after a new record is stored, `ingest_record` returns `similar`, up to `KH_SIMILAR_LIMIT` items of the same group whose best chunk has `similarity` of at least `KH_SIMILAR_MIN_SCORE`, with `id`, `authority`, `title` and `similarity`. Superseded and outdated items are left out. The lookup embeds the text with a 5 second limit and runs in a savepoint; any failure gives `[]` and never loses the record. `KH_SIMILAR_LIMIT=0` switches it off.

## Datasets

A dataset is a typed table that the hub owns, defined by an administrator (`kh dataset`, or the panel's Datasets tab) and filled by an n8n workflow (see [feeds](../guides/feeds.md)). Migration `0007_datasets.sql` creates it; later changes append to it while it is unreleased.

- **Catalog.** `kh.datasets` and `kh.columns` live in Postgres and change in the transaction of the DDL, which runs as `kh_migrator`, the owner of schema `kh_data`. Each dataset is a table `kh_data.<name>` with a typed column per field plus `_id`, `_key`, `_audience`, `_source_updated_at`, `_seen_at`, `_sync_id` and the outdated fields. A dataset is never renamed or dropped; its columns can be renamed and dropped.
- **Policies.** Every data table has forced row-level security. `kh_app` reads and writes only rows whose `_audience` it holds and the dataset lists: `_audience = ANY ((SELECT audiences FROM kh.datasets WHERE name = '<n>')::text[])` is an uncorrelated subquery that Postgres evaluates once per statement, not per row. There is no DELETE and no DDL. A trigger freezes row identity, so a key or group cannot be changed by an update.
- **Guard.** The write tools (`upsert_rows`, `delete_rows`, `finish_sync`) are for hub keys only, check that the caller holds the group, then that the dataset lists it. `rows` and `where` are JSON strings parsed strictly. A ref resolves only in the row's own group; otherwise it is null.
- **Mirror.** The definer function `kh.dataset_mirror_row` keeps one mirror record per row (source `dataset:<name>`, marked in `kh.records.dataset_row`) in step with it through generated triggers that fire only when the title, an embedded column, the timestamp or the outdated flag changes. The text is built from `embed` columns that are not `sensitive`; a `sensitive` column never reaches the embedder, the text, the title or the excerpt (owner decision) but is returned by `query`, `get_doc` and BI. `ingest_record` refuses the `dataset:` prefix; `mark_record_outdated` and `kh move` refuse row records. Removing a group from a dataset deletes that group's mirror records at once.
- **Sync rule.** A newer or equal `source_updated_at` wins per column. A full sync ends with `finish_sync`, which outdates the rows not seen since the sync started (`_seen_at < started_at`, so an overlapping incremental run is safe) and refuses to outdate more than `max_outdated_percent` (default 20) of the live rows unless `force=true`.
- **Query.** `query` builds one parameterised statement from a validated specification (select, `where` on filterable columns, group by, metrics, time bucket, order, limit up to `KH_QUERY_MAX_ROWS`) with `statement_timeout = KH_QUERY_TIMEOUT_MS`. A saved query always reads only its own group.
- **History.** Optional per dataset: a twin table `kh_data.<n>__h` with transaction-time versions, read with `query(as_of=...)` (a plain date means midnight UTC), purged by `kh daily` after `KH_DATASET_HISTORY_DAYS`.
- **BI.** Off unless `KH_BI_ENABLED=true`. `kh dataset bi-role create <group>` makes a read-only login whose group comes from `session_user` through `kh.bi_roles`, so `SET` statements cannot widen it. Residuals are under "Accepted residuals".

## Moving an item

`kh move` moves a record or a document from one group to another; both keep their ids.

- **Tombstone.** `kh.record_moves` stores `(audience, source, source_ref)` of every record moved out of a group. After its dedupe lookup finds nothing, `ingest_record` (a workflow) asks `kh.record_moved`; a true answer refuses with `a record with this source and source_ref was moved out of this audience`, so a workflow that re-sends by design cannot put the moved information back. Only a caller who holds the group learns of a tombstone. Moving a record back deletes that group's tombstone.
- **Worker lock and re-embed policy.** The embed worker takes `pg_advisory_xact_lock` on `rec:<id>` at the start of its write transaction and re-reads the audience; if it differs from the one used for `may_embed`, the job fails and retries. The move queues its own job, which embeds under the target group's policy: a move into a group that may embed sends the body to the embedder for the first time; a move into a group that may not drops the vectors, so the item is then found by full-text search only.
- **A move is not a purge.** Past usage queries and backups keep the old copy.

## Admin panel

`kh panel serve` is a second process of the same image: one Starlette app on one uvicorn worker (the job table and the write lock are in memory). It lets the people listed in `admins` change labels, groups, people and datasets, read the authority categories and policies (`in_sync` compares the applied digest with the file), watch the pipeline and read health checks. It replaces the host applier of the compose repo, so it needs no Docker socket and no host unit.

**Trust and credentials.** The panel holds what `kh setup` and the admin commands need: the Postgres admin credential, the `kh_indexer` and migrator passwords, its own OIDC client secret and a session key. For that reason it is never mounted inside `kh serve`: the public process keeps none of the admin credentials. The panel imports neither the hub app, the MCP modules, the admin command modules nor `ruamel`; a unit test enforces it. Its sign-in client is its own (`KH_PANEL_*`), so the hub's `KH_PUBLIC_URL` and `KH_OIDC_*` stay unset in the panel container.

**Sign-in and cookies.** The flow is the upstream OIDC authorization code flow with PKCE, state and nonce, using the same `UpstreamClient` as the hub. The flow cookie (600 s, SameSite Lax, because the provider's redirect is a cross-site navigation) and the session cookie (`__Host-` prefix when the public URL is https, HttpOnly, SameSite Strict, `KH_PANEL_SESSION_HOURS`) are HMAC-signed with sub-keys derived per purpose from the key file, never from the OIDC client secret. There is no `next` parameter, so no open redirect. The callback answers 200 with a meta refresh instead of a redirect, because a Strict cookie is not reliably sent on a redirect that continues a cross-site navigation. Being an administrator means that the lower-cased email is in `admins` of a `kh.yaml` loaded fresh on every request; an invalid file or an empty list means nobody is one, so removing an email takes effect at once.

**Request rules.** The `Host` header must equal the host of the public URL (`/healthz` excepted). Every request except `/healthz`, the sign-in routes and the static files needs the session; `/api/*` answers 401 without it. A state-changing request needs an `Origin` equal to the panel origin, `Sec-Fetch-Site: same-origin` when sent and `Content-Type: application/json`. Responses carry a strict content security policy (no inline script or style), `nosniff`, no referrer and `frame-ancestors 'none'`; the scripts build the page with `createElement` and `textContent` only (a unit test forbids `innerHTML` and its relatives). The panel reads and writes as `kh_indexer` (statistics, health reads and the pipeline operations) and connects as `kh_migrator` only for the `migrations` health check. The statistics queries run in read-only transactions with a 5 s statement timeout.

**The write path.** The panel never edits `kh.yaml` itself. An operation from a fixed allowlist runs `python -m knowledge_hub.cli label|group|person ...` as a subprocess: no shell, an explicit environment (every `KH_*` variable except `KH_PANEL_*`), no stdin, its own process group that is killed after 300 s, and the output capped and scrubbed of every secret file content. Arguments are exactly the listed keys. Each value is validated with the same patterns as `kh.yaml` (a control character is refused) and placed after `--`, so no value can be read as an option; a test feeds the argv of every operation to the real admin parser. One operation runs at a time (`409 busy` otherwise). `--if-sha256` closes the preview-to-apply race: the panel sends the hash it displayed, the command refuses when the file differs, and every command re-reads the file right before it commits. One JSON audit line is logged per operation and per state-changing request. The per-operation line is printed to stdout; the per-request line goes to the logger `knowledge_hub.panel.audit`, for which no handler is installed, so it is not printed by default. `admins` is not in the allowlist: nobody can add an administrator through the panel.

**Exit-75 restart.** The hub reads its config once, and many modules hold it, so a hot reload was rejected. Instead `kh serve` (and `kh directory sync --every`) polls the file every `KH_CONFIG_WATCH_SECONDS`. The digest is the SHA-256 of the validated config without `admins`, so comments, formatting and `admins` edits restart nothing. The debounce asks for the same new digest on two consecutive polls, so a half-written or momentary state does not restart the hub; an invalid file is logged once and the loaded config stays in force. On a change the process stops accepting requests, drains for up to 60 s so a running job finishes, and exits with code 75; the restart policy of the container starts it again. `/healthz` still answers `ok` and adds `X-KH-Config-Digest`, which the Health `hub` check compares with the file on disk.

**Queued reindex.** `kh reindex` needs only the indexer pool: it queues one `index_document` job per published document, unless one is already queued, and the hub's worker runs it, so the result is asynchronous. Retry and Reclaim act on `index_jobs` rows only.

**Accepted residuals.**

- **An 8-hour cookie window.** There is no session table (it would need a migration). A stolen cookie works until it expires, while a person removed from `admins` is refused at once.
- **`reclaim_stuck` can repeat work.** A job has no start time, so a job that waited long in the queue and still runs can be reclaimed and run twice. `index_document` takes an advisory lock and is idempotent, so the cost is repeated work.
- **The compose repo's kh tab.** tkcs-work-compose re-renders `kh.yaml` from its own registry and would drop `admins`, `authority` and `policies`. Its template must carry them before both tools run together.
- **Same image tag.** An image without `admins` refuses the file (`extra="forbid"`); all kh containers run one tag.

## Rejected alternatives

| Alternative | Why not |
|---|---|
| SQLAlchemy and Alembic | Raw policies, triggers and the fusion query dominate; `psycopg` 3 with a small migration runner is lighter. |
| One table for records and documents (a merged `kh.items`) | About ten definer functions and the dataset mirror are written against `kh.records`; merging rewrites them for no visible gain. Both tables get the same governance columns and chunks already serve both. A merge stays an option. |
| A view over two tables | It adds a layer without removing either table's definer functions. |
| Policies only in `kh.yaml` | The definer functions need them in the database, and reading the file at run time leaves a gap between a restart and an apply. |
| Policies only in the database, edited by commands | `kh.yaml` is the administrator's file for labels and groups already; two sources of truth would drift. |
| Approve, then publish in a later step | One definer call publishes, and chunks follow by an `index_document` job that swaps them; withdrawal deletes chunks in the same transaction. |
| Policy enforced in Python only, or in definers only | Python gives good errors and the whole rule; the definers re-check the invariants so a code bug cannot publish. Both are kept. |
| An approver identity set by a GUC from `kh_app` | `kh_app` sets its own GUCs, so a GUC is no boundary; a separate `kh_review` role and pool is. |
| Grant lists with read, write and approve per item | Read is group membership, contribute is a key bound to the group's policy, approve is the policy's approver group and administration is `admins`; no requirement needs more. |
| Formal four-eyes approval | Submitters are keys and approvers people, so they are never the same actor. |
| A built-in Git reader, or a push connector | An n8n workflow reads the repository and calls `sync_document`: no Git code in the hub or the repository, and n8n is the single ingress. |
| Keeping `propose_doc` for documents authored in the hub | Every document has an external source fed by n8n, so no knowledge exists only in the hub. |
| Revision text in a Postgres column | S3 holds the text with its SHA-256 in an immutable row and a check on every read. |
| A new framework (RAG, policy engine, workflow engine) | The search statement already weights by a per-owner key; a table join replaces the setting, and the policy engine is a pure function. |
| Migrating the pilot documents and records | The hub was in pilot use: migration 0017 deletes them, datasets stay, and n8n feeds again; there is a window with no documents, never one with unreviewed ones. |
| HNSW index from day one | Older pgvector filters after the index scan, so narrow audiences lose recall. Exact scans are correct; speed is measured after the first deploy. |
| Datasets in Grist or `kh.yaml` | The owner chose structured data owned by the hub (option B); a catalog in `kh.yaml` would need the exit-75 restart and could drift from the tables. |
| One generated mirror function per dataset | Many definer bodies to audit; one function with a generated `WHEN` is enough. |
| Relying on `UNIQUE (audience, source, source_ref)` for row records | A hub key could pre-create a row record; `dataset_row` has a CHECK, a partial unique index and an insert policy. |
| `finish_sync` comparing `_sync_id` | An overlapping incremental run would be outdated; `_seen_at < started_at` is used. |
| History as daily snapshots | Coarse and heavy; versions are kept in transaction time, and without history trends cannot be drawn. |
| `kh_bi_<group>` login names, or `current_user` for the BI group | Names truncate at 63 bytes and `current_user` changes inside definer functions; generated names and `session_user` are used. |
| Filtering in Python | The requirement is enforcement in the database. |
| The SDK's `auth=` hook | Verifying the bearer needs the hub's own middleware (two credential types, the live membership); the hub mounts the SDK's OAuth routes and uses no `auth=` hook. |
| Filesystem blob store | Owner declined; S3 from day one (`blobs/s3.py`, path-style, one object version, history from backups). |
| A second auth path | Superseded on 2026-11-19 by the owner's decision in issue #58: one middleware now verifies two credential types (design, "Sign-in, OAuth and keys"). |
| Label join tables | Arrays plus the two triggers give the same guard with far less SQL. |
| A global unique `(source, source_ref)` | It leaks the existence of records of other audiences. |
| Building the new modules beside the old ones | Two schemas and double test-support work; the old world was deleted instead. |
| Rank-by-pool hit counts as the "an authoritative document answers it" signal | Always above 0 while `KH_SEARCH_MIN_SIMILARITY` is 0; replaced by full-text match counts and the rank of the record against the first authoritative key. |
| Requiring a full-text match for every search hit | `websearch_to_tsquery('english')` ANDs every term and the corpus has Hungarian text, so recall would drop; the similarity floor is used instead. |
| A "no confident match" flag in the `search` answer | An empty `hits` list already says it once the similarity floor is set. |
| A stored `overdue_days` column on documents and chunks | Needs a migration, two trigger changes and a daily rewrite of every overdue document's chunks, and ranking would depend on when `kh daily` ran; the search computes the age from `review_by`. |
| Keeping the stored `review_by` when an edit omits it | An edit is a review; the approver sees the new date in the diff, and the caller can pass the old date from `get_doc`. |
| Writing the usage event inside the tool transaction | The `normative` error rolls it back, and a failed insert would fail the tool. |
| Writing the usage event in a `finally` | Runs on cancellation; awaiting the pool there is unsafe. |
| A second connection opened inside the tool's transaction | Can exhaust the pool of 10 under load. |
| Daily rollup tables for usage | Need one rollup per audience set to keep the subset rule; more code; lose the open-to-query link. |
| Metrics or log export of usage | No row-level security; the design rejects filtering outside the database. |
| `outcome`, `page_offset`, `labels`, `audience_filter` and a stored `query_norm` column in the usage log | Derivable or unused by either view (`query_norm` is a generated column). |
| A separate usage key file | One more secret; the sub-key derived from the cursor key is enough. |
| Logging n8n workflows | They are not people, and the agent's own searches would feed back into its signal. |
| Keycloak as the only authorization server | Google, the production provider, has no dynamic registration and no RFC 8707 audience, so "switch by config" would break. |
| A broker in front of the hub | A second service the owner does not want; the point is independence. |
| Signed JWT access tokens | Revocation within minutes needs a lookup anyway. |
| A second middleware for keys | Duplicate body and error handling; one middleware verifies both credential types. |
| A `groups` token claim | Google ID tokens carry none, and `kh setup` needs the whole table, including people who never signed in. |
| A per-login live directory lookup | A Google call on every request. |
| A refresher inside `kh serve` | Puts a delegation key or a Keycloak admin secret in the internet-facing process and breaks "the hub never holds admin credentials". |
| The converge-time model for directory groups | Leavers wait for the next converge. |
| `groups.<g>.google.*` in `kh.yaml` | `GroupConfig` would have to name providers; `groups.<g>.directory.<provider>` lets both identifier sets sit side by side, so switching is `directory.provider` only. |
| Open registration without consent | Confused deputy: the consent page names the client and the redirect host. |
| Pre-registration only (no `/register`) | claude.ai cannot be configured without a registered client unless the operator knows its settings; `kh client` is not built now. |
| Client ID metadata documents (CIMD) | The hub would fetch arbitrary URLs (SSRF) and the SDK does not advertise it; Claude falls back to registration. |
| `<provider>:<upstream sub>` as `sub` | Switching provider would reset usage counts and cursors; `sub` is `u:<lower email>`. |
| A legacy PrivacyFence path | On 2026-11-19 the owner said backward compatibility is not needed; a legacy mode would keep the vendored verifier, the replay table, two principal types and a flag alive for nothing. |
| Call `admin.apply.execute` in process | `asyncio.run` inside the CLI cannot nest, output goes through `print`, and every `*_cmd` module would need a refactor. |
| Mount the panel inside `kh serve` | The public process would hold the setup admin credentials. |
| Cloudflare Access plus a shared password | The owner chose the hub's own OIDC sign-in. |
| A session table in Postgres | Needs a migration; the 8 h window of a stolen cookie is accepted, and admin removal is immediate because `admins` is re-read. |
| Hot reload of `kh.yaml` in `kh serve` | Many modules hold the config; the owner chose exit and restart. |
| A session key derived from the OIDC client secret | The provider's operators can read that secret and its rotation would sign everyone out. |
| The panel editing Keycloak group members | Gives the panel a Keycloak `manage-users` credential; out of scope (owner decision). |
| Docling in `kh serve` | Parsers of untrusted files next to every credential; memory; image size. |
| docling-serve | Larger surface (Ray, RQ, cloud clients, URL fetching, MCP); output and limits not ours. The client contract is small, so a later switch changes only the client. |
| A converter worker with its own database role | Bucket-wide S3 keys would let one hostile file read every group. |
| Extracted Markdown as a new revision | Loses page locations; reprocessing would need new approval, against the owner's decision; the original would stop being the content. |
| Renditions keyed by revision | A metadata-only or restore revision would convert again. |
| Base64 originals inside `sync_document` | The owner chose an upload; the 1 MiB MCP body and the 4/3 overhead. |
| Multipart S3 upload | 50 MiB fits one `PutObject` with `If-None-Match`; concurrency is capped instead. |
| LibreOffice for legacy formats | The owner: convert upstream; a second parser of untrusted files and a much larger image. |
| RapidOCR or EasyOCR | Weight licences and Hungarian support unconfirmed; Tesseract has an explicit Hungarian model. |
| HybridChunker for authored Markdown | No evidence that it is better; the benchmark compares both first. |
| A separate vector store, Redis or a broker for processing | The job table, pgvector and the search statement suffice at this size. |
| Docling-generated page images and previews | Not needed for retrieval; a document browser is out of scope. |
