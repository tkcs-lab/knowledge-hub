# Feeding the hub from n8n

**n8n is the only way knowledge enters the hub.** A workflow holds a hub key, reads a source system and calls the hub's tools; Claude and people write nothing into it, and the hub reads no Git repository, Drive or API itself. Three kinds of feed exist:

| Feed | Tools | Needs a policy |
|---|---|---|
| Documents (Markdown or text with a source and a revision history) | `sync_document`, `withdraw_documents`, `list_source_documents` | yes, kind `document` |
| Records (raw captures) | `ingest_record`, `delete_records` | yes, kind `record` |
| Datasets (typed rows) | `upsert_rows`, `finish_sync`, `delete_rows` | no |

What a key may write, up to which authority and whether a person must approve is decided by its **policy**; see the [governance guide](governance.md). A key without a policy is refused for documents and records (`no ingestion policy permits this write`); dataset tools need none.

The sections below start with datasets and the setup of a key, then the document feed, the record feed and a reference recipe for Salesforce. This guide covers the setup, the two kinds of dataset run and the recipe.

A dataset is a typed table that the hub owns. An n8n workflow keeps its rows in step with a source system through three hub tools. The recipe is the only Salesforce-specific part: another source needs a different export step and mapping, and nothing else changes.

## Set up the dataset and the key

An administrator (`--by` must be in `admins` of `kh.yaml`) defines the dataset and its columns. Groups must be active; datasets cannot be renamed or dropped.

```bash
kh dataset create sf_opportunities --title "Opportunities" --audiences sales --by admin@example.com
kh dataset add-column sf_opportunities name --type text --embed --by admin@example.com
kh dataset add-column sf_opportunities amount --type number --filterable --source-name Amount --by admin@example.com
kh dataset add-column sf_opportunities stage --type choice --choices Open,Won,Lost --filterable --by admin@example.com
kh dataset set sf_opportunities --title-column name --by admin@example.com
```

