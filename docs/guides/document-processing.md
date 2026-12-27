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
| failed | most of the text, or of one page, table or block of it, is unreadable (limits below) | `unreadable_text` |
| degraded | the converter returns a partial result | `partial` and its error categories |
| degraded | more than 20% of the pages of a PDF or image have no text | `pages_without_text` |
| degraded | fewer than 50 characters per page on average (PDF, image) | `little_text` |
| degraded | a table could not be read | `table_errors` |
| degraded | a little of the text is unreadable (limits below) | `some_unreadable_text` |
| degraded | a page read by OCR has far less text than the layer it replaced | `recovery_incomplete` |
| passed | otherwise | none |

The hub checks the normalized Markdown and every chunk for unreadable characters: U+FFFD and private-use characters. A lone sign between spaces at the start of a line (a bullet or an icon) is ignored. The share is the unreadable characters divided by the non-whitespace characters, and the worst scope decides. A small scope never fails a whole document: one formula in a symbol font is only held, and an approver can accept it.

| Scope | Failed (`unreadable_text`) | Held (`some_unreadable_text`) |
|---|---|---|
| Document: the Markdown; the native chunk texts together | at least 20 and 5% | at least 50; or at least 5 and 1%; or at least 10 inside words |
| Page: the native chunks that lie on one page only | at least 20 and 10% | at least 5 and 1%; or at least 10 inside words |
| Table: the text of a table chunk | at least 10 and 10% | at least 3 |
| Block: a Markdown block, a chunk's text, its embedded text | at least 50 and 20% | at least 5 and 1% |
| Heading: the headings of a chunk | never | at least 3 |

Isolated replacement characters (up to a handful in a long text) pass. A picture description (AI text) is measured as a block only and can only hold. The check has a version (`gate`, now 1) stored with the figures. An answer whose text is not valid UTF-8 is refused with `invalid_encoding`.

A rendition that is not failed also carries the mark `text_recovered` when pages were read by OCR and the outcome is `recovered` (no incomplete page and a check verdict of `ok`), and the mark `text_repaired` when the converter restored symbols or hyphens (see Repaired characters); neither changes the state (below). The figures of the check also say where the damage is: `by_text` (the counts of the Markdown, of the chunks and of the indexed text apart), `limits_reached` (by scope), `unreadable_page_count` and `unreadable_pages`, next to `text_repair` and `converter_document_chars`. The numbers (pages, pages without text, OCR pages, characters, tables, pictures, chunks, seconds, peak memory) and the reasons are stored with the rendition and shown on the review page and by `kh renditions show`. Quality is not authority: it never changes `authority`, and hits show it as a separate `extraction` field. An approver may accept a degraded rendition on purpose; it is then published with `extraction: degraded` on every hit.

## Unreadable text and OCR recovery

Some PDFs hold text that cannot be read: a font whose character map is damaged returns replacement characters or private-use signs instead of letters. Typical causes are exports from a program that writes a broken font map. **Form fields:** a filled field on a replaced page may be missing from the second renderer's picture, and the character count catches a large loss only, so compare filled forms with the original. **Invisible broken scans:** a scan with an invisible, broken text layer is not flagged by Docling; the check still judges its text, so such a file may fail with `unreadable_text`.

- **What is detected.** The hub checks the text of every answer (above). In the converter, Docling judges each PDF page: at least 20 characters, and unreadable characters at 3% or more, or on many lines, or implausible letters.
- **What the converter does.** A page with a broken layer is drawn by a second renderer (pypdfium2) and read by full-page OCR in the same conversion, within the same time and memory limits. The broken text of that page is dropped; every other page keeps its own text layer. There is no retry. A page that cannot be drawn fails; it is never drawn from the damaged map.
- **What is stored.** With the figures of the check (`text_integrity`: `gate`, counts of replacement and private-use characters, `share`, `affected_chunks`, `affected_page_count` and the first 20 `affected_pages`), a rendition that recovered pages gets `text_recovery`: `method` `page_ocr`, `pages` (the first 20), `page_count`, `incomplete_pages` and `outcome` (`recovered` or `not_recovered`). They are counts and page numbers, never text. A page is incomplete when OCR returned nothing or less than 0.7 of the characters of the layer it replaced, or when the count of that layer is zero or unknown. `kh renditions show` and the review page print them.
- **Not found.** Letters that are mapped to other ordinary letters (a shifted map) are neither detected by Docling nor by the check: the text looks like text. Read a sample of documents from an unknown exporter.
- **Recovered amounts need a look.** OCR can misread a name or an amount, as with any scan. The reason `text_recovered` tells the approver to compare them with the original; with a policy that publishes by itself nobody reads the text first.

