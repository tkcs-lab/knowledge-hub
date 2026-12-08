# Plan 111: Docling document processing for uploaded originals

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** An administrator adds content types such as `application/pdf` to a document policy in `kh.yaml`. n8n then uploads an original (PDF, DOCX, PPTX, XLSX, HTML or an image, up to 50 MiB) to `POST /ingest/upload` with its hub key and calls `sync_document` with the returned `upload` id. The original becomes the revision; a separate Docling converter extracts text and structure, and a passed extraction publishes or waits for an approver under the existing policy rules. Search hits and `get_doc` then carry the page, section and extraction quality. `kh reprocess` re-extracts the original after an upgrade, and `kh renditions` shows the diagnostics.

**Scope:** New: the upload endpoint, renditions (one processing result per document, content hash and configuration), a second job lane with job leases, the converter image `kh-convert`, quality states, citation fields, approval of processed revisions on the review page, `kh reprocess`, `kh renditions`, `kh bench-processing` and `kh eval-search`. Unchanged: Markdown and plain-text documents (same chunker, same path), records (text only), datasets, the authorization model, Postgres, S3 and Ollama. Out of scope: legacy Office formats, previews, a browser, an editor, connectors.

**Security:** Uploads are hub-key only and reach the hub only on its internal host. Each upload is single-use and bound to its key, checked against the policy's content types, magic bytes and archive limits, and capped in size and concurrency. The converter parses untrusted files with no database, blob-store or internet access, runs each conversion in a child process with time and memory limits, and its answers are validated as untrusted input. Approval binds both the revision digest (now including the content type) and the rendition the approver saw.

**Performance:** Conversion is CPU-only, one document at a time in its own job lane. Per-page cost is measured by the benchmark phase before limits are set.

**Review focus:** the publication gate in `kh.submit_revision` and `kh.rendition_ready` (3.4); the rendition key and the automatic activation after reprocessing (3.3, 3.4); the upload endpoint's checks and its internal-only exposure (3.6); job leases (3.7); the converter's isolation and the residual risk of a converter shared across groups (3.8, 3.13).

## 1. Goal

