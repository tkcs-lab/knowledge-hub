# Knowledge-hub dashboard: sign-in for everyone, requests with Accept, document browser, status and data sources

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** Staff open the panel address, sign in with the company account and land on the dashboard. Requests: the change proposals they asked for; an approver also sees what waits for them, reads the diff and presses Accept or Decline. Documents: browse readable documents by label or all, read them as Markdown, technical documents behind a switch. Overview: service status, labels, groups, and per group and tier the data sources. Administrators in `admins` keep today's six tabs. Operators set `KH_DASHBOARD_URL` on the hub so the proposal tools and `kh move` hand out dashboard links, never git host links, and give n8n keys a link with `kh key create --workflow-url`.

**Scope:** The panel process becomes the dashboard. New `/api/user/` routes read Postgres as `kh_app` with the person's groups, so row-level security decides what they see. Accept and Decline call the git host as the person through the site-admin token with a `Sudo` header. T3 sources are derived from stored records and hub keys (migration 0009); no map tool, no n8n API. Forgejo's own Slack hooks and the admin tabs do not change.

**Security:** A process holding the Forgejo site-admin token and database admin credentials is now reachable by every staff member with a group (3.1, 3.5). Mitigations: default-deny route audiences, bounded Sudo (account checks, fixed merge body, 60-minute sign-in rule, audit line), and a DOM-only Markdown renderer under Trusted Types (3.9). The session key joins the T0 trust root (5).

**Performance:** The sources query uses a new partial index and a 60-second cache; status runs are shared for 30 seconds; pull request lists are cached 20 seconds.

**Review focus:** the Sudo guard list and fixed merge body (3.5); the audience gate (3.1); `kh.source_summary()` after a record moves (3.6); the one-Markdown-file merge rule (3.4); the owner-confirmable defaults in section 5.

## 1. Goal

Issue: https://github.com/tkcs-lab/knowledge-hub/issues/107

Every staff member gets one place in the browser: their own change proposals and, for approvers, an Accept button that hides the git host; a browser and Markdown viewer for the documents they may read; the labels, the groups and the health of the service; and, per group and tier, where the data comes from. Administrators keep the current admin panel (called kh-admin in deployments) inside the same application. The owner's decisions (ask a-b50a106d05d44a48): extend the panel rather than add a process; sign in with the same Google or Keycloak client as today; merge through the site-admin token with Sudo; Merge, Close and Withdraw; derive T3 sources from what kh stores. The architect role's findings are built in (3.1 to 3.9).

## 2. Current state

- `kh panel serve` (`src/knowledge_hub/panel/cli.py:23-85`) runs one Starlette app. `auth.py:56-74` `current_admin` returns an email only when it is in `admins`; `auth.py:138-140` refuses everyone else at the callback; `app.py:92-105` `AuthGateMiddleware` therefore gates by "is admin" and redirects `/` to the sign-in. Every route is admin only. `context.py` holds the indexer pool (`pool`), no `kh_app` pool.
- `panel/api_read.py` and `panel/stats.py` read as `kh_indexer` across all groups (counts, members, people): unsafe to show to users.
- `forgejo/reader.py:41-46` `_Http` sets headers once on the shared client; `forgejo/bot.py` writes only `bot/` branches; `forgejo/admin.py` holds the site-admin client used by `kh setup`. No pull request read, merge or close exists in the panel; approvers merge in Forgejo's own pages.
- `propose_doc` and `propose_doc_deletion` (`tools/propose.py:129-142`, `tools/propose_deletion.py:70-83`) open pull requests whose body ends with `Requested-by: <sub>`, `Principal:`, `Written-by: <bot>` (deletion adds `Deletes: doc:<uuid>`) and return `pr_url` from Forgejo.
- `tools/catalog.py:23-76` builds the `list_groups` and `list_repos` answers; it imports `mcp`, which the panel must not import (`tests/unit/test_import_boundary.py:51-61`).
- `directory/store.py:111-177` `MembershipCache` keeps the `KhConfig` it was built with.
- `kh.records` keeps `source`, `created_by_sub` (`key:<id>` for hub keys), `outdated`, `outdated_reason` and `dataset_row` (0001, 0003, 0007, 0008); `kh.api_keys` has name, group and status columns but no link, and is readable by `kh_app` only through definer functions (`0006_identity.sql`).
- `docs/architecture/design.md` section "Admin panel" says the panel is for administrators only and its 8-hour cookie residual covers admins only.

## 3. Design

### 3.1 Roles, gate and sessions

- New `panel/gate.py`. `Person(email: str, is_admin: bool, iat: int)` (frozen dataclass). `current_person(request, ctx) -> Person | None`: with `dev_admin` set it is `Person(dev_admin, True, now)`; with `dev_user` set `Person(dev_user, email in config.admins, now)`; otherwise the signed `session` cookie gives email and `iat`, and `is_admin = email.lower() in config.admins` from a `kh.yaml` loaded on this request. An invalid `kh.yaml` gives `None` (fail closed, as today).
- `AudienceRoute(Route)` carries `audience: Literal["public", "user", "admin"]`. `mark(routes, audience)` returns the routes as `AudienceRoute`s and keeps the audience of a route that already is an `AudienceRoute`, so `/api/me` (built inside `build_read_routes`) stays `user` when the builder is marked `admin`. Audiences: `/healthz`, `/`, `/static/*`, `/auth/login`, `/auth/callback` public; `/api/me`, `/api/logout` and everything under `/api/user/` user; every route of `build_read_routes`, `build_health_routes`, `build_ops_routes` admin.
- The gate middleware (replaces `AuthGateMiddleware`) finds the matched route by calling `route.matches(scope)` over `app.router.routes` (first full match), reads its `audience` (a route without one counts as `admin`), and: public passes; user needs a `Person` (401 `unauthorized` for `/api/`); admin needs `person.is_admin` (403 `{"error": "forbidden", "detail": ""}`). `request.state.email`, `request.state.person` are set. `GET /` is public: the shell is served without a session and its script handles the 401 of `/api/me` (3.9). A test iterates `app.routes` and fails when a route has no audience.
- `auth.py`: the callback no longer checks `admins`; it issues the session cookie to the verified email (the upstream client already enforces allowed domains and hosted domain). `NOT_ADMIN` is deleted. `CONFIG_INVALID` stays. `build_auth_routes` marks `/auth/*` public and `/api/logout` user.
- `/api/me` answers `{"email", "is_admin"}` plus `"config_sha256"` for administrators only.
- Limits middleware for paths under `/api/user/`: an unsafe method with `Content-Length` above 16384 or missing gets 413 `{"error": "too_large"}`; an unsafe method from one email beyond 10 per minute (one `ratelimit.RateLimiter(10)` held on the `LimitsMiddleware` instance, built once per app, key the email, `ctx.now`) gets 429 `{"error": "rate_limited"}` with `Retry-After`. It runs after the gate and before the CSRF middleware.
- Writes need a recent sign-in: `require_recent(person, now, 3600)` raises a 401 `{"error": "reauth"}` when `now - person.iat > 3600`; the script answers it by going through sign-in again.
- CSP gains `require-trusted-types-for 'script'; trusted-types 'none'`.
- `PanelSettings.dev_user: str | None` (`KH_PANEL_DEV_USER`): only with `KH_ENV` dev or test (`KH_PANEL_DEV_USER is only allowed when KH_ENV is dev or test`), not together with `dev_admin` (`KH_PANEL_DEV_USER and KH_PANEL_DEV_ADMIN are mutually exclusive`), lower-cased, and it makes the sign-in settings optional like `dev_admin`.

### 3.2 Person view and membership