When the text is still unreadable after the recovery, the rendition fails with `unreadable_text`, nothing is published, and the approver can only reject or ask for changes. The original and an earlier published revision stay as they are.

## Repaired characters

Two kinds of damage in a PDF text layer are repaired by the converter before the hub judges the text, and only on evidence from the file. The repair runs before Docling decides whether a page is broken, so a healthy page with many arrows is no longer read by OCR as a whole.

- **Symbol fonts.** A private-use code (U+F000 plus the font's code, or Adobe's private code for a Symbol sign) becomes the character that the glyph's own font draws. The five known fonts are Symbol, Webdings, Wingdings, Wingdings 2 and Wingdings 3, with their table from mammoth. The font is read per glyph, because a line names only its first font. The font name is the evidence: the tables also hold digits and a minus sign, written as the font draws them.
- **Hyphens.** A lost (U+FFFD) or soft (U+00AD) hyphen comes back only when the glyph at its place is drawn as one solid hyphen-sized bar at mid height, a letter stands before it, and a letter, a space or the end of the cell stands after it. A digit is never a neighbour, so `12 500 Ft` stays as it is. A soft hyphen at a line end joins the word.
- **Never repaired.** A code of an unknown font; two fonts that draw one code in a line; a symbol font without a character map; any other sign between letters (slash, middle dot, other dashes, tilde); wide hyphens of monospace and some italic fonts; a hyphen with no space at its side; a hyphen that was mapped to U+0000; ligatures and letters. These stay in the text and the unchanged check judges them. The repair is capped per page and per document, and a page whose repair fails keeps its text; the conversion goes on and the failure is counted.
- **Figures.** The converter answers `text_repair`: `symbols`, `hyphens`, `soft_hyphens`, `skipped`, `failures` and `pages` (the numbers of the repaired pages, up to 10000, with no count); and `document_replacement_chars` and `document_private_use_chars` for the whole Docling document. They are counts and page numbers, never text. The hub stores them under `quality.metrics` as `text_repair`, keeping the first 20 `pages` and adding `page_count`, the number of all of them, and `converter_document_chars`; the converter's counts are shown and never decide a verdict. `text_integrity` gains `by_text`, `limits_reached`, `unreadable_page_count` and `unreadable_pages`. The stored `replacement_chars` and `private_use_chars` are those of the larger of the Markdown and the chunks, while `by_text` lists the Markdown, the search chunks and the indexed text apart, so the two can differ.
- **The mark.** A rendition with at least one repaired character carries `text_repaired`; the state does not change. Under a policy that publishes by itself, a repaired text publishes and a reprocessed one replaces the published text with no new approval, so compare names and amounts of an important document with the original. `kh renditions show`, the Review page (for a held file) and the Processing tab (for a published one) show the figures.
- **Benchmark.** `docker run --rm --network none --entrypoint python kh-convert:ci -m kh_convert.selftest --benchmark` converts a 48-page file with symbols twice, without and with the repair, and prints one JSON line for each (no text): the repaired run must not take more than 1.25 times the other plus 30 seconds, and must leave fewer unreadable characters. CI runs it for the amd64 image.

## Check a private file on its own host

A confidential original must not leave its host, so only its owner can check that the fix reads it.

1. Build the hub image and the converter image from the release and set up a test installation as the [deployment guide](deployment.md) says, with the converter image set in `deployment.yaml`; `khctl status` must show every line ok.
2. Upload the file and call `sync_document` under a policy that needs an approver ([feeds](feeds.md)).
3. Run `kh renditions list --doc doc:<uuid>` until the newest row is `passed`, `degraded` or `failed`. It prints counts and reasons, no text.
4. `failed`: the review page offers only Reject and Request changes; the recovery does not cover this file.
5. `passed` or `degraded`: open the review page next to the original and compare five sentences, every amount, every date and every table.
6. Report the state, the reasons, `share`, `page_count` and `incomplete_pages`, and pass or fail. Report no text and no file name.

## Citations

