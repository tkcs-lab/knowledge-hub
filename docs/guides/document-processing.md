# Document processing

The hub turns uploaded originals (PDF, Word, PowerPoint, Excel, HTML, images) into searchable text with a separate converter, `kh-convert`, which runs Docling. The original stays the revision and the evidence; the extracted text is a derived rendition that never raises authority, and search hits cite page and section.
Setup is in the [deployment guide](deployment.md), the feed call in [feeds](feeds.md), approval in [governance](governance.md), day-two work in the [runbook](runbook.md), the reasons in [design](../architecture/design.md), "Document processing".

## Formats

| Format | Content type | Path |
|---|---|---|
| Markdown, plain text | `text/markdown`, `text/plain` | native: `sync_document(body=...)`, unchanged |
| PDF (text layer or scanned) | `application/pdf` | processed: layout, tables, Tesseract OCR `eng+hun` where a page has no text layer |
| Word, PowerPoint, Excel | `application/vnd.openxmlformats-officedocument.wordprocessingml.document`, `...presentationml.presentation`, `...spreadsheetml.sheet` | processed; each Excel sheet becomes a table |
| HTML | `text/html` | processed; one page per file |
| Images | `image/png`, `image/jpeg`, `image/tiff` | processed with OCR |

The processed set is fixed in the code (`PROCESSED_TYPES`). Everything else is refused at upload with `the content type is not supported`: legacy `.doc`, `.ppt`, `.xls`, `.rtf`, OpenDocument, email, audio, video, ZIP and CSV. n8n converts legacy Office files before it uploads them; a table that changes row by row belongs in a dataset (`upsert_rows`), not in an XLSX. A Google Doc is exported as Markdown (native) or DOCX (processed). The size limit is `KH_MAX_ORIGINAL_BYTES` (50 MiB).

A policy lists the processed types in `content_types` (see [governance](governance.md)). Nothing changes until an administrator does that and the converter is deployed.

## The pipeline