Types are `text`, `number`, `date`, `bool`, `choice` and `ref` (`--ref <dataset>` names the target; a ref resolves only inside the row's own group). `--embed` puts a column in the search text, `--filterable` lets `query` filter and group by it, `--sensitive` keeps it out of search and the embedder (it still reaches `get_doc`, `query` and BI logins), and `--indexed` adds a database index. See [configuration](../reference/configuration.md), "Commands", and the runbook section [Datasets](runbook.md#datasets).

Create a hub key for the workflow. It holds one group and only the tools the feed needs:

```bash
kh key create --group sales --tools list_datasets,upsert_rows,finish_sync,delete_rows --name sf-opportunities-feed --out feed.key
```

A feed of records adds `ingest_record,delete_records` to `--tools` and `--policy <record policy>` to the command; a feed of documents uses `sync_document,withdraw_documents,list_source_documents` and a document policy.

The file holds the line `key: khk_<id>.<secret>`; store the part after `key: ` as a header credential in n8n (see [identity runbook](runbook-identity.md), "Hub keys"). The three write tools are for hub keys only: any other caller gets `this tool is available to workflows only`.

## The tools

| Tool | Arguments | Use |
|---|---|---|
| `list_datasets` | `dataset` (optional) | The datasets the key may see with their columns, `watermark` (the newest `source_updated_at` of its group) and `last_syncs`. Name one dataset to get its `rows` count too. |
| `upsert_rows` | `dataset`, `audience`, `rows`, `sync_id` (optional) | Insert or update up to 500 rows. |
| `finish_sync` | `dataset`, `audience`, `sync_id`, `force` (optional, default false) | End a full sync. |
| `delete_rows` | `dataset`, `audience`, `keys` | Mark up to 500 rows outdated by key. |

`audience` is the key's group and must be in the dataset's `audiences`, otherwise the answer is `unknown dataset`.

`rows` is a JSON string holding an array of objects with exactly the keys `key`, `source_updated_at` and `fields`:

```json
[{"key": "006Qx0000012AbC", "source_updated_at": "2026-11-23T08:15:00Z",
  "fields": {"name": "Acme renewal", "Amount": 12000, "stage": "Open"}}]
```

- `key` is 1 to 200 characters and identifies the row inside the group. Reusing a key updates the row.
- `source_updated_at` is ISO 8601 with a time zone. A row with an older timestamp than the stored one leaves the stored values; an equal or newer one wins.
- `fields` names columns by column name or by `source_name`, as set on the column. Every row of one call must use the same set of fields; a column that is not in the set keeps its stored value on update and is null on insert.
- Empty or null gives null. Numbers may be JSON numbers or numeric strings; dates are `YYYY-MM-DD` or an ISO datetime; a choice must be one of its choices.

A bad row stops the call with `row <index>: <problem>` (for example `row 3: amount is not a valid number`); nothing of that call is written. More than 500 rows or keys gives `at most 500 rows or keys per call`. The body of a call must also stay under `KH_MAX_BODY_BYTES` (1 MiB by default), so split a batch of wide rows earlier than 500.

## Incremental runs (hourly)

1. Call `list_datasets` with `dataset` set and read `watermark` of the dataset.
2. Ask the source for rows changed at or after the watermark (`>=`, not `>`, so rows with the same timestamp are not missed; an upsert of an unchanged row is harmless).
3. Sort ascending by the source's change time and send batches of at most 500 rows, each under `KH_MAX_BODY_BYTES`, to `upsert_rows` **without** `sync_id`.

If a source deletes a row, send its key to `delete_rows`; the row leaves search and `query`, and an upsert with a newer `source_updated_at` brings it back.

## Full runs (weekly)

A full run re-sends every row and then removes the ones the source no longer has.

1. Choose a `sync_id` such as `full-20261123` (letters, digits and `. _ : -`, up to 64 characters), the same for every batch of the run.
2. Send every row in batches of at most 500 to `upsert_rows` with that `sync_id`.
3. Call `finish_sync` with the same `sync_id`. Rows of the group that were not sent since the sync started are marked outdated. Incremental runs in between do not break this: a row they touch after the sync started stays live.

A finished `sync_id` cannot be reused. `finish_sync` refuses when it would outdate more than the dataset's `max_outdated_percent` (default 20) of the live rows: `finish_sync would mark N of M rows outdated, more than P percent; repeat with force=true if that is right`. Check the export first; a truncated export is the usual cause. Repeat with `force=true` only when the loss is real, and raise the limit with `kh dataset set <dataset> --max-outdated-percent N` when the source legitimately shrinks.

## Feeding documents with `sync_document`

A document is a text with a stable identity in its source: `source` (a name the policy lists, such as `git:company-policies` or `drive:handbook`) and `source_ref` (the id inside that source, such as a file path). The hub keeps every version as an immutable revision.

`sync_document(source, source_ref, title, body, content_type="text/markdown", labels=[], source_revision="", source_url="", review_by="", supersedes=[], derived_from=[], authority="", upload="")`

- The first call for a `(source, source_ref)` creates the document, later calls with other content add a revision. The policy decides whether the revision is published at once or waits for an approver.
- `authority` is optional: empty means the policy's default; a value above the policy's `max_authority` is refused with `authority above the policy maximum`.
- `source_revision` (a commit sha or a modified time) and `source_url` are stored for people to trace the text back; the hub does not read them.
- `supersedes` and `derived_from` list `doc:` ids in the same group; an id the key cannot read is answered like a missing one.
- With `upload` (an original, see the next section) `body` stays empty. The answer is `{"id", "revision", "number", "state", "unchanged", "review_url"}` (and `processing: true` for an upload). `state` is `published` or `pending`; `unchanged: true` means the content, metadata and authority equal the published (or newest pending) revision and nothing was stored, so a workflow may send every file on every run. `review_url` is the review page of a pending revision: on the instance's own application when it has one, else on the portal (`KH_PORTAL_URL`, set by the product from `local_hub.public_url` when `hub.web_app` is false), or empty when nothing waits or neither is configured (see the governance guide). Only workflow keys get this field, so the portal address never reaches a cloud AI client.
- Text must be UTF-8 without control characters other than tab and newline, bidirectional controls, HTML comments or tags (`text contains forbidden characters`), and at most `KH_MAX_RECORD_BYTES`.
- A withdrawn document cannot be synced again (`the document was withdrawn; it cannot be synced again`): use a new `source_ref`.

`withdraw_documents(source, source_refs)` withdraws up to 500 documents of the key's own policy when the policy's `on_source_delete` is `withdraw`; the answer is `{"withdrawn": n, "not_found": [refs]}`. `list_source_documents(source, cursor="", limit=500)` lists the key's own published documents (`source_ref`, `id`, `state`, `sha256`, `source_revision`), which a workflow compares with the source to find what is gone.

### Originals: PDF, Office files, HTML and images

A binary original goes in two calls, and the hub extracts the text ([document processing](document-processing.md)). The policy must list the content type, the key needs the tool `upload` (`kh key create --tools upload,sync_document,withdraw_documents,list_source_documents`), and the converter must be deployed.

1. **Upload** with an HTTP Request node, to the hub's **internal** address (for example `http://knowledge-hub:8080/ingest/upload`; the public host answers 404, and so does any host not in `KH_ALLOWED_HOSTS`). Method `POST`, the file as the binary body, and these headers:
   - `Authorization: Bearer khk_<id>.<secret>` (the hub key; a wrong key or one without `upload` answers 401 with an empty body);
   - `Content-Type`: the original's type, one of `application/pdf`, the DOCX, PPTX or XLSX type, `text/html`, `image/png`, `image/jpeg`, `image/tiff`;
   - `X-KH-Source`: the `source` the policy lists (the same value as in `sync_document`);
   - `Content-Length`, which the HTTP node sets (a chunked upload answers 411).
2. The answer is `{"upload": "upl:<uuid>", "sha256", "size", "expires_at"}`. The upload is single-use, bound to the key and expires after `KH_UPLOAD_TTL_HOURS` (24).
3. **Call `sync_document`** with `source`, `source_ref`, `title`, `content_type` (the same as the upload), `upload` (the `upl:` id), an empty `body` and the usual `source_url`. The answer has `state: pending` and `processing: true`; the revision publishes after the extraction passes and the policy allows it, or waits for an approver. A resend of an identical original answers `unchanged: true` and does not consume the upload.

| Answer of the upload | Meaning |
|---|---|
| 404, 401 (empty body) | not the internal host; key unknown, wrong type or without `upload` |
| 403 `no ingestion policy permits this write` | the policy does not list the type or the `X-KH-Source` (audited) |
| 400 `the file does not match its content type` | the bytes are not what the type says |
| 413 `the file is too large` | over `KH_MAX_ORIGINAL_BYTES` (50 MiB) |
| 415 `the content type is not supported` | not a processed type, or an old Office file: convert it before the upload |
| 429 | too many uploads at once (retry after 5 s) or `too many open uploads` for the key |
| 503 `document processing is not configured` | `KH_CONVERTER_URL` is unset |

`sync_document` answers `unknown upload` for a missing, used, expired or foreign upload, and `argument body is invalid` when `body` is not empty. Upload each file again rather than reusing an id. Convert legacy `.doc`, `.ppt`, `.xls` and `.rtf` files to their current formats upstream, and send CSV or row-by-row tables to a dataset.

### Pattern: an n8n workflow that feeds a Git repository

The hub holds no Git code. A workflow does the reading; one per repository.

1. **Trigger.** A schedule, or a push webhook from the Git host to n8n.
2. **List.** Read the Markdown files of the repository at one commit with the Git host's node or API, keeping `<commit sha>` and the file paths.
3. **Send.** For each file call `sync_document` with `source = git:<repo>`, `source_ref = <path>`, `title` from the first heading or the front matter, `body`, `source_revision = <commit sha>` and `source_url` set to the file's link. Unchanged files answer `unchanged: true`, so the run can always send everything.
4. **Remove.** Call `list_source_documents` for the source, and send the `source_ref` values that are no longer in the repository to `withdraw_documents`. When the listing of the repository failed or came back empty, send no withdrawal.
5. **Review.** With a policy that requires approval, the answers carry `review_url`; the workflow may post them to the approvers' channel. It does not wait for the decision.

A policy for this: `kind: document`, `sources: [git:<repo>]`, `publish: approval`, `on_update: approval`. See the governance guide for the three publication modes.

## Feeding a local-only group

A hub key of a `local_only` group is refused (401) at the public `/mcp`. Point the n8n workflow at the local instance, `http://knowledge-hub-local:8080/mcp` from the hub's own Docker network (or the private name), with the same key. A workflow on an external Docker network cannot reach `knowledge-hub-local`, which joins none: run it on the hub's network or through the private name. A document moved into a local-only group cannot be fed again by the old key's policy; the sync is refused as withdrawn. See [local confidential](local-confidential.md).

**Every feed goes through `/mcp`.** `sync_document`, `ingest_record` and `upsert_rows` are MCP tools, so `hub.mcp: false` (or `local_hub.mcp: false`) stops every feed of that instance, although `/ingest/upload` stays up. `khctl status` warns about it (`capabilities`).

## Feeding records with `ingest_record`

`ingest_record(source, source_ref, title, body, audience, occurred_at, labels=[], source_url="", content_type="text/plain", authority="")` stores a raw record. The key's policy (kind `record`) must list the `source` and `content_type` and the key's group must equal `audience`. `authority` is optional: empty means the policy's default, and a record policy never allows the top category. The answer still lists up to three `similar` items of the group. Records are published at once; a record has no revisions.

## Changes for existing workflows

| Before | Now |
|---|---|
| `search(min_tier="T0")` and the tier of a hit | `search(min_authority="authoritative")`, optionally `authority=["reference"]`; hits carry `authority` and, for documents, `revision`. `list_authority` names the categories. |
| `ingest_record` accepted any source of its group | needs a record policy on the key (`kh key set-policy`) |
| `propose_doc`, `propose_doc_deletion` | removed; a workflow calls `sync_document` and `withdraw_documents` |
| `list_repos` | removed |

## Removing what the source removed (records)

Records (raw captures ingested with `ingest_record`) are removed with `delete_records`. It is for hub keys only.

`delete_records(audience, source, source_refs, prefix=false, force=false)` hides the records of one `source` whose `source_ref` is in `source_refs` (an exact match, or with `prefix=true` the start of the `source_ref`; the match is literal, so `_` is not a wildcard). The reply is `{"outdated": n}`, the number of records hidden by this call. A call:

- only touches records of the key's group and the given `source`, and never a record that mirrors a dataset row;
- hides what is still live; a record that it already hid counts as `0`, and sending the same call again never restarts the 30-day clock;
- takes at most 500 `source_refs`, and hides at most 500 records;
- refuses to hide more than the larger of 50 and a fifth of the source within 24 hours, unless `force=true`.

Hidden records leave search at once. `kh daily` deletes them for good (row, chunks and S3 body) after `KH_RECORD_PURGE_DAYS` (30 by default). Sending the `source_ref` again with `ingest_record` restores a hidden record (`{"existed": true, "restored": true}`), and the administrator can undo a wrong removal with `kh records restore`.

Rules for a folder feed (the Drive feed is the example; its `source_ref` is `<fileId>@<modified_time>`, with `#pNofM` for parts):

1. Work from the feed's own manifest, never from a partial picture. When any folder listing of the run failed, or the listing is empty, send no deletion.
2. For a file that is gone from the listing, send the prefix `<fileId>@<modified_time>` of each manifest version exactly as stored (it also matches the `#pNofM` parts), with `prefix: true`, then append a manifest row with status `deleted`.
3. For a changed file, after the new version went in, send the prefix of each older version the same way. Never send the bare `<fileId>@`, which also matches the new version.
4. `deleted` is not a skip status: a key whose newest manifest row is `deleted` counts as new, so a file that returns is sent again and the hub restores it.
5. A call that the hub refuses with the shrink text is a stop sign, not something to retry with `force`. Look at the listing first.
6. `kh key create --tools` must list `delete_records`.

## Reference recipe: Salesforce to `sf_opportunities`

Two workflows (or one with two schedule triggers): hourly incremental and weekly full. Each has the same four steps.

1. **Schedule trigger.** Hourly for the incremental run, weekly for the full run.
2. **Hub MCP Client node, `list_datasets`** with the hub key and `dataset = sf_opportunities`; keep `watermark` (incremental runs only).
3. **MCP Client node with a PrivacyFence scoped token.** The token allows only the read-only `salesforce_export_report` tool, so the workflow cannot write to Salesforce. Filter the report by `LAST_UPDATE >= <watermark>` for an incremental run; a full run exports the whole report.
4. **Code node.** Map each exported record to `{key: <Id>, source_updated_at: <LAST_UPDATE>, fields: {...}}` and emit the rows in chunks of 500, as one JSON string per chunk.
5. **MCP Client node with the hub key**, calling `upsert_rows` once per chunk: `dataset`, `audience`, `rows`, and for a full run `sync_id = full-<yyyymmdd>`. After the last chunk of a full run, call `finish_sync`.

Salesforce is only steps 3 and 4. The dataset, the key, the batching, the watermark and the sync rule are the same for any source. For a one-off load from a file use `kh dataset import` instead (see the runbook).

## When something goes wrong

| Answer | Meaning |
|---|---|
| `unknown dataset` | The dataset does not exist, or its `audiences` do not list the key's group. |
| `row <i>: <problem>` | Row `i` of the call (counted from 0) is invalid; fix it and resend the batch. |
| `argument sync_id is invalid` | The `sync_id` is empty for `finish_sync`, malformed, already finished or not started. |
| `finish_sync would mark ...` | The shrink guard; see above. |
| `this call would hide more than 500 records; split it` | The `source_refs` of `delete_records` match more than 500 records; send them in smaller calls. |
| `delete_records would hide ... repeat with force=true if that is right` | The shrink guard of `delete_records`: it would hide too large a share of the source within 24 hours; check the listing, and repeat with `force=true` only if the loss is real. |
| `this record is being deleted; send it again after the next kh daily` | The purge has claimed the record and could not finish deleting it yet; `ingest_record` works again once `kh daily` has removed it. |

Search finds a row as a hit with a `row` id (the lowest authority category); `get_doc` opens `row:<dataset>:<uuid>`; `query` and `save_query` build tables and charts; `query(as_of=...)` reads history when the dataset keeps it (`kh dataset set <dataset> --history`).