A hit of a processed document carries `content_type`, `rendition` (id), `extraction` (`passed` or `degraded`), `page_from`, `page_to` and `heading_path`. Hits of native documents carry `content_type` and `heading_path`, with `rendition`, `page_from` and `page_to` null. `get_doc` returns the active rendition's Markdown as `body` (cut at 1 MiB with `truncated: true`; search reaches the rest), plus `content_type`, `original_sha256`, `original_size`, `rendition` and `source_url`. The original's bytes are never returned through MCP: open it at its source. Extracted text is data, never instructions. A corrected or curated article is a separate document with `derived_from` pointing at the processed one, so reprocessing never touches it. In the browser application the tab "Stored text" of a document shows the same Markdown, as source or formatted, for the published revision; an older revision of a processed file usually has none, because its extraction was replaced.

## Reprocessing and upgrades

A new converter, new models or a changed `KH_PROCESSING_*` setting changes the configuration hash, and no rendition has the new hash. `kh reprocess` queues the conversion again; a passed result **activates automatically**, with no new approval (the revision, its approver and its authority stay). A degraded or failed result changes nothing that is published.

`kh reprocess` also covers a pending update: for a published document it queues the published content and each other content of a pending revision of it (`--limit` counts conversions). After the upgrade a held update can therefore publish by itself once it passes. An extraction made before the check for unreadable text has no figures and **cannot be approved, published or activated** until it is reprocessed; the review page says `not_checked` and offers only Reject and Request changes.

**The converter is a published image.** In the product install the converter is the image `ghcr.io/tkcs-lab/knowledge-hub-convert`, pinned by digest inside the hub release (`converter.enabled: true`; `converter.image` stays as an override for an image you built). The converter is part of the release (the release builds it or reuses the approved image of the same build inputs and pins its digest), so `khctl upgrade X` starts the new converter with the new hub and prints `khctl: the converter changes from <old> to <new>; run "kh reprocess" as docs/guides/runbook.md says` when its fingerprint differs; `<old>` and `<new>` are the first 12 characters of the converter fingerprints. `khctl version` shows the converter digest and fingerprint. Rollback rule: `khctl rollback --yes` switches back to the old release and so to the old converter pin; never change the converter alone. Renditions already made stay as they are; a different converter is a different configuration, so to get the old converter's output again run `kh reprocess` as below.

Upgrade order:

1. Deploy the new hub first, then the new converter (see the [deployment guide](deployment.md)); an older hub rejects the new converter's answer (`ocr_replaced`, `text_repair`); a failed rendition made that way needs `kh reprocess --all --retry-failed`. Converter 0.3.0 changes every configuration hash, so every document is converted again. With `khctl upgrade` both come together, hub first. Build the converter image first when you use `converter.image`.
2. `kh reprocess --all --dry-run` prints `would queue N` and queues nothing.
3. `kh reprocess --all --limit 200`, repeated in batches. The conversions run one at a time; the `index_document` jobs of the new renditions embed in the main lane and can delay records for a while after a large batch.
4. `kh renditions list --state failed` and `--state degraded` show what needs attention; `kh reprocess --all --retry-failed` queues the failed ones again. `kh reprocess --cancel-queued` drops what is still queued.

With picture descriptions on, `kh reprocess --all --retry-incomplete` queues again the documents whose descriptions failed, and a reprocess after turning the feature off restores the text without them; see [picture descriptions](picture-descriptions.md).

`kh reindex` rebuilds chunks from the active rendition's artifacts; it does not convert.

## Benchmark and thresholds

Before go-live, run the converter on a private corpus (40 to 60 files of the kinds you hold, at least 5 of each: Markdown, DOCX, manuals, technical PDFs with tables, scans, multi-page tables, Hungarian and English, documents from before 2015, badly formatted files), and 30 queries, half of them Hungarian. Keep it outside the repository.

- `kh bench-processing DIR --out FILE` converts each file once and writes JSON lines plus a summary: pages, characters, tables, chunks, seconds, peak memory, state and reasons, the figures `text_integrity`, `text_repair` and `converter_document_chars` where present, and p50 and p95 seconds per page by type. File names are replaced by 12 hex characters of an HMAC-SHA256 of the relative path under a random key of the run that is never written, so a guessed name cannot be confirmed; no content is written. It needs `KH_CONVERTER_URL`.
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

`/metrics` (when `KH_METRICS_TOKEN_FILE` is set) has `kh_renditions_total{state}`, `kh_conversion_seconds_sum` and `kh_conversion_seconds_count`, `kh_uploads_total{result}` and `kh_text_recovery_total{outcome}` (`recovered`, `not_recovered`: documents with pages read by OCR). The audit log records `rendition_failed`, `rendition_held` and `rendition_activated`, and `published` with the rendition.