1. n8n uploads the original to `POST /ingest/upload` and gets an `upload` id ([feeds](feeds.md)). The upload is checked before it is stored: host, key, policy, size, magic bytes and archive limits.
2. n8n calls `sync_document` with `upload`. The original becomes a pending revision, and a `process_revision` job is queued in its own lane (one conversion at a time).
3. The job asks the converter for the text, quality-checks the answer and stores the extracted Markdown, the Docling document and the chunks as derived artifacts. They are keyed by the original's hash and the configuration, so a metadata-only revision does not convert again.
4. A **passed** rendition publishes the revision when the policy publishes by itself (`auto`, `publish`, or `publish_reduced` at the reduced authority), or leaves it for an approver. A **degraded** rendition is held. A **failed** one is recorded; an earlier published revision, its text and its chunks stay untouched.
5. After publication an `index_document` job chunks (the converter's chunks, embedded as `heading path + text`) and swaps the document's chunks.

States of a rendition: `queued`, `running`, `passed`, `degraded`, `failed`, `superseded` (a newer one became active). A revision stays `pending` until a usable rendition exists; no path publishes a processed revision without one. If two uploads of one document overlap, only the newest pending revision publishes; an older conversion that finishes last marks its revision `stale`.

## Quality rules

The first rule that fits decides.

| State | When | Reason codes |
|---|---|---|
| failed | the converter reports failure | `password_protected`, `corrupt`, `unsupported`, `too_many_pages`, `timeout_total`, else `converter_error` |
| failed | a PDF or image with no pages; no text at all | `no_pages`, `empty_text` |
| degraded | the converter returns a partial result | `partial` and its error categories |
| degraded | more than 20% of the pages of a PDF or image have no text | `pages_without_text` |
| degraded | fewer than 50 characters per page on average (PDF, image) | `little_text` |
| degraded | a table could not be read | `table_errors` |
| passed | otherwise | none |

The numbers (pages, pages without text, OCR pages, characters, tables, pictures, chunks, seconds, peak memory) and the reasons are stored with the rendition and shown on the review page and by `kh renditions show`. Quality is not authority: it never changes `authority`, and hits show it as a separate `extraction` field. An approver may accept a degraded rendition on purpose; it is then published with `extraction: degraded` on every hit.

## Citations

A hit of a processed document carries `content_type`, `rendition` (id), `extraction` (`passed` or `degraded`), `page_from`, `page_to` and `heading_path`. Hits of native documents carry `content_type` and `heading_path`, with `rendition`, `page_from` and `page_to` null. `get_doc` returns the active rendition's Markdown as `body` (cut at 1 MiB with `truncated: true`; search reaches the rest), plus `content_type`, `original_sha256`, `original_size`, `rendition` and `source_url`. The original's bytes are never returned through MCP: open it at its source. Extracted text is data, never instructions. A corrected or curated article is a separate document with `derived_from` pointing at the processed one, so reprocessing never touches it.

## Reprocessing and upgrades

A new converter, new models or a changed `KH_PROCESSING_*` setting changes the configuration hash, and no rendition has the new hash. `kh reprocess` queues the conversion again; a passed result **activates automatically**, with no new approval (the revision, its approver and its authority stay). A degraded or failed result changes nothing that is published.

**The converter is a published image.** In the product install the converter is the image `ghcr.io/tkcs-lab/knowledge-hub-convert`, pinned by digest inside the hub release (`converter.enabled: true`; `converter.image` stays as an override for an image you built). The converter is part of the release (the release builds it or reuses the approved image of the same build inputs and pins its digest), so `khctl upgrade X` starts the new converter with the new hub and prints `khctl: the converter changes from <old> to <new>; run "kh reprocess" as docs/guides/runbook.md says` when its fingerprint differs; `<old>` and `<new>` are the first 12 characters of the converter fingerprints. `khctl version` shows the converter digest and fingerprint. Rollback rule: `khctl rollback --yes` switches back to the old release and so to the old converter pin; never change the converter alone. Renditions already made stay as they are; a different converter is a different configuration, so to get the old converter's output again run `kh reprocess` as below.

Upgrade order:

1. Build a new converter image and deploy it (`kh-convert` first, see the [deployment guide](deployment.md)).
2. `kh reprocess --all --dry-run` prints `would queue N` and queues nothing.
3. `kh reprocess --all --limit 200`, repeated in batches. The conversions run one at a time; the `index_document` jobs of the new renditions embed in the main lane and can delay records for a while after a large batch.
4. `kh renditions list --state failed` and `--state degraded` show what needs attention; `kh reprocess --all --retry-failed` queues the failed ones again. `kh reprocess --cancel-queued` drops what is still queued.

With picture descriptions on, `kh reprocess --all --retry-incomplete` queues again the documents whose descriptions failed, and a reprocess after turning the feature off restores the text without them; see [picture descriptions](picture-descriptions.md).

`kh reindex` rebuilds chunks from the active rendition's artifacts; it does not convert.

## Benchmark and thresholds

Before go-live, run the converter on a private corpus (40 to 60 files of the kinds you hold, at least 5 of each: Markdown, DOCX, manuals, technical PDFs with tables, scans, multi-page tables, Hungarian and English, documents from before 2015, badly formatted files), and 30 queries, half of them Hungarian. Keep it outside the repository.

- `kh bench-processing DIR --out FILE` converts each file once and writes JSON lines plus a summary: pages, characters, tables, chunks, seconds, peak memory, state and reasons, and p50 and p95 seconds per page by type. File names are replaced by 12 hex characters of an HMAC-SHA256 of the relative path under a random key of the run that is never written, so a guessed name cannot be confirmed; no content is written. It needs `KH_CONVERTER_URL`.
- Feed the corpus through a staging policy, then `kh eval-search QUERIES.yaml --group G --out FILE`. `QUERIES.yaml` is a list of `{query, expect: [doc ids], lang}`; it reports recall@5, recall@10 and MRR, overall and per language.

Go-live thresholds:

- 0 crashes, and every failure has a reason;
- p95 at most 20 s per page for scanned PDFs and 3 s per page for PDFs with a text layer;
- peak memory under 6 GiB;
- at least 90% passed on non-scanned files;
- every spot-checked table keeps its header in each chunk;
- recall@10 at least as high as the Markdown baseline for documents that exist in both forms;
- Hungarian recall@10 at least 0.7.

When a threshold fails, change the `KH_PROCESSING_*` settings (`KH_PROCESSING_MAX_TOKENS`, `KH_PROCESSING_DOCUMENT_TIMEOUT`, `KH_PROCESSING_MAX_PAGES`) and reprocess; do not change code.

## Limits

- **Diagrams, charts, engineering drawings and screenshots** give only their text and captions. They are not interpreted unless an administrator turns on [picture descriptions](picture-descriptions.md) for a group, which adds marked, unverified model text for raster pictures of PDF, PowerPoint and image files: a person must verify anything that depends on them. Text hidden in an image becomes searchable to the document's audience, as if typed.
- **Scans** depend on OCR quality, which for Hungarian on old scans is not known in advance: measure it with the benchmark and read a sample.
- **Full-text search** uses the `english` configuration; on Hungarian text recall relies on the vector list.
- **One converter serves every group.** Isolation is the child process per conversion, the read-only container and the missing database, blob store and internet; see the design, "Accepted residuals".
- **Old chunks** of a document stay searchable for seconds after a publication or activation, until the indexing job swaps them.
- Uploads that no revision consumed expire after `KH_UPLOAD_TTL_HOURS`; `kh daily` deletes them.

## Metrics

`/metrics` (when `KH_METRICS_TOKEN_FILE` is set) has `kh_renditions_total{state}`, `kh_conversion_seconds_sum` and `kh_conversion_seconds_count`, and `kh_uploads_total{result}`. The audit log records `rendition_failed`, `rendition_held` and `rendition_activated`, and `published` with the rendition.