Issue [#111](https://github.com/tkcs-lab/knowledge-hub/issues/111) asks the hub to take the heterogeneous originals the company has gathered over the years and process them with an established open-source converter (Docling), not with custom parsers. The hub keeps responsibility for identity, revisions, storage, authorization, authority, approval, provenance, lifecycle, embeddings and retrieval. After this plan:

- n8n can feed PDFs, scans, Office files, HTML and images as documents under the same ingestion policies.
- The original stays the evidence of what was received.
- Extracted text is a derived, regenerable rendition that never raises authority.
- Search answers can cite page and section.

Owner decisions (board ask a-b10faa360c30466c, 2026-12-07):

- Binary files arrive through an upload endpoint.
- Maximum size is 50 MiB.
- Legacy `.doc`, `.ppt`, `.xls` and `.rtf` files are converted upstream by n8n, never in the hub.
- A reprocessed rendition becomes active automatically when its quality check passes, without new approval.
- A degraded extraction is held, not published.
- Binary files enter only as documents.
- The host is a Mac mini M4 Pro.
- The document languages are English and Hungarian.

How each item of the request is classified, as the request asked:

- **Confirmed requirements:** request sections 2-11, 13 and 14 with the owner decisions above.
- **Existing constraints kept:**
  - Row-level security by audience, with one group per item (`docs/architecture/design.md` "Access model").
  - n8n is the only ingress and hub keys are bound to policies.
  - Immutable revisions in S3, read with `read_verified`.
  - The policy engine and its definers.
  - The `kh.index_jobs` worker.
  - Ollama embeddings with bge-m3 (`src/knowledge_hub/settings.py:40-43`).
  - Hybrid search in one SQL statement (`src/knowledge_hub/search/sql.py`).
  - Datasets unchanged.
- **Proposed decisions:** section 3.
- **Verified Docling capabilities:** section 3.1, from the package metadata and wheel source of docling-slim 2.156.0, docling-core 2.110.0 and docling-serve 1.41.0 (PyPI, read 2026-12-07), and from research report r-20261207-1.
- **Optional future capabilities:**
  - Page previews and figure images.
  - A structured table API.
  - Picture description models.
  - LibreOffice for legacy formats.
  - The Knowledge Browser.
  - A REST read API (its fields are defined in 3.10).
  - The Hungarian text search configuration (3.9).
- **Open questions:** section 6.

## 2. Current state

### Documents and ingestion

- **Plan 109 is implemented and merged (#110).** It brought authority categories, `kh.policies`, immutable revisions in S3 under `docs/<document>/<revision>/<sha256>` (`src/knowledge_hub/revisions/store.py:34-44`), `kh.submit_revision`, the `kh.revision_make_published` helper, `kh.publish_revision` and `kh.decide_revision` (`src/knowledge_hub/migrations/0012_submit_definers.sql`, `0013_publish_definers.sql`; the latest `submit_revision` is in `0017_drop_git.sql:103`), the review page `/review` and the audit log.
- **Documents are text only.** `sync_document` takes `body: str` (`src/knowledge_hub/tools/sync.py:96-150`). `check_text` refuses control characters, bidirectional controls and HTML (`src/knowledge_hub/revisions/text.py:12-21`). A policy's `content_types` defaults to `text/plain` and `text/markdown`. Every MCP body is capped at `KH_MAX_BODY_BYTES` = 1 MiB (`settings.py:27`), and documents at `KH_MAX_RECORD_BYTES` = 1 MiB (`settings.py:65`).
- **Indexing.** There is one job table and one worker loop that claims one job at a time (`src/knowledge_hub/indexer/worker.py:17-27`, kinds `embed_record`, `index_document`, `dataset_refresh`, constraint in `0017_drop_git.sql:59-61`). `index_document` reads the published revision verified, chunks it with the Markdown chunker, embeds outside the transaction, then swaps all of the document's chunks under the advisory lock `doc:<id>` (`indexer/index_document.py:20-70`). `reclaim_stuck` re-queues `running` jobs by `created_at`, which re-runs a long job that waited in the queue (`src/knowledge_hub/jobs/retry.py:28-41`).
- **Chunker.** Heading-based Markdown, 1200 characters with a 150-character overlap, the chunker version folded into `content_sha` (`indexer/chunker.py:9-99`). The chunks table has `heading_path`, `text`, `embedding vector(1024)`, `tsv` built with `to_tsvector('english', ...)` (`0001_baseline.sql:77-95`) and `revision_id` (0011).
- **Reading.** `get_doc` and the review page decode the revision blob as UTF-8 (`tools/docs.py:188`, `review/app.py:120-122`), so a PDF would show as garbage. The revision digest leaves out the content type (`0012_submit_definers.sql:45-55`).
- **Deployment.** One image (python:3.13-slim, uid 10001, arm64 built natively and amd64 under QEMU, `Dockerfile`). The compose example runs read-only containers with all capabilities dropped on the internal networks `db` and `kh`; Ollama has a 3 GB memory limit (`deploy/compose.example.yaml`).
- **Specs and model.** `openspec/specs/document-indexing` still has a Purpose that names Forgejo. SysML has `Ingestion::Indexer` and no processing part.

### Assessment

- **Reused:** revisions, the policy engine, the approval definers, the job table, the embedder, the search SQL and `read_verified`.
- **Simplified:** nothing is removed. The Markdown chunker stays for authored text.
- **Replaced by Docling:** nothing that exists, because the hub parses no binary format today. Docling adds what is missing.

## 3. Design

### 3.1 Docling: verified capabilities, licences and deployment options

Verified from the package metadata and wheel source on PyPI, read 2026-12-07:

- `docling` 2.156.0 (MIT) is a meta package over `docling-slim[standard]`. `docling-slim` has per-format extras: `format-pdf`, `format-docx`, `format-pptx`, `format-xlsx`, `format-html`, `feat-chunking`, `feat-ocr-tesserocr` and more. `docling-core` 2.110.0, `docling-parse` 7.28.0 and `docling-ibm-models` 4.0.5 are MIT. `docling-ibm-models` needs torch and transformers.
- **Input formats** (`docling/datamodel/base_models.py:98-137`):
  - Office: docx, pptx, xlsx, odt, ods, odp, and legacy doc, ppt, xls, rtf.
  - Web and text: html, mhtml, md, asciidoc, latex, csv.
  - Pages and images: pdf, and images (png, jpeg, tiff, gif, bmp, webp).
  - Other: email, epub, xml (jats, uspto, xbrl), audio and video.
  - Legacy doc, ppt, xls and rtf go through a LibreOffice `soffice` subprocess (`backend/msword_backend.py:1016`, `backend/docx/drawingml/utils.py:275`).
- **Pipeline options:**
  - `document_timeout` returns a partial result with a TIMEOUT error.
  - `enable_remote_services` and `allow_external_plugins` are off by default.
  - `artifacts_path` points at pre-downloaded models.
  - PDF: `do_ocr` and `do_table_structure` are on by default; `ocr_options` defaults to automatic engine choice (RapidOCR, EasyOCR or Tesseract); page and picture images are optional.
  - ZIP-based backends enforce `ArchiveLimits` (`backend/utils/archive_limits.py:36`).
- **`HybridChunker`** (docling-core): a Hugging Face tokenizer, `max_tokens`, `merge_peers`, `repeat_table_header=True`. Chunk metadata carries `doc_items` with provenance (page number and bounding box) and `headings`. `contextualize()` gives the text to embed.
- **`docling-serve`** 1.41.0 (MIT) is a FastAPI service. It pulls `docling-jobkit[azure,gcloudstorage,gdrive,ray,rq,vlm]`, `docling-mcp` and OpenTelemetry, and has `/v1/convert/source`, which fetches URLs.

Research report r-20261207-1 (pasted by the owner, 2026-12-07; data):

- The default layout model `docling-layout-heron` is Apache-2.0 (https://huggingface.co/docling-project/docling-layout-heron, 2026-12-07).
- The `docling-models` repository is tagged both cdla-permissive-2.0 and apache-2.0 without saying which covers TableFormer (https://huggingface.co/docling-project/docling-models, 2026-12-07).
- EasyOCR code is Apache-2.0, with no stated licence for its weights and no confirmed Hungarian support (https://github.com/JaidedAI/EasyOCR, 2026-12-07).
- `quay.io/docling-project/docling-serve-cpu` is a CPU-only torch image of 4.4 GB for linux/amd64 and linux/arm64 (https://github.com/docling-project/docling-serve, 2026-12-07).
- Models can be pre-downloaded with `docling-tools models download` and found with `artifacts_path` or `DOCLING_ARTIFACTS_PATH` (https://docling-project.github.io/docling/usage/advanced_options/, 2026-12-07).
- No published CPU timings exist; Tesseract is available through the CLI (https://docling-project.github.io/docling/usage/model_catalog/, 2026-12-07).
- Unknown: the licences of TableFormer and the RapidOCR and EasyOCR weights, CPU seconds and RAM per page, and Hungarian OCR quality.

Consequences:

- OCR uses Tesseract through its CLI with the Debian packages `tesseract-ocr`, `tesseract-ocr-eng` and `tesseract-ocr-hun`, language `eng+hun`. Tesseract ships an explicit Hungarian model. RapidOCR and EasyOCR are not installed.
- The licence review of every artifact the image bakes in is `mb1-model-licences`.
- CPU and RAM are measured by `kh bench-processing` (3.12).

Deployment options:

| Option | For | Against | Decision |
|---|---|---|---|
| A. Docling as a library inside `kh serve` | No extra container | torch and the parsers in the internet-facing process, which holds every database and S3 credential; one hostile PDF reaches all groups; memory spikes next to the request path; the hub image grows by several GB | Rejected |
| B. Own stateless converter image `kh-convert` built from this repository | No database, S3 or egress; one request at a time with a child process per conversion; our pinning, hardening (uid, read-only), schema and limits; only the Docling extras we use | About 200 lines of server code to maintain; we build an arm64 image | **Chosen** |
| C. Official `docling-serve-cpu` image in the same isolated place | Maintained, arm64 image exists | Large surface (Ray, RQ, cloud storage clients, docling-mcp, URL fetching); async job API and output shape we do not control; no per-conversion process isolation | Rejected; the hub side (3.7) speaks one small contract, so a later switch changes only the client |
| D. `kh process` worker with its own narrow database role | No HTTP hop | The parsers hold database and S3 credentials; Garage keys cover a whole bucket, so one hostile file could read every group's blobs past RLS | Rejected |

### 3.2 Format and processing matrix

| Format | Content type | Path | Notes |
|---|---|---|---|
| Native Markdown | `text/markdown` | **native**: `sync_document(body=...)`, current chunker | Authored knowledge; unchanged |
| Plain text | `text/plain` | **native** | Unchanged |
| PDF with a text layer | `application/pdf` | **docling**: layout, tables, OCR only where a page has no text layer | Technical specifications and manuals |
| Scanned PDF | `application/pdf` | **docling** with Tesseract `eng+hun` | Quality check (3.5) |
| Word | `application/vnd.openxmlformats-officedocument.wordprocessingml.document` | **docling** | No OCR, no models |
| PowerPoint | `...presentationml.presentation` | **docling** | Slide text and tables; charts are not understood |
| Excel | `...spreadsheetml.sheet` | **docling** (each sheet becomes a table) | A tabular feed that changes row by row belongs in a dataset (`upsert_rows`), not here |
| HTML, Confluence HTML export | `text/html` | **docling** | Upload one page per file; attachments are separate uploads |
| Google Docs | export as Markdown, or as DOCX | Markdown: **native**; DOCX: **docling** | n8n chooses the export |
| Google Sheets | dataset, or XLSX export | dataset or **docling** | as for Excel |
| Google Slides | PPTX or PDF export | **docling** | |
| Images (screenshots, photos of text) | `image/png`, `image/jpeg`, `image/tiff` | **docling** with OCR | Usually degraded when the image holds little text |
| CSV | — | **dataset** | Refused at upload |
| Legacy `.doc`, `.ppt`, `.xls`, `.rtf`, OpenDocument, email, audio, video, ZIP | — | **refused** (`the content type is not supported`) | Converted upstream (owner); engineering drawings and charts give text fragments only (3.11) |

The processed set is a fixed tuple, `PROCESSED_TYPES`, in `src/knowledge_hub/processing/formats.py`: the eight types in the rows marked docling above. Its SQL mirror is the function `kh.is_processed_type(text)`, which is true for any type other than `text/markdown` and `text/plain`; the upload refuses anything outside `PROCESSED_TYPES`.

### 3.3 Data model (migrations 0018-0021)

**Original.** The revision's blob is the original file, so there is no copy and no second store. `kh.document_revisions` gains `publish_rule text NOT NULL DEFAULT 'none' CHECK (publish_rule IN ('none','now','reduced','pending'))` and `publish_authority text NULL REFERENCES kh.authority(name)`, both set only at insert. The immutability trigger is unchanged: the new columns are not decision fields.

**Renditions.** `kh.renditions`, one row per processing of one content, keyed by content rather than by revision, so a metadata-only revision or a `publish_reduced` restore revision does not run OCR again:

```sql
CREATE TABLE kh.renditions (
    id            uuid PRIMARY KEY,
    document_id   uuid NOT NULL REFERENCES kh.documents (id) ON DELETE CASCADE,
    sha256        text NOT NULL,                 -- the original's content hash
    config_hash   text NOT NULL,                 -- sha256 of the canonical JSON of {config, converter info}
    processor     text NOT NULL CHECK (processor IN ('docling')),
    versions      jsonb NOT NULL DEFAULT '{}',   -- converter /v1/info: kh_convert, docling, docling_core, models_digest, tesseract, tokenizer
    config        jsonb NOT NULL DEFAULT '{}',   -- ocr_lang, max_pages, max_tokens, document_timeout, contract
    state         text NOT NULL DEFAULT 'queued'
                  CHECK (state IN ('queued','running','passed','degraded','failed','superseded')),
    accepted_by   text NULL,                     -- approver email when a degraded rendition was accepted
    job_id        bigint NULL,                   -- kh.index_jobs id of the conversion that owns a queued or running rendition
    quality       jsonb NOT NULL DEFAULT '{}',   -- 3.5 metrics and reasons
    diagnostics   jsonb NOT NULL DEFAULT '{}',   -- converter errors, timings, peak RSS; never content
    artifacts     jsonb NOT NULL DEFAULT '{}',   -- {"markdown": {key, sha256, size}, "document": {key, sha256, size}}
    created_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz NULL,
    UNIQUE (document_id, sha256, config_hash)
);
```

- `ENABLE` and `FORCE ROW LEVEL SECURITY` with `kh_migrator_all`.
- `kh_indexer`: ALL.
- `kh_app`: SELECT where `EXISTS (SELECT 1 FROM kh.documents d WHERE d.id = document_id)`. The documents policy already limits `kh_app` to readable published documents.
- `kh_review`: no table grant; it reads through definers.

**Active rendition.** `kh.documents.active_rendition uuid NULL REFERENCES kh.renditions(id) ON DELETE SET NULL` is mutable and lives on the document, never on the revision. It is NULL for native documents.

**Chunks.** `kh.chunks` gains:

- `rendition_id uuid NULL REFERENCES kh.renditions(id) ON DELETE CASCADE`;
- `page_from int NULL`, `page_to int NULL`;
- `locator jsonb NOT NULL DEFAULT '{}'`, holding `{"table": "<self_ref>"|null, "boxes": [[page, l, t, r, b], ...]}` with at most 20 boxes.

**Uploads.** `kh.uploads`:

```sql
CREATE TABLE kh.uploads (
    id            uuid PRIMARY KEY,
    key_sub       text NOT NULL,            -- key:<id>, from kh.caller_sub()
    policy        text NOT NULL REFERENCES kh.policies (name) ON DELETE CASCADE,
    audience      text NOT NULL,
    blob_key      text NOT NULL,            -- docs/_in/<upload id>/<sha256>
    sha256        text NOT NULL,
    size          bigint NOT NULL,
    content_type  text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz NOT NULL,
    consumed_at   timestamptz NULL,
    revision_id   uuid NULL
);
```

- FORCE RLS.
- `kh_app`: INSERT with check `key_sub = kh.caller_sub() AND kh.can_read(audience) AND kh.caller_type() = 'n8n_workflow'`; SELECT where `key_sub = kh.caller_sub()`; no UPDATE and no DELETE. Consumption happens inside the definer.
- `kh_indexer`: SELECT and DELETE, for the purge.

**Jobs.** `kh.index_jobs` gains `claimed_at timestamptz NULL` and `lease_until timestamptz NULL`. The kind check becomes `('embed_record','dataset_refresh','index_document','process_revision')`.

**Digest.** `kh.revision_digest` today takes 11 arguments (`0012_submit_definers.sql:45-48`). Migration 0020 creates a 12-argument `kh.revision_digest` with `content_type` after the content hash, recreates every definer that calls it (the latest definitions of `kh.submit_revision`, `kh.revision_make_published` and the restore insert; find them with `grep -n revision_digest src/knowledge_hub/migrations/*.sql`) to pass the content type, and then drops the 11-argument function, so no overload remains. Stored digests of existing revisions are compared as stored (`0013_publish_definers.sql:46`), so nothing already pending breaks.

### 3.4 Lifecycle, publication gate and activation (definers)

A revision is **processed** when `kh.is_processed_type(content_type)` is true.

**`kh.submit_revision(doc, rev)`** (migration 0020, a `CREATE OR REPLACE` copied from `0017_drop_git.sql:103` and then changed). For a processed type:

1. `rev.upload` (a uuid) is required, else `P0K11` `unknown upload`.
2. The upload row must have `key_sub = kh.caller_sub()`, `policy = rev.policy`, `audience` equal to the document's audience, `consumed_at IS NULL`, `expires_at > now()`, and `sha256`, `size` and `content_type` equal to the revision's; else `P0K11` `unknown upload`.
3. Set `consumed_at = now()` and `revision_id`, and take `blob_key` from the upload. Python sends `blob_key` empty for uploads.
4. Compute the policy decision exactly as today, but store it in `publish_rule` (`now`, `reduced` or `pending`) and `publish_authority`. The revision always stays `pending`: no `revision_make_published` call for processed types.
5. Queue `INSERT INTO kh.index_jobs (kind, payload) VALUES ('process_revision', jsonb_build_object('revision_id', <id>))`.
6. Return `{..., "state": "pending", "processing": true}`.
7. `unchanged` detection is unchanged. A native type never names an upload (else `P0K11`). Native behaviour stays byte for byte the same; `publish_rule` stays `none`.

**`kh.rendition_ready(p_rendition uuid) RETURNS jsonb`** (migration 0021, granted to `kh_indexer` only). Called by the process job after it wrote the rendition's final state.

1. Lock the document: `SELECT ... FOR UPDATE` on `kh.documents`, plus `pg_advisory_xact_lock(hashtext('doc:' || id))`. Return `{"action": "none"}` when the document is withdrawn.
2. **passed.** Take the **newest** pending revision `N` (by `created_at`, then `id`) of the document whose `base_revision` is the document's `published_revision` and whose `publish_rule` is `now` or `reduced`.
   - When `N` exists and its `sha256` differs from the rendition's, the rendition belongs to an older pending revision that a newer upload replaced: set that older revision `stale` (as `kh.revision_make_published` does for superseded pending revisions, `0012_submit_definers.sql:78-81`), audit nothing else, and return `{"action": "none"}`. `N` publishes when its own rendition is ready. An older conversion that finishes last therefore never replaces a newer upload.
   - Before publishing, re-check the stored rule: the revision's policy must still exist with the same document's group active (`kh.policies`, `kh.groups`). Otherwise leave the revision pending for an approver, audit `rendition_held` with reason `policy_changed`, and return `{"action": "held"}`.
   - When `N`'s `sha256` equals the rendition's, call it `R` and:
     - publish it through `kh.revision_make_published` exactly as `submit_revision` did for the same rule (with `reduced`, at `reduced_authority`, then insert the restore revision with `publish_rule = 'pending'`; it shares the content, so it reuses this rendition);
     - set `documents.active_rendition = p_rendition`;
     - audit `published` with `detail {"rendition": id, "rule": publish_rule}`;
     - return `{"action": "published", "revision": R}`.
   - When no such `N` exists and the published revision's `sha256` equals the rendition's (a reprocessing), and `active_rendition` differs: set `active_rendition`, mark the previous active rendition `superseded`, audit `rendition_activated` with `{"rendition", "previous"}`, and return `{"action": "activated"}` (owner: automatic).
   - Otherwise return `{"action": "none"}`. This covers a pending revision with `publish_rule = 'pending'`, which waits for an approver.
   - Either way, publication or activation queues `index_document` with `{"revision_id": <published revision>, "rendition_id": p_rendition}`.
3. **degraded.** Audit `rendition_held` and return `{"action": "held"}`. Nothing is published, and an earlier published revision keeps its active rendition and chunks.
4. **failed.** Audit `rendition_failed` with the reasons, and return `{"action": "failed"}`.

**`kh.publish_revision(p_rev uuid, p_digest text, p_authority text, p_rendition uuid, p_accept_degraded boolean) RETURNS jsonb`** (new 5-argument overload, `kh_review`).

- It runs `kh.revision_for_decision(p_rev, p_digest)` and, for a processed revision, requires a rendition `p_rendition` of the same document with the revision's `sha256`, in state `passed`, or `degraded` when `p_accept_degraded`. Otherwise it raises `P0K15` `the extraction is not usable`.
- With `p_accept_degraded` it sets `accepted_by` to the approver's email (from `kh.caller_sub()`).
- It then behaves like the 3-argument function, plus `active_rendition = p_rendition`, the audit detail `{"rendition", "accepted_degraded"}` and the `index_document` payload with the rendition.
- The 3-argument `kh.publish_revision` is redefined to raise `P0K15` for a processed revision, so a processed revision can never be published without a rendition.
- `kh.decide_revision` is unchanged: reject and request changes need no rendition.

**`kh.revision_view`** (redefined, same grant) adds to its JSON:

- `content_type`;
- `processing`: `{"rendition", "state", "quality", "reasons", "markdown_key", "markdown_sha256"}` of the newest rendition of `(document_id, sha256)` by `created_at`, or `null`.

`kh.published_revision` adds `content_type` and the active rendition's `{id, state, quality, markdown_key, markdown_sha256, versions, accepted_by}` as `rendition`.

Revision and rendition states:

```
revision (processed): pending --[rendition passed, rule now|reduced]--> published   (kh.rendition_ready)
                      pending --[approver, rendition passed or accepted degraded]--> published (kh.publish_revision/5)
                      pending --[reject | changes]--> rejected | changes_requested   (unchanged)
rendition:            queued -> running -> passed | degraded | failed;  passed -> superseded (on a newer activation)
job process_revision: queued -> running(lease) -> done | failed(retry up to 5, then failed for good)
```

A failed or degraded rendition never touches the published revision, its active rendition or its chunks. The request's "Atomic activation" and "a failed job never replaces a valid published revision" both follow from this.

### 3.5 Quality check (`src/knowledge_hub/processing/quality.py`, pure)

`assess(resp: ConvertResponse, content_type: str) -> Quality` with `Quality(state: Literal["passed","degraded","failed"], reasons: list[str], metrics: dict[str, float|int])`. The rules, in order, with the first fitting state:

- **failed:**
  - `status == "failure"` (reason the converter's category: `password_protected`, `corrupt`, `unsupported`, `too_many_pages`, `timeout_total`, else `converter_error`);
  - `pages == 0` for `application/pdf` and images (`no_pages`);
  - `chars == 0` (`empty_text`).
- **degraded:**
  - `status == "partial_success"` (`partial`, with the converter's error categories);
  - `pages_without_text / pages > 0.2` for PDFs and images (`pages_without_text`);
  - `chars / pages < 50` for PDFs and images (`little_text`);
  - `table_errors > 0` (`table_errors`).
- **passed** otherwise.

Metrics stored: `pages`, `pages_without_text`, `ocr_pages`, `chars`, `tables`, `pictures`, `chunks`, `seconds`, `peak_rss_bytes`. Processing quality is not authority: the rendition's state never changes `authority`, and hits show it as a separate field.

### 3.6 Upload endpoint (`src/knowledge_hub/ingest/upload.py`)

- **Route.** `POST /ingest/upload` is a Starlette route added in `app.py` next to `/mcp`, mounted always. It is **not** added to the public paths of `auth/hostguard.py`, so the guard answers 404 for it on the public hostname. That guard runs only when `KH_PUBLIC_URL` is set (`app.py:161`), and `KH_ALLOWED_HOSTS` is enforced by the MCP SDK for `/mcp` only (`app.py:101`). The endpoint therefore checks the `Host` header itself first: the host without port must be one of `KH_ALLOWED_HOSTS` and must not be the public hostname, else 404 with an empty body. With `KH_ALLOWED_HOSTS` empty the endpoint answers 404 always. n8n reaches the hub on the internal host today.
- **Auth.** `Authorization: Bearer khk_...` only, verified with `auth.keys.verify_key(pool, config, token)` at every request. The caller must be `n8n_workflow` and its allowlist must contain `upload` (`auth/keys.py` `KEY_TOOLS` gains `upload`). Anything else answers 401 with an empty body.
- **Headers.** `Content-Type` must be in `PROCESSED_TYPES`, else 415 `{"error": "the content type is not supported"}`. `Content-Length` is required (411) and must be at most `KH_MAX_ORIGINAL_BYTES`, default 52428800 (413 `{"error": "the file is too large"}`). `X-KH-Source` is required and must match the policy source pattern.
- **Policy.** Load the key's policy (`policy/store.py` `load_policy`). It must be a document policy of an active group whose `content_types` lists the type and whose `sources` list `X-KH-Source`. Otherwise answer 403 `{"error": "no ingestion policy permits this write"}` and write a `policy_denied` audit event with reason `upload`.
- **Converter.** With `KH_CONVERTER_URL` unset, answer 503 `{"error": "document processing is not configured"}`, right after the host and key checks and before any policy or body work.
- **Limits.** An `asyncio.Semaphore(KH_UPLOAD_CONCURRENCY)` (default 2) answers 429 when no slot frees within 5 s. A key with `KH_UPLOADS_PER_KEY` (default 50) unconsumed, unexpired uploads answers 429 `{"error": "too many open uploads"}`.
- **Body.** The body is read in chunks with a running SHA-256 and a hard stop at `Content-Length` + 1 byte (413).
- **Sniff** (`processing/formats.py` `sniff(content_type, data) -> str | None`, which returns a refusal text):
  - PDF starts with `%PDF-`.
  - PNG starts with `\x89PNG\r\n\x1a\n`, JPEG with `\xff\xd8\xff`, TIFF with `II*\x00` or `MM\x00*`.
  - OOXML is a ZIP with `[Content_Types].xml` and `word/document.xml`, `ppt/presentation.xml` or `xl/workbook.xml` respectively. Its archive limits: at most 10000 members, at most 256 MiB uncompressed per member and 512 MiB in total, checked from the central directory without decompressing.
  - HTML decodes as UTF-8 and its first 4096 bytes contain `<html` or `<!doctype html` (case-insensitive).
  - A mismatch answers 400 `{"error": "the file does not match its content type"}`. The OLE header `\xd0\xcf\x11\xe0` answers 415 `the content type is not supported`.
- **Store.** `blobs.put_new("docs/_in/<upload uuid>/<sha256>", data, content_type)`, then INSERT `kh.uploads` in `caller_tx` with `expires_at = now() + KH_UPLOAD_TTL_HOURS` (default 24). A failed insert deletes the blob.
- **Answer.** 200 with `{"upload": "upl:<uuid>", "sha256": ..., "size": ..., "expires_at": ...}`.
- **`sync_document`** gains `upload: str = ""`. With `upload`:
  - `body` must be empty, else `argument body is invalid`;
  - `content_type` must be in `PROCESSED_TYPES`;
  - the upload is read from `kh.uploads` under RLS (`unknown upload` when it is missing, expired or consumed). `_map_submit_error` (`tools/sync.py:191`) maps `P0K11` with the message `unknown upload` to the tool error `unknown upload`, before its general `P0K11` branch (`tools/sync.py:196`);
  - its size, sha256 and content type go into `rev_fields`, with `upload` set to its uuid and `blob_key` empty;
  - `revisions.store.submit` gains a path that skips `put_new` when `rev_fields["upload"]` is set;
  - the answer adds `"processing": true`.
  - Without `upload`, a processed `content_type` answers `argument content_type is invalid`.
- **Unchanged content.** When `kh.submit_revision` answers `unchanged`, the upload is not consumed; it expires and the purge deletes its blob.
- **Purge.** `kh daily` deletes uploads with `expires_at < now()` and `consumed_at IS NULL`, with their blobs. It also deletes consumed rows older than 7 days but never their blobs, which are now revision blobs.

### 3.7 Converter contract v1 and the process job

The converter (`src/kh_convert/`, its own distribution and image, 3.8) exposes two routes on port 8090. The internal network `convert` is shared only with `knowledge-hub`.

`GET /v1/info` (Bearer token) answers:

```
{"contract": 1, "kh_convert": "<version>", "docling": "<version>", "docling_core": "<version>",
 "models_digest": "<sha256 of models.sha256>", "tesseract": "<version>", "ocr_langs": ["eng","hun"],
 "tokenizer": "BAAI/bge-m3"}
```

`POST /v1/convert?ocr_lang=eng%2Bhun&max_pages=<n>&timeout=<s>&max_tokens=<n>`:

- The request has `Authorization: Bearer <token>`, `Content-Type` = the original's type, and the body = the original's bytes.
- The answer is 200 JSON:

```
{"contract": 1, "status": "success|partial_success|failure",
 "errors": [{"category": "<timeout|password_protected|corrupt|unsupported|too_many_pages|page|table|other>", "message": "<text <= 500>"}],
 "pages": {"count": n, "without_text": [page numbers], "ocr": [page numbers]},
 "stats": {"chars": n, "tables": n, "pictures": n, "table_errors": n, "seconds": f, "peak_rss_bytes": n},
 "markdown": "<extracted Markdown>",
 "document_gz_b64": "<base64 of gzipped DoclingDocument JSON>",
 "chunks": [{"text": "...", "embed_text": "...", "headings": ["..."], "page_from": n|null, "page_to": n|null,
             "table": "<self_ref>"|null, "boxes": [[page, l, t, r, b], ...]}]}
```

- Chunks come from `HybridChunker(tokenizer=<baked bge-m3 tokenizer>, max_tokens=<n>, merge_peers=True, repeat_table_header=True)`; `embed_text` is `chunker.contextualize(chunk)`.

The hub side (`src/knowledge_hub/processing/`):

- `contract.py`: pydantic models `ConverterInfo` and `ConvertResponse` with `extra="forbid"` and bounds:
  - at most 5000 chunks, each `text` at most 20000 characters;
  - `markdown` at most 16 MiB;
  - `document_gz_b64` at most 32 MiB;
  - at most 50 errors and at most 20 boxes per chunk;
  - `contract == 1`.
- `client.py`, `ConverterClient(url, token, timeout_s, max_response_bytes)`:
  - `async info() -> ConverterInfo`;
  - `async convert(data: bytes, content_type: str, cfg: ProcessingConfig) -> ConvertResponse`;
  - `httpx.AsyncClient` with `follow_redirects=False` and the response read to at most `KH_CONVERTER_MAX_RESPONSE_BYTES` (default 67108864);
  - connection errors, HTTP 5xx and HTTP 429 raise `ConverterUnavailable`, so the job retries;
  - HTTP 4xx other than 429, and an invalid body, raise `ConverterRejected`, so the rendition fails;
  - a timeout (`KH_CONVERTER_TIMEOUT_SECONDS`, default 900) raises `ConverterTimeout`, so the rendition fails with `timeout_total`.
- `normalize.py`: `normalize_extracted(text) -> str`.
  - It removes control characters other than tab and newline, and the bidirectional controls U+202A-202E and U+2066-2069.
  - It replaces `<!-- image -->` with `[image]` and removes every other `<!-- ... -->`.
  - Applied to `markdown`, `text` and `embed_text`.
  - `check_text` is not applied to extracted text.
- `artifacts.py`:
  - keys `derived/<document>/<sha256>/<config_hash>/content.md` and `.../document.json.gz`, written with `put_new` (a 412 on retry is treated as already written after a `read_verified` against the recorded hash);
  - `async read_markdown(blobs, rendition_artifacts) -> str` reads verified.
- `config.py`: `ProcessingConfig(ocr_lang, max_pages, max_tokens, document_timeout)` from settings, and `config_hash(cfg, info) -> str`, the sha256 of the canonical JSON (`sort_keys=True`, `separators=(",", ":")`) of `{"config": cfg, "converter": info}`.

The job `process_revision` (`src/knowledge_hub/indexer/process_revision.py`, `async def process_revision(pool, blobs, client, cfg, payload)`):

1. Load the revision and its document. Return when the revision is not `pending` or `published`, when the document is withdrawn, or when the revision is not processed.
2. `info = await client.info()`, then `h = config_hash(cfg, info)`.
3. INSERT the rendition with `job_id` = this job's id `ON CONFLICT (document_id, sha256, config_hash) DO NOTHING`, then lock it with `SELECT ... FOR UPDATE`.
   - When it is `passed`, `degraded` or `failed`, call `kh.rendition_ready(id)` again (idempotent) and return.
   - When it is `queued` or `running` and its `job_id` names another job that is `running` with `lease_until > now()`, return: that job owns it.
   - Otherwise (its own job, a job that died, or a requeued retry of the same job) set `job_id` to this job and continue.
4. Set it `running`, read the original with `read_verified`, and `resp = await client.convert(...)`. On `ConverterUnavailable`, set the rendition back to `queued` in its own transaction and re-raise, so the job's retry takes it again.
5. Normalize; `q = assess(resp, content_type)`. Write the artifacts (passed or degraded only). Write `quality`, `diagnostics` (errors, timings, RSS; no text), `versions`, `config`, `artifacts`, `state`, and `finished_at`.
6. `SELECT kh.rendition_ready(id)`.

`ConverterUnavailable` propagates, so the job retries with its lease. `ConverterRejected` and `ConverterTimeout` set the rendition `failed` and call `rendition_ready`.

`index_document` (changed):

- The payload may carry `rendition_id`. When the revision is processed, it uses `rendition_id` when present and the document's `active_rendition` otherwise; `kh reindex` (`admin/reindex_cmd.py:28`) and `kh.move_document` (`0016_admin_definers.sql:92`) queue payloads without it. It returns without change when that rendition is NULL or is not the document's `active_rendition`.
- It reads the rendition's chunks from a third artifact: the process job also writes `derived/.../chunks.json.gz` (the normalized `chunks` list) and records it as `artifacts.chunks`; `index_document` reads it verified.
- Each chunk is embedded as `embed_text` (`may_embed` unchanged).
- It inserts `rendition_id`, `page_from`, `page_to`, `locator {table, boxes}`, `heading_path` = `" > ".join(headings)` and `text`. `content_sha` is `sha256("docling|" + config_hash + "|" + heading_path + "|" + text)`.
- Native revisions follow today's code.
- Chunk reuse: chunks and embeddings follow the rendition. A metadata-only revision or a reduced-authority restore with the same content reuses the same rendition (3.3), so it does no new OCR. It re-embeds today's way.

Job lanes and leases (migration 0018, `indexer/worker.py`, `jobs/retry.py`):

- `Worker` gains `kinds: tuple[str, ...] | None` and `exclude: tuple[str, ...] = ()`. The claim adds `AND (%s::text[] IS NULL OR kind = ANY(%s)) AND NOT (kind = ANY(%s))` and sets `claimed_at = now(), lease_until = now() + make_interval(secs => lease)`.
- While a job runs, a heartbeat task extends `lease_until` every `lease/3` seconds.
- `kh serve` runs the main lane (`exclude=("process_revision",)`, lease 600 s) and, when the converter is configured, a processing lane (`kinds=("process_revision",)`, lease `KH_PROCESSING_LEASE_SECONDS`, default 1200, concurrency 1).
- The claim also takes a job that is `running` with `lease_until < now()` (its worker died), counting it as a new attempt under the same attempts cap, so lease expiry needs no admin action. `reclaim_stuck` is called only from the admin panel (`panel/pipeline_ops.py:20`).
- `reclaim_stuck(pool)` re-queues `running` jobs whose `lease_until < now()`, and jobs with `lease_until IS NULL AND created_at < now() - 60 min` (rows from before the migration).

Cancellation of obsolete work:

- the job returns when its revision is no longer `pending` or `published`, or when its document was withdrawn;
- `index_document` returns when the rendition is no longer active;
- `kh reprocess --cancel-queued` deletes queued `process_revision` jobs.

### 3.8 The converter image (`src/kh_convert/`, `Dockerfile.convert`)

- **Package layout.** `src/kh_convert/` is a separate top-level package: `__init__.py`, `settings.py`, `server.py`, `worker.py`, `chunks.py`. It is not part of the `knowledge_hub` wheel: `pyproject.toml` `packages.find` stays `where = ["src"]`, but `include = ["knowledge_hub*"]` is added. Its dependencies are in `convert/requirements.txt`, hash-pinned (`pip-compile --generate-hashes` output, committed): `docling-slim[format-pdf,format-docx,format-pptx,format-xlsx,format-html,feat-chunking]==2.156.0`, `docling-core==2.110.0`, `starlette`, `uvicorn`, `torch` (the CPU wheel), `transformers`.
- **Server.** A Starlette app under uvicorn with one worker. It answers only the two routes, requires `Authorization: Bearer` equal to the content of `KHC_TOKEN_FILE` (compared with `hmac.compare_digest`), and runs one conversion at a time (`asyncio.Semaphore(1)`; 429 when busy). It refuses bodies over `KHC_MAX_BYTES` (default 52428800).
- **Child process per conversion.** Each conversion runs in a fresh `multiprocessing` child (`spawn`). The parent reads the child's resident memory from `/proc/<pid>/status` (`VmRSS`) every second and kills it above `KHC_MEMORY_BYTES` (default 6442450944), answering `failure` with category `other` and message `memory limit`; it also kills it at `timeout + 30` s. `RLIMIT_AS` is not used: torch reserves large virtual address ranges at import and fails under it. The container's `mem_limit` is the hard backstop. The child builds `DocumentConverter` with:
  - `PdfPipelineOptions(do_ocr=True, ocr_options=TesseractCliOcrOptions(lang=["eng","hun"]), do_table_structure=True, document_timeout=timeout, artifacts_path=KHC_ARTIFACTS_PATH, enable_remote_services=False, allow_external_plugins=False, generate_page_images=False, generate_picture_images=False)`;
  - `max_num_pages=max_pages`.
  The child returns the response JSON through a pipe. No state survives between documents, which bounds what a hostile file can see.
- **Models.** At build: `docling-tools models download layout tableformer -o /opt/kh-convert/models`, plus the `BAAI/bge-m3` tokenizer files (`huggingface_hub.snapshot_download(repo_id="BAAI/bge-m3", allow_patterns=["tokenizer*","special_tokens_map.json","sentencepiece.bpe.model","config.json"])`). Then `find /opt/kh-convert/models -type f -exec sha256sum {} + | sort > /opt/kh-convert/models.sha256`; `models_digest` is its sha256. Nothing is downloaded at run time: `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1` and `DOCLING_ARTIFACTS_PATH`.
- **Image.** From `python:3.13-slim` with `apt-get install --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-hun`, uid 10001, `ENTRYPOINT ["python", "-m", "kh_convert.server"]`. Other commands run with `--entrypoint python` (for example `docker run --entrypoint python kh-convert:test -m kh_convert.selftest`).
- **Compose service `kh-convert`.** `read_only`, `tmpfs /tmp`, `cap_drop ALL`, `no-new-privileges`, `mem_limit 7g`, `pids_limit 256`, `cpus 6`, network `convert` (internal) only, the token as a secret `kh_convert_token`. The hub gets `KH_CONVERTER_URL: http://kh-convert:8090` and `KH_CONVERTER_TOKEN_FILE: /run/secrets/kh_convert_token`.
- **CI.** `ci.yml` gains a job `convert-image` (arm64 runner like `image`) that builds `Dockerfile.convert` and runs `docker run --rm --network none --entrypoint python <image> -m kh_convert.selftest`: one conversion of the bundled `src/kh_convert/selftest.pdf`, a two-page PDF with a table and Hungarian text that the phase generates with a script committed under `scripts/make_selftest_pdf.py` using only the standard library. The job asserts `status == "success"` and that the text contains `őrző`.
- **Release.** `release.yml` is protected (it is the profile's `release.workflow`), so publishing `ghcr.io/tkcs-lab/knowledge-hub-convert` is the manual step `ma3-release-convert-image`.

### 3.9 Chunking and retrieval

- **Authored Markdown and plain text keep `chunk_markdown`.** It is predictable for authored text, and nothing shows that HybridChunker is better there. The benchmark compares the two on the corpus (3.12).
- **Processed documents use HybridChunker** with the bge-m3 tokenizer (the embedding model's own XLM-R tokenizer) and `max_tokens` `KH_PROCESSING_MAX_TOKENS`, default 512, range 128-2048. 512 is about 1.5-2 times today's 1200-character chunks. It is a starting value that `ma2-benchmark` calibrates, and since it is part of `config_hash`, a change is a reprocess, not a migration. The chunker has no overlap: it splits at document element boundaries and repeats table headers. The heading path is in `embed_text`, as it is in the native path.
- **Search SQL is unchanged except for the new hit fields** (3.10). Full-text search stays on the `english` configuration. Switching to `simple` or adding a Hungarian configuration is a separate decision measured by `kh eval-search` (Risks). There is no new vector store and no ANN index.
- **Tables.** HybridChunker keeps column headers in every chunk of a table, and the DoclingDocument JSON keeps the structured table data for a future table API. Charts, diagrams and engineering drawings give only their text and caption. They are not interpreted, and pictures are not described: no VLM, and `enable_remote_services` stays false.

### 3.10 Provenance and citation fields

- **`search` hits** of a processed document gain:
  - `content_type`;
  - `rendition` (id);
  - `extraction` (`passed`, or `degraded` when accepted);
  - `page_from`, `page_to`;
  - `heading_path` (already in the chunk; now returned).
  Native document hits carry `content_type` and `heading_path`, with `rendition`, `page_from` and `page_to` null. The fields come from the chunk row and the joined rendition under the same RLS as the hit.
- **`get_doc`** for a processed document:
  - `body` = the active rendition's Markdown (`read_verified`), cut at 1048576 bytes on a UTF-8 character boundary with `"truncated": true` when longer, like every other body the tools return; search hits reach the rest;
  - plus `content_type`, `original_sha256`, `original_size`, `rendition` (`{id, state, quality, versions, accepted_by, created_at}`) and `source_url`.
  - Native documents add `content_type`.
  - The original's bytes are never returned through MCP. Opening the original is the source URL in the source system, or a future REST endpoint `/api/documents/<id>/original` (not built) that would stream the revision blob after the same RLS check.
- **Distinguishing content.** The `extraction` field and `content_type` mark extracted text; a native document is authored. A curated or corrected article is a separate document with `derived_from` pointing at the processed one (existing mechanism), so reprocessing never touches it.
- **No leak.** The fields come only from rows the caller can already read; `kh_app` reaches renditions only through readable documents.

### 3.11 Security and isolation

- **Where trust is enforced.** Trust stays in Postgres for every caller-facing path. `kh_indexer` already has table rights on documents and revisions (`0001_baseline.sql:226-227`, `0011_revisions.sql:85-86`), so the indexer process is trusted code as today: the processing code publishes and activates only through `kh.rendition_ready`, which applies the rule stored at submission after re-checking that the policy and group still allow it. The converter, which parses the untrusted files, has no credential except its own bearer token and no database or blob-store access.
- **Limits on untrusted files:**
  - the upload size;
  - magic bytes;
  - archive limits checked at upload and again by Docling's `ArchiveLimits`;
  - converter limits on bytes, pages, time, memory (the resident-memory watcher and `mem_limit`) and pids;
  - a child process per conversion;
  - no network egress;
  - `enable_remote_services=False`;
  - no legacy formats, so no LibreOffice.
- **Hub-side validation.** The converter's answer is validated (3.7). Extracted text is data; it is never executed or used as instructions. Agents already treat hits as content.
- **Accepted residual risks:**
  - One converter serves every group. A compromised conversion could tamper with later conversions of other groups if it escaped the child process. The child process per conversion and the read-only filesystem are the mitigation (3.13).
  - Picture text inside images is extracted with OCR, so text hidden in a screenshot becomes searchable to the document's audience, exactly as if typed.
- **Security events audited:**
  - `policy_denied` (upload reason);
  - `rendition_failed` with the category (e.g. `password_protected`);
  - `rendition_held`;
  - `rendition_activated`;
  - `published` with the rendition.

### 3.12 Benchmark and evaluation

- **`kh bench-processing DIR --out FILE`** (`src/knowledge_hub/admin/bench_cmd.py`). It needs `KH_CONVERTER_URL`.
  - For every file under `DIR` whose extension maps to a processed type, it converts once and records per file: type, size, pages, chars, tables, chunks, seconds, `peak_rss_bytes`, quality state and reasons, and the converter versions.
  - For `.md` and `.txt` it records `chunk_markdown` counts and sizes for comparison.
  - Output is JSON lines plus a summary line: p50 and p95 seconds per page by type, the share of passed, degraded and failed, and the maximum RSS.
  - No content is written: file names are replaced by their sha256 prefix.
- **`kh eval-search QUERIES.yaml --group G --out FILE`** (`src/knowledge_hub/admin/eval_cmd.py`). `QUERIES.yaml` is a list of `{query, expect: [doc ids], lang}`. It runs `search` as a development caller holding group `G` against the live hub database (indexer pool, `caller_tx` with that audience). It reports recall@5, recall@10 and MRR, overall and per `lang`.
- **Corpus** (`ma2-benchmark`, owner): 40-60 files, at least 5 of each:
  - native Markdown;
  - DOCX;
  - product manuals (PDF);
  - technical PDFs with tables;
  - scanned PDFs;
  - multi-page tables;
  - Hungarian and English documents;
  - documents from before 2015;
  - badly formatted files.
  Plus 30 queries, half of them Hungarian. It is kept outside the repository (private company content).
- **Acceptance thresholds for go-live** (owner checks them in `ma2-benchmark`):
  - 0 crashes;
  - 100% of failures with a reason;
  - p95 at most 20 s per page for scanned PDFs and at most 3 s per page for PDFs with a text layer;
  - peak RSS under 6 GiB;
  - at least 90% passed on non-scanned files;
  - every table spot-checked keeps its header in each chunk;
  - recall@10 at least as high as the Markdown baseline on documents that have both forms;
  - Hungarian recall@10 at least 0.7.
  - When a threshold fails, change `KH_PROCESSING_*` settings and reprocess. Do not change code.

### 3.13 Accepted residuals (new)

- One converter is shared across groups (3.11). A per-audience converter is a later option.
- The time between a publication or activation and the `index_document` swap: old chunks stay searchable for seconds, as today.
- `english` full-text search on Hungarian text: recall relies on the vector list until a configuration change is measured.
- An accepted degraded rendition is published with `extraction: degraded` on every hit; it still carries its policy's authority (quality is not authority).
- Uploaded but unused originals stay in S3 for up to `KH_UPLOAD_TTL_HOURS`.

### 3.14 Migration and backward compatibility

- **Kept as they are.** Existing native documents, records, chunks, embeddings, jobs, MCP tools, n8n workflows and datasets keep working unchanged. No existing data is reprocessed: migrations only add columns with defaults, and `kh.revision_digest`'s change affects new revisions only.
- **Gradual adoption.** Nothing changes until an administrator adds processed content types to a policy and deploys the converter. One policy and one n8n workflow at a time.
- **n8n.** Feeds that already send text keep doing so. A feed that wants originals uploads first, then calls `sync_document(upload=...)`. A Drive feed that exports Google Docs as Markdown stays native.
- **Identity.** Document ids, revisions, approvals, authority and access never change because of processing.
- **Rebuild.** `kh reindex` still rebuilds chunks, from the active rendition's artifacts for processed documents. `kh reprocess` rebuilds renditions from the originals.

### 3.15 Admin commands

- **`kh reprocess`** (`admin/reprocess_cmd.py`, indexer pool):
  - `--doc ID`, or `--content-type T`, or `--all`, with `--dry-run`. For each published or pending processed document, it queues `process_revision` for its published revision (or its newest pending revision when unpublished) unless a rendition with the current `config_hash` exists for that content. It prints `queued <n>`. The config hash needs `GET /v1/info`, so the command needs `KH_CONVERTER_URL`.
  - `--limit N` (default 1000) bounds a bulk run.
  - `--cancel-queued` deletes queued `process_revision` jobs and prints `cancelled <n>`.
  - `--retry-failed` first deletes the `failed` renditions of the selection (no chunks refer to them), so the run queues them again; without it a failed rendition with the current configuration counts as existing.
- **`kh renditions list [--doc ID] [--state S] [--limit 100]`** and **`kh renditions show RENDITION`** (`admin/renditions_cmd.py`) print JSON lines of the rendition rows: no artifact content, only keys, quality, diagnostics and versions.
- **Metrics** (`metrics.py`):
  - `kh_renditions_total{state}`;
  - `kh_conversion_seconds` (sum and count);
  - `kh_uploads_total{result}`.
- **`kh daily`** deletes the upload rows and blobs of 3.6, and the `derived/<document>/` prefix of each purged document (`blobs` list and delete).

### 3.16 The spec change

`openspec/changes/docling-processing/` (`tld ops spec validate --change docling-processing` exits 0):

- **document-indexing**, ADDED:
  - Originals are uploaded by keys;
  - Uploads are checked before they are stored;
  - Processed originals publish only with a usable rendition;
  - Reprocessing creates renditions, not revisions;
  - Chunks of processed documents carry source locations.
- **knowledge-governance**, MODIFIED: Approval publishes exactly the reviewed revision.
- **mcp-search-and-read**, ADDED: Citations of processed documents.
- **configuration**, ADDED: Converter settings.

Twenty scenarios. Each is named as a `pytest <file>::<test>` acceptance item of the phase that makes it true.

### 3.17 The architecture change

`sysml/changes/docling-processing/` replaces `ingestion.sysml`, `hubruntime.sysml` and `operations.sysml`. `tld ops sysml check --change docling-processing` reports:

```
changed part def HubRuntime::ReviewPage
added part def HubRuntime::UploadIngress
added dependency HubRuntime::dependency(AppWiring->UploadIngress)
added dependency HubRuntime::dependency(McpTools->Ingestion::DocumentProcessing)
added dependency HubRuntime::dependency(ReviewPage->Ingestion::DocumentProcessing)
added dependency HubRuntime::dependency(UploadIngress->Adapters::EmbedBlobs)
added dependency HubRuntime::dependency(UploadIngress->Adapters::Persistence)
added dependency HubRuntime::dependency(UploadIngress->AuthOAuth)
added dependency HubRuntime::dependency(UploadIngress->Governance)
added part def Ingestion::Converter
added part def Ingestion::DocumentProcessing
changed part def Ingestion::Indexer
added dependency Ingestion::dependency(DocumentProcessing->Adapters::EmbedBlobs)
added dependency Ingestion::dependency(DocumentProcessing->Adapters::Observability)
added dependency Ingestion::dependency(DocumentProcessing->Adapters::Persistence)
added dependency Ingestion::dependency(DocumentProcessing->Converter)
added dependency Ingestion::dependency(DocumentProcessing->HubRuntime::Governance)
added dependency Ingestion::dependency(Indexer->DocumentProcessing)
added dependency Operations::dependency(AdminSetup->Ingestion::DocumentProcessing)
```

Code to model mapping:

| Model part | Code |
|---|---|
| `Ingestion::DocumentProcessing` | `src/knowledge_hub/processing/` and `indexer/process_revision.py` |
| `Ingestion::Converter` | `src/kh_convert/` |
| `HubRuntime::UploadIngress` | `src/knowledge_hub/ingest/` |

### 3.18 Settings (all in `src/knowledge_hub/settings.py`, documented in `docs/reference/configuration.md`)

| Setting | Default | Range or rule |
|---|---|---|
| `KH_CONVERTER_URL` | unset | http or https; set together with the token file, else start fails with `KH_CONVERTER_URL and KH_CONVERTER_TOKEN_FILE are set together` |
| `KH_CONVERTER_TOKEN_FILE` | unset | file, at least 32 bytes |
| `KH_CONVERTER_TIMEOUT_SECONDS` | 900 | 60-7200 |
| `KH_CONVERTER_MAX_RESPONSE_BYTES` | 67108864 | 1048576-268435456 |
| `KH_MAX_ORIGINAL_BYTES` | 52428800 | 1-209715200 |
| `KH_UPLOAD_CONCURRENCY` | 2 | 1-8 |
| `KH_UPLOAD_TTL_HOURS` | 24 | 1-168 |
| `KH_UPLOADS_PER_KEY` | 50 | 1-1000 |
| `KH_PROCESSING_OCR_LANG` | `eng+hun` | `^[a-z]{3}(\+[a-z]{3})*$` |
| `KH_PROCESSING_MAX_PAGES` | 1000 | 1-5000 |
| `KH_PROCESSING_MAX_TOKENS` | 512 | 128-2048 |
| `KH_PROCESSING_DOCUMENT_TIMEOUT` | 600 | 30-7200 (sent to the converter; below `KH_CONVERTER_TIMEOUT_SECONDS`, else start fails) |
| `KH_PROCESSING_LEASE_SECONDS` | 1200 | 120-14400 |

Converter settings (`src/kh_convert/settings.py`, environment only):

| Setting | Default |
|---|---|
| `KHC_TOKEN_FILE` | required |
| `KHC_ARTIFACTS_PATH` | `/opt/kh-convert/models` |
| `KHC_MAX_BYTES` | 52428800 |
| `KHC_MEMORY_BYTES` | 6442450944 (resident memory of one conversion) |
| `KHC_PORT` | 8090 |

### 3.19 Rejected alternatives (for design.md)

| Alternative | Why not |
|---|---|
| Docling in `kh serve` | Parsers of untrusted files next to every credential; memory; image size (3.1 A) |
| docling-serve | Larger surface (Ray, RQ, cloud clients, URL fetch, MCP); output and limits not ours; the client contract keeps a switch possible (3.1 C) |
| A converter worker with its own database role | Bucket-wide S3 keys would let one hostile file read every group (3.1 D) |
| Extracted Markdown as a new revision | Loses page locations; reprocessing would need new approval, against the owner's decision; the original would stop being the content |
| Renditions keyed by revision | A metadata-only or restore revision would OCR again |
| Base64 originals inside `sync_document` | Owner chose upload; the 1 MiB MCP body and 4/3 overhead |
| Multipart S3 upload | 50 MiB fits one `PutObject` with `If-None-Match`; concurrency is capped instead |
| LibreOffice for legacy formats | Owner: convert upstream; a second parser of untrusted files and a much larger image |
| RapidOCR or EasyOCR | Weight licences and Hungarian support unconfirmed (r-20261207-1); Tesseract has an explicit Hungarian model |
| HybridChunker for authored Markdown | No evidence it is better; the benchmark compares both first |
| A separate vector store, Redis or a broker | The job table, pgvector and the search statement suffice at this size |
| Docling-generated page images and previews | Not needed for retrieval; the Knowledge Browser is out of scope |

## 4. ADRs

(Not used in this repository: the profile has no ADR directory. The decisions are recorded in 3.19 and moved to `docs/architecture/design.md` by the last phase.)

## 5. Manual steps

### Before implementation

#### mb1-model-licences: accept the licences of what the converter image bakes in (about 30 minutes)

1. Open https://huggingface.co/docling-project/docling-layout-heron and confirm the licence tag reads Apache-2.0.
2. Open https://huggingface.co/docling-project/docling-models and read the model card for TableFormer. The repository is tagged both CDLA-Permissive-2.0 and Apache-2.0; both allow internal commercial use. Note which applies.
3. Open https://github.com/tesseract-ocr/tessdata_fast (the source of the Debian `tesseract-ocr-hun` and `tesseract-ocr-eng` data) and confirm its licence file reads Apache-2.0.
4. Open https://huggingface.co/BAAI/bge-m3 and confirm the licence reads MIT (only its tokenizer files go into the converter; the model already runs in Ollama).
5. Open https://github.com/docling-project/docling/blob/main/LICENSE and confirm MIT.
6. If any of these is not acceptable for company use, answer `no` in the Start ask and say which one; implement then does not start any phase, and the plan is revised first.

Done when: the owner answers yes to `mb1-model-licences` in the Start ask of implement.

### After implementation

#### ma1-converter-on-host: build and run the converter on the Mac mini (about 45 minutes)

1. On the Mac mini, in a checkout of the feature branch: `docker build -f Dockerfile.convert -t kh-convert:test .` (arm64, about 10-20 minutes the first time).
2. Create a token file: `openssl rand -hex 32 > /tmp/kh_convert_token` (keep it only for the test).
3. Run `docker run --rm --read-only --tmpfs /tmp --memory 7g --network none -e KHC_TOKEN_FILE=/run/token -v /tmp/kh_convert_token:/run/token:ro --entrypoint python kh-convert:test -m kh_convert.selftest`. You see `selftest: ok`, the versions and the peak resident memory of the conversion.
4. Report on the pull request: `ma1: pass` with the `docling` version and `models_digest`, or `ma1: fail` with the last 20 lines of output.

#### ma2-benchmark: run the benchmark on representative documents (about 2 hours)

1. Collect the corpus described in 3.12 (40-60 files and 30 queries, half Hungarian) in a private folder on the Mac mini, for example `~/kh-bench/`. Never commit it.
2. Start the stack of the feature branch with the converter (the compose example's `kh-convert` service) on a staging database.
3. Run `kh bench-processing ~/kh-bench/files --out ~/kh-bench/bench.jsonl` inside the hub container.
4. Feed the corpus through a staging policy, then run `kh eval-search ~/kh-bench/queries.yaml --group <staging group> --out ~/kh-bench/eval.json`.
5. Compare the summary with the thresholds of 3.12. If one fails, adjust `KH_PROCESSING_MAX_TOKENS` or `KH_PROCESSING_DOCUMENT_TIMEOUT` and run `kh reprocess --all`, then repeat steps 3-4.
6. Report on the pull request: `ma2: pass` with the summary lines (no file names), or `ma2: fail` with the failed threshold.

#### ma3-release-convert-image: publish the converter image (about 15 minutes)

1. `.github/workflows/release.yml` is protected for sessions. In a separate pull request by hand, add a second build-and-push step for `Dockerfile.convert`, tagging `ghcr.io/tkcs-lab/knowledge-hub-convert:<version>` for linux/arm64 and linux/amd64, next to the existing image step, with the same version input.
2. Merge it after review, so the next release publishes both images.
3. Report on the feature pull request: `ma3: done` with the link to that pull request.

#### ma4-staging-upload: one end-to-end upload in staging (about 20 minutes)

1. In the staging `kh.yaml`, add `application/pdf` to one document policy's `content_types` and run `kh setup apply`.
2. Give the staging n8n key `upload` with `kh key create` (a new key; the secret is shown once and goes into n8n's credential store only).
3. From n8n, upload one PDF to `http://knowledge-hub:8080/ingest/upload` with headers `Authorization`, `Content-Type: application/pdf` and `X-KH-Source`, then call `sync_document` with the `upload` id.
4. Check with `kh renditions list --doc <id>` that the state is `passed`, then search a phrase from page 2 and see `page_from: 2`.
5. Report on the pull request: `ma4: pass` or `ma4: fail` with the rendition's `quality.reasons`.

## 6. Risks and open questions

- **CPU time on arm64 is unknown** (r-20261207-1). If `ma2` shows scanned PDFs above the threshold, the remedy is configuration (`max_pages`, the timeout, OCR only where needed), not code. A worker never tunes these values.
- **Image size.** torch for CPU and the models may exceed 3 GB. Acceptable on the host; measured in `ma1`.
- **TableFormer and Tesseract data licences** are confirmed in `mb1`, not by research. A `no` stops before p10.
- **Hungarian.** Tesseract `hun` quality on old scans is unknown, and full-text search uses `english`. `kh eval-search` measures it; the configuration change is a follow-up plan.
- **Memory on the host.** The owner gave no RAM figure. The defaults assume `mem_limit 7g` for the converter next to Ollama's 3 GB. The per-conversion limit is a resident-memory watcher, not `RLIMIT_AS` (torch fails under an address-space limit); `ma1` reports the peak.
- **Processed chunks share the main lane's embedding.** Conversion has its own lane, but `index_document` of a large processed document embeds in the main lane and can delay records for minutes after a bulk `kh reprocess`; `--limit` bounds a run.
- **SQL size of phase p3.** `kh.submit_revision` is long. The brief copies it from `0017_drop_git.sql:103` and changes only the marked parts. A worker that finds the function differs from that file stops with `status=blocked`.
- **Stop conditions a worker must recognise:**
  - a function or file named here does not exist at the named line;
  - a test of plan 109 starts failing for native documents;
  - a definer needs a grant this plan does not list.
  In each case, stop with `status=blocked` and name it.

## Implementation manifest

```yaml
plan_slug: docling-processing
feature_branch: feature/docling-processing
tracking_issue: 111
spec_change: docling-processing
sysml_change: docling-processing
max_parallel: 2
manual_before:
  - id: mb1-model-licences
    title: Accept the licences of the models and OCR data the converter image bakes in
    why: p10 builds an image that contains docling-layout-heron, TableFormer, Tesseract eng and hun data and the bge-m3 tokenizer; research could not confirm every licence.
    done_when: The owner answers yes to mb1-model-licences in the Start ask, after the steps of plan section 5.
manual_after:
  - id: ma1-converter-on-host
    title: Build the converter image on the Mac mini and run its self-test
    why: CI builds the image, but only the production host shows that it runs there within its memory limit.
  - id: ma2-benchmark
    title: Run kh bench-processing and kh eval-search on the private corpus and check the 3.12 thresholds
    why: Company documents cannot be in CI; only they show extraction quality, speed and Hungarian recall.
  - id: ma3-release-convert-image
    title: Add the converter image to release.yml in a separate pull request
    why: release.yml is protected for sessions; without it no release publishes the converter image.
  - id: ma4-staging-upload
    title: Upload one PDF end to end in staging and find it by a phrase from page 2
    why: Proves the upload endpoint, the converter network and the citation fields in a real deployment.
verify_after_merge:
  - .venv/bin/python -m pytest -q
final_checks:
  - "`tld plan deviations check --file docs/plans/111/deviations.md --plan docs/plans/111/plan.md --all` exits 0"
  - "CHANGELOG.md has entries under ## [Unreleased] and no version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `openspec/changes/docling-processing` does not exist"
  - "`tld ops sysml render --check --profile .tld/toolkit.yaml` and `tld ops sysml check --profile .tld/toolkit.yaml` exit 0 and `sysml/changes/docling-processing` does not exist"
phases:
  - id: p1-job-lanes
    title: Job leases and a separate job lane per kind
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0018_job_lanes.sql
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/jobs/retry.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/app.py
      - tests/integration/test_jobs_retry.py
      - tests/integration/test_job_lanes.py
      - tests/integration/test_wiring.py
    brief: |
      Read first: docs/plans/111/plan.md (3.3 "Jobs", 3.7 "Job lanes and leases"), docs/architecture/design.md ("Indexer").
      1. Create src/knowledge_hub/migrations/0018_job_lanes.sql: ALTER TABLE kh.index_jobs ADD COLUMN claimed_at timestamptz NULL, ADD COLUMN lease_until timestamptz NULL; drop and re-add index_jobs_kind_check as CHECK (kind IN ('embed_record','dataset_refresh','index_document','process_revision')). No grant changes (kh_indexer already has ALL).
      2. src/knowledge_hub/indexer/worker.py: Worker.__init__ gains keyword-only `kinds: tuple[str, ...] | None = None`, `exclude: tuple[str, ...] = ()`, `lease_seconds: int = 600`. Extend _CLAIM with `AND (%s::text[] IS NULL OR kind = ANY(%s::text[])) AND NOT (kind = ANY(%s::text[]))` and `SET state = 'running', attempts = attempts + 1, claimed_at = now(), lease_until = now() + make_interval(secs => %s)`. The claim's state condition becomes `(state = 'queued' AND run_after <= now()) OR (state = 'running' AND lease_until < now())` (keep the existing attempts cap and ordering; use the existing column names of _CLAIM), so a job whose worker died is taken again without admin action (plan 3.7). In run_once, while _run executes, run a heartbeat task that every lease_seconds/3 seconds runs `UPDATE kh.index_jobs SET lease_until = now() + make_interval(secs => %s) WHERE id = %s AND state = 'running'`; cancel it in a finally block. _run raises ValueError for a kind it does not handle; leave process_revision unhandled here (p6 adds it).
      3. src/knowledge_hub/jobs/retry.py reclaim_stuck: re-queue `state = 'running' AND (lease_until < now() OR (lease_until IS NULL AND created_at < now() - make_interval(mins => %s)))`; keep the signature and the attempts cap.
      4. src/knowledge_hub/deps.py: the existing worker becomes the main lane with exclude=("process_revision",). Keep the attribute name `worker`. Add `processing_worker = None` to Deps (p6 fills it). src/knowledge_hub/app.py: start `deps.processing_worker.run_forever()` as a second task when it is not None and stop it like the first.
      5. Tests: tests/integration/test_job_lanes.py with test_main_lane_skips_process_revision (a queued process_revision job stays queued after run_once of the main lane), test_kind_lane_claims_only_its_kind, test_claim_sets_lease, test_heartbeat_extends_lease (lease_seconds=3, a job that sleeps 2.5 s; lease_until moves), test_claim_takes_running_job_with_expired_lease, test_claim_skips_running_job_with_live_lease. Extend tests/integration/test_jobs_retry.py with test_reclaim_by_expired_lease and test_reclaim_keeps_live_lease. Keep tests/integration/test_wiring.py green; add an assertion that deps.processing_worker is None without converter settings.
      6. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
      Stop condition: if the kind constraint in the database differs from 0017_drop_git.sql:59-61, stop with status=blocked.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_job_lanes.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_job_lanes.py::test_claim_takes_running_job_with_expired_lease -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_jobs_retry.py -q passes"
      - "grep -n \"lease_until\" src/knowledge_hub/indexer/worker.py matches"
      - ".venv/bin/python -m pytest -q passes"
  - id: p2-renditions-schema
    title: Renditions, uploads, chunk locators and revision publish rule columns
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0019_renditions.sql
      - tests/integration/test_migration_0019.py
      - tests/integration/test_governance_rls.py
      - tests/integration/test_schema_tables.py
      - tests/integration/test_rls_tables.py
    brief: |
      Read first: docs/plans/111/plan.md (3.3), docs/architecture/design.md ("Roles and RLS matrix").
      1. Create src/knowledge_hub/migrations/0019_renditions.sql with, in this order: CREATE TABLE kh.renditions and kh.uploads exactly as in plan 3.3; ENABLE and FORCE ROW LEVEL SECURITY on both with a kh_migrator_all policy USING (true) WITH CHECK (true) as the other tables do (copy the pattern from 0011_revisions.sql); grants and policies from plan 3.3 (kh.renditions: kh_indexer ALL with policy USING (true); kh_app SELECT with policy USING (EXISTS (SELECT 1 FROM kh.documents d WHERE d.id = document_id)). kh.uploads: kh_app SELECT USING (key_sub = kh.caller_sub()) and INSERT WITH CHECK (key_sub = kh.caller_sub() AND kh.can_read(audience) AND kh.caller_type() = 'n8n_workflow'); kh_indexer SELECT, DELETE USING (true)); ALTER TABLE kh.documents ADD COLUMN active_rendition uuid NULL REFERENCES kh.renditions(id) ON DELETE SET NULL; ALTER TABLE kh.chunks ADD COLUMN rendition_id uuid NULL REFERENCES kh.renditions(id) ON DELETE CASCADE, ADD COLUMN page_from int NULL, ADD COLUMN page_to int NULL, ADD COLUMN locator jsonb NOT NULL DEFAULT '{}'; ALTER TABLE kh.document_revisions ADD COLUMN publish_rule text NOT NULL DEFAULT 'none' CHECK (publish_rule IN ('none','now','reduced','pending')), ADD COLUMN publish_authority text NULL REFERENCES kh.authority(name); CREATE FUNCTION kh.is_processed_type(p text) RETURNS boolean LANGUAGE sql IMMUTABLE AS $$ SELECT p NOT IN ('text/markdown','text/plain') $$ with EXECUTE granted to kh_app, kh_indexer, kh_review.
      2. Check that the revision immutability trigger of 0011 still allows the INSERT of the new columns and refuses an UPDATE of publish_rule (it refuses every non-decision field already; verify with a test).
      3. Tests: tests/integration/test_migration_0019.py with test_renditions_unique_per_content_and_config, test_kh_app_sees_renditions_of_readable_documents_only, test_kh_app_cannot_update_uploads, test_kh_app_inserts_upload_only_for_own_sub, test_publish_rule_is_immutable, test_is_processed_type. Extend tests/integration/test_governance_rls.py with test_kh_app_cannot_write_renditions and test_kh_review_has_no_rendition_grant. Update tests/integration/test_schema_tables.py and tests/integration/test_rls_tables.py if they enumerate tables (add kh.renditions and kh.uploads).
      4. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
      Stop condition: if an existing test enumerates migrations by count and fails, update that count in the same test file only if it is one of the touched files; otherwise stop with status=blocked.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_migration_0019.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_governance_rls.py -q passes"
      - ".venv/bin/python -m pytest -q passes"
  - id: p3-submit-gate
    title: Upload consumption, digest with content type and the processing gate in submit_revision
    depends_on: [p1-job-lanes, p2-renditions-schema]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0020_submit_processing.sql
      - tests/integration/test_submit_definer.py
      - tests/integration/test_submit_processing.py
      - tests/support/processed.py
    brief: |
      Read first: docs/plans/111/plan.md (3.3 "Digest", 3.4 "kh.submit_revision"), src/knowledge_hub/migrations/0012_submit_definers.sql, src/knowledge_hub/migrations/0017_drop_git.sql.
      1. Create src/knowledge_hub/migrations/0020_submit_processing.sql. kh.revision_digest takes 11 positional arguments (0012_submit_definers.sql:45-48), so CREATE OR REPLACE with a 12th would add an overload. Instead: CREATE FUNCTION kh.revision_digest with 12 arguments, content_type as the new argument right after the content hash, folded into the hashed text after the content hash (copy the body of 0012:45-55); recreate in this migration every function whose latest definition calls the 11-argument one (find them with `grep -n "revision_digest(" src/knowledge_hub/migrations/*.sql` and take each function's latest definition; expected: kh.submit_revision and kh.revision_make_published's restore path) so it passes the revision's content_type; then DROP FUNCTION the 11-argument kh.revision_digest with its exact argument types. Keep its grants as they were.
      2. Then CREATE OR REPLACE FUNCTION kh.submit_revision copied whole from 0017_drop_git.sql:103 onward, changed only as plan 3.4 steps 1-7 say: when kh.is_processed_type(rev->>'content_type'): require rev->>'upload', lock and check the kh.uploads row (SELECT ... FOR UPDATE; conditions of 3.4 step 2; failure raises P0K11 with message 'unknown upload'), set consumed_at and revision_id, use its blob_key. The existing check that refuses an empty blob_key with 22023 `revision fields are invalid` (in the 0017 body) must move after the upload step, so an upload revision (sent with blob_key "") reaches it with the upload's blob_key filled in. Do not consume the upload when the function answers `unchanged` (plan 3.6 "Unchanged content"); store publish_rule and publish_authority from the policy decision the function already computes; never call kh.revision_make_published for a processed type; INSERT the process_revision job; add "processing": true to the returned jsonb. A native type that names an upload raises P0K11 'unknown upload'. Native behaviour must stay identical (publish_rule 'none').
      3. Tests: tests/integration/test_submit_processing.py (use the fixtures of tests/integration/test_submit_definer.py) with test_processed_revision_stays_pending_under_auto_policy, test_processed_revision_stores_publish_rule_now, test_processed_revision_queues_process_job, test_upload_is_single_use, test_upload_of_other_key_is_refused, test_expired_upload_is_refused, test_upload_hash_mismatch_is_refused, test_native_revision_with_upload_is_refused, test_digest_differs_by_content_type, test_unchanged_revision_does_not_consume_upload, test_only_one_revision_digest_function (pg_proc has exactly one kh.revision_digest). Put a helper `make_upload(conn, *, key_sub, policy, audience, content_type, data) -> uuid` in tests/support/processed.py that writes the blob to the test blob store and inserts the kh.uploads row as kh_migrator; p6 reuses it. Keep every existing test in tests/integration/test_submit_definer.py and tests/integration/test_publish_definers.py green.
      4. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
      Stop condition: if submit_revision in the database (pg_get_functiondef) differs from 0017_drop_git.sql:103 onward in more than whitespace, stop with status=blocked and name the difference.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_submit_processing.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_submit_definer.py tests/integration/test_publish_definers.py -q passes"
      - ".venv/bin/python -m pytest -q passes"
  - id: p4-rendition-definers
    title: rendition_ready, the five-argument publish_revision and the read definers
    depends_on: [p3-submit-gate]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0021_rendition_definers.sql
      - tests/integration/test_rendition_definers.py
      - tests/integration/test_publish_definers.py
      - tests/support/processed.py
    brief: |
      Read first: docs/plans/111/plan.md (3.4, 3.5 "processing quality is not authority"), src/knowledge_hub/migrations/0013_publish_definers.sql.
      1. Create src/knowledge_hub/migrations/0021_rendition_definers.sql with SECURITY DEFINER functions, SET search_path = kh, pg_temp, EXECUTE revoked from PUBLIC, exactly as plan 3.4 specifies (the newest pending revision rule and the policy re-check of step 2 included): kh.rendition_ready(p_rendition uuid) RETURNS jsonb granted to kh_indexer; kh.publish_revision(p_rev uuid, p_digest text, p_authority text, p_rendition uuid, p_accept_degraded boolean) RETURNS jsonb granted to kh_review; CREATE OR REPLACE of the three-argument kh.publish_revision (copied from 0013_publish_definers.sql:59) raising P0K15 'the extraction is not usable' for a processed revision; CREATE OR REPLACE of kh.revision_view and kh.published_revision adding the fields of plan 3.4. The audit actions are published (detail with rendition), rendition_activated, rendition_held, rendition_failed. Every path that publishes or activates queues index_document with {"revision_id", "rendition_id"}.
      2. Use kh.revision_make_published for publication, never a copy of its body.
      3. Tests: tests/integration/test_rendition_definers.py (scenarios from openspec/changes/docling-processing/specs): test_auto_policy_publishes_after_a_passed_rendition (scenario "Auto policy publishes after a passed rendition", up to the queued index_document job), test_degraded_rendition_is_held (scenario "Degraded rendition is held": revision pending, earlier published revision and active_rendition unchanged), test_failed_conversion_keeps_the_published_revision (scenario "Failed conversion keeps the published revision"), test_reprocess_activation_keeps_revision_and_approver (scenario "Reprocess with a new configuration activates a passed rendition", at the definer level), test_reduced_rule_publishes_reduced_and_queues_restore, test_rendition_ready_is_idempotent, test_withdrawn_document_is_not_published, test_older_conversion_finishing_last_does_not_replace_newer_upload (R1 then R2 on the same base, R2's rendition passes first and publishes R2, then R1's passes: R1 is stale, R2 stays published), test_removed_policy_holds_revision. Use make_upload from tests/support/processed.py. In tests/integration/test_publish_definers.py add test_approval_of_processed_revision_without_usable_rendition_is_refused (scenario "Approval of a processed revision without a usable rendition is refused"), test_approver_accepts_degraded_rendition (scenario "Approver accepts a degraded rendition"), test_three_argument_publish_refuses_processed_revision; keep the existing tests for the scenarios "Approval with a stale base is refused", "Approval digest mismatch is refused" and "Approval records submitter and approver" green.
      4. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
      Stop condition: if kh.revision_make_published's signature differs from 0012_submit_definers.sql:62, stop with status=blocked.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_rendition_definers.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_publish_definers.py -q passes"
      - "Scenario Auto policy publishes after a passed rendition: .venv/bin/python -m pytest tests/integration/test_rendition_definers.py::test_auto_policy_publishes_after_a_passed_rendition -q passes"
      - "Scenario Degraded rendition is held: .venv/bin/python -m pytest tests/integration/test_rendition_definers.py::test_degraded_rendition_is_held -q passes"
      - "Scenario Failed conversion keeps the published revision: .venv/bin/python -m pytest tests/integration/test_rendition_definers.py::test_failed_conversion_keeps_the_published_revision -q passes"
      - "Scenario Approval with a stale base is refused: .venv/bin/python -m pytest tests/integration/test_publish_definers.py::test_approval_with_stale_base_refused -q passes"
      - "Scenario Approval digest mismatch is refused: .venv/bin/python -m pytest tests/integration/test_publish_definers.py::test_approval_digest_mismatch_refused -q passes"
      - "Scenario Approval records submitter and approver: .venv/bin/python -m pytest tests/integration/test_publish_definers.py::test_approval_records_submitter_and_approver -q passes"
      - "Scenario Approval of a processed revision without a usable rendition is refused: .venv/bin/python -m pytest tests/integration/test_publish_definers.py::test_approval_of_processed_revision_without_usable_rendition_is_refused -q passes"
      - "Scenario Approver accepts a degraded rendition: .venv/bin/python -m pytest tests/integration/test_publish_definers.py::test_approver_accepts_degraded_rendition -q passes"
      - ".venv/bin/python -m pytest -q passes"
  - id: p5a-processing-rules
    title: Format sniffing, text normalization, quality rules, processing config and settings
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/processing/__init__.py
      - src/knowledge_hub/processing/formats.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/processing/normalize.py
      - src/knowledge_hub/processing/config.py
      - src/knowledge_hub/settings.py
      - tests/unit/test_processing_formats.py
      - tests/unit/test_processing_quality.py
      - tests/unit/test_processing_normalize.py
      - tests/unit/test_processing_config.py
      - tests/unit/test_settings.py
    brief: |
      Read first: docs/plans/111/plan.md (3.2, 3.5, 3.6 "Sniff", 3.7 "normalize.py" and "config.py", 3.18).
      1. src/knowledge_hub/processing/__init__.py (empty docstring module) and formats.py: PROCESSED_TYPES (the eight types of plan 3.2), NATIVE_TYPES = ("text/markdown", "text/plain"), and sniff(content_type: str, data: bytes) -> str | None per plan 3.6, returning the exact refusal texts of 3.6 or None. Archive checks use zipfile.ZipFile(io.BytesIO(data)).infolist() and never read a member.
      2. quality.py: assess(resp, content_type) -> Quality per plan 3.5, with the exact reason strings listed there. Type `resp` as a Protocol with the fields it reads (status, errors, pages, stats) so this phase does not need contract.py; p5b's ConvertResponse satisfies it.
      3. normalize.py: normalize_extracted() per plan 3.7.
      4. config.py: ProcessingConfig (frozen dataclass: ocr_lang, max_pages, max_tokens, document_timeout), ProcessingConfig.from_settings(settings) and config_hash(cfg, info: dict) -> str per plan 3.7.
      5. settings.py: add every KH_* setting of plan 3.18 with its default, bounds and the two start-up rules (URL and token file together; document timeout below converter timeout), plus a property `processing_enabled` (true when KH_CONVERTER_URL is set). Add tests to tests/unit/test_settings.py: test_converter_url_without_token_file_fails (scenario "Converter URL without token file stops start-up"), test_converter_url_must_be_http, test_document_timeout_below_converter_timeout.
      6. Unit tests: test_processing_formats.py (each sniff branch, OLE refused, archive over each limit refused), test_processing_quality.py (every rule of 3.5 with its reason, using a small dataclass stub), test_processing_normalize.py, test_processing_config.py (hash stable under key order; changes with max_tokens and with models_digest).
      7. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q -m unit.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_processing_formats.py tests/unit/test_processing_quality.py tests/unit/test_processing_normalize.py tests/unit/test_processing_config.py -q passes"
      - "Scenario Converter URL without token file stops start-up: .venv/bin/python -m pytest tests/unit/test_settings.py::test_converter_url_without_token_file_fails -q passes"
      - ".venv/bin/python -m pytest -q -m unit passes"
  - id: p5b-converter-client
    title: Converter contract, HTTP client and derived artifacts
    depends_on: [p5a-processing-rules]
    complexity: M
    touches:
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/client.py
      - src/knowledge_hub/processing/artifacts.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_client.py
      - tests/integration/test_processing_artifacts.py
      - tests/fixtures/convert/response-v1.json
    brief: |
      Read first: docs/plans/111/plan.md (3.7 contract and "The hub side"), src/knowledge_hub/revisions/store.py (read_verified, put_new use).
      1. contract.py: pydantic models ConverterInfo, ConvertError, ConvertPages, ConvertStats, ConvertChunk, ConvertResponse with model_config extra="forbid" and the bounds of plan 3.7. tests/fixtures/convert/response-v1.json is a valid example response (two pages, one table chunk with a header row, Hungarian text "őrző"); p6 and p10a use the same file.
      2. client.py: ConverterClient and the exceptions ConverterUnavailable, ConverterRejected, ConverterTimeout per plan 3.7, built on httpx.AsyncClient with follow_redirects=False; accept an optional `transport` argument for tests; read the body in chunks and stop at KH_CONVERTER_MAX_RESPONSE_BYTES.
      3. artifacts.py: artifact_key(document_id, sha256, config_hash, name) -> str, async write_artifact(blobs, key, data: bytes, content_type) -> dict (key, sha256, size; a BlobExistsError from put_new is accepted only when read_verified of the existing object equals the hash, else re-raised), async read_artifact(blobs, ref: dict) -> bytes using revisions.store.read_verified.
      4. Tests: test_processing_contract.py (fixture parses; extra field refused; oversize chunk text refused; contract 2 refused), test_processing_client.py (httpx.MockTransport: 503 and 429 -> ConverterUnavailable, connection error -> ConverterUnavailable, 400 -> ConverterRejected, invalid JSON -> ConverterRejected, oversize body -> ConverterRejected, timeout -> ConverterTimeout, a 302 is not followed and gives ConverterRejected), tests/integration/test_processing_artifacts.py with the test blob store (write then read; second write of the same bytes passes; second write of other bytes raises; tampered blob fails read).
      5. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
      Stop condition: if pydantic or httpx is not importable in the hub environment, stop with status=blocked (no new dependency may be added).
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_processing_contract.py tests/unit/test_processing_client.py tests/integration/test_processing_artifacts.py -q passes"
      - ".venv/bin/python -m pytest -q passes"
  - id: p6-process-job
    title: The process_revision job, rendition chunks in index_document and the processing lane
    depends_on: [p4-rendition-definers, p5b-converter-client]
    complexity: M
    touches:
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/indexer/index_document.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/deps.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_index_document.py
      - tests/support/fake_converter.py
      - tests/support/processed.py
    brief: |
      Read first: docs/plans/111/plan.md (3.4, 3.7 "The job process_revision", "index_document (changed)", "Job lanes and leases", 3.9), tests/support/processed.py (make_upload from p3).
      1. tests/support/fake_converter.py: a Starlette app implementing GET /v1/info and POST /v1/convert from plan 3.7 that answers from tests/fixtures/convert/response-v1.json, with switches for status failure, partial_success, HTTP 503 and slow answers; used through httpx.ASGITransport.
      2. src/knowledge_hub/indexer/process_revision.py: async def process_revision(pool, blobs, client, cfg, payload) per plan 3.7 steps 1-6, including the job_id ownership rules of step 3 and the reset to queued on ConverterUnavailable of step 4 (the Worker passes the job id in the payload handling: add `job_id` as a keyword argument); it also writes the chunks artifact (gzip of the normalized chunk list as JSON) and records it in artifacts.chunks.
      3. src/knowledge_hub/indexer/index_document.py: for a processed revision follow plan 3.7 "index_document (changed)", including the fallback to documents.active_rendition when the payload has no rendition_id; native revisions keep today's code path unchanged.
      4. src/knowledge_hub/indexer/worker.py: _run handles kind process_revision by calling process_revision with the client and config given to the Worker (new keyword-only arguments `converter=None`, `processing_config=None`).
      5. src/knowledge_hub/deps.py: when settings.processing_enabled, build ConverterClient from settings (token read from the file) and Deps.processing_worker = Worker(..., kinds=("process_revision",), lease_seconds=settings.processing_lease_seconds, converter=client, processing_config=ProcessingConfig from settings).
      6. Tests in tests/integration/test_process_revision.py with the fake converter: test_auto_policy_publishes_after_a_passed_rendition_end_to_end (scenario "Auto policy publishes after a passed rendition": after both jobs run, search finds the fixture text), test_auto_policy_does_not_publish_before_conversion (scenario "Auto policy does not publish before conversion": get_doc answers not found), test_partial_conversion_is_held, test_converter_503_retries_job (first run raises, rendition back to queued, job queued again; second run passes), test_rendition_owned_by_live_job_is_skipped, test_rendition_of_dead_job_is_taken_over, test_reindex_without_rendition_id_uses_active_rendition, test_move_document_reindexes_processed_document (kh.move_document then the queued index_document keeps the chunks), test_converter_failure_marks_rendition_failed, test_same_content_reuses_rendition, test_table_chunk_keeps_its_header (scenario "Table chunk keeps its header": every chunk with locator.table starts with the header row of the fixture table), test_chunks_carry_pages_and_locator. Keep tests/integration/test_index_document.py green and add test_native_revision_path_unchanged.
      7. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_process_revision.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_index_document.py -q passes"
      - "Scenario Auto policy publishes after a passed rendition: .venv/bin/python -m pytest tests/integration/test_process_revision.py::test_auto_policy_publishes_after_a_passed_rendition_end_to_end -q passes"
      - "Scenario Auto policy does not publish before conversion: .venv/bin/python -m pytest tests/integration/test_process_revision.py::test_auto_policy_does_not_publish_before_conversion -q passes"
      - "Scenario Table chunk keeps its header: .venv/bin/python -m pytest tests/integration/test_process_revision.py::test_table_chunk_keeps_its_header -q passes"
      - ".venv/bin/python -m pytest -q passes"
  - id: p7-upload-ingress
    title: The upload endpoint and sync_document with an upload
    depends_on: [p6-process-job]
    complexity: M
    touches:
      - src/knowledge_hub/ingest/__init__.py
      - src/knowledge_hub/ingest/upload.py
      - src/knowledge_hub/app.py
      - src/knowledge_hub/auth/keys.py
      - src/knowledge_hub/tools/sync.py
      - src/knowledge_hub/revisions/store.py
      - src/knowledge_hub/jobs/daily.py
      - tests/integration/test_upload.py
      - tests/integration/test_sync_document.py
      - tests/integration/test_daily.py
      - tests/unit/test_hub_keys.py
      - tests/unit/test_tool_schemas.py
      - src/knowledge_hub/mcp/errors.py
    brief: |
      Read first: docs/plans/111/plan.md (3.6), docs/architecture/design.md ("Caller middleware and call binding", "Sign-in, OAuth and keys").
      1. src/knowledge_hub/ingest/upload.py: an endpoint class for POST /ingest/upload implementing plan 3.6 in that order of checks, using auth.keys.verify_key, policy.store.load_policy, processing.formats.sniff, revisions.store blob helpers and db.caller_tx.caller_tx for the INSERT. Responses are JSON with the exact texts of 3.6; 401 has an empty body. Write the policy_denied audit event as tools/sync.py _deny does.
      2. src/knowledge_hub/app.py: always add Route("/ingest/upload", ..., methods=["POST"]); do not add it to the public paths of auth/hostguard.py. The endpoint does its own Host check first (plan 3.6 "Route") and answers 503 "document processing is not configured" when settings.processing_enabled is false (plan 3.6 "Converter").
      3. src/knowledge_hub/auth/keys.py: add "upload" to KEY_TOOLS (sorted position). In tests/unit/test_hub_keys.py, test_key_tools_match_registered_tools asserts KEY_TOOLS equals the MCP tool names; change it to assert set(KEY_TOOLS) - {"upload"} == names and that "upload" is in KEY_TOOLS. In tests/unit/test_tool_schemas.py, test_source_sync_tools_are_flat_and_keep_their_arguments lists sync_document's arguments; add upload there.
      3a. src/knowledge_hub/tools/sync.py _map_submit_error: map P0K11 whose message is "unknown upload" to the tool error "unknown upload" before the general P0K10/P0K11 branch (tools/sync.py:196); add the text constant where the other error texts live (src/knowledge_hub/mcp/errors.py if they are there).
      4. src/knowledge_hub/tools/sync.py: sync_document gains `upload: str = ""` as its last parameter, with the rules of plan 3.6 "sync_document"; the answer adds "processing" (false for native). src/knowledge_hub/revisions/store.py submit(): when rev_fields has "upload", skip put_new and the blob delete paths, and pass blob_key "" and the upload's sha256 and size.
      5. src/knowledge_hub/jobs/daily.py: purge uploads per plan 3.6 "Purge"; print the counts like the other purges.
      6. Tests in tests/integration/test_upload.py, each named for its scenario: test_upload_of_a_pdf_under_a_policy_that_lists_it, test_upload_of_another_key_is_refused, test_upload_with_a_type_the_policy_does_not_list_is_refused, test_declared_type_that_does_not_match_the_bytes_is_refused, test_upload_without_a_converter_is_refused (processing off: 503 with "document processing is not configured"), plus test_upload_needs_content_length, test_upload_too_large, test_upload_refuses_ole_file, test_upload_not_on_public_host (404 on the public hostname), test_upload_needs_allowed_host (404 for a Host outside KH_ALLOWED_HOSTS, also with KH_PUBLIC_URL unset), test_open_upload_cap_per_key, test_sync_with_unknown_upload_answers_unknown_upload. Extend tests/integration/test_sync_document.py with test_sync_with_upload_and_body_is_refused and test_processed_type_without_upload_is_refused; tests/integration/test_daily.py with test_daily_purges_expired_uploads.
      7. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
      Stop condition: if CallerMiddleware or the bearer middleware intercepts /ingest/upload (they wrap /mcp only per design.md), stop with status=blocked.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_upload.py -q passes"
      - "Scenario Upload of a PDF under a policy that lists it: .venv/bin/python -m pytest tests/integration/test_upload.py::test_upload_of_a_pdf_under_a_policy_that_lists_it -q passes"
      - "Scenario Upload of another key is refused: .venv/bin/python -m pytest tests/integration/test_upload.py::test_upload_of_another_key_is_refused -q passes"
      - "Scenario Upload with a type the policy does not list is refused: .venv/bin/python -m pytest tests/integration/test_upload.py::test_upload_with_a_type_the_policy_does_not_list_is_refused -q passes"
      - "Scenario Declared type that does not match the bytes is refused: .venv/bin/python -m pytest tests/integration/test_upload.py::test_declared_type_that_does_not_match_the_bytes_is_refused -q passes"
      - "Scenario Upload without a converter is refused: .venv/bin/python -m pytest tests/integration/test_upload.py::test_upload_without_a_converter_is_refused -q passes"
      - ".venv/bin/python -m pytest tests/unit/test_hub_keys.py tests/unit/test_tool_schemas.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_sync_document.py tests/integration/test_daily.py -q passes"
      - "grep -n \"ingest\" src/knowledge_hub/auth/hostguard.py prints nothing"
      - ".venv/bin/python -m pytest -q passes"
  - id: p8-review-page
    title: Review page shows extracted text and approves with a rendition
    depends_on: [p6-process-job]
    complexity: M
    touches:
      - src/knowledge_hub/review/app.py
      - src/knowledge_hub/review/render.py
      - src/knowledge_hub/review/actions.py
      - tests/integration/test_review_page.py
      - tests/integration/test_review_actions.py
      - tests/unit/test_review_render.py
    brief: |
      Read first: docs/plans/111/plan.md (3.4 "kh.publish_revision", "kh.revision_view"), docs/architecture/design.md ("The review page").
      1. src/knowledge_hub/review/app.py: for a processed revision (revision_view content_type not in NATIVE_TYPES) read the rendition's Markdown with processing.artifacts.read_artifact instead of decoding the blob, and pass the rendition id, state, quality reasons and content type to the renderer. A revision whose rendition is queued or running shows "The extraction is still running." and no approve form; a failed one shows "The extraction failed: <reasons>." and offers only reject and request changes.
      2. src/knowledge_hub/review/render.py: show the original's content type, the rendition id, the quality state and reasons above the diff; diff the extracted Markdown against the published rendition's Markdown (or against nothing); for a degraded rendition add the decision value accept_degraded with the label "Accept degraded extraction". All text through the existing escaping helper.
      3. src/knowledge_hub/review/actions.py: the form gains the hidden field rendition; the CSRF token binds csrf|<iat>|<email>|<rev>|<digest>|<rendition>; approve and accept_degraded call SELECT kh.publish_revision(%s::uuid, %s, %s, %s::uuid, %s) with accept_degraded true only for that decision; native revisions keep the three-argument call. Map SQLSTATE P0K15 to the message "The extraction is not usable." next to the existing mappings (review/actions.py:206-210).
      4. Tests: tests/integration/test_review_page.py: test_processed_revision_shows_extracted_text, test_running_extraction_has_no_approve_form, test_csrf_binds_rendition (a token for another rendition answers 403); tests/integration/test_review_actions.py: test_accept_degraded_publishes_with_rendition (records accepted_by), test_approve_processed_revision_passes_rendition, test_unusable_extraction_message; tests/unit/test_review_render.py: test_extracted_markdown_is_escaped. Keep every existing review test green.
      5. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_review_page.py tests/integration/test_review_actions.py tests/unit/test_review_render.py -q passes"
      - ".venv/bin/python -m pytest -q passes"
  - id: p9-read-citations
    title: Citation fields in search and get_doc
    depends_on: [p7-upload-ingress, p8-review-page]
    complexity: M
    touches:
      - src/knowledge_hub/search/sql.py
      - src/knowledge_hub/tools/search.py
      - src/knowledge_hub/tools/docs.py
      - tests/integration/test_tool_get_doc.py
      - tests/integration/test_search_citations.py
      - tests/integration/test_search_leaks.py
      - tests/unit/test_search_sql.py
    brief: |
      Read first: docs/plans/111/plan.md (3.10), docs/architecture/design.md ("Search").
      1. src/knowledge_hub/search/sql.py: select c.heading_path, c.page_from, c.page_to, c.rendition_id and, through a LEFT JOIN on kh.renditions r ON r.id = c.rendition_id, r.state. Do not compute content_type in the search statement. Instead tools/search.py reads it after the statement, for the page of hits, with one query `SELECT d.id, kh.published_revision(d.id) ->> 'content_type' FROM kh.documents d WHERE d.id = ANY(%s)` inside the same caller transaction; records get null.
      2. src/knowledge_hub/tools/search.py: add the hit fields of plan 3.10 (content_type, rendition, extraction, page_from, page_to, heading_path), null where not applicable.
      3. src/knowledge_hub/tools/docs.py: get_doc for a document whose published revision is processed returns body from the active rendition's Markdown (processing.artifacts.read_artifact), cut at 1048576 bytes on a character boundary with "truncated": true per plan 3.10, and the fields of plan 3.10; native documents add content_type only.
      4. Tests: tests/integration/test_search_citations.py: test_hit_of_a_processed_document_carries_its_page (scenario "Hit of a processed document carries its page"), test_native_hit_has_null_page; tests/integration/test_tool_get_doc.py: test_get_doc_of_a_processed_document_returns_extracted_text (scenario "get_doc of a processed document returns extracted text"), test_get_doc_never_returns_original_bytes, test_get_doc_cuts_long_extracted_text; tests/integration/test_search_leaks.py: test_citation_fields_of_unreadable_document_never_returned.
      5. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_search_citations.py tests/integration/test_tool_get_doc.py tests/integration/test_search_leaks.py -q passes"
      - "Scenario Hit of a processed document carries its page: .venv/bin/python -m pytest tests/integration/test_search_citations.py::test_hit_of_a_processed_document_carries_its_page -q passes"
      - "Scenario get_doc of a processed document returns extracted text: .venv/bin/python -m pytest tests/integration/test_tool_get_doc.py::test_get_doc_of_a_processed_document_returns_extracted_text -q passes"
      - ".venv/bin/python -m pytest -q passes"
  - id: p10a-converter-service
    title: The kh-convert service code and its unit tests
    depends_on: [p5b-converter-client]
    complexity: M
    worker_level: strong
    worker_level_reason: The converter parses untrusted files; its child-process isolation, memory watcher, timeout kill and token check are security-sensitive concurrency code that cannot be made mechanical.
    touches:
      - src/kh_convert/__init__.py
      - src/kh_convert/settings.py
      - src/kh_convert/server.py
      - src/kh_convert/worker.py
      - src/kh_convert/chunks.py
      - pyproject.toml
      - tests/unit/test_kh_convert_server.py
      - tests/unit/test_kh_convert_chunks.py
    brief: |
      Read first: docs/plans/111/plan.md (3.7 contract, 3.8, 3.18 converter settings), tests/fixtures/convert/response-v1.json, pyproject.toml.
      1. src/kh_convert/settings.py: the KHC_* settings of plan 3.18 read from the environment, the token read from KHC_TOKEN_FILE at start (at least 32 bytes, else exit with a message).
      2. src/kh_convert/server.py: a Starlette app with GET /v1/info and POST /v1/convert per plan 3.7; bearer check with hmac.compare_digest (401 with an empty body otherwise); body over KHC_MAX_BYTES answers 413; one conversion at a time (asyncio.Semaphore(1), 429 when busy); each conversion in a fresh multiprocessing child (spawn context) that returns the response JSON through a pipe; the parent polls the child's VmRSS from /proc/<pid>/status every second, kills it above KHC_MEMORY_BYTES (status failure, category other, message "memory limit"), and kills it at timeout + 30 s (status failure, category timeout). `if __name__ == "__main__"` runs uvicorn on KHC_PORT with one worker. /v1/info reads models.sha256 under KHC_ARTIFACTS_PATH's parent for models_digest.
      3. src/kh_convert/worker.py: the child function. It builds DocumentConverter with the options of plan 3.8 and returns the contract v1 dict (status, errors with categories, pages, stats, markdown, document_gz_b64, chunks). src/kh_convert/chunks.py: HybridChunker from the baked tokenizer path and the mapping of chunk.meta to the contract chunk (headings, page_from and page_to from doc_items provenance, table self_ref, at most 20 boxes).
      4. kh_convert never imports knowledge_hub. Docling, docling_core and transformers are imported only inside functions of worker.py and chunks.py, so the unit tests run without them installed.
      5. pyproject.toml: [tool.setuptools.packages.find] gains include = ["knowledge_hub*"] so the hub wheel never ships kh_convert; [tool.pytest.ini_options] pythonpath becomes [".", "src"] so tests import kh_convert. Keep tests/unit/test_release_files.py green.
      6. Tests: tests/unit/test_kh_convert_server.py with the child function replaced by test doubles (no docling): token required; wrong token 401; body over cap 413; busy 429; child that sleeps past the timeout is killed and answers status failure with category timeout; child that allocates past a small KHC_MEMORY_BYTES is killed with "memory limit"; a successful answer parses with knowledge_hub.processing.contract.ConvertResponse. tests/unit/test_kh_convert_chunks.py: mapping of a stub chunk with provenance to the contract fields, the box cap of 20.
      7. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q -m unit. The pull request names pyproject.toml under Security.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_kh_convert_server.py tests/unit/test_kh_convert_chunks.py -q passes"
      - "grep -rn \"import knowledge_hub\\|from knowledge_hub\" src/kh_convert prints nothing"
      - ".venv/bin/python -m pytest -q -m unit passes"
  - id: p10b-converter-image
    title: The kh-convert image, pinned requirements and the CI self-test
    depends_on: [p10a-converter-service]
    complexity: M
    touches:
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest.pdf
      - scripts/make_selftest_pdf.py
      - convert/requirements.txt
      - Dockerfile.convert
      - .dockerignore
      - .github/workflows/ci.yml
      - tests/unit/test_selftest_pdf.py
    brief: |
      Read first: docs/plans/111/plan.md (3.8), Dockerfile, .github/workflows/ci.yml.
      1. scripts/make_selftest_pdf.py writes a two-page PDF with a text layer (one table, the Hungarian line "Az őrző és a tűzoltó" in a font that covers it), standard library only; commit its output as src/kh_convert/selftest.pdf. tests/unit/test_selftest_pdf.py checks the committed file equals a fresh run of the script.
      2. src/kh_convert/selftest.py converts selftest.pdf through the same child function the server uses, asserts status success and that "őrző" is in the markdown, and prints "selftest: ok", the /v1/info JSON and the peak resident memory.
      3. convert/requirements.txt: the pins of plan 3.8 as pip-compile --generate-hashes output for Python 3.13 on linux/arm64 and linux/amd64 (the torch CPU index as an extra index URL line).
      4. Dockerfile.convert per plan 3.8: python:3.13-slim, apt tesseract-ocr tesseract-ocr-eng tesseract-ocr-hun, pip install --require-hashes -r convert/requirements.txt, model and tokenizer download at build into /opt/kh-convert/models, models.sha256, ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 DOCLING_ARTIFACTS_PATH=/opt/kh-convert/models, uid 10001, COPY src/kh_convert, ENTRYPOINT ["python", "-m", "kh_convert.server"]. Check .dockerignore does not exclude what it copies.
      5. .github/workflows/ci.yml: add a job convert-image next to image (same runner label) that builds Dockerfile.convert and runs `docker run --rm --network none --entrypoint python <image> -m kh_convert.selftest`. Do not rename existing jobs (release.yml requires their names). The pull request names .github/workflows/ci.yml, Dockerfile.convert and convert/requirements.txt under Security.
      6. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q -m unit.
      Stop condition: if pip-compile or the torch CPU index cannot be reached from the session, write convert/requirements.txt with exact version pins without hashes, use pip install without --require-hashes, say so in the report and add a deviation; never leave a version unpinned.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_selftest_pdf.py -q passes"
      - "grep -n \"convert-image\" .github/workflows/ci.yml matches"
      - "grep -n \"tesseract-ocr-hun\" Dockerfile.convert matches"
      - ".venv/bin/python -m pytest -q -m unit passes"
  - id: p11a-admin-commands
    title: kh reprocess, kh renditions and the derived-artifact purge
    depends_on: [p9-read-citations]
    complexity: M
    touches:
      - src/knowledge_hub/admin/reprocess_cmd.py
      - src/knowledge_hub/admin/renditions_cmd.py
      - src/knowledge_hub/admin/cli.py
      - src/knowledge_hub/cli.py
      - src/knowledge_hub/jobs/daily.py
      - src/knowledge_hub/blobs/s3.py
      - tests/support/blobs.py
      - tests/integration/test_reprocess.py
      - tests/integration/test_daily.py
      - tests/unit/test_admin_cli.py
    brief: |
      Read first: docs/plans/111/plan.md (3.15), src/knowledge_hub/admin/reindex_cmd.py (the pattern to copy), src/knowledge_hub/admin/cli.py (COMMAND_MODULES), src/knowledge_hub/cli.py (the dispatch tuple near line 136).
      1. src/knowledge_hub/admin/reprocess_cmd.py and renditions_cmd.py per plan 3.15 (with --dry-run, --limit, --cancel-queued and --retry-failed), registered in admin/cli.py COMMAND_MODULES and in the dispatch tuple of src/knowledge_hub/cli.py like reindex.
      2. src/knowledge_hub/blobs/s3.py: add `async def list_keys(self, prefix: str) -> list[str]` to the BlobStore protocol and S3BlobStore (ListObjectsV2 with pagination); tests/support/blobs.py MemoryBlobStore gains the same.
      3. src/knowledge_hub/jobs/daily.py: before calling kh.documents_purge, nothing changes; after it, for each purged document id delete every key under derived/<document>/ with list_keys and delete; print the count like the other purges.
      4. Tests: tests/integration/test_reprocess.py: test_reprocess_with_a_new_configuration_activates_a_passed_rendition (scenario "Reprocess with a new configuration activates a passed rendition", end to end with the fake converter and a changed KH_PROCESSING_MAX_TOKENS), test_reprocess_with_an_unchanged_configuration_queues_nothing (scenario "Reprocess with an unchanged configuration queues nothing": prints "queued 0"), test_reprocess_retry_failed_requeues, test_reprocess_cancel_queued, test_renditions_list_prints_no_content; tests/integration/test_daily.py: test_daily_deletes_derived_artifacts_of_purged_documents; tests/unit/test_admin_cli.py: the parser accepts the new commands.
      5. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_reprocess.py tests/integration/test_daily.py tests/unit/test_admin_cli.py -q passes"
      - "Scenario Reprocess with a new configuration activates a passed rendition: .venv/bin/python -m pytest tests/integration/test_reprocess.py::test_reprocess_with_a_new_configuration_activates_a_passed_rendition -q passes"
      - "Scenario Reprocess with an unchanged configuration queues nothing: .venv/bin/python -m pytest tests/integration/test_reprocess.py::test_reprocess_with_an_unchanged_configuration_queues_nothing -q passes"
      - ".venv/bin/python -m pytest -q passes"
  - id: p11b-processing-metrics
    title: Rendition, conversion and upload metrics
    depends_on: [p9-read-citations]
    complexity: S
    touches:
      - src/knowledge_hub/metrics.py
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/ingest/upload.py
      - tests/integration/test_metrics.py
    brief: |
      Read first: docs/plans/111/plan.md (3.15 "Metrics"), src/knowledge_hub/metrics.py (the global METRICS near line 137 and how counters are declared and exported).
      1. src/knowledge_hub/metrics.py: declare kh_renditions_total{state}, kh_conversion_seconds (sum and count) and kh_uploads_total{result} the way the existing metrics are declared.
      2. Increment kh_renditions_total and kh_conversion_seconds in indexer/process_revision.py where the final state is written; kh_uploads_total in ingest/upload.py for every answer (result: ok, refused, too_large, unsupported, busy, unavailable).
      3. tests/integration/test_metrics.py: test_rendition_metrics_exported and test_upload_metrics_exported read the metrics endpoint after one conversion with the fake converter and one refused upload.
      4. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_metrics.py -q passes"
      - ".venv/bin/python -m pytest -q passes"
  - id: p12-benchmark-tools
    title: kh bench-processing and kh eval-search
    depends_on: [p11a-admin-commands, p11b-processing-metrics]
    complexity: M
    touches:
      - src/knowledge_hub/admin/bench_cmd.py
      - src/knowledge_hub/admin/eval_cmd.py
      - src/knowledge_hub/cli.py
      - tests/integration/test_bench_cmd.py
      - tests/integration/test_eval_cmd.py
    brief: |
      Read first: docs/plans/111/plan.md (3.12).
      1. src/knowledge_hub/admin/bench_cmd.py: kh bench-processing DIR --out FILE per plan 3.12, using processing.client.ConverterClient and processing.quality.assess, indexer.chunker.chunk_markdown for .md/.txt; file names replaced by the first 12 hex characters of their sha256; the summary line is JSON with p50 and p95 seconds per page by type, counts by state and max peak_rss_bytes.
      2. src/knowledge_hub/admin/eval_cmd.py: kh eval-search QUERIES.yaml --group G --out FILE per plan 3.12, using the existing search SQL builder and caller_tx with a development caller holding group G (principal type claude_client, sub "u:eval@localhost"), usage logging off for these calls; recall@5, recall@10 and MRR overall and by lang.
      3. Register both in src/knowledge_hub/cli.py.
      4. Tests: tests/integration/test_bench_cmd.py with the fake converter on a temp dir holding a PDF fixture and a Markdown file (summary has both types; no file name in the output); tests/integration/test_eval_cmd.py on two documents and three queries with known recall.
      5. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_bench_cmd.py tests/integration/test_eval_cmd.py -q passes"
      - ".venv/bin/python -m pytest -q passes"
  - id: p13-docs
    title: Document processing guide and reference docs
    depends_on: [p10b-converter-image, p12-benchmark-tools]
    complexity: M
    touches:
      - docs/guides/document-processing.md
      - docs/architecture/design.md
      - docs/guides/deployment.md
      - docs/guides/governance.md
      - docs/guides/feeds.md
      - docs/guides/runbook.md
      - docs/reference/configuration.md
      - deploy/compose.example.yaml
      - deploy/kh.example.yaml
      - README.md
      - tests/unit/test_deploy_files.py
    brief: |
      Read first: docs/README.md, docs/plans/111/plan.md (3.2, 3.5, 3.8, 3.11-3.15, 3.18, 3.19), docs/guides/deployment.md.
      1. New docs/guides/document-processing.md (under 400 lines, starts with "# Document processing" and a summary of at most 3 lines): the format matrix of 3.2, the pipeline and states of 3.4, the quality rules of 3.5, citations of 3.10, reprocessing and upgrades of 3.15 (upgrade order: build a new converter image, deploy it, run kh reprocess --all --dry-run, then kh reprocess --all --limit 200 in batches), the benchmark method and thresholds of 3.12, and the limits of 3.9 (diagrams, charts, screenshots need human verification). Report `docs-changed: added docs/guides/document-processing.md`.
      2. docs/architecture/design.md: a section "Document processing" (renditions, the gate, activation, the converter isolation) and the rows of plan 3.19 in "Rejected alternatives"; the residuals of 3.13 under "Accepted residuals"; the roles table gains kh.renditions and kh.uploads.
      3. docs/guides/deployment.md: the kh-convert container, its secret kh_convert_token, network convert, limits, the build and the model download; docs/guides/runbook.md: kh reprocess, kh renditions, rendition_held and rendition_failed handling, upgrade of the converter; docs/guides/governance.md: processed content types in policies, the review of extracted text and accept degraded; docs/guides/feeds.md: the upload call from n8n (headers, then sync_document(upload=...)); docs/reference/configuration.md: every setting of 3.18 and the KHC_* settings; README.md: the tools table row for sync_document mentions upload, and the commands table gains kh reprocess, kh renditions, kh bench-processing, kh eval-search.
      4. deploy/compose.example.yaml: the kh-convert service per plan 3.8, the convert network, the secret, and KH_CONVERTER_URL and KH_CONVERTER_TOKEN_FILE on knowledge-hub (commented out like the review settings); deploy/kh.example.yaml: one commented policy example listing application/pdf. Keep tests/unit/test_deploy_files.py green and add a check that kh-convert has no db network.
      5. Do not edit docs/README.md, CLAUDE.md, CHANGELOG.md, docs/architecture.md, openspec/ or sysml/ (the retirement phase does).
      6. Run .venv/bin/python -m ruff check . and .venv/bin/python -m pytest -q -m unit.
    acceptance:
      - "test -f docs/guides/document-processing.md"
      - ".venv/bin/python -m pytest tests/unit/test_deploy_files.py tests/unit/test_docs_links.py -q passes"
      - ".venv/bin/python -m pytest -q -m unit passes"
  - id: p14-retire
    title: Archive the spec and architecture changes, index rows and changelog
    depends_on: [p13-docs]
    complexity: S
    touches:
      - openspec/**
      - sysml/**
      - docs/architecture.md
      - docs/architecture.svg
      - docs/README.md
      - CHANGELOG.md
    brief: |
      Read first: docs/README.md, docs/plans/111/plan.md (3.16, 3.17), docs/plans/111/deviations.md.
      1. Reconcile openspec/changes/docling-processing/ with docs/plans/111/deviations.md so the deltas describe what was built; also rewrite nothing else.
      2. `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs` must exit 0; otherwise stop with status=blocked (main changed the specs, so the MODIFIED block may be stale).
      3. `tld ops spec archive --profile .tld/toolkit.yaml docling-processing`.
      4. `tld ops spec validate --profile .tld/toolkit.yaml` must exit 0.
      5. `grep -rn "TBD" openspec/specs` must print nothing.
      6. Commit the moved change and the updated specs.
      7. Reconcile sysml/changes/docling-processing/ with the deviations file, then `tld ops sysml archive --profile .tld/toolkit.yaml docling-processing`; a `changed since` finding means another plan changed a file this change replaces: stop with status=blocked and name the file.
      8. `tld ops sysml check --profile .tld/toolkit.yaml` and `tld ops sysml render --check --profile .tld/toolkit.yaml` must exit 0; commit the moved change, the model and the drawn docs (run `tld ops sysml render --profile .tld/toolkit.yaml` to draw them; never edit docs/architecture.md or docs/architecture.svg by hand).
      9. docs/README.md: under "Guides" add the row `- [Document processing](guides/document-processing.md) - formats, the processing pipeline and states, quality, citations, reprocessing and the benchmark; read when you feed originals, review extracted text or upgrade the converter.`; run `tld ops docs-index check --profile .tld/toolkit.yaml` until it exits 0.
      10. CHANGELOG.md under "## [Unreleased]": one Added entry "Document processing for uploaded originals (PDF, DOCX, PPTX, XLSX, HTML, images) with a separate Docling converter, renditions with a quality check, citations with page and section, `kh reprocess`, `kh renditions`, `kh bench-processing` and `kh eval-search` (#111)." and one Changed entry "`kh.revision_digest` covers the content type; the job worker has leases and a separate lane for document processing (#111)."; no version heading.
    acceptance:
      - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and openspec/changes/docling-processing does not exist"
      - "`tld ops sysml check --profile .tld/toolkit.yaml` and `tld ops sysml render --check --profile .tld/toolkit.yaml` exit 0 and sysml/changes/docling-processing does not exist"
      - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
      - "grep -n \"document-processing.md\" docs/README.md matches"
```