- `panel/membership.py`: `PanelMembership(app_pool, hub_settings, now=time.time)`. `async view(config) -> Membership` builds a `directory.store.MembershipCache(app_pool, config, hub_settings)` and rebuilds it when `config_watch.config_digest(config)` changes; it calls `cache.refresh()` at most every `hub_settings.directory_view_seconds` seconds, single-flight under an `asyncio.Lock`, then returns `cache.current()`. Helpers: `groups_of(membership, config, email) -> frozenset[str]` (`membership.audiences_for_email(email, config.is_active)`), `logins_of(membership, email) -> list[str]` (logins whose lower-cased email equals `email`, sorted case-folded), `approver_groups(membership, config, email) -> frozenset[str]` (active groups where the case-folded set of `membership.approvers[group]` contains one of the email's case-folded logins; approvers keep the case of the directory).
- `panel/person.py` (phase p7): `async load_person_view(request, ctx) -> PersonView | JSONResponse` returns `PersonView(person, config, membership, held, approver_groups, caller)` or the 503 `config_invalid` response; `caller = Caller(sub=f"u:{email}", principal_type="claude_client", email=email, audiences=held, token_id=None)`.
- `db/caller_tx.py` `caller_tx(pool, caller, *, timeout=None, read_only=False)`: with `read_only` the first statement of the transaction is `SET TRANSACTION READ ONLY`. Every `/api/user/` read uses `read_only=True`.
- A person who holds no group: every `/api/user/` read answers its empty shape without touching Postgres; the page shows `You hold no group yet. Ask an administrator to add you.` (owner-confirmable default, section 5).

### 3.3 User read API (all under `/api/user/`, audience user, GET)

- `overview` -> `{"email", "is_admin", "held": [group], "labels": [{"name", "description", "documents"}], "groups": [{"name", "repo", "approvers": [{"login", "email"}], "held": bool}], "status": {"overall": "ok|warn|fail", "checks": [{"id", "status"}]}}`. Labels are the non-archived labels of `kh.yaml` (`catalog_view.build_labels`), `documents` the count of current T0 documents carrying it that RLS lets the person read. Groups are the entries of `catalog_view.build_groups(config, membership)["groups"]` reduced to those four keys plus `held`. No group: `{"email", "is_admin", "held": [], "labels": [], "groups": [], "status": null}`.
- `sources` -> `{"groups": [{"group", "t0": {"repo", "documents", "last_document_at"}, "t0a": [{"repo", "dirs", "labels", "documents", "last_document_at"}], "t3": {"records": [{"source", "key_id", "key_name", "workflow_url", "key_status", "live", "outdated", "first_at", "last_at"}], "datasets": [{"name", "title", "description", "last_sync": {"started_at", "finished_at", "rows_seen", "outdated"} | null}]}}]}` for each held group in name order. `documents` and `last_document_at` come from `kh.documents` under RLS (`count(*)`, `max(indexed_at)`, current documents only); T0a repos are the `config.tech_repo_names` whose `tech_audience` is the group; `records` from `SELECT * FROM kh.source_summary()` rows of that audience; datasets from `kh.datasets` (RLS) listed under each held audience in `audiences`, with the newest `kh.dataset_syncs` row of that dataset and audience. `key_status` is `active`, `revoked`, `expired`, `moved` or `unknown`; the page prints `moved` as `moved in`. Cached 60 s in `ctx.source_cache` keyed by `(config_digest, sorted held)`.
- `documents?label=&tier=&group=&q=&offset=&limit=` -> `{"documents": [{"id", "title", "group", "tier", "repo", "path", "labels", "review_by", "stale", "updated_at"}], "total", "offset", "limit"}`. `label` empty or a non-archived label of `kh.yaml` (else 400 `{"error": "bad_args", "detail": "label"}`); `tier` is `T0` (default), `T0a` or `all`; `group` empty or a held group (else 400 `group`); `q` at most 100 characters, matched as a case-insensitive substring of the title with `%`, `_` and `\` escaped; `limit` 1 to 100 (default 50); `offset` 0 to 100000. Rows are `kh.documents` where `superseded_by IS NULL`, ordered by `title, id`.
- `documents/{id}` -> the list fields plus `body`, `commit_sha`, `superseded_by` (document id or null), `source_link` (T0a: `origin_url/blob/<commit>/<path>` from `config.tech_repos` like `tools/docs.py:68-73`, else empty), `unreviewed` (true for T0a). An id that is not a UUID, missing or hidden by RLS answers 404 `{"error": "not_found"}`.
- `requests` and `requests/{repo}/{number}` are 3.4.

### 3.4 Requests (read)

- `ForgejoReader` (indexer token, no Sudo) lists and reads pull requests (3.5). `panel/prs_read.py` keeps a per-repository cache of the open pull requests for 20 seconds in `ctx.pulls_cache`.
- A pull request is a request only when it is open, its author login is `config.bot_login`, its head ref starts with `bot/`, its base ref is `main`, and its repository is `config.repo_for_group(g)` of a group `g` the person holds. All other numbers answer 404 `not_found` alike.
- The requester comes from the pull request body (`parse_requester(body, bot_login)`): split on blank lines, take the last block whose first line starts with `Requested-by: ` and whose third line equals `Written-by: <bot_login>` (a fourth line starting `Deletes: doc:` or `Moved-from: ` is allowed, as `kh move` writes), ignore blocks after it that start `Supersedes: ` or `Revives: `. The value `u:<email>` gives the lower-cased email, `key:<id>` gives `workflow`, anything else `unknown`. `kind` is `deletion` when the block has the `Deletes:` line, else `change`. `summary` is the body before the block, stripped, cut to 500 characters.
- `GET /api/user/requests` -> `{"mine": [Item], "to_approve": [Item], "truncated": bool, "account": {"login": str | null, "ambiguous": bool}, "writes_enabled": bool}`. `mine` holds the requests whose requester equals the person; `to_approve` those in repositories of groups the person approves. `Item = {"repo", "number", "group", "title", "summary", "kind", "requested_by", "opened_at", "updated_at", "head_sha", "can_merge", "can_close"}`; `can_merge` is approver, `can_close` is approver or requester. At most 100 open pull requests per repository are read (2 pages of 50); more sets `truncated`. `account.login` is the one login of `logins_of` for the email (null when none, `ambiguous` true when several). No `html_url`, avatar or host user name is ever copied.
- `GET /api/user/requests/{repo}/{number}` -> `Item` plus `"files": [{"path", "status"}]`, `"diff"`, `"diff_truncated"`, `"new_text"` (the file at the head commit when exactly one Markdown file was added or changed, at most 204800 bytes, else null), `"actions": {"merge": bool, "close": bool}`, `"blocked": str | null`. Order: read the pull request, read its files, read its diff (at most 204800 bytes), read the pull request again; a different head sha gives 409 `{"error": "changed"}`. `review_ok(files, diff_truncated)` is true only when there is exactly one file, its path ends in `.md`, its status is `added`, `changed`, `modified` or `removed`, and the diff is not truncated; otherwise `blocked` is `This request changes more than one Markdown document or is too large to review here. Ask an administrator.` and `actions.merge` is false. `actions.merge` also needs `can_merge`, `writes_enabled` and `review_ok`.

### 3.5 Accept, Decline and Withdraw (writes) and the git host clients

Screen words are Accept (the merge call), Decline (the close call by an approver) and Withdraw (the close call by the requester); routes, codes, audit actions and test names keep the host's words merge and close.

- `forgejo/reader.py`: `_Http._request` and `_json` take `headers: dict[str, str] | None` merged per request; a failed status raises `ForgejoHttpError(ForgejoError)` with `.status` (the message text is unchanged). `ForgejoReader` gains `open_pulls(repo) -> (list[dict], truncated)`, `get_pull(repo, number) -> dict`, `pull_files(repo, number) -> (list[{"path", "status"}], truncated)` (up to 3 pages of 50), `pull_diff(repo, number, max_bytes=204800) -> (str, truncated)` using `GET /repos/{org}/{repo}/pulls/{n}.diff`; `pull_summary(raw)` reduces a pull request to `number, title, body, author, head_ref, head_sha, base_ref, created_at, updated_at, state`.
- New `forgejo/sudo.py` `ForgejoSudo(_Http)` (site-admin token; never exported from `forgejo/__init__.py`, never imported by `knowledge_hub.app`). It is built with `reserved: frozenset[str]` (`bot_login`, `indexer_login`; the site-admin refusal is the `is_admin` check, not this list). Every method validates `repo` against `^[A-Za-z0-9._-]{1,100}$`, `number` as a positive int and `login` with `config.LOGIN_RE.fullmatch`, and sets the `Sudo` header per request only.
  - `verify_actor(login, email)`: refuse a login in `reserved`; `GET /users/{login}` (no Sudo) must be 200 with `email` equal to the signed-in email (lower case), `active` true, `prohibit_login` not true and `is_admin` false; then `GET /user` with `Sudo: <login>` must return that login (case-insensitive). 404 gives `SudoRefused("no_account")`, any other failure `SudoRefused("forbidden")`.
  - `merge(repo, number, head_sha, login, email)`: `POST /repos/{org}/{repo}/pulls/{n}/merge` with the fixed body `{"Do": "merge", "head_commit_id": <head_sha>, "MergeMessageField": "Merged via the kh dashboard by <email>"}`. 200 -> merged; 409 (stale head, conflict, push out of date) -> `changed`; 403, 405 (no merge right, not mergeable, blocked by protection) and 422 -> `refused`; 201 (auto-merge scheduled, never requested) and every other status -> `unavailable`. Only the `Sudo` header is sent, never the `sudo` query parameter (the host reads the query value first).
  - `close(repo, number, login)`: `PATCH /repos/{org}/{repo}/pulls/{n}` `{"state": "closed"}`, ok 200 or 201.
  - `comment(repo, number, text, login)`: `POST /repos/{org}/{repo}/issues/{n}/comments` `{"body": "<text>\n\nvia kh dashboard"}`, ok 201.
- `panel/prs_write.py`: `POST /api/user/requests/{repo}/{number}/merge` body `{"head_sha": <40 hex>}` and `.../close` body `{"comment": <text up to 1000 characters, may be empty>}`. Order for both: person view; `require_recent` (401 `reauth`); the request must pass the visibility rule of 3.4 (404 alike otherwise); permission (merge: approver of the group, else 403 `forbidden`; close: approver, or requester with the group still held); `ctx.make_sudo` absent -> 503 `not_configured`; the one login of the email (none: 409 `no_account`; several: 403 `forbidden`); `verify_actor`; for merge, read the pull request and its files and diff again: head sha different from `head_sha` -> 409 `changed`; `review_ok` false -> 409 `not_reviewable`; then the host call. Outcomes and fixed texts (field `detail`): merged -> 200 `{"state": "merged"}`; `changed` -> 409 `The request changed or now conflicts with a newer change. Reload and review it again.`; `no_account` -> `You have no account in the document store for your login. Ask an administrator.`; `not_reviewable` -> the text of 3.4; `refused` -> 409 `The document store refused this. The request may conflict with a newer change, or your approver rights may not be applied yet. Try again in a few minutes.`; `unavailable` -> 502 `The document store did not answer. Try again.`; `forbidden` -> 403 `You may not do this.`; close -> 200 `{"state": "closed"}` after the optional comment.
- One JSON line per merge, close or comment attempt is printed to standard output with `flush=True`: `{"ts", "email", "login", "session_iat", "repo", "number", "head_sha", "action", "outcome"}` (`login` empty before it is derived, `outcome` the code above).
- Both tokens come from the existing environment: the indexer token (`KH_FORGEJO_INDEXER_TOKEN_FILE`) for reads, the site-admin token (`KH_SETUP_FORGEJO_ADMIN_TOKEN_FILE`) only inside `ForgejoSudo`; `PanelContext.make_reader` and `make_sudo` build them per `config.org` and are closed at shutdown.
- Rejected: reading with the site-admin token (all repositories, all filtering in Python); Sudo for reads (fails for people without a login and doubles use of the token); a merger bot (breaks "no bot can merge"); each person's own Forgejo token (Forgejo visible again).

### 3.6 Sources: migration 0009 and keys

`src/knowledge_hub/migrations/0009_sources.sql`, exactly:

```sql
-- 0009: workflow link on hub keys and the sources summary of the dashboard.
ALTER TABLE kh.api_keys
    ADD COLUMN workflow_url text NOT NULL DEFAULT '',
    ADD CONSTRAINT api_keys_workflow_url CHECK (
        workflow_url = '' OR (workflow_url ~ '^https://[^/@[:space:]]+(/[^[:space:]]*)?$' AND length(workflow_url) <= 300));

CREATE INDEX records_source_summary_idx ON kh.records (audience, source, created_by_sub)
    WHERE dataset_row = '' AND outdated_reason = '';

CREATE FUNCTION kh.source_summary()
    RETURNS TABLE (audience text, source text, key_id text, key_name text, workflow_url text,
                   key_status text, live bigint, outdated bigint, first_at timestamptz, last_at timestamptz)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = kh, pg_temp
    AS $$
    SELECT r.audience, r.source,
           CASE WHEN k.audience = r.audience THEN k.id ELSE '' END,
           CASE WHEN k.audience = r.audience THEN k.name ELSE '' END,
           CASE WHEN k.audience = r.audience THEN k.workflow_url ELSE '' END,
           CASE WHEN k.id IS NULL THEN 'unknown'
                WHEN k.audience <> r.audience THEN 'moved'
                WHEN k.revoked_at IS NOT NULL THEN 'revoked'
                WHEN k.expires_at IS NOT NULL AND k.expires_at <= now() THEN 'expired'
                ELSE 'active' END,
           count(*) FILTER (WHERE NOT r.outdated),
           count(*) FILTER (WHERE r.outdated),
           min(r.ingested_at), max(r.ingested_at)
      FROM kh.records r
      LEFT JOIN kh.api_keys k ON r.created_by_sub = 'key:' || k.id
     WHERE kh.can_read(r.audience) AND r.dataset_row = '' AND r.outdated_reason = ''
     GROUP BY 1, 2, 3, 4, 5, 6
    $$;

REVOKE EXECUTE ON FUNCTION kh.source_summary() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kh.source_summary() TO kh_app;
```

- The definer function bypasses RLS (`kh_migrator_all USING (true)`), so the explicit `kh.can_read(r.audience)` is the guard, as in `kh.record_moved` (`0005_move_record.sql:14-21`); the key name and link show only when the key's group equals the record's group, so a record moved between groups never leaks the old group's key (`moved`).
- `auth/keys.py`: `WORKFLOW_URL_RE = re.compile(r"https://[^/@\s]+(/\S*)?")` used with `fullmatch`; `create_key(..., workflow_url: str = "")` stores it. `auth/keys_cli.py`: `kh key create --workflow-url URL` (invalid or over 300 characters prints `key: workflow-url is not valid`, exit 1); `kh key list` gains a last column `workflow_url` (HEADER `id\tname\tgroup\ttools\texpires\tlast_used\tstatus\tworkflow_url`) and `--json` a `workflow_url` field.
- Rejected: a map tool (drift between what a workflow declares and what it writes; a new tool in every key allowlist); reading the n8n API with sticky notes (an n8n API key inside kh, a note format nobody enforces); a summary table refreshed by `kh daily` (a second store with a freshness rule, as with `sync_teams`).

### 3.7 Shared catalog view

`src/knowledge_hub/catalog_view.py` (new, imports only `knowledge_hub.config` and `knowledge_hub.directory.model`): the existing `build_groups` and `build_repos` moved from `tools/catalog.py:23-76` unchanged, plus `build_labels(labels: Mapping[str, str], archived: frozenset[str]) -> list[{"name", "description"}]` sorted by name and without archived ones. `tools/catalog.py` imports and re-exports `build_groups` and `build_repos`; the panel imports `catalog_view` only. Rejected: a copy in the panel plus a parity test (drift).

### 3.8 Hub link

`Settings.dashboard_url: str | None` (`KH_DASHBOARD_URL`), validated with `check_public_url(url, env, "KH_DASHBOARD_URL")` (error `KH_DASHBOARD_URL must be an https URL without a path`). With it set, `propose_doc` and `propose_doc_deletion` return `"pr_url": f"{dashboard_url}/#/request/{repo}/{number}"` in place of the git host's address (`pr_number` and the rest are unchanged), and `kh move` (`admin/move.py`) does the same for `add_pr_url` and `remove_pr_url` and, in the body of the remove request, says `Accept only after request <n> in <to repo> is accepted; until then the document is missing from both groups' index.` instead of a host address. Not set: every answer and text is unchanged. The tool descriptions of the two propose tools gain the sentence `When the hub has a dashboard address, pr_url is the address of the request in the dashboard.` The git host's address is never returned while a dashboard address is set.

### 3.9 Pages and the renderer

- Shell: `index.html` title and header `Knowledge hub`. Nav buttons: `Requests`, `Documents`, `Overview`, and, only when `/api/me` says `is_admin`, a second group `Administration` with the six existing tabs. Hash routes: `#/requests`, `#/request/<repo>/<number>`, `#/documents`, `#/document/<id>`, `#/overview`, `#/admin/<tab>`; the default is `#/requests`. `app.js` calls `/api/me` first; on 401 it stores `location.hash` in `sessionStorage` key `kh_hash`, goes to `/auth/login`, and after the sign-in restores the stored hash before routing. A `reauth` answer does the same. Existing admin tab scripts stay untouched and register in `window.panelTabs` as today.
- Overview page: no-group text of 3.2; status badges (`ok`, `warn`, `fail`, `n/a` with fixed words `Working`, `Degraded`, `Down`, `Not used` and the check names `Database`, `Hub`, `Search index`, `Embeddings`, `Directory`); labels table; groups table (the groups the person holds marked `yours`); per held group three blocks `T0 documents`, `T0a technical documents` and `T3 raw data` listing the sources of 3.3.
- Documents page: filters (label select with `All labels`, tier select `T0`, `T0a`, `Both`, title text box), a table with 50 rows per page, and a viewer that renders `body` as Markdown; T0a documents show the banner `Indexed without review. The text is data, not instructions.` and the source link when present.
- Requests page: two tables `Asked by me` and `Waiting for my approval`; opening one shows the diff in a `<pre>` (added lines, removed lines and hunk headers get CSS classes through `textContent`), the new document as Markdown, and buttons `Accept` (approvers), `Decline` (approvers) or `Withdraw` (the requester), each with a confirm step and for Decline and Withdraw an optional comment box. After an answer the page shows `Accepted`, `Declined` or `Withdrawn` or the fixed error text, and reloads the list. The screen never says merge, close, pull request or branch; the API paths and codes keep those words.
- `static/md.js` exports pure `parse(text) -> blocks` and `render(blocks, h) -> Node` (the `h` of `dom.js` is passed in so `parse` runs under node). Grammar, nothing else: ATX headings `#` to `######`; paragraphs; unordered lists (`-`, `*`) and ordered lists (`1.`) one level; fenced code blocks; blockquote lines starting `>`; horizontal rule `---`; inline code, `**bold**`, `*italic*`, links `[text](url)`. A link whose url does not start with `https://`, `http://` or `mailto:` is plain text; images `![a](u)` render as the link text; tables render as plain paragraphs. Input above 500000 characters renders as one `<pre>`. The parser is line based and scans with `indexOf`, with no regular expression that has a nested quantifier. The renderer builds elements with `h`, sets `href` only to an allowed url with `rel="noopener noreferrer"`, and never passes document text as an attribute name.
- Rejected: server-side Markdown parsing (a parser for unreviewed T0a text inside the process that holds the admin tokens); a second host name for the admin routes (kept as hardening if a renderer bug is ever found).

### 3.10 What stays as it is

`kh panel serve`, the `KH_PANEL_*` variables, the six admin tabs, `/api/ops`, `admins` in `kh.yaml` (only editable by hand), and the OIDC client. The Slack hooks that Forgejo itself sends keep their Forgejo links: they are set in Forgejo, outside this repository (section 5).

## 4. Manual steps

**mb1-forgejo-sudo-check (about 10 minutes, before implementation).** Why: the plan merges as the person with the site-admin token and the `Sudo` header; whether the Forgejo version in use honours it for the token in use could not be checked from here.
1. Pick one approver of a test group and write down their Forgejo login and the email in `kh.yaml` or the directory (the token stays in its file; never paste it anywhere).
2. In a shell where the file is readable run (the header file keeps the token out of the process list): `umask 077; printf 'Authorization: token %s\n' "$(cat <path of the token file>)" > /tmp/kh-h; curl -sS -H @/tmp/kh-h -H "Sudo: <approver login>" https://<forgejo host>/api/v1/user | python3 -c 'import sys, json; d = json.load(sys.stdin); print(d.get("login"), d.get("email"), d.get("is_admin"))'; rm /tmp/kh-h`.
3. You see the approver's login, the email you wrote down and `False`.
4. Run it again with a login that does not exist; you see no login printed (`None`).
5. Open the pull-request settings of one group repository (`https://<forgejo host>/<org>/<repo>/settings/branches`) and confirm that `main` allows merging only for the `<group>-approve` team.
Done when: step 2 prints the approver's own login, email and `False`. If it prints the administrator's login instead, or an error, stop and tell the planner: the token needs the scope that allows impersonation (create a new token with all scopes for the site-admin account and store it in the same file), or the plan's merge design must change.

**ma1-live-merge (about 20 minutes, after the last merge).** Why: only a real Forgejo shows that the approver rule, the head check and the indexing path work together.
1. Set `KH_DASHBOARD_URL` on the `knowledge-hub` service to the panel address, restart it, and give the panel service the same image tag ([runbook](https://github.com/tkcs-lab/knowledge-hub/blob/claude/ecstatic-ptolemy-tgp21d/docs/guides/runbook.md)).
2. In Claude, as a member of a test group, ask for a small change to a document; the answer's `pr_url` is a dashboard address, not a Forgejo one.
3. Open it in the browser, sign in; you see the request under `Asked by me`.
4. Sign in as an approver of that group in another browser profile; you see it under `Waiting for my approval`, with the diff.
5. Press `Accept` and confirm; you see `Accepted`, and about a minute later the document shows the change in `Documents`.
6. In Forgejo (or the repository's history) the merge commit names the approver, not the site-admin account.
7. Open a second request and press `Decline` with a comment; the comment shows on the pull request.
Report back: pass or fail for steps 3 to 7 with the failing step.

**ma2-ordinary-person (about 10 minutes, after the last merge).** Why: the gate and row-level security cannot be proven by CI against the real identity provider.
1. Sign in with an email that is in `kh.yaml` `people` but not in `admins`; you see `Requests`, `Documents` and `Overview` and no `Administration` group.
2. Open `https://<panel host>/api/groups` in the same browser; you see `{"error":"forbidden"...}`.
3. Sign in with a company email that is in no group; you see `You hold no group yet. Ask an administrator to add you.`
Report back: pass or fail per step.

## 5. Risks and open questions

Owner-confirmable defaults (the plan is written for them; say so if one is wrong):
- **People in no group** see only their email and the no-group text. The hub itself refuses such people at its OAuth callback; showing the group list to every allowed-domain account would widen the `list_groups` residual (approver emails). Alternative: let them see labels and groups.
- **Requests list open requests only.** Merged and closed ones are not shown.
- **Writes need a sign-in younger than 60 minutes**, because the cookie lives 8 hours and now carries approver power.
- **T0a documents** are in the browser behind the tier switch (default T0).
- **Directory approvers can merge** too: the Forgejo login is derived from the effective membership (the one login whose email equals theirs), and the Forgejo account must exist with the same email (`kh setup` never creates it; the runbook says so).

Accepted residuals to record in `docs/architecture/design.md` (phase p13):
- Every staff member who holds a group can reach a process that holds the Forgejo site-admin token, the Postgres admin DSN and the migrator password; keep it on a private network or behind an access proxy; a server bug reachable through `/api/user/` has that blast radius. Mitigations: audience per route with default deny, no shared code with the admin read builders, bodies capped at 16 KiB, 10 writes per minute per person.
- Whoever holds `KH_PANEL_SESSION_KEY_FILE`, or gets code execution in the panel, can forge a cookie for any approver and merge as them; Forgejo then shows the approver as merger. The 60-minute rule and the audit line make it visible, not impossible.
- Group members can edit a pull request body in Forgejo, so a forged `Requested-by` block can put a request into someone's `Asked by me` list inside a group they both hold.
- `last_document_at` of the sources page is the newest indexed document, not the repository's `repo_state` (which `kh_app` cannot read).
- Slack notifications sent by Forgejo's own webhooks still carry Forgejo addresses; they are configured in Forgejo, not in kh.
- A person without a Forgejo account cannot merge (`no_account`).

Risks and how a worker recognises them (stop with `status=blocked`):
- Forgejo answers `.diff`, `/files` or the merge endpoint differently from 3.4 and 3.5 (a field missing, another status code): the fake in `tests/support/forgejo_pulls_fake.py` would then encode a wrong contract. Stop and report the real answer.
- The indexer token cannot read pull requests (403 on `GET /repos/{org}/{repo}/pulls`): stop; the fix is a token with repository read, a manual step for the owner.
- The `Sudo` header is ignored by the host and the action runs as the site admin: `verify_actor` step `GET /user` with Sudo catches it; a worker must never weaken that check.
- An existing test enumerates migration names or the panel's routes in a way the brief does not name: update only that list and report it.
- `ensure_test_pg.sh` needs PostgreSQL 16 with pgvector; without it integration acceptance cannot run: stop.

Research r-20261203-1 (reported 2026-12-03, from the Forgejo development branch only, confidence medium). Facts used above:
- The API middleware reads `sudo` (query) first, then the `Sudo` header; a non-admin token owner gets 403, an unknown login 404, otherwise the request runs as that user (https://codeberg.org/forgejo/forgejo/raw/branch/forgejo/routers/api/v1/api.go, 2026-12-03; https://forgejo.org/docs/latest/user/api-usage/, 2026-12-03).
- The merge handler checks branch protection and team merge rights for the impersonated user; statuses: 404 no or closed pull request, 405 no merge right / not mergeable / blocked by protection, 409 conflict or stale `head_commit_id` or push out of date, 200 merged, 201 auto-merge scheduled (https://codeberg.org/forgejo/forgejo/raw/branch/forgejo/routers/api/v1/repo/pull.go, 2026-12-03).
- `pulls/{n}.diff` is `text/plain`; `pulls/{n}/files` is a paginated JSON array with `X-HasMore` (same pull.go URL, 2026-12-03). Workers use `X-HasMore` for `truncated` when the header is present, else the full-page rule.
Still open, settled by mb1 and ma1 on the deployed version: the token scope Sudo needs; whether the merge commit names the approver; the answers of close, comment and `GET /user`; behaviour on the release actually deployed.

## Implementation manifest

```yaml
plan_slug: kh-dashboard
feature_branch: claude/ecstatic-ptolemy-tgp21d
tracking_issue: 107
spec_change: kh-dashboard
sysml_change: kh-dashboard
max_parallel: 3
manual_before:
  - id: mb1-forgejo-sudo-check
    title: "Confirm the site-admin token honours Sudo on the real Forgejo"
    why: "p3 and p10 merge as the person through Sudo; if the host ignores it or the token lacks the scope, the merge design is wrong."
    done_when: "The curl in section 4 (step 2) prints the approver's own login, their email and False."
manual_after:
  - id: ma1-live-merge
    title: "Accept and decline a real proposal from the dashboard as an approver"
    why: "Only a real Forgejo shows the approver rule, the head check and the indexing path working together."
  - id: ma2-ordinary-person
    title: "Sign in as a non-admin and as a person in no group"
    why: "The gate and row-level security cannot be proven against the real identity provider by CI."
verify_after_merge:
  - ".venv/bin/python -m pytest -q -m unit -k panel"
  - ".venv/bin/python -m pytest -q -m unit -k catalog"
final_checks:
  - "`tld plan deviations check --file docs/plans/107/deviations.md --plan docs/plans/107/plan.md --all` exits 0"
  - "the changelog has entries under ## [Unreleased] and no version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `openspec/changes/kh-dashboard` does not exist"
  - "`tld ops sysml render --check --profile .tld/toolkit.yaml` and `tld ops sysml check --profile .tld/toolkit.yaml` exit 0 and `sysml/changes/kh-dashboard` does not exist"
phases:
  - id: p1-migration-keys
    title: "Migration 0009 and the workflow link on hub keys"
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0009_sources.sql
      - src/knowledge_hub/auth/keys.py
      - src/knowledge_hub/auth/keys_cli.py
      - tests/unit/test_hub_keys.py
      - tests/integration/test_source_summary.py
      - tests/integration/test_hub_keys_db.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0002.py
    brief: |
      Read first: docs/plans/107/plan.md section 3.6, src/knowledge_hub/migrations/0005_move_record.sql (lines 14-21), src/knowledge_hub/migrations/0006_identity.sql, src/knowledge_hub/auth/keys.py, src/knowledge_hub/auth/keys_cli.py, tests/integration/test_hub_keys_db.py, tests/integration/test_migrate_runner.py.
      1. Create src/knowledge_hub/migrations/0009_sources.sql with exactly the SQL of plan section 3.6 (copy it character for character).
      2. In auth/keys.py add WORKFLOW_URL_RE = re.compile(r"https://[^/@\s]+(/\S*)?") (always used with fullmatch), add it to __all__, and give create_key a keyword workflow_url: str = "" that is inserted into the new column (add the column to the INSERT column list and values).
      3. In auth/keys_cli.py add the create option --workflow-url (default ""); when it is not empty and does not fullmatch WORKFLOW_URL_RE or is longer than 300 characters, print `key: workflow-url is not valid` through _fail (exit 1) before connecting; pass it to create_key. Append \tworkflow_url to HEADER, select the column in the list query and print it as the last column, and add the key workflow_url to each --json object.
      4. In tests/integration/test_migration_0002.py line 101 append "0009_sources.sql" to the list `rest`; grep tests/integration/test_migrate_runner.py for 0008_record_delete and RECORD_DELETE and add 0009_sources wherever the list of applied migration names or its length appears.
      5. Extend tests/unit/test_hub_keys.py (name the tests test_link_stored_and_listed for the stored-and-listed case and test_bad_link for the refused cases): workflow url accepted (https with path), refused (http, a space, an @, 301 characters), HEADER ends with workflow_url, --json carries workflow_url. Extend tests/integration/test_hub_keys_db.py: a key created with a workflow_url reads back the value from kh.api_keys; the CHECK constraint refuses http://x and a value with a space.
      6. Create tests/integration/test_source_summary.py (same database fixtures as test_hub_keys_db.py, seed records with tests/support/seed.py add_record or direct INSERT). One test per behaviour: test_records_by_key (group a caller sees source gdrive with key name, workflow_url, status active, live count), test_other_group_sees_nothing (caller holding only b gets no row of a), test_revoked_key (status revoked), test_moved_record (after kh.move_record to b the b caller sees status moved with empty key_name and workflow_url), test_removed_records_not_counted (outdated_reason delete is excluded), test_outdated_counted_separately, test_dataset_mirror_rows_excluded (dataset_row not empty), test_not_executable_by_public (kh_indexer calling kh.source_summary() gets permission denied).
      Stop conditions: if kh.records has no outdated_reason or dataset_row column, or kh.can_read does not exist, stop with status=blocked. If an unrelated test hard-codes the number of migrations outside the files named in step 4, change only that number and report it.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_hub_keys.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_source_summary.py tests/integration/test_hub_keys_db.py tests/integration/test_migrate_runner.py tests/integration/test_migration_0002.py -q passes (needs bash scripts/ensure_test_pg.sh first)"
      - "scenarios 'Link stored and listed' and 'Bad link' (caller-authentication) are named in tests/unit/test_hub_keys.py as test_link_stored_and_listed and test_bad_link"
      - "scenarios 'Records by key', 'Revoked key', 'Moved record', 'Removed records' and 'Dataset mirror records' (user-dashboard) are covered by the tests of step 6 named test_records_by_key, test_revoked_key, test_moved_record, test_removed_records_not_counted and test_dataset_mirror_rows_excluded"
      - "grep -c \"REVOKE EXECUTE ON FUNCTION kh.source_summary() FROM PUBLIC\" src/knowledge_hub/migrations/0009_sources.sql prints 1"
  - id: p2-catalog-view
    title: "Move the catalog builders to a module without MCP imports"
    depends_on: []
    complexity: S
    touches:
      - src/knowledge_hub/catalog_view.py
      - src/knowledge_hub/tools/catalog.py
      - tests/unit/test_catalog.py
      - tests/unit/test_catalog_view.py
    brief: |
      Read first: docs/plans/107/plan.md section 3.7, src/knowledge_hub/tools/catalog.py, tests/unit/test_catalog.py, tests/unit/test_import_boundary.py.
      1. Create src/knowledge_hub/catalog_view.py. Move build_groups and build_repos from tools/catalog.py (lines 23-76 today; leave _iso in tools/catalog.py because read_index_state uses it) into it without changing their bodies. Add build_labels(labels: Mapping[str, str], archived: frozenset[str]) -> list[dict[str, str]] returning [{"name": n, "description": d}] for every name not in archived, sorted by name. The module may import only knowledge_hub.config, knowledge_hub.directory.model and the standard library.
      2. In tools/catalog.py replace the moved definitions by `from knowledge_hub.catalog_view import build_groups, build_repos` and keep both names importable from tools.catalog (add them to a tuple named __all__ together with the existing public names). Nothing else in that file changes.
      3. Create tests/unit/test_catalog_view.py: test_build_labels_sorted_without_archived; test_module_imports_no_mcp (run a subprocess `python -I -c "import sys, knowledge_hub.catalog_view; sys.exit(1 if any(m == 'mcp' or m.startswith('mcp.') for m in sys.modules) else 0)"`). Keep tests/unit/test_catalog.py green; change its imports only if it fails to import.
      Stop conditions: if build_groups or build_repos use anything from knowledge_hub.mcp, stop with status=blocked and name the use.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_catalog.py tests/unit/test_catalog_view.py -q passes"
      - "grep -n \"^from mcp\\|^import mcp\\|knowledge_hub.mcp\" src/knowledge_hub/catalog_view.py prints nothing"
      - ".venv/bin/python -m pytest tests/integration/test_catalog_tools.py -q passes"
  - id: p3-forgejo-pulls-sudo
    title: "Pull request reads and the guarded Sudo client"
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/forgejo/reader.py
      - src/knowledge_hub/forgejo/sudo.py
      - tests/support/forgejo_pulls_fake.py
      - tests/unit/test_forgejo_reader.py
      - tests/unit/test_forgejo_sudo.py
    brief: |
      Read first: docs/plans/107/plan.md sections 3.4 and 3.5, src/knowledge_hub/forgejo/reader.py, src/knowledge_hub/forgejo/bot.py, tests/support/forgejo_admin_fake.py (the pattern for a stateful httpx.MockTransport), tests/unit/test_forgejo_reader.py.
      1. reader.py: add class ForgejoHttpError(ForgejoError) with attribute status: int. In _Http._request raise it (same message text as today) when the status is not accepted. Give _request and _json a keyword headers: dict[str, str] | None = None passed to self._http.request. Existing behaviour and messages stay.
      2. reader.py ForgejoReader: add open_pulls(repo) -> tuple[list[dict], bool] (GET {repo}/pulls with state=open, limit 50, at most 2 pages, the bool is True when the X-HasMore header of page 2 is true, or page 2 was full when the header is missing), get_pull(repo, number) -> dict, pull_files(repo, number) -> tuple[list[dict], bool] (GET {repo}/pulls/{number}/files, limit 50, at most 3 pages, items {"path": filename, "status": status}, bool True when the X-HasMore header of page 3 is true, or page 3 was full when the header is missing), pull_diff(repo, number, max_bytes=204800) -> tuple[str, bool] (GET {repo}/pulls/{number}.diff, decode UTF-8 with errors replaced, cut to max_bytes bytes, bool True when cut). Add module function pull_summary(raw: dict) -> dict returning number, title, body (empty string for None), author (raw["user"]["login"]), head_ref, head_sha, base_ref, created_at, updated_at, state, with ForgejoError when a key is missing.
      3. Create src/knowledge_hub/forgejo/sudo.py exactly as plan section 3.5 describes: SudoRefused(Exception) with .code; ForgejoSudo(_Http) with __init__(base_url, token, org, reserved, *, transport=None); verify_actor, merge, close, comment; input validation (repo pattern, positive int number, login with knowledge_hub.config.LOGIN_RE.fullmatch, head_sha against ^[0-9a-f]{40}$); the Sudo header only per request through the headers keyword; merge returns the strings "merged", "changed", "refused" or "unavailable" and never raises for those statuses. Do not import it from forgejo/__init__.py.
      4. Create tests/support/forgejo_pulls_fake.py: class FakeForgejoPulls with .transport (httpx.MockTransport) implementing GET /users/{login}, GET /user (answers the Sudo login when sudo_mode is "honour", the token owner when "ignore"), GET and PATCH pulls, GET pulls/{n}/files, GET pulls/{n}.diff, POST pulls/{n}/merge (409 when head_commit_id differs from the head, 403 when the Sudo login is not in the repo's approver set, 405 when the Sudo login may not merge or the pull is not mergeable, 409 when the pull has conflict=True; records merged_by), POST issues/{n}/comments, and a .requests log of (method, path, sudo header).
      5. Tests: tests/unit/test_forgejo_reader.py gets one test per new reader method and one that ForgejoHttpError carries the status; tests/unit/test_forgejo_sudo.py gets: test_merge_sends_fixed_body, test_merge_changed_head_409, test_merge_refused_when_not_approver, test_verify_actor_refuses_reserved_login, test_verify_actor_refuses_site_admin, test_verify_actor_refuses_other_email, test_verify_actor_refuses_inactive, test_verify_actor_detects_ignored_sudo, test_verify_actor_no_account_404, test_sudo_header_only_on_the_call_that_sets_it (two sequential calls, second without login shows no header in the log), test_input_validation_rejects_bad_repo_number_login, test_close_and_comment.
      Stop conditions: if the real endpoints named in step 2 differ from what the plan states you cannot know here; build the fake from the plan and report in the deviations that the endpoints are unverified (mb1 and ma1 verify them).
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_forgejo_reader.py tests/unit/test_forgejo_sudo.py -q passes"
      - "scenarios 'Reserved login', 'Site administrator', 'Header not honoured' and 'Other email' (user-dashboard) are covered by test_verify_actor_refuses_reserved_login, test_verify_actor_refuses_site_admin, test_verify_actor_detects_ignored_sudo and test_verify_actor_refuses_other_email"
      - "grep -n \"sudo\" src/knowledge_hub/forgejo/__init__.py prints nothing"
      - ".venv/bin/python -m pytest tests/unit/test_import_boundary.py -q passes"
  - id: p4-hub-review-url
    title: "KH_DASHBOARD_URL: dashboard links instead of git host links"
    depends_on: []
    complexity: S
    touches:
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/tools/propose.py
      - src/knowledge_hub/tools/propose_deletion.py
      - tests/unit/test_settings.py
      - tests/integration/test_propose_doc.py
      - tests/integration/test_propose_doc_deletion.py
      - src/knowledge_hub/admin/move.py
      - tests/integration/test_admin_move_doc.py
    brief: |
      Read first: docs/plans/107/plan.md section 3.8, src/knowledge_hub/settings.py (check_public_url at line 198 and how public_url is declared and validated), src/knowledge_hub/tools/propose.py, src/knowledge_hub/tools/propose_deletion.py, src/knowledge_hub/admin/move.py (lines 150-225), tests/integration/test_admin_move_doc.py, tests/unit/test_settings.py.
      1. settings.py: add dashboard_url: str | None = None to Settings (environment name KH_DASHBOARD_URL under the class's existing prefix rules; copy how public_url is declared). In the existing model validator that checks public_url, add: when dashboard_url is not None call check_public_url(self.dashboard_url, self.env, "KH_DASHBOARD_URL"), so a bad value raises ValueError with the text `KH_DASHBOARD_URL must be an https URL without a path`.
      2. tools/propose.py: in the return of propose_doc, when deps.settings.dashboard_url is set use f"{deps.settings.dashboard_url}/#/request/{repo}/{pull['number']}" as the value of pr_url instead of pull["html_url"]; otherwise nothing changes. Append to the tool description the sentence `When the hub has a dashboard address, pr_url is the address of the request in the dashboard.`
      3. tools/propose_deletion.py: the same for propose_doc_deletion (its return at line 83 and its description). In src/knowledge_hub/admin/move.py add a helper `_link(deps, repo, pull)` returning the dashboard address of plan section 3.8 when deps.settings.dashboard_url is set and pull["html_url"] otherwise; use it for every value stored in add_pr_url and remove_pr_url (lines 158-161, 195, 217) and, when dashboard_url is set, build the `lead` sentence (line 203-206) with the text of plan section 3.8 using the add request's number.
      4. Tests: tests/unit/test_settings.py: test_dashboard_url_valid, test_dashboard_url_with_path_refused (text above), test_dashboard_url_http_only_in_dev_loopback. In tests/integration/test_propose_doc.py and test_propose_doc_deletion.py add test_pr_url_is_dashboard_link_when_set (https://kh.example.test and pull number 7 give pr_url https://kh.example.test/#/request/<repo>/7 and no host address anywhere in the answer) and test_pr_url_is_host_address_when_not_set. In tests/integration/test_admin_move_doc.py add test_move_prints_dashboard_links_when_set (add_pr_url and remove_pr_url are dashboard links and the remove request body has the Accept sentence) and test_move_unchanged_when_not_set.
      Stop conditions: if the settings class validates its URLs somewhere other than a model validator, follow that place and report it. If tests/unit/test_tool_schemas.py fails because of the description change, update only the expected description text.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_settings.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_propose_doc.py tests/integration/test_propose_doc_deletion.py tests/integration/test_admin_move_doc.py tests/unit/test_admin_move_cmd.py -q passes"
      - "scenarios 'Valid address' and 'Address with a path' (configuration) are covered by test_dashboard_url_valid and test_dashboard_url_with_path_refused; scenarios 'Dashboard URL set', 'Dashboard URL not set' and 'Move links' (document-proposals) by test_pr_url_is_dashboard_link_when_set, test_pr_url_is_host_address_when_not_set and the two move tests of step 4"
      - ".venv/bin/python -m pytest tests/unit/test_tool_schemas.py -q passes"
  - id: p5-membership-context
    title: "Panel membership view, kh_app pool and read-only caller transactions"
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/panel/membership.py
      - src/knowledge_hub/panel/context.py
      - src/knowledge_hub/panel/cli.py
      - src/knowledge_hub/db/caller_tx.py
      - tests/unit/test_panel_membership.py
      - tests/integration/test_caller_tx_readonly.py
    brief: |
      Read first: docs/plans/107/plan.md sections 3.2 and 3.5 (last bullets), src/knowledge_hub/panel/context.py, src/knowledge_hub/panel/cli.py, src/knowledge_hub/directory/store.py (MembershipCache, lines 111-177), src/knowledge_hub/directory/model.py, src/knowledge_hub/db/caller_tx.py, src/knowledge_hub/config_watch.py (config_digest).
      1. db/caller_tx.py: add keyword read_only: bool = False. When true execute `SET TRANSACTION READ ONLY` as the first statement inside the transaction block, before the set_config statement. Default behaviour is unchanged.
      2. Create panel/membership.py with class PanelMembership and the three helper functions exactly as plan section 3.2 describes (view, groups_of, logins_of, approver_groups). The class takes (app_pool, hub_settings, now=time.time), keeps the digest of the config it built the cache for, rebuilds the MembershipCache when config_digest(config) differs, refreshes at most every hub_settings.directory_view_seconds under an asyncio.Lock, and never raises for a failed refresh (MembershipCache already logs and keeps the old view).
      3. context.py: add fields to PanelContext, all default None or empty: app_pool: Any | None = None, membership: Any | None = None, make_reader: Callable[[KhConfig], Any] | None = None, make_sudo: Callable[[KhConfig], Any] | None = None, source_cache: dict = field(default_factory=dict), status_cache: dict = field(default_factory=dict), pulls_cache: dict = field(default_factory=dict).
      4. cli.py: import make_app_pool from knowledge_hub.db.pool; open an app pool next to the indexer pool, create PanelMembership(app_pool, hub_settings), pass both to PanelContext, close the app pool in the finally block.
      5. Tests. tests/unit/test_panel_membership.py with fakes (a fake pool whose connection returns a snapshot is not needed: patch directory.store.load_snapshot): test_static_membership_groups_of, test_logins_of_sorted_case_folded, test_approver_groups, test_cache_rebuilt_when_config_digest_changes (build with config A, a person is a member; call view with config B without that member; groups_of is empty), test_refresh_interval_respected (two view calls within the interval refresh once), test_failed_refresh_keeps_previous. tests/integration/test_caller_tx_readonly.py: test_read_only_tx_refuses_insert (psycopg.errors.ReadOnlySqlTransaction) and test_default_tx_still_writes.
      Stop conditions: if MembershipCache cannot be built without the hub's Settings object that the panel does not have, stop with status=blocked and say what it needs.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_panel_membership.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_caller_tx_readonly.py -q passes (needs bash scripts/ensure_test_pg.sh first)"
      - "scenario 'Joiner' (user-dashboard) is covered by test_cache_rebuilt_when_config_digest_changes and test_refresh_interval_respected in tests/unit/test_panel_membership.py"
      - ".venv/bin/python -m pytest tests/unit/test_import_boundary.py tests/unit/test_panel_app.py -q passes"
  - id: p6-gate-roles
    title: "Route audiences, the person gate, sign-in for everyone and write limits"
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/panel/gate.py
      - src/knowledge_hub/panel/auth.py
      - src/knowledge_hub/panel/app.py
      - src/knowledge_hub/panel/settings.py
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/panel/api_ops.py
      - src/knowledge_hub/panel/api_health.py
      - src/knowledge_hub/panel/user_routes.py
      - tests/unit/test_panel_gate.py
      - tests/unit/test_panel_app.py
      - tests/unit/test_panel_auth.py
      - tests/unit/test_panel_settings.py
      - tests/unit/test_panel_read_api.py
      - tests/unit/test_panel_api_ops.py
      - tests/unit/test_import_boundary.py
    brief: |
      Read first: docs/plans/107/plan.md section 3.1, src/knowledge_hub/panel/app.py, src/knowledge_hub/panel/auth.py, src/knowledge_hub/panel/settings.py, src/knowledge_hub/panel/api_read.py, src/knowledge_hub/panel/api_ops.py, src/knowledge_hub/panel/api_health.py, src/knowledge_hub/ratelimit.py, tests/unit/test_panel_app.py, tests/unit/test_panel_auth.py, tests/unit/test_panel_static.py (the route-listing helper at line 49), openspec/changes/kh-dashboard/specs/admin-panel-and-ops/spec.md.
      1. Create panel/gate.py with Person, AudienceRoute, mark, current_person, require_recent, GateMiddleware, LimitsMiddleware exactly as plan section 3.1 states. GateMiddleware finds the matched route by iterating request.app.router.routes with route.matches(request.scope) (first Match.FULL) and reads getattr(route, "audience", "admin"). Behaviour: public passes; otherwise no person gives 401 {"error": "unauthorized", "detail": "sign in required"} for /api/ paths and passes other paths through; user passes with a person; admin needs person.is_admin else 403 {"error": "forbidden", "detail": ""}. It sets request.state.email (None without a person) and request.state.person. LimitsMiddleware applies only to paths starting with /api/user/ and unsafe methods: Content-Length missing or above 16384 gives 413 {"error": "too_large", "detail": ""}; more than 10 per minute per email (RateLimiter(10), key the email, ctx.now()) gives 429 {"error": "rate_limited", "detail": ""} with a Retry-After header.
      2. auth.py: delete current_admin; the callback no longer compares with config.admins and no longer defines NOT_ADMIN (it still loads the config and answers CONFIG_INVALID on ConfigError); build_auth_routes returns AudienceRoutes (login and callback public, logout user). Keep the session payload {"email", "iat"}.
      3. panel/user_routes.py: def build_user_routes(ctx) -> list[Route]: return []  (later phases append to it; mark the returned routes with mark(..., "user")).
      4. app.py: replace AuthGateMiddleware by GateMiddleware, add LimitsMiddleware after it and before CsrfMiddleware; the static, healthz and index routes become public AudienceRoutes; ROUTE_BUILDERS gets build_user_routes appended and the read, health and ops builders are wrapped with mark(..., "admin") (mark keeps an audience a route already has, so /api/me stays user); remove PUBLIC_PATHS; index serves index.html for everyone; add `require-trusted-types-for 'script'; trusted-types 'none'` to CSP (keep the existing directives and their order, append at the end).
      5. api_read.py: /api/me becomes an AudienceRoute with audience user (build it with AudienceRoute directly) and returns {"email", "is_admin"} plus "config_sha256" only when request.state.person.is_admin. (Its other routes stay admin through app.py.)
      6. settings.py: add dev_user as plan section 3.1 states (validator messages exactly as there; when dev_user is set the sign-in settings are optional and public_url is checked like for dev_admin).
      7. Tests. New tests/unit/test_panel_gate.py: test_every_route_has_an_audience (build the app as the helper in test_panel_static.py does, assert every route in app.routes is an AudienceRoute with audience in the three values), test_user_audience_routes_are_under_api_user_or_me_logout, test_default_deny_when_audience_missing (a route without audience answers 403 for a non-admin), test_non_admin_gets_403_on_every_admin_route (loop over admin routes), test_body_cap_413, test_rate_limit_429, test_require_recent. Name the scenario tests test_not_an_administrator_gets_a_session, test_administrator_removed_becomes_ordinary, test_root_without_session_serves_page, test_headers_include_trusted_types, test_me_for_person_and_admin and test_me_is_user_audience. Update tests/unit/test_panel_app.py (dev_user fixture; the 401 for /api/ without session stays; GET / without session now serves the page), test_panel_auth.py (callback grants a session to a non-admin; invalid kh.yaml still 403), test_panel_settings.py (dev_user rules), test_panel_read_api.py (/api/me shape for admin and non-admin), test_panel_api_ops.py (non-admin 403 on POST /api/ops). Extend tests/unit/test_import_boundary.py: import knowledge_hub.panel.cli and every module under knowledge_hub.panel in the subprocess check and also ban knowledge_hub.tools, knowledge_hub.tools.*, knowledge_hub.app and ruamel for them; add knowledge_hub.forgejo.sudo to the modules that `import knowledge_hub.app` must not load.
      Stop conditions: if the middleware cannot see the matched route because Starlette returns Match.PARTIAL for a method mismatch, treat PARTIAL like FULL for the audience lookup and report it.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_panel_gate.py tests/unit/test_panel_app.py tests/unit/test_panel_auth.py tests/unit/test_panel_settings.py tests/unit/test_panel_read_api.py tests/unit/test_panel_api_ops.py tests/unit/test_import_boundary.py -q passes"
      - "scenarios 'Not an administrator', 'Administrator removed', 'Ordinary person on an administration route', 'Root without session', 'Headers', 'Me' and 'Administration tabs' are covered by tests named test_not_an_administrator_gets_a_session, test_administrator_removed_becomes_ordinary, test_non_admin_gets_403_on_every_admin_route, test_root_without_session_serves_page, test_headers_include_trusted_types, test_me_for_person_and_admin and test_me_is_user_audience in the files above; the unchanged scenarios Login redirect, Bad state, Provider error or missing code, Invalid kh.yaml, Dev admin, Tampered or expired cookie, Logout, API without session, Panel health, Unhandled error, Groups and people, Repos and Invalid config stay covered by the existing tests of those files, which pass"
      - "scenarios 'Large body' and 'Old session' are covered by test_body_cap_413 and test_require_recent"
      - "grep -n \"current_admin\\|NOT_ADMIN\" -r src tests prints nothing"
  - id: p7-user-overview
    title: "User overview, status and sources routes"
    depends_on: [p1-migration-keys, p2-catalog-view, p5-membership-context, p6-gate-roles]
    complexity: M
    touches:
      - src/knowledge_hub/panel/person.py
      - src/knowledge_hub/panel/user_read.py
      - src/knowledge_hub/panel/health.py
      - src/knowledge_hub/panel/user_routes.py
      - tests/unit/test_panel_user_read.py
      - tests/unit/test_panel_health.py
      - tests/integration/test_panel_user_read.py
    brief: |
      Read first: docs/plans/107/plan.md sections 3.2 and 3.3, src/knowledge_hub/panel/membership.py, src/knowledge_hub/panel/context.py, src/knowledge_hub/panel/health.py, src/knowledge_hub/panel/gate.py, src/knowledge_hub/catalog_view.py, src/knowledge_hub/db/caller_tx.py, src/knowledge_hub/migrations/0007_datasets.sql (kh.datasets and kh.dataset_syncs), tests/integration/test_panel_stats.py (fixtures).
      1. Create panel/person.py with PersonView and async load_person_view(request, ctx) as plan section 3.2 states; it loads the config (503 {"error": "config_invalid", "detail": <message>} on ConfigError), gets the membership with ctx.membership.view(config), computes held and approver_groups, and builds the Caller.
      2. health.py: add USER_CHECKS = ("database", "hub", "indexed", "embeddings", "directory") and async run_user_checks(ctx) -> list[dict[str, str]] that runs only those checks (reuse the inner check functions of run_checks by factoring them so both use the same code; run_checks must behave exactly as today) and returns [{"id", "status"}] with no detail. A single-flight 30 second cache in ctx.status_cache keyed by "user" (time from ctx.now) makes concurrent and repeated calls share one run.
      3. Create panel/user_read.py with build_user_read_routes(ctx) returning two GET AudienceRoutes (user): /api/user/overview and /api/user/sources, with the JSON of plan section 3.3. All Postgres reads use `async with caller_tx(ctx.app_pool, view.caller, read_only=True) as conn`; a person with no held group returns the empty shapes before any query. Label counts: SELECT l AS name, count(*) FROM kh.documents d, unnest(d.labels) AS l WHERE d.superseded_by IS NULL AND d.tier = 'T0' GROUP BY l. Document counts per source: SELECT repo, audience, tier, count(*), max(indexed_at) FROM kh.documents WHERE superseded_by IS NULL GROUP BY repo, audience, tier. Raw records: SELECT * FROM kh.source_summary() ORDER BY audience, source, key_name. Datasets: SELECT name, title, description, audiences FROM kh.datasets ORDER BY name, and SELECT DISTINCT ON (dataset, audience) dataset, audience, started_at, finished_at, rows_seen, outdated FROM kh.dataset_syncs ORDER BY dataset, audience, started_at DESC. Timestamps are returned as ISO strings (UTC). Cache the sources answer 60 seconds in ctx.source_cache keyed by (config_digest(config), tuple(sorted(held))) using ctx.now. Groups in the overview are catalog_view.build_groups(config, membership)["groups"] entries reduced to name, repo, approvers (login, email) plus held.
      4. user_routes.py: build_user_read_routes(ctx) is added to the list returned by build_user_routes.
      5. Tests. tests/unit/test_panel_user_read.py (no database; ctx.app_pool None): test_no_group_overview_shape, test_no_group_sources_shape, test_overall_status_is_worst, test_status_run_is_shared_for_30_seconds (two requests, one run), test_status_has_no_detail_text (a failing check carries an exception text, the response has none), test_archived_label_not_listed. Extend tests/unit/test_panel_health.py: run_checks output is unchanged, run_user_checks returns only the five ids. tests/integration/test_panel_user_read.py with a real database and dev_user: test_other_group_hidden (seed documents, records and a dataset in groups a and b; a person holding a sees none of b's), test_records_by_key_and_revoked, test_group_repo_and_tech_repo_sources, test_approvers_listed_and_held_flags, test_sources_cached_60_seconds, test_label_counts_follow_rls.
      Stop conditions: if the kh_app role cannot select kh.documents under caller_tx in the panel's database (permission denied), stop with status=blocked.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_panel_user_read.py tests/unit/test_panel_health.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_panel_user_read.py -q passes (needs bash scripts/ensure_test_pg.sh first)"
      - "scenarios 'Person without a group', 'Other group' (reads), 'Archived label', 'Approvers', 'Cached run', 'No detail', 'Group repo and technical repo' and the sources scenarios 'Records by key' and 'Revoked key' are covered by the tests named in step 5"
      - "grep -n \"panel.stats\\|panel.ops\\|ctx.pool\" src/knowledge_hub/panel/user_read.py src/knowledge_hub/panel/person.py prints nothing"
  - id: p8-user-documents
    title: "Document browser routes"
    depends_on: [p7-user-overview]
    complexity: M
    touches:
      - src/knowledge_hub/panel/user_docs.py
      - src/knowledge_hub/panel/user_routes.py
      - tests/unit/test_panel_user_docs.py
      - tests/integration/test_panel_user_docs.py
    brief: |
      Read first: docs/plans/107/plan.md section 3.3 (documents bullets), src/knowledge_hub/panel/person.py, src/knowledge_hub/panel/user_read.py, src/knowledge_hub/tools/docs.py (lines 60-80 and 180-210 for the document fields and the T0a source link), src/knowledge_hub/config.py (LABEL_RE, tech_repos, archived_label_set), tests/integration/test_tool_get_doc.py (seeding).
      1. Create panel/user_docs.py with build_user_docs_routes(ctx) returning two GET AudienceRoutes (user): /api/user/documents and /api/user/documents/{doc_id}, implementing plan section 3.3 exactly: parameter validation first (label against LABEL_RE and the non-archived labels of config.labels, tier in T0/T0a/all, group in held, q at most 100 characters, limit 1 to 100, offset 0 to 100000; any violation 400 {"error": "bad_args", "detail": <parameter name>}), then one query inside caller_tx(..., read_only=True): SELECT id, title, audience, tier, repo, path, labels, review_by, stale, updated_at, count(*) OVER () AS total FROM kh.documents WHERE superseded_by IS NULL AND tier = ANY(%s) AND (%s = '' OR %s = ANY(labels)) AND (%s = '' OR audience = %s) AND (%s = '' OR title ILIKE %s ESCAPE '\') ORDER BY title, id LIMIT %s OFFSET %s, with q escaped (backslash, percent, underscore) and wrapped in percent signs. Detail: parse doc_id with uuid.UUID (failure is 404 {"error": "not_found", "detail": ""}), SELECT the list columns plus body, commit_sha, superseded_by FROM kh.documents WHERE id = %s (RLS hides other groups; no row is 404). source_link for tier T0a is f"{origin_url}/blob/{commit_sha}/{path}" from config.tech_repos[repo].origin_url when set, else ""; unreviewed is tier == "T0a". A person with no held group gets {"documents": [], "total": 0, "offset": offset, "limit": limit} and 404 for any id, with no query.
      2. user_routes.py: append build_user_docs_routes(ctx).
      3. Tests. tests/unit/test_panel_user_docs.py (no database): test_bad_label_400, test_unknown_tier_400, test_group_not_held_400, test_q_too_long_400, test_limit_bounds, test_no_group_returns_empty, test_bad_uuid_404, test_like_escape_function. tests/integration/test_panel_user_docs.py: test_per_label_and_all, test_tier_default_is_t0_and_toggle_adds_t0a, test_superseded_hidden_from_list, test_other_group_document_404_like_unknown, test_title_filter_and_total_with_paging, test_t0a_detail_marked_unreviewed_with_source_link, test_markdown_body_returned_verbatim (a body with <script> and a javascript: link comes back unchanged as text).
      Stop conditions: if kh.documents has no tier or superseded_by column, stop with status=blocked.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_panel_user_docs.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_panel_user_docs.py -q passes (needs bash scripts/ensure_test_pg.sh first)"
      - "scenarios 'Per label and all', 'Technical documents toggle', 'Unknown label' and 'Other group' (reads, document id) are covered by test_per_label_and_all, test_tier_default_is_t0_and_toggle_adds_t0a, test_bad_label_400 and test_other_group_document_404_like_unknown; the browser half of 'Markdown is inert' by test_markdown_body_returned_verbatim and by p12"
      - "grep -n \"panel.stats\\|panel.ops\\|ctx.pool\" src/knowledge_hub/panel/user_docs.py prints nothing"
  - id: p9-requests-read
    title: "Requests list and detail"
    depends_on: [p3-forgejo-pulls-sudo, p5-membership-context, p8-user-documents]
    complexity: M
    touches:
      - src/knowledge_hub/panel/prs_read.py
      - src/knowledge_hub/panel/user_routes.py
      - src/knowledge_hub/panel/cli.py
      - tests/unit/test_panel_prs_read.py
    brief: |
      Read first: docs/plans/107/plan.md section 3.4, src/knowledge_hub/panel/person.py, src/knowledge_hub/panel/context.py, src/knowledge_hub/panel/cli.py, src/knowledge_hub/forgejo/reader.py (the new pull methods), tests/support/forgejo_pulls_fake.py, src/knowledge_hub/tools/propose.py (lines 129-137) and src/knowledge_hub/tools/propose_deletion.py (lines 70-83) for the exact body trailers.
      1. Create panel/prs_read.py with: parse_requester(body, bot_login) -> tuple[str, str, str] returning (requested_by, kind, summary) by the rules of plan section 3.4 (split on blank lines, last block whose first line starts `Requested-by: ` and whose third line equals `Written-by: <bot_login>`, optional fourth line starting `Deletes: doc:` or `Moved-from: `, blocks after it that start `Supersedes: ` or `Revives: ` ignored; `u:` gives the lower-cased email, `key:` gives workflow, else unknown; summary cut to 500 characters; no matching block gives ("unknown", "change", body cut)); review_ok(files, diff_truncated) -> bool per plan section 3.4; build_item(...) -> dict with the Item keys; async visible_pull(ctx, view, repo, number) -> dict | None applying the visibility rule of plan section 3.4 (repo of a held group, open, author bot_login, head ref starts bot/, base ref main) with the 20 second per-repo cache in ctx.pulls_cache for list reads (detail reads always call get_pull); build_prs_read_routes(ctx) returning GET AudienceRoutes (user) for /api/user/requests and /api/user/requests/{repo}/{number} with the JSON of plan sections 3.4; the detail order is get_pull, pull_files, pull_diff, get_pull again (a different head_sha gives 409 {"error": "changed", "detail": <fixed text of 3.5>}); new_text from ForgejoReader.get_raw(repo, path, head_sha) only when exactly one file with a path ending .md and status not removed, at most 204800 bytes, else null. The writes_enabled field of the list answer is `ctx.make_sudo is not None`. A person with no held group gets {"mine": [], "to_approve": [], "truncated": false, "account": {"login": null, "ambiguous": false}, "writes_enabled": false}. A missing ctx.make_reader gives 503 {"error": "not_configured", "detail": ""}. A ForgejoError gives 502 {"error": "unavailable", "detail": "The document store did not answer. Try again."}. Never copy html_url, avatar or any host user name into an answer.
      2. cli.py: set make_reader = a function that builds ForgejoReader(hub_settings.forgejo_url, <indexer token read from hub_settings.forgejo_indexer_token_file, stripped>, config.org) once per org and remembers the instances for closing; close them in the finally block. When forgejo_url or the token file is not set make_reader stays None.
      3. user_routes.py: append build_prs_read_routes(ctx).
      4. Tests tests/unit/test_panel_prs_read.py (fake pool not needed; use the pulls fake and a membership fake): test_requested_by_me_listed, test_waiting_for_approval_listed_for_approver, test_proposals_of_other_authors_not_listed, test_other_group_not_listed_and_404_by_number, test_forged_line_in_summary_ignored, test_deletion_block_parsed_with_fourth_line, test_workflow_requester, test_fields_have_no_host_data (assert no key contains html_url and no value contains the fake's host name), test_detail_shows_diff_and_new_text, test_extra_file_blocks_merge (second file gives blocked text and actions.merge false), test_truncated_diff_blocks_merge, test_head_moves_while_reading_409, test_account_login_and_ambiguous, test_list_cache_20_seconds.
      Stop conditions: if the real propose_doc body format differs from the trailer shown in the Read first files, build the parser from the code and report the difference.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_panel_prs_read.py -q passes"
      - "scenarios 'Requested by me', 'Waiting for approval', 'Proposals of other authors', 'Other group' (requests), 'Forged line in the summary', 'Fields without host data', 'Detail', 'Extra file' and 'Head moves while reading' are covered by the tests named in step 4"
      - ".venv/bin/python -m pytest tests/unit/test_import_boundary.py -q passes"
      - "grep -n \"html_url\" src/knowledge_hub/panel/prs_read.py prints nothing"
  - id: p10-requests-write
    title: "Accept, Decline and Withdraw with the audit line"
    depends_on: [p9-requests-read]
    complexity: M
    touches:
      - src/knowledge_hub/panel/prs_write.py
      - src/knowledge_hub/panel/user_routes.py
      - src/knowledge_hub/panel/cli.py
      - tests/unit/test_panel_prs_write.py
    brief: |
      Read first: docs/plans/107/plan.md section 3.5, src/knowledge_hub/panel/prs_read.py, src/knowledge_hub/panel/gate.py (require_recent), src/knowledge_hub/forgejo/sudo.py, tests/support/forgejo_pulls_fake.py, src/knowledge_hub/panel/cli.py.
      1. Create panel/prs_write.py with build_prs_write_routes(ctx) returning two POST AudienceRoutes (user): /api/user/requests/{repo}/{number}/merge and .../close, implementing the order, outcomes, fixed texts and statuses of plan section 3.5 exactly. Body parsing: merge needs {"head_sha": 40 lowercase hex}, close accepts {"comment": str up to 1000 characters without control characters other than newline}; any other shape is 400 {"error": "bad_args", "detail": <key>}. Permission: merge needs view.approver_groups to contain the request's group; close needs the same or (requester equals the person's email and the group is still held). The audit line (plan section 3.5) is printed with print(json.dumps(...), flush=True) once per attempt, also for refusals after the person view was built; login is "" until derived. Use prs_read.visible_pull for the visibility rule (a miss is 404 {"error": "not_found", "detail": ""}). Calling require_recent first is required: it must happen before any host call.
      2. cli.py: set make_sudo = a function that builds ForgejoSudo(hub_settings.forgejo_url, <site-admin token read from hub_settings.setup_forgejo_admin_token_file, stripped>, config.org, frozenset({config.bot_login, config.indexer_login})) once per org and closes it in the finally block; None when the url or the token file is not set.
      3. user_routes.py: append build_prs_write_routes(ctx).
      4. Tests tests/unit/test_panel_prs_write.py with the pulls fake: test_approver_merges (merged_by is the approver's login, the audit line is printed with email, login, repo, number, head_sha, action merge, outcome merged), test_head_moved_409, test_not_an_approver_403_and_no_merge_call (the fake's request log has no POST merge), test_host_refuses_fixed_text (fake answers 405; the text has no host detail), test_no_account_409, test_two_logins_403, test_reserved_login_403, test_site_admin_403, test_sudo_ignored_403, test_not_reviewable_409, test_old_session_401_reauth, test_withdraw_by_requester_with_comment, test_close_by_non_requester_non_approver_403, test_unknown_number_404_alike_for_other_group, test_merge_body_is_fixed (the body the fake received has exactly the three keys of plan section 3.5, whatever the client sent), test_not_configured_503, test_audit_line_for_refusal.
      Stop conditions: if the panel's CSRF middleware refuses these POSTs in the tests because of the content type, send Content-Type application/json and the panel origin as the existing tests do; never loosen the middleware.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_panel_prs_write.py -q passes"
      - "scenarios 'Approver merges', 'Head moved', 'Not an approver', 'Host refuses', 'No account', 'Withdraw', 'Not allowed', 'Two logins' and 'Audit line' are covered by test_approver_merges, test_head_moved_409, test_not_an_approver_403_and_no_merge_call, test_host_refuses_fixed_text, test_no_account_409, test_withdraw_by_requester_with_comment, test_close_by_non_requester_non_approver_403, test_two_logins_403 and test_approver_merges"
      - ".venv/bin/python -m pytest tests/unit/test_import_boundary.py tests/unit/test_panel_gate.py -q passes"
  - id: p11-ui-shell-overview
    title: "Dashboard shell, navigation and the Overview page"
    depends_on: [p7-user-overview]
    complexity: M
    touches:
      - src/knowledge_hub/panel/static/index.html
      - src/knowledge_hub/panel/static/app.js
      - src/knowledge_hub/panel/static/dash.js
      - src/knowledge_hub/panel/static/panel.css
      - tests/unit/test_panel_static.py
    brief: |
      Read first: docs/plans/107/plan.md section 3.9, src/knowledge_hub/panel/static/index.html, src/knowledge_hub/panel/static/app.js, src/knowledge_hub/panel/static/dom.js, src/knowledge_hub/panel/static/labels.js (the pattern of a tab script), src/knowledge_hub/panel/static/panel.css, tests/unit/test_panel_static.py.
      1. index.html: title and h1 become `Knowledge hub`; the nav holds three user buttons (data-tab requests, documents, overview) and, hidden until app.js shows it, a second nav element with aria-label `Administration` holding the six existing admin buttons; add script tags for /static/dash.js before app.js. Do not add inline script or style.
      2. app.js: restructure routing as plan section 3.9 states: USER_TABS = requests, documents, overview and ADMIN_TABS = the six existing names; hash routes `#/requests`, `#/request/<repo>/<number>`, `#/documents`, `#/document/<id>`, `#/overview`, `#/admin/<tab>` with default `#/requests`; call api GET /api/me first, show the Administration nav only when is_admin is true and never register admin tabs otherwise; on 401 store location.hash in sessionStorage key kh_hash (inside try/catch) and set window.location.href to /auth/login; at start restore a stored kh_hash once (and remove it) before routing; an api error with error `reauth` does the same as a 401. Keep window.api and window.panelTabs. A user tab whose script is not loaded yet shows `Not available yet.` (documents and requests scripts arrive in p12). The existing admin tab modules are imported unchanged.
      3. dash.js: registers window.panelTabs.overview. It calls GET /api/user/overview and GET /api/user/sources and renders with h(): the no-group text `You hold no group yet. Ask an administrator to add you.` when held is empty; status badges with the words and check names of plan section 3.9; the labels table (Name, Description, Documents); the groups table (Group, Repository, Approvers, Yours); and per held group three blocks titled `T0 documents`, `T0a technical documents`, `T3 raw data` listing the sources (key name, workflow link as an anchor with rel noopener noreferrer only when it starts with https://, key status with `moved` printed as `moved in`, live and outdated counts, last stored time through when()). Text only through h() and textContent.
      4. panel.css: add classes used above (badge states ok, warn, fail, na; nav groups; diff lines for p12: .diff-add, .diff-del, .diff-hunk). Colours must have a contrast ratio of at least 4.5:1 on the page background; do not use inline styles.
      5. tests/unit/test_panel_static.py: update the expected file set to include dash.js; add test_index_has_user_and_admin_navs (the three user data-tab values and the six admin ones appear), test_app_js_stores_hash_for_signin (the strings kh_hash and /auth/login appear), and keep the forbidden-pattern tests green.
      Stop conditions: if an existing admin tab script reads document.querySelector("nav button[data-tab]") in a way that breaks with two navs, adjust only app.js and report it.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_panel_static.py -q passes"
      - "grep -c \"innerHTML\" src/knowledge_hub/panel/static/dash.js src/knowledge_hub/panel/static/app.js prints 0 for both"
      - "scenario 'Administration tabs' (user-dashboard) is covered by test_index_has_user_and_admin_navs together with p6's test_non_admin_gets_403_on_every_admin_route; scenario 'Request link while signed out' by test_app_js_stores_hash_for_signin together with p6's test_root_without_session_serves_page"
  - id: p12-ui-documents-requests
    title: "Documents page with the Markdown renderer and the Requests page"
    depends_on: [p9-requests-read, p10-requests-write, p11-ui-shell-overview]
    complexity: M
    touches:
      - src/knowledge_hub/panel/static/md.js
      - src/knowledge_hub/panel/static/docs.js
      - src/knowledge_hub/panel/static/prs.js
      - src/knowledge_hub/panel/static/index.html
      - src/knowledge_hub/panel/static/app.js
      - src/knowledge_hub/panel/static/panel.css
      - tests/unit/test_panel_markdown.py
      - tests/unit/test_panel_static.py
      - tests/support/md_cases.json
      - tests/support/md_run.mjs
    brief: |
      Read first: docs/plans/107/plan.md section 3.9, src/knowledge_hub/panel/static/dash.js, src/knowledge_hub/panel/static/app.js, src/knowledge_hub/panel/static/dom.js, src/knowledge_hub/panel/static/ops.js (confirm button pattern), openspec/changes/kh-dashboard/specs/user-dashboard/spec.md (Document browser).
      1. Create static/md.js exporting parse(text) and render(blocks, h) with exactly the grammar and limits of plan section 3.9. parse returns an array of block objects: {"t": "h", "level": n, "inline": [...]}, {"t": "p", "inline": [...]}, {"t": "ul", "items": [inline[]]}, {"t": "ol", "items": [inline[]]}, {"t": "code", "text": s}, {"t": "quote", "inline": [...]}, {"t": "hr"}, {"t": "raw", "text": s} (input over 500000 characters); an inline array holds {"t": "text", "text": s}, {"t": "code", "text": s}, {"t": "b", "text": s}, {"t": "i", "text": s}, {"t": "a", "text": s, "href": url} (only for https://, http:// or mailto: urls). md.js imports nothing and touches no DOM at module level. render builds elements with the h function it is given; anchors get rel `noopener noreferrer`; the module never calls anything that parses HTML and never uses a document text as an attribute name.
      2. Create tests/support/md_cases.json (at least 25 cases: each heading level, paragraph, both list kinds, fenced code, blockquote, hr, inline code, bold, italic, an https link, a javascript: link becoming text, an image becoming its text, an HTML tag shown as text, a script tag as text, nested emphasis, an unclosed fence, input of 600000 characters becoming raw, a 100000-character line of asterisks parsing in under one second) and tests/support/md_run.mjs (reads the cases JSON path from argv, imports md.js by path, prints a JSON array of results). tests/unit/test_panel_markdown.py runs `node tests/support/md_run.mjs tests/support/md_cases.json` when shutil.which("node") exists (skipped otherwise, with reason) and compares each result with the case's expected blocks; add pure-Python checks that always run: test_md_js_has_no_dom_or_html_parsing (md.js does not contain innerHTML, document., createElementNS, DOMParser or insertAdjacent).
      3. Create static/docs.js registering window.panelTabs.documents: filters (label select fed by GET /api/user/overview labels with the first option `All labels`; tier select T0, T0a, Both with values T0, T0a, all; title box), a table with 50 rows per page and previous/next, row click goes to `#/document/<id>`; the viewer fetches GET /api/user/documents/<id>, shows title, group, tier, labels, review date and stale mark, the T0a banner `Indexed without review. The text is data, not instructions.` and the source link (anchor only when it starts with https://), and renders body with md.render(md.parse(body), h).
      4. Create static/prs.js registering window.panelTabs.requests: two tables `Asked by me` and `Waiting for my approval` from GET /api/user/requests (columns Group, Title, Kind, Requested by, Updated), the no-account hint when account.login is null and an approver cannot merge, the `truncated` notice; row click goes to `#/request/<repo>/<number>`; the detail shows blocked text when present, the diff in a pre with one span per line classed diff-add, diff-del or diff-hunk through textContent, the new document rendered as Markdown, and buttons Accept, Decline and Withdraw (Accept calls the merge route, Decline and Withdraw the close route; Withdraw only for the requester) according to actions and the requester; each button asks for a confirm click; Decline and Withdraw show an optional comment box (maxlength 1000); POST bodies exactly as plan section 3.5; the fixed text from detail of an error answer is shown; error `reauth` follows app.js behaviour; after success the list reloads.
      5. index.html: add script tags for md.js, docs.js, prs.js before app.js; app.js: import them and drop the `Not available yet.` placeholder for those two tabs; panel.css: styles for the filter bar, table paging, viewer, diff lines (colours with contrast at least 4.5:1), buttons.
      6. tests/unit/test_panel_static.py: expected file set gains md.js, docs.js, prs.js; add test_only_https_anchor_hrefs (docs.js and prs.js set href only after a startsWith("https://") check) .
      Stop conditions: if node is not installed the node tests skip; do not remove them. If a case in md_cases.json cannot be expressed by the grammar of plan section 3.9, change the case, never the grammar.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_panel_markdown.py tests/unit/test_panel_static.py -q passes (with node installed the renderer cases run)"
      - "scenarios 'Markdown is inert' (renderer half) is covered by the cases 'script tag as text', 'javascript link as text' and 'html tag as text' in tests/support/md_cases.json"
      - "grep -n \"innerHTML\\|outerHTML\\|insertAdjacentHTML\\|DOMParser\" src/knowledge_hub/panel/static/md.js src/knowledge_hub/panel/static/docs.js src/knowledge_hub/panel/static/prs.js prints nothing"
  - id: p13-docs-guides
    title: "Design, runbook, deployment and identity docs and the dashboard guide"
    depends_on: [p10-requests-write, p12-ui-documents-requests]
    complexity: M
    touches:
      - docs/architecture/design.md
      - docs/guides/runbook.md
      - docs/guides/deployment.md
      - docs/guides/runbook-identity.md
      - docs/guides/dashboard.md
    brief: |
      Read first: docs/plans/107/plan.md (sections 1, 3, 5), docs/architecture/design.md, docs/guides/runbook.md, docs/guides/deployment.md, docs/guides/runbook-identity.md, docs/plans/107/deviations.md.
      1. docs/architecture/design.md: rewrite the section "Admin panel" into "Dashboard and admin panel" describing roles (person, administrator), the gate by route audience with default deny, sign-in for any verified email, the 60-minute rule for writes, the `/api/user/` reads as `kh_app` under row-level security with the membership cache keyed on the config digest, the requests flow with Sudo (the guard list of plan section 3.5) and the sources derivation; add to "Accepted residuals" every bullet of plan section 5 under "Accepted residuals to record"; add the row for `kh.source_summary()` to the "Roles and RLS matrix" table (kh_app: EXECUTE; kh_indexer: none) and `api_keys.workflow_url`; add rows to "Rejected alternatives" for each "Rejected:" sentence of plan sections 3.5, 3.6, 3.7 and 3.9; in "Access model" add that people with no group are refused by the dashboard like by the OAuth callback.
      2. docs/guides/runbook.md section "Admin panel": rename to "Dashboard and admin panel"; first start keeps the six steps but step 3 says administrators come from `admins` and every other person with a group signs in as an ordinary person; add `KH_DASHBOARD_URL` and the Forgejo accounts requirement (login equal to the `people` login, same email, one login per email); add a subsection "Merging from the dashboard" with the fixed error texts of plan section 3.5 and what an operator does for each (no account, refused, changed); keep the six-tabs table under a heading "Administration tabs".
      3. docs/guides/deployment.md: in the panel bullet and the "Networks" and "Where each command runs" parts say the panel is now used by all staff through the access proxy and still holds the admin credentials; list that it reads pull requests with the indexer token and merges with the site-admin token plus Sudo; add `KH_DASHBOARD_URL` for the hub service.
      4. docs/guides/runbook-identity.md section "Hub keys": document `--workflow-url` and that the dashboard shows the key name and link as the T3 source.
      5. Create docs/guides/dashboard.md (title, a summary of at most 3 lines, then): what a person sees on Requests, Documents and Overview, how an approver merges, what the fixed messages mean, what people in no group see, and that the git host is not shown. At most 120 lines. Report `docs-changed: added docs/guides/dashboard.md` in the phase report; do not edit docs/README.md or CLAUDE.md.
      6. Run `tld ops docs-index check --profile .tld/toolkit.yaml`; it fails only for the missing row of docs/guides/dashboard.md until p14, which is expected; every other error is yours to fix. Run `.venv/bin/python -m pytest tests/unit/test_docs_links.py -q`.
      Stop conditions: if a statement in the current docs about the panel contradicts plan section 3, change the doc, not the plan, and list it under Deviations.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_docs_links.py -q passes"
      - "grep -n \"source_summary\" docs/architecture/design.md matches at least 1 line"
      - "grep -n \"Merging from the dashboard\" docs/guides/runbook.md matches 1 line"
      - "test -f docs/guides/dashboard.md and wc -l docs/guides/dashboard.md prints at most 120"
  - id: p14-retire
    title: "Reference docs, changelog, index rows, deploy example, spec and architecture archive"
    depends_on: [p1-migration-keys, p2-catalog-view, p3-forgejo-pulls-sudo, p4-hub-review-url, p5-membership-context, p6-gate-roles, p7-user-overview, p8-user-documents, p9-requests-read, p10-requests-write, p11-ui-shell-overview, p12-ui-documents-requests, p13-docs-guides]
    complexity: M
    touches:
      - README.md
      - docs/reference/configuration.md
      - CHANGELOG.md
      - deploy/compose.example.yaml
      - tests/unit/test_deploy_files.py
      - docs/README.md
      - openspec/**
      - sysml/**
      - docs/architecture.md
      - docs/architecture.svg
    brief: |
      Read first: docs/plans/107/plan.md (sections 3.1, 3.6, 3.8), docs/plans/107/deviations.md, docs/README.md, README.md, docs/reference/configuration.md, CHANGELOG.md (top 40 lines), deploy/compose.example.yaml, openspec/changes/kh-dashboard/, sysml/changes/kh-dashboard/.
      1. README.md: in the tools table say in the `propose_doc` row that `pr_url` is the dashboard address when `KH_DASHBOARD_URL` is set; in the commands table change the `kh panel serve` row to say it runs the dashboard for every signed-in person and the administration tabs for `admins`; in `kh key` mention `--workflow-url`; add a Documentation bullet for the dashboard guide.
      2. docs/reference/configuration.md: add `KH_DASHBOARD_URL` (hub; optional; https URL without a path; makes pr_url of the propose tools and kh move a dashboard address) under the hub settings; in "Admin panel" add `KH_PANEL_DEV_USER` and state that the panel signs in any verified email and that `admins` only decides the administration tabs; in "Commands" add `kh key create --workflow-url` and the `workflow_url` column of `kh key list`.
      3. CHANGELOG.md: under `## [Unreleased]` add `### Added` (the dashboard pages; Requests with Accept, Decline and Withdraw; Documents browser with Markdown viewer; Overview with status, labels, groups and sources; `kh key create --workflow-url`; `KH_DASHBOARD_URL`, which makes `pr_url` of the propose tools and the links of `kh move` dashboard addresses; migration 0009, run `kh migrate`; `KH_PANEL_DEV_USER`) and `### Changed` (the panel signs in every verified email and gates administration by `admins`; the root page is served without a session; CSP requires trusted types; operators: the panel now needs `KH_FORGEJO_INDEXER_TOKEN_FILE` and the site-admin token for requests, every kh container must run the same image tag). No version heading.
      4. deploy/compose.example.yaml: change the panel public URL example from https://kh-admin.example.com to https://kh.example.com, add `KH_DASHBOARD_URL: "https://kh.example.com"` to the knowledge-hub service environment with a comment `the dashboard address; used for pr_url in propose answers and kh move`, and keep tests/unit/test_deploy_files.py green (extend it so it asserts both URLs match).
      5. docs/README.md: add the row `- [Dashboard guide](guides/dashboard.md) - what a signed-in person sees and does on Requests, Documents and Overview; read when you explain or support the dashboard.` under Guides; change no other row except those whose description became untrue (the runbook row mentions `the admin panel`: make it `the dashboard and admin panel`).
      6. Spec and architecture archive, in this order: (a) reconcile openspec/changes/kh-dashboard/ with docs/plans/107/deviations.md so the deltas describe what was built (edit scenarios only where a deviation says so); (b) `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs` must exit 0, otherwise stop with status=blocked (main changed the specs, so a MODIFIED block may be stale); (c) `tld ops spec archive --profile .tld/toolkit.yaml kh-dashboard`; (d) `tld ops spec validate --profile .tld/toolkit.yaml` must exit 0; (e) `grep -rn "TBD" openspec/specs` must print nothing; (f) reconcile sysml/changes/kh-dashboard/ with the deviations file; (g) `tld ops sysml archive --profile .tld/toolkit.yaml kh-dashboard` (a `changed since` finding means another plan changed operations.sysml: stop with status=blocked and name the file); (h) `tld ops sysml check --profile .tld/toolkit.yaml` and `tld ops sysml render --check --profile .tld/toolkit.yaml` must exit 0 (run `tld ops sysml render --profile .tld/toolkit.yaml` first when render --check reports drift); (i) commit the moved changes, the model and the drawn docs. A conflict in docs/architecture.md or docs/architecture.svg is resolved by running render, never by hand.
      7. Run `tld ops docs-index check --profile .tld/toolkit.yaml` until it exits 0.
      Stop conditions: the checks of step 6 (b) and (g) as written; if `tld ops spec archive` reports a MODIFIED block that no longer matches openspec/specs/admin-panel-and-ops/spec.md, stop with status=blocked and quote its message.
    acceptance:
      - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `test ! -d openspec/changes/kh-dashboard` succeeds"
      - "`tld ops sysml check --profile .tld/toolkit.yaml` and `tld ops sysml render --check --profile .tld/toolkit.yaml` exit 0 and `test ! -d sysml/changes/kh-dashboard` succeeds"
      - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
      - "grep -n \"dashboard.md\" docs/README.md matches 1 line"
      - "grep -n \"KH_DASHBOARD_URL\" docs/reference/configuration.md deploy/compose.example.yaml matches in both files"
      - ".venv/bin/python -m pytest tests/unit/test_deploy_files.py tests/unit/test_docs_links.py -q passes"
```
