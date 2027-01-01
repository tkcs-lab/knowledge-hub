# Changelog

All notable changes to knowledge-hub, the trusted core of the company knowledge layer, are listed here.

## [Unreleased]

### Added

- `kh processing backfill --dry-run|--apply|--revert` (plan 163, 3.12): registers the stored native documents of renditions made by 0.13.1 and earlier as `legacy` recognitions (profile `legacy-v1`, the recognition fingerprint the resolver gives that profile; the recognition names the very object of its rendition, so a later rechunk reads it without recognizing again). It converts nothing, activates nothing, marks nothing as assessed and changes no text, chunk or approval; it works in batches of 100 (one transaction each), skips what has no native document, a withdrawn document and an object that cannot be read, and continues after an interruption. Every row carries `diagnostics.backfill`; `--revert` removes only those rows, and only while no rendition was derived from them and no assessment names them, and deletes no file. The dry run prints numbers only and needs no blob store. `tests/integration/test_upgrade_0131.py` proves the upgrade of a database and object store written as 0.13.1 left them: searches, reads, citations, rights and zone results, originals and artifacts are unchanged, only the builds of pending revisions are queued, a held native result stays invisible to readers and visible to its approver.
- `kh processing profiles|catalog|show|effective|validate` read the profiles of `kh.yaml` through the converter's resolver (`validate` prints `path: code: message` per problem and exits 1 on an error, for example a misspelled option or a profile that sends pages as a default or a policy's `processing`; it prints `picture_descriptions_not_available`, `on_request_holds`, `no_way_back_to_native`, `enhancement_not_available` and `verification_not_for_authored_text` as warnings), and `kh processing rederive|reassess|reindex (--all | --document | --group)` queue `process_revision` jobs that start at the derivation, the assessment or the embedding (`start` in the payload): they print the numbers per action first, never convert, and `--all` needs `--confirm` with the digest of the dry run. `kh reprocess --profile NAME` queues one native run with that profile and refuses one that sends pages (the job refuses it again); `kh bench-processing --profile NAME` times recognize, derive and evidence per file. Without the new options nothing changes (plan 163).
- The assessment of converted text (plan 163, 3.9, `processing/assessment.py`, `stages.ensure_assessment`): `process_revision` sends the original, the native document, the stored Markdown and the chunk file to `/v2/evidence` (with the `token_budget` of the derivation) between the derivation and the build and stores one row in `kh.assessments` per rendition, quality version and compared native result. The verdict is made in the hub: `failed` for a failed check, `uncertain` for any finding, `clear` only when every check that applies to the content type and pipeline (the list of `kh.required_checks`) ran in a known version and found nothing; a check that did not run or raised, an unknown check or version, an unavailable recovery figure and the agreement of two readings alone never give `clear`; a difference between two readings is resolved only where the page supports the enhanced one. An answer that names other hashes than the stored text is refused; with no evidence the outcome is `uncertain` (`incomplete_checks`) and publication follows the policy as before. A new quality version adds a row and calls neither `recognize` nor `derive`; a text, a chunk and a rendition never change. The build compares an assessment with the hash of the stored chunk file, the one `kh.assessments_guard` checks.
- Checkpoint 2 of plan 163: `scripts/checkpoint_extra.sh` runs `kh_convert.selftest --stages` with `--network none` in the image the converter-checkpoint workflow built (real layout, table, form and OCR models, `native-standard`, `native-quality` and the native reference profile `reference-kh16-native` on the layout corpus), and prints seconds and peak memory per stage (the kernel's peak is set back before each stage); the workflow's time limit is 170 minutes. Three misses of the real models get a mark of their own: `heading_scope` reports the column labels of a lost table read as one heading (`heading_in_columns`) and a heading line read as the caption of its table (`caption_in_heading_type`); `table_header` reports a table that continues the table of the page before under another header (`continued_header_differs`). `EXPECTED_DOUBT` stays empty.
- The stage self-test of the converter image and the routes that profiles need (plan 163): `python -m kh_convert.selftest --stages` runs the v1 self-test, prints the v1 result of `legacy-v1` against the numbers of `selftest_expected.py`, then recognizes, derives and measures the committed synthetic PDFs, a DOCX, a PPTX and a PNG with `native-standard` and `native-quality` (a fact is right or marked by a check, never wrong and unmarked; known misses of the real models go in `EXPECTED_DOUBT`), checks that the layout, table and OCR engines are registered, and runs a DOCX, a PPTX, an HTML file and a PDF that name a remote image or an external relation through the real recognition with `socket.connect` and `getaddrinfo` recording and raising (the record must stay empty); CI runs it with `--network none` on both platforms. The image keeps `models.json` in the models folder and the service verifies every model file against it at start; the converter serves `GET /v2/info`, `GET /v2/catalog` and `POST /v2/resolve` (without them every profile but `legacy-v1` failed with `converter_too_old`); the hub sends `recognize` and `derive` the `profiles` of `kh.yaml` for a profile defined there; `KHC_TESSERACT_CMD` and `KHC_OCR_LANG` reach the OCR of the evidence stage.
- The derived checks of the evidence stage (plan 163, `kh_convert/evidence/derived.py`): `derived_tables`, `derived_headings`, `derived_unknown_header`, `derived_coverage` and `derived_doubt` (version 1) read the native document, the stored Markdown and the chunk file back, without calling the derivation, and report by place whether a cell lost its row label or headings, a chunk carries the headings of another section, a table without recognized headings lost its notice or shows its first data row as headings, a text was dropped, an embedding text is above the budget (the upstream triplet form's missing first-column heading is reported as `first_column_heading_absent`) or a finding of another check lies on no chunk. `/v2/evidence` takes the parts `markdown` and `chunks` (and an optional `token_budget`), answers their SHA-256 beside the measurements (`EvidenceV2` accepts both) and says `not_run` without them. A key-value item is not counted: docling-core writes it as a comment in the Markdown.
- The enhancement services of the distribution (plan 163), off by default: `converter.enhancement` in `deployment.yaml` (endpoint, model, router, `confidential`, groups and the rest; every incomplete combination and every public or plain-text route is refused with its key, there is no default model) starts, in the profile `enhancement`, `kh-convert-enhance` (a second instance of the converter image with its own token and its own security file) and `kh-docvlm-gate` (the only service with the endpoint key and a way out), on the new networks `convert-enhance`, `docvlm` (internal) and `docvlm-out`; the two converters share no network and no secret. `khctl` renders the security file, the gate's environment and prompt hash list and the hub's route file with every condition of 3.10 (none of it reaches the local instance), creates the two tokens when missing (an upgrade of an installation without them passes) and expects the endpoint key in `secrets/kh_docvlm_api_key`. With the block absent or switched off the rendered output is unchanged.
- The recognition stage of the converter (plan 163, `kh_convert/recognize.py`): it verifies the original, resolves the profile and converts with upstream Docling classes only (no custom PDF backend, no text or table repair), for PDF, images, DOCX, PPTX, XLSX and HTML, with no fetch of any kind for a remote image, an external relation or a link. It answers with the part `native` (canonical JSON, gzip with a zero time stamp) and a manifest with the outcome and a fixed code for each page, the models, the effective configuration and the pages read by OCR from a broken text layer, whose before and after figures are null with the reason `no_reference`. The `vlm` pipeline sends pages only to the approved route and token of the security policy, sets the request timeout, counts the requests sent and answered in full, and lists a page that ended with an inference error, the token limit or a repetition (state `partial`); no text of Docling or of a model leaves the child. The hub's `RecognitionV2` accepts the three added optional keys.
- The durable queue of the second recognition (plan 163, migration 0037): `kh.enhancement_request` is idempotent by document, original and recognition fingerprint and refuses a withdrawn document, a policy that is off and, by hand, stopped admission; an automatic request that meets a full queue (`KH_ENHANCEMENT_MAX_QUEUED`) or stopped admission is answered and kept as `not_queued`, and `admit_refused` queues it later, oldest first. `kh.enhancement_control_set` (admission, pause, drain, resume, cancel, retry, acknowledge-upstream) and `kh.enhancement_probe_put` are migrator-only and audited. The worker side (`knowledge_hub.enhancement.queue`) claims one row at a time under a lease token and uses no attempt while the runtime is away (checks after 1, 2, 4 up to 15 minutes); `kh enhancement request|status|admission|pause|drain|resume|cancel|retry|acknowledge-upstream` keeps admission, `drained`, the converter child and the upstream request apart and says nothing about the memory or load of the model server (the command is registered by a later phase).
- The two KH16 reference profiles of the converter, `reference-kh16-native` and `reference-kh16-granite` (reference, not a recommendation; no default, preset or example selects them): each value carries its source, a committed file holds the complete effective options, and the operational numbers of the successful batch are listed beside them and in no fingerprint (plan 163).
- The built-in presets of the converter (`legacy-v1`, `native-standard`, `native-quality`, `granite-full`) and the profile resolver: it merges `extends`, checks options against Docling and the security policy, pins model revisions to the inventory, and returns the redacted effective configuration, the operational values and the inputs of the recognition and derived fingerprints (plan 163).
- Configuration of processing profiles and enhancement policies (plan 163): the `processing:` block and the `processing`, `verification`, `override_approvers` and `enhancement` keys of a policy in `kh.yaml`, written to `kh.policies` by `kh setup`; the `KH_CONVERTER_ENHANCE_*`, `KH_ENHANCEMENT_*` and `KH_PROCESSING_KEEP_*` settings. Without the new keys nothing changes.
- Migration 0032 stores recognitions, assessments and the checks each content type and pipeline must pass (`kh.recognitions`, `kh.assessments`, `kh.required_checks`), and adds the processing and enhancement columns of a policy with defaults that change nothing (plan 163).
- The converter side of the stage contract v2 (plan 163): the routes `POST /v2/recognize`, `/v2/derive` and `/v2/evidence` (framed bodies, one slot for recognition and two shared by the light stages, 429 when busy), `GET /v2/ready` (the gate's readiness and configuration hash; ready with a null hash without an approved route), `POST /v2/jobs/{id}/lease` and `DELETE /v2/jobs/{id}`, all behind the token. Every stage runs in a watched child with its own process group that shows nothing of the document: its log of `docling`, `pydantic` and `urllib3` is dropped, its output is only counted, and it answers with a frame or a fixed code. A job that sends pages is killed 90 seconds after its last lease renewal or when its connection is gone. `KHC_SECURITY_FILE` (and `KHC_GATE_TOKEN_FILE` with a gate route) is read at start, and an unreadable or invalid file stops the start. The stage modules come in later phases; until then each stage answers 501 `stage_unavailable`.
- The hub side of the stage contract v2: strict answer models, a stage client with caps, lease renewal and fixed error codes, and the configuration fingerprints and result identities of the staged pipeline (plan 163).
- Migration 0033 adds the tables for index builds and their staged chunks, the index identity, the enhancement queue and its control row, promotions, verifications, candidate grants and the profile state, and the job kinds `build_index` and `validate_profiles`. The worker role writes builds but only reads promotions, verifications, grants and the queue control, and the chunks of a finished build go only with the build (plan 163).
- The full page gate `knowledge_hub.docvlm_gate` (plan 163): one request shape with a prompt hash list, PNG pages only, a token, size and concurrency limits; one endpoint over TLS with a pinned authority (plain `http` only to `host.docker.internal`, `127.0.0.1` or `::1` with `KHD_SAME_HOST=true`), one pinned address, no redirect or proxy, a model and Bifrost routing check; 503 before the endpoint was contacted, 424 after; `GET /v1/ready` with the configuration hash; `python -m knowledge_hub.docvlm_gate.check_upstream` for the second hop behind a router. Nothing starts it yet.
- Index builds: `build_index` embeds the chunk file of a rendition into `kh.staged_chunks` beside the active index and marks the build ready only when the stored rows and the embedded strings equal the chunk file (`index_mismatch` otherwise); `kh.chunks` is not touched. The worker writes `kh.index_identity` before its first job, and chunk files are read through the bounded gunzip (plan 163).
- Migration 0034 adds the database functions that switch a document's index: `kh.activate_build` replaces the document's chunks by those of a finished build of its active rendition, group and index identity, only while the document is published (no role may call it directly); `kh.refresh_active_build` lets the worker repair or replace the index of the active text without publishing anything; `kh.publication_rule` holds the publication checks of `kh.rendition_ready` without its side effects. Nothing calls them yet (plan 163).
- The converter's security policy for processing profiles (plan 163): every option of the accepted formats is classified as open, typed or closed; a closed option (address, header, credential, command, path, code loading, fetching, model outside the inventory, KServe engine, a format the hub does not accept) is refused with `forbidden_by_policy`, an option without a recorded class with `unclassified_option`, a number above its ceiling with `over_limit`, each with its path; an API engine is accepted only at `vlm_options` of the `vlm` pipeline with an approved route, and the built-in default policy forbids it.
- Conversion by profile runs as resumable stages (plan 163): a profile other than `legacy-v1` recognizes, derives, checks the text, builds the index and lets `kh.rendition_ready` decide, and each stage finds its finished row first, so a crash repeats only the open stage and a new serializer calls the recognizer zero times. Every attempt has its own write-once native document, two complete results of one configuration are kept side by side, `kh reprocess --doc doc:<id> --new-attempt` queues a new attempt, a converter without v2 fails the job with `converter_too_old`, a busy stage puts the job back without an attempt, and `kh.profile_state` is written at the start and by the job `validate_profiles`.
- The evidence stage of the converter reads tables (plan 163): `kh_convert.evidence` runs the registered checks on the original and the recognized document and answers with places and numbers, never text, and `table_text_coverage`, `table_header`, `table_groups`, `table_boundary` and `table_alignment` find ink that no cell holds, a missing header or unit line, group rows and spans against the ruled lines, joined tables and rows on one line; a page without a text layer answers `not_run`. Detection only: nothing is changed or approved.
- The derivation stage of the converter (`kh_convert.derive`, plan 163): it reads a native Docling document (image addresses other than `data:` are refused, no recognizer is imported), writes the Markdown and the chunks with docling-core's own `HybridChunker` and a public serializer provider (Markdown or triplet tables), and counts the tokens of each stored `embed_text` with the profile's tokenizer, so no chunk is above the budget (a chunk that cannot fit fails with `token_budget`). Text that a model wrote always carries the AI marker; a table without a recognized heading row gets an empty heading row, the fixed notice "(table without recognized column headings)" in the Markdown and in every chunk it reaches, and the chunk field `header_unknown`, and its first data row is never a heading.
- The content checks of the evidence stage (plan 163, `kh_convert/evidence/`): `control_state` (field value, appearance state and drawn mark of a form field, a drawn box or a typed sign against the recognized control; hidden fields are counted and never named), `label_value`, `text_agreement` (the text layer and the recognized digits against an OCR reading of the same line, at most 200 areas a document, the unread figure reported; `not_run` without an OCR engine), `heading_scope` and `cross_recognition` (differences of two readings by place, each saying in its reason code whether the page supports the `enhanced` reading, the `native` one or `none`). Items hold codes, pages, boxes and numbers, never a word.

### Changed

- Every file of a `legacy-v1` rendition carries the hash of its bytes in its name, so a retry whose converter answered differently never meets the write-once file of an earlier try.
- `kh reindex` and a model change queue `build_index` for converted documents (from the stored chunk file, no conversion) and `index_document` for authored text; at its start the worker queues `build_index` for pending revisions that have a usable rendition and no fitting build, any number of times without a second job. A test activates a document of 5,000 chunks and prints its time (plan 163).
- The converter image uses Docling 2.159.2 (docling-parse 7.29.1, docling-ibm-models 4.0.6, transformers 5.27.1). Every model is pinned by commit and file hash in `convert/models.json` and fetched by `convert/fetch_models.py` at build, which fails on any difference; the Python packages are installed with hashes. Documents are offered for reprocessing; nothing starts by itself (plan 163).
- Readers see only a rendition that is or was a document's active text; a result that was never published no longer appears in its history (plan 163).
- A converted text and its search index are published in one transaction (migration 0035): `kh.rendition_ready` and `kh.publish_revision` switch the chunks of a finished index build together with the text, so a search never sees the new text and the old index or a mix of both. The worker builds the index before a conversion may publish; during an embedding outage the published text and its index stay and the publication waits. Approving a converted text whose index is not built yet answers `index_not_ready` ("The index of this text is being prepared. Try again in a moment."), asks for the build and succeeds once it is ready; a metadata-only revision and a restored authority reuse the active text and its index without a conversion. An `index_document` job for a converted document runs as `build_index`, and the review and reader views add `assessment`, `index_ready`, `hold_reason` and `candidate` (plan 163).
- Move, withdrawal and purge cover the staged results (migration 0036, plan 163): a move or a withdrawal deletes every index build of the document with its staged rows and grants and cancels its open enhancements, a move queues a new build, and a purge deletes recognitions, renditions, assessments, builds, enhancements, verifications and the content of promotions, waits while an enhancement holds a lease, and a file written after it is queued for deletion; each takes the document's advisory lock before its row.

### Fixed

- The text of an earlier revision of a converted document is shown again after a newer original was published, from the rendition that was active for it (plan 163).
- `kh daily` no longer fails with a not-null violation on `stale` when a published document has no review date; such a document is never stale (plan 163).

## [0.13.1] - 2026-12-29

### Added

- `table_uncertain` on search hits, section reads and document reads (true, false or null), the rendition reason `table_unclear` (a mark that holds nothing) and the figures `table_structure` (plan 154, issue #154).
- `kh document list`, `kh document withdraw` and `kh document purge` (with `--resume`) and `kh dataset delete`: an administrator can list documents, withdraw them whatever their policy says, purge withdrawn documents before retention ends and delete a dataset, each after a preview and its digest, and the admin application has a Documents page and dataset deletion (issue #157).

### Changed

- Snippets of table hits show the notes, the headings and the matching rows, up to 1,200 characters (plan 154, issue #154).
- Converter 0.4.0 changes every configuration hash, so every document is converted again; upgrade the hub first, because it must know the new fields (plan 154, issue #154).
- The library facets, sources and groups open in the left navigation, under Library, with their counts; the separate panel is gone and the documents use its width (issue #155).

### Fixed

- Search chunks of a table keep their column headings and whole rows, say which part of a split table they are and where headings are not confirmed; a continued table binds no headings it does not show; checkboxes drawn in PDF cells are stored as `[x]`, `[ ]` or `[unclear mark]`; values such as `<LOQ` are no longer stripped as a tag; a page holding only a table no longer counts as empty and holds a rendition (plan 154, issue #154).
- A failed file delete after a document purge is retried, no longer orphaning the file, and `kh group remove` now deletes the files of the group's documents (issue #157).
- Badges in the tables show their whole text instead of being cut to "auth…"; a table wider than the page scrolls sideways in its own frame (issue #155).

## [0.13.0] - 2026-12-28

### Changed

- BREAKING (plan 151): the `local` block of deployment.yaml is now `local_hub`. Upgrade with `deployment.yaml.next`: copy the file, edit it, export the new release and run `releases/X.Y.Z/khctl upgrade X.Y.Z` from the new release; the installed khctl does not know `deployment.yaml.next`.
- BREAKING: `KH_WEB_APP` must be set together with a session key; the application no longer turns on because the session key is set.
- BREAKING: `KH_READ_PAGE` defaults to false; the read page is off until you enable it. A deployment without the bundle that sets `KH_WEB_APP=true` but not `KH_READ_PAGE=true` loses the read page, and citation links answer 404; set `KH_READ_PAGE=true` to keep it.

### Added

- The switches `hub.read_page` and `hub.mcp` and the `local_hub` block in deployment.yaml, and the variables `KH_MCP` and `KH_PORTAL_URL`.
- Confidentiality marks on home, library, search, document, record, datasets, dataset and both review pages (local instance only), and a confidentiality filter in the library.
- Status check capabilities: `capabilities` compares the web, read and mcp interfaces each instance reports as running (from `/readyz`) with deployment.yaml, fails on a difference or when an instance does not answer, and warns when MCP is off.

## [0.12.4] - 2026-12-27

### Fixed

- Symbol codes and lost hyphens of a PDF (plan 144, issue #144): a private-use code of Symbol, Webdings, Wingdings, Wingdings 2 or Wingdings 3 becomes the sign its font draws, and a lost or soft hyphen between letters returns when the page draws a hyphen, so a sound PDF is no longer held for them. Anything the file does not prove stays as it is and is judged by the unchanged check.

### Added

- The document page has a tab "Stored text": the text the hub stores, for a PDF, Office file or image the extracted Markdown, as source or formatted (issue #145).
- The reason `text_repaired` and the figures `text_repair`, `converter_document_chars` and, in `text_integrity`, `by_text`, `limits_reached`, `unreadable_page_count` and `unreadable_pages`; the Review page and the Processing tab show them, and `kh bench-processing` prints them. `python -m kh_convert.selftest --benchmark` and a CI step measure the repair.

### Changed

- Converter 0.3.0: every document is converted again after the upgrade. Deploy the hub before the converter; an older hub refuses the new fields.

## [0.12.3] - 2026-12-26

### Fixed

- Unreadable text no longer passes (plan 142, issue #142): a PDF whose font map is damaged returned replacement characters, and 60.84% of its text still got a passed extraction that could be approved, published and searched. The hub now checks the extracted text and every chunk, page, table and heading; most-unreadable text fails with `unreadable_text`, a little damage is held as `some_unreadable_text`, and isolated characters pass.
- The page numbers of the OCR pages in the converter's answer were one too high.

### Added

- OCR recovery: a PDF page whose text layer is broken is drawn by a second renderer and read by OCR in the same conversion; the other pages keep their text. The rendition records the pages, the method and the outcome (`text_recovery`).
- The reasons `unreadable_text`, `some_unreadable_text`, `recovery_incomplete`, `text_recovered`, `invalid_encoding` and `not_checked`, and the metric `kh_text_recovery_total{outcome}`. Migration 0028.

### Changed

- Every document is converted again after the upgrade (the configuration hash covers the check). Deploy the hub before the converter, then run `kh reprocess --all` as the runbook says.
- An extraction made before this release cannot be approved, published or activated until it is reprocessed.
- `kh reprocess` also covers a pending update of a published document, so a held update can publish by itself once it passes.

## [0.12.2] - 2026-12-26

### Changed

- The MCP server no longer serves `subscriptions/listen` and answers it with "Method not found": the hub never published a change notification, so such a stream carried nothing and never ended.
- The hub services of the compose bundle have `stop_grace_period: 100s`, so from the next upgrade on `khctl down`, `restart`, `backup` and `upgrade` let a running job finish (up to 60 s) instead of killing it after 10 s.

### Fixed

- A change of `kh.yaml` always restarts the hub (issue #139). A client that kept a request open, for example an MCP `subscriptions/listen` stream or a half-sent upload, stopped `kh serve` from leaving, so the hub no longer listened and stayed down until a manual restart. Open requests now get 10 s, jobs up to 60 s, and the process leaves after 90 s at the latest.

## [0.12.1] - 2026-12-25

### Fixed

- `khctl backup` works on an installation whose datasets hold rows (issue #136): it took the search record of a row, which has no stored object, for a missing object. Any other empty reference now fails with its own message. 0.11.0 and 0.12.0 cannot back themselves up in that state, so upgrade them with the host command of the new release: see the runbook, "Upgrade". The backup manifest gains `written_by`.

## [0.12.0] - 2026-12-23

### Added

- Confidential knowledge is served only inside a local trust zone (plan 128, issue #128). `kh.yaml` `groups.<g>.local_only: true`, applied by `khctl setup`, makes a group readable only on a second hub instance on a private address (`KH_TRUST_ZONE=local`, `KH_WORKERS=false`), by its members, through clients an administrator registered; the public instance treats the group as one nobody holds and answers a hub key of it with the 401 of an unknown key. Postgres enforces the zone too (migration 0026: `kh.zone_audiences`, `kh.zone_allows`, the review definers, `kh.bi_group()`). Nothing changes until a group is marked. See [local confidential](docs/guides/local-confidential.md).
- `kh client create|list|rotate|revoke` and migration 0027: confidential OAuth clients of the local instance (`client_secret_post`, PKCE S256, the exact redirect URI), a secret written once to a 0600 file and stored as a SHA-256, valid in their zone only and read-only (`kh:read`).
- `deployment.yaml` `local` block (`enabled`, `bind_address`, `port`, `public_url`, `allowed_hosts`, `embedding_is_local`), the compose service `knowledge-hub-local`, the secret `kh_local_session_key`, `khctl setup --declassify GROUP` and `kh move --declassify`. Marking is applied by setup; unmarking, and a move out of a local-only group, need `--declassify`; a move into one leaves a tombstone that stops the old feed.
- `deploy/open-webui-local/`: an isolated Open WebUI whose only way out is a gateway to the model host and the private hub (`HUB_UPSTREAM`), with `check.sh` for the egress.
- The admin panel shows `Local only` and `Not applied yet` per group and masks titles, dataset texts, column labels, converter diagnostics, picture fingerprints and job errors of local-only groups (it masks every dataset text when `kh.yaml` cannot be loaded). Every tool audit line names `zone` and `withheld`.
- Optional local picture descriptions (issue 130, off by default): `deployment.yaml` `converter.picture_description` (endpoint, model, groups, limits) starts the gate `kh-vlm-gate` (`kh distribution vlm-gate`) on the internal network `vlm`, the only way from the converter to a local vision model; the key is the file `secrets/kh_vlm_api_key` and `khctl status` expects the gate. For the listed groups (`KH_CONVERTER_DESCRIBE_GROUPS`), diagrams and charts in PDF, PowerPoint and image files get a description chunk marked `[AI-generated picture description, unverified]`; native chunks and quality are unchanged. A file with no text of its own is held for review (`ai_only`). No database migration. See [picture descriptions](docs/guides/picture-descriptions.md). Upgrade the hub and the converter of one release together: an older hub refuses the new `deployment.yaml` key, and `khctl rollback` restores the earlier file.
- Picture descriptions and local-only groups: a local-only group is never described. Rendering refuses one in `converter.picture_description.groups`, and the hub and `kh reprocess` leave out the description request and its hash part for a document whose group is local-only in `kh.yaml` or in the database, so marking a described group (or a move into one) converts it again without descriptions.
- `kh reprocess --retry-incomplete` queues again the documents whose picture descriptions failed; it cannot be combined with `--retry-failed`. A reprocess after the feature is turned off restores the earlier text without descriptions (a `superseded` rendition can become active again). Metrics `kh_enrichment_total`, `kh_enrichment_pictures_total`, `kh_enrichment_tokens_total` and `kh_enrichment_seconds`.
- Search hits carry `ai_generated` and `get_doc` of a processed document carries `ai_generated_content`; the server instructions say that such text is an unverified model observation. The web application shows the badge `AI-generated, unverified` on search hits, the document page and the review page, and explains the reasons `ai_descriptions`, `ai_only` and `enrichment_incomplete`.
- `deployment.yaml` `hub.networks` (plan 131, issue #129): up to 8 operator-owned internal Docker networks the hub joins under stable aliases, so an attachment survives restarts and upgrades. `khctl` checks the networks before anything stops, never creates or deletes them, and the hub then uses private names for its own services. Upgrade first, then add the key. See the deployment guide, "External networks for the hub".
- The dataset forms in the admin panel state their rules, count the description, check fields before sending and offer the active groups as audiences (plan 131, issue #127). Dataset names are limited to 40 characters.

### Changed

- The HTTP embedding provider never embeds a group marked `local_only`. A pending proposal whose document group is archived or missing from the configuration no longer appears in the review queue.
- The hub requires SCRAM authentication when it connects to PostgreSQL over the network with a password, so a stand-in server cannot ask for the password in another form. A role whose password is stored as `md5` must be set again.

### Fixed

- Dataset operations in the panel work again (plan 131, issue #126): operations without a real preview have no Preview button and ask for confirmation instead, and Stop history works. Retry, Reclaim and Queue embeddings now ask for confirmation too.

## [0.11.0] - 2026-12-15

### Breaking

- `deployment.yaml` `hub.review_page` is renamed `hub.web_app` (plan 115): the old key is refused with `hub.review_page was renamed to hub.web_app`. Register `<hub.public_url>/auth/callback` at the identity provider (the application's sign-in); `/review/callback` is no longer used. `KH_REVIEW_KEY_FILE` is removed and only logs a warning once while it is set. The old panel pages are removed (plan 115, p29): `panel/static/` and the panel's `/static/` route are gone, `/static/app.js` answers 404; the panel serves the admin build only. The server-rendered review page is retired (plan 115, p28): `GET /review` and `GET /review/<revision uuid>` answer 308 to `/reviews` and `/reviews/<revision uuid>`, every other method and path under `/review` answers 404, and the page's sign-in, cookie and form code is removed. `KH_REVIEW_KEY_FILE` is no longer used (`kh serve` logs a warning once when it is still set and starts); the `kh_review` pool is on when the web application is on (`KH_SESSION_KEY_FILE`) and `KH_DB_REVIEW_PASSWORD_FILE` is set. Register `/auth/callback` at the identity provider; `/review/callback` is not used.
- One clean break to the unified knowledge model (issue #109), with no compatibility period: tiers T0, T0a and T3 become authority categories, Forgejo is gone, documents enter only through n8n and hub keys are refused until they are bound to a policy. Migration 0017 deletes the pilot documents and every record outside datasets (datasets, mirror records and usage events are kept), so back up first. Run `kh setup apply`, not `kh migrate` alone (migration 0012 needs the `kh_review` role). Follow [the runbook](docs/guides/runbook.md), section "Cut-over to the unified model": `kh setup apply`, `kh key set-policy` for every hub key, then update the n8n workflows and skills (`min_authority`, `authority`, `sync_document`).
- Existing clients must change in the same rollout: `search` takes `min_authority` instead of `min_tier`, hits and `get_doc` carry `authority` and `revision` instead of `tier`, `repo`, `path` and `blob_sha`, and `usage` fields are renamed.
- `deploy/compose.example.yaml` and `deploy/backup-kh.sh` are removed (#112). Install the product with khctl (a fresh install, then re-feed through n8n).

### Added
- One release operation (plan 121, which also publishes the converter image of plan 118 as `ghcr.io/tkcs-lab/knowledge-hub-convert`): a release now builds or reuses the converter image (by the fingerprint of its build inputs) and pins its digest in the release metadata of the hub image, with no commit afterwards. `khctl version` and `kh distribution version` name the source commit and the converter fingerprint and digest (`source_commit`, `converter_fingerprint`; `null` in a build without release metadata), the release gains a `VERSIONS.json` asset, and the upgrade hint prints 12-character converter fingerprints. The owner applies the new release workflow by hand.
- `hub.oauth_redirect_uris` in `deployment.yaml`: extra https redirect URIs (for example Open WebUI) added to the OAuth allowlist after the built-in defaults; needs `hub.oidc`.
- `hub.oauth_scopes` in `deployment.yaml` (`KH_OAUTH_SCOPES`): limits the scopes every OAuth client can get. `[kh:read]` limits all OAuth clients to the read tools (write tools stay listed and are refused when called with `TOOL_NOT_ALLOWED`), at once for tokens already issued too; the default stays `[kh:read, kh:write]`. It must include `kh:read`.
- `kh distribution embed-check [--json] [--pull]` checks an external Ollama (reachable, model present, optional digest, 1024 dimensions) and prints `embedding-external`; `khctl status` reports that line instead of `embedding` and no longer expects an `ollama` service when `KH_DISTRIBUTION_EMBEDDING=external`, and `kh distribution setup` skips the ollama step there (plan 118). New setting `KH_OLLAMA_PULL` (default true): with false the ollama setup step reports a missing model instead of pulling it.
- `kh requeue-embeddings --stale-model` queues an `embed_record` job for every record and an `index_document` job for every published document that has chunks embedded by a model other than the configured one; `kh distribution status` gets the check `embedding-models`, a warning with the number of such chunks (plan 118).
- `deployment.yaml` `resources.hub_memory` (3g), `postgres_memory` (2g), `garage_memory` (512m) and `converter_cpus` (4.0, was a fixed 6) set the container ceilings; `postgres_shared_buffers` must be below `postgres_memory` and `converter_cpus` may not exceed the host CPUs when the converter is on (plan 118).
- `scripts/bench_search.py` (search latency with N concurrent MCP sessions, printing p50, p95, p99 and the count of answers per `mode`), with `scripts/bench_sample.sh` for container samples.
- Guides [embedding](docs/guides/embedding.md), [shared host](docs/guides/shared-host.md) and [capacity and benchmark](docs/guides/capacity.md), and a rewritten Open WebUI guide.
- CI job `distribution-external` runs the distribution check against an external Ollama (`scripts/ci_distribution_external.sh`).
- `converter.enabled` (plan 118, p7): `deployment.yaml` `converter.enabled: true` uses the converter image the release pins (a build without release metadata refuses with a message); it excludes `converter.image`, which stays a custom override. `kh-convert` gets a health check on `/v1/info`, `resources.converter_memory` must be at least 3g and `KHC_MEMORY_BYTES` is the limit minus 1 GiB, and `khctl upgrade` prints a `kh reprocess` hint when the converter fingerprint changes.
- External embedding mode in `khctl` (plan 118, p4): `setup` starts no Ollama, removes a managed install's leftover `ollama` container (never its volume), runs the one-off `kh-embed-check` before anything starts, and `status` reports the check. Compose profiles `managed-ollama` and `managed-tools` replace the always-on Ollama and `ollama-pull` under `tools`.
- `deployment.yaml` gains an `embedding` block (plan 118, p1): `mode` managed or external, `url`, `model`, `pull_missing`, `model_digest` and `groups`, with the rules checked on load. The renderer adds the `managed-ollama` profile in managed mode, `KH_OLLAMA_PULL`, `KH_DISTRIBUTION_EMBEDDING`, optional `KH_EMBED_ALLOWED_AUDIENCES` and `KH_EMBED_MODEL_DIGEST`, and the new generated file `embed.env`.
- Embedding outage resilience (plan 118): an unreachable or refusing embedding service (`EmbeddingUnavailable`: transport errors, 401, 403, 404, 429, 5xx) no longer uses up index job attempts; the job stays queued and is retried after 60 seconds, while a wrong dimension still fails after five attempts. Search answers in keyword mode meanwhile. Ollama requests connect within 5 seconds, non-finite vectors are refused, and `KH_EMBED_ALLOWED_AUDIENCES` limits which groups the Ollama provider embeds (unset: all).
- AI consumption through MCP (plan 116): MCP citation fields (`hub_url`, `revision`, `authority_rank`, `lifecycle`, `citation`), a `section` argument of `get_doc`, server instructions, request ids and a structured audit line, tool latency buckets and `denied`/`budget` outcomes, `/readyz` and a panel check, retrieval limits (`KH_MCP_MAX_HITS`, `KH_MCP_MAX_BODY_BYTES`, `KH_MCP_OPENS_PER_HOUR`), a per-group clients limit stored on OAuth tokens (migration 0025, `client_host`), a read page at `/read/<id>`, and the [Open WebUI guide](docs/guides/open-webui.md).
- Metrics change with plan 116: a tool call outside the credential's allowlist is counted as `denied` instead of `error` in `kh_tool_calls_total`, and `kh_tool_seconds` is a histogram (`_bucket` rows next to `_sum` and `_count`). Update alerts and dashboards that read these series; see the [runbook](docs/guides/runbook.md), "MCP service".
- The browser application (plan 115): a React application (`web/`, built into the image) that the hub serves on its public address for people (Home, Library with facets, Search, documents with preview, history and processing, datasets, Reviews, Profile) and that the panel serves as the admin build on its own host name. It signs in with the hub's OIDC client (`/auth/callback`), reads through the REST API `/api/v1/*` as the signed-in person under row-level security, is branded by the `ui` section of `kh.yaml`, and is on when `KH_SESSION_KEY_FILE` is set. See [design](docs/architecture/design.md), "The web application", and [configuration](docs/reference/configuration.md), "Web application".
- Documentation of the application (plan 115): the governance guide, runbooks, deployment guide, configuration and distribution references describe the browser sign-in, the admin host name, branding, the session key rotation and the rollback (remove `ui` from `kh.yaml` before an older image starts). Known limits are documented: `kh serve` refuses to start with `KH_SESSION_KEY_FILE` set and `KH_CURSOR_KEY_FILE` unset; `GET /api/v1/ui/config` answers `font_family` as an empty string when no font is set; the public-host prefixes are plain `startswith` matches.
- Distribution (plan 115): `deployment.yaml` `hub.review_page` is renamed `hub.web_app` (the old key fails with "hub.review_page was renamed to hub.web_app"); with it the hub gets `KH_SESSION_KEY_FILE` (secret `kh_session_key`, generated by `khctl setup` and `khctl upgrade` when missing, listed in `required-secrets.txt`) and, when the panel is enabled, `KH_ADMIN_URL` from `panel.public_url`. `KH_REVIEW_KEY_FILE` is no longer rendered and the `kh_review_key` mount is removed (an existing secret file is left in place).
- MCP answers link into the application (plan 115): `get_doc` of a document, `list_stale` items and document search hits carry `url` (`<KH_PUBLIC_URL>/doc/<id>`, with `#page=<n>` on a search hit), `null` without the web application; `review_url` of `sync_document` answers `<KH_PUBLIC_URL>/reviews/<revision>` when the web application is on.
- The hub serves the reader build (plan 115): the client routes `/`, `/signin`, `/library`, `/search`, `/datasets`, `/reviews`, `/doc/…`, `/rec/…` and `/profile` answer `index.html` with the configured name as title, a per-response style nonce and the strict content security policy; `/assets/*` (immutable cache) and `/branding/*` are public paths too, and without a build the page answers 503. `KH_WEBUI_DIR` overrides the build directory. `/ingest/upload`, `/metrics`, `/healthz`, `/v1/*`, `/ui` and `/api/admin/*` stay 404 on the public host.
- REST API v1 reviews (plan 115): `GET /api/v1/reviews`, `GET /api/v1/reviews/{rev}` (metadata diff and an escaped source diff as text lines, control characters marked) and `POST /api/v1/reviews/{rev}/decision` (approve, accept_degraded, reject, changes) for approver groups only; a decision needs the CSRF token and a sign-in not older than `KH_REVIEW_SESSION_MINUTES` (401 `reauth`), and a changed proposal answers 409 `proposal_changed`.
- REST API v1 content and downloads (plan 115): `GET /api/v1/documents/{id}/content` (Markdown or extracted text with the extraction state, any published or retired revision, at most 1 MiB), `/api/v1/documents/{id}/original` (the original as an attachment with `nosniff` and a sandbox CSP, ETag revalidation, an `original_downloaded` audit event, at most `KH_DOWNLOAD_CONCURRENCY` at once and 429 beyond), `/api/v1/datasets` and `/api/v1/datasets/{name}/rows`; the metric `kh_downloads_total{result}`.
- REST API v1 reads of the browser application (plan 115): `GET /api/v1/me`, `/api/v1/ui/config`, `/api/v1/facets` and `/api/v1/documents` (filters, five sorts, keyset paging) behind the session cookie, counted in `kh_web_requests_total{route,status}`; with `KH_SESSION_KEY_FILE` set the `kh_review` pool no longer needs `KH_REVIEW_KEY_FILE`.
- REST API v1 document reads (plan 115): `GET /api/v1/documents/{id}` (the `get_doc` answer without `body`, plus `url`, `superseded_by_title`, `rendition` and `history_count`), `/api/v1/documents/{id}/revisions`, `/api/v1/records/{id}` and `/api/v1/search` (hits with `url`, `mode`); a hidden document answers the same 404 as a missing one.
- `ui` section in `kh.yaml` (branding and facets, plan 115) and `KH_BRANDING_DIR` for the branding files; see the [configuration reference](docs/reference/configuration.md).
- Browser sign-in for the application (plan 115): `KH_SESSION_KEY_FILE` (at least 32 bytes), `KH_SESSION_MINUTES` (15-720, default 480), `KH_ADMIN_URL` and `KH_DOWNLOAD_CONCURRENCY`; routes `/auth/login`, `/auth/callback` and `/auth/logout` (mounted by a later phase), and the metric `kh_web_signins_total{result}`.
- The panel serves the admin application build (`KH_PANEL_WEBUI_DIR`, default the packaged `panel/webui/dist`) on its admin routes, with `GET /assets/`, `GET /branding/` and `GET /api/ui/config`; the old `/static/` files stay until the build replaces them.
- Admin panel reads `GET /api/renditions`, `/api/renditions/{id}`, `/api/keys`, `/api/audit` and `/api/usage` (no extracted text, no secret hash, no query text), the operations `documents.reprocess` and `key.revoke`, and one `admin_op` audit event for every operation the panel runs (argument names only).
- Migration 0024: `kh.document_history` and `kh.reader_revision` give the web reader the published and retired revisions of a readable document, only those created after its last group move, without any `kh_app` read on revisions or audit events; plus the `documents_updated_idx` and `documents_labels_idx` indexes for the Library (plan 115, p17).
- `search` falls back to keyword-only results when the embedder fails or takes longer than 3 s, answers `mode` (`hybrid` or `keyword`) and counts the fallback in `kh_search_keyword_fallback_total`.
- Reader Search (four presets, authority and label filters, highlighted snippets with page and heading links, a notice when only keyword search ran), the read-only record view and the dataset list and rows pages with column filter, sort and `as_of` (unified UI, p9).
- Admin app Groups, People, Labels and Datasets pages with every group, member, approver, person, label and dataset operation (preview, then apply), the facet labels marked and the dataset `set_choices`, history and `max_outdated_percent` settings.
- Reader Home and Library in the new web application: facet tree, document table with filters and sorting, and a document panel (unified UI, p6).
- Admin application: the Overview, Pipeline, Processing and Hub keys pages with a shared operation form (preview, then apply, polling the job); keys are revoked there and created with `kh key create` (plan 115, phase p10).
- Reader document page in the new web application: Preview (PDF.js original or extracted text, degraded-extraction notice), Details, History with a revision diff, and Processing tabs (unified UI, p7).
- Web application shell (plan 115, p4): theme from the branding config, application frame, Trusted Types default policy, mock handlers, and every reader and admin route and navigation entry as a stub.
- Admin Authority and policies (with a Drift badge), Audit (filters and Load more) and Usage (counts only, no query text) pages (plan 115, p12).
- Web application reading components (plan 115, p5): shared data table, authority, lifecycle and extraction badges, sanitized Markdown view, PDF.js preview and escaped diff view.
- Web application Reviews (plan 115, p8): the Reviews list and review page with the escaped source diff, the metadata table, a "Show formatted" toggle and the decision form (digest, CSRF, 409 reload).
- `kh api openapi --which hub|admin --out PATH` writes the OpenAPI 3.1 document of the REST API contract (`knowledge_hub.api`: pydantic models and route lists); the hub's file is committed as `web/openapi.json` (plan 115).
- The self-contained distribution (#112): `khctl setup`, `up`, `down`, `status`, `backup`, `restore`, `upgrade` and `rollback` run PostgreSQL 16 with pgvector 0.8.7, Garage v2.6.0 and Ollama 0.40.16 with bge-m3:567m pinned, plus `kh distribution`, `kh daily --every` with the jobs service, and full backups with documents, revisions, audit, keys and objects.
- Document processing for uploaded originals (PDF, DOCX, PPTX, XLSX, HTML, PNG, JPEG, TIFF) through a separate Docling converter, with renditions and a quality check, citations with page and section, and the commands and metrics below (#111).
- `kh bench-processing DIR --out FILE` converts a folder once and writes timings, states and chunk counts as JSON lines plus a summary (file names are hashed, no text is written); `kh eval-search QUERIES.yaml --group G --out FILE` reports recall@5, recall@10 and MRR of `search` for a group, overall and by language.
- Metrics `kh_renditions_total{state}`, `kh_conversion_seconds_sum` and `_count`, and `kh_uploads_total{result}` on `/metrics` for document processing and uploads.
- `search` hits carry `content_type`, `rendition`, `extraction`, `page_from`, `page_to` and `heading_path`, null where they do not apply, so an agent can cite a page of an uploaded original; `get_doc` of a processed document returns the active rendition's extracted Markdown (cut at 1 MiB with `truncated`), `content_type`, `original_sha256`, `original_size` and the `rendition` object. The original's bytes are never returned.
- The review page shows the extracted Markdown of an uploaded original (PDF, Office and the like) with its content type, rendition and quality reasons, and approves it with that rendition; a degraded extraction is accepted only by the explicit decision "Accept degraded extraction", and a running or failed extraction cannot be approved. The decision's CSRF token binds the rendition.
- `kh reprocess (--doc ID | --content-type T | --all) [--dry-run] [--limit N] [--retry-failed]` queues a conversion for each processed document whose rendition does not have the current configuration hash (after a converter upgrade or a changed `KH_PROCESSING_*` setting; needs `KH_CONVERTER_URL`) and prints `queued <n>`; a passed result becomes active without a new approval. `kh reprocess --cancel-queued` deletes the queued conversions. `kh renditions list|show` prints the rendition rows as JSON lines (keys, quality, diagnostics and versions, never content). `kh daily` also deletes the `derived/<document>/` artifacts of purged documents.
- The `kh-convert` image (`Dockerfile.convert`, pins in `convert/requirements.txt`) with a self-test (`python -m kh_convert.selftest`) that CI runs offline in the new `convert-image` job.
- The `process_revision` job and the processing lane: when `KH_CONVERTER_URL` is set, `kh serve` starts a second worker (lease `KH_PROCESSING_LEASE_SECONDS`) that sends the original of a processed revision to the converter, stores the Markdown, document and chunk artifacts of the rendition, and calls `kh.rendition_ready`. `index_document` indexes a processed document from its active rendition's chunks (pages and locator included). The hub refuses to start when the converter token file is missing or shorter than 32 bytes.
- `POST /ingest/upload` for originals (PDF, DOCX, PPTX, XLSX, HTML, PNG, JPEG, TIFF), reachable only on a host of `KH_ALLOWED_HOSTS` that is not the public host, for hub keys with the new key tool `upload` (`kh key create --tools upload,...`). The upload is checked against the key's document policy (content types and the `X-KH-Source` header), `Content-Length` (`KH_MAX_ORIGINAL_BYTES`, default 50 MiB) and the file's magic bytes, and is capped per key (`KH_UPLOADS_PER_KEY`) and in concurrency (`KH_UPLOAD_CONCURRENCY`). It answers `{"upload": "upl:<uuid>", "sha256", "size", "expires_at"}`, and 503 "document processing is not configured" while `KH_CONVERTER_URL` is unset. `sync_document` gains `upload`: with an upload id, an empty `body` and the upload's content type, the original becomes the revision, is processed before it publishes, and the answer carries `processing: true` (an unknown, expired, used or foreign upload answers "unknown upload"; a processed type without an upload answers "argument content_type is invalid"). `kh daily` deletes expired, unused uploads with their blobs and used upload rows after 7 days (`KH_UPLOAD_TTL_HOURS`, default 24).
- Authority categories: the `authority:` section of `kh.yaml` (name, rank, weight, description; defaults `authoritative` 1.0, `reference` 0.7, `unverified` 0.4) copied to `kh.authority` by `kh setup apply`; documents, records and chunks carry one. New tool `list_authority` (rank, weight, description of each category). `kh authority set ID CATEGORY --by EMAIL` changes the authority of a document or record (audited).
- Ingestion policies: the `policies:` section of `kh.yaml` (group, kind, sources, scope, content types, authority and maximum, labels, operations, `publish`, `on_update`, `reduced_authority`, `on_source_delete`, approvers), mirrored to `kh.policies` with the digest of the loaded file in `kh.governance_state`. Deny by default: a write the key's policy does not permit answers "no ingestion policy permits this write" and is audited as `policy_denied`; automatic publication can never reach the top authority. The new `governance` step of `kh setup` writes categories, policies and approvers and reports drift in `kh setup plan`. Hub keys are bound to a policy: `kh key create --policy`, `kh key set-policy KEY POLICY`; `kh key list` shows it; revoking a key or removing its policy retires its pending revisions. `ingest_record` gains `authority` and is decided by the key's policy.
- Documents as immutable revisions: content in S3 (`docs/<document>/<revision>/<sha256>` for a published document; a revision of a never-published draft may carry a different uuid in its key, written once, SHA-256 checked on every read) and a lifecycle in Postgres (documents `draft`, `published`, `withdrawn`; revisions `pending`, `changes_requested`, `rejected`, `stale`, `published`, `retired`). New key tools `sync_document` (creates a document or a revision under the key's policy; unchanged content creates nothing; answers `review_url` when the review page is on), `withdraw_documents` and `list_source_documents`. A publication queues an `index_document` job that replaces the document's chunks; pending revisions are not searchable. `get_doc` reads the published revision and answers its policy, submitter and approver.
- Review page on the public host (on when `KH_PUBLIC_URL`, the `KH_OIDC_*` settings, `KH_REVIEW_KEY_FILE` and `KH_DB_REVIEW_PASSWORD_FILE` are set): approvers sign in through the hub's OpenID provider (register `<KH_PUBLIC_URL>/review/callback` there), see the pending revisions of the groups they approve with an escaped text and metadata diff, and approve (up to the policy maximum), reject or ask for changes, bound to the revision's digest. Strict Content-Security-Policy, no script, approver rights re-checked on every request, every POST needs the hub origin and a CSRF token. Settings `KH_REVIEW_KEY_FILE` and `KH_REVIEW_SESSION_MINUTES` (default 60, 5 to 60).
- Database role `kh_review` (created by `kh setup`; password file `KH_DB_REVIEW_PASSWORD_FILE`) is the only role that may publish; the definers `kh.submit_revision`, `kh.publish_revision`, `kh.decide_revision` and the others re-check policy, approver, digest and base revision inside Postgres. Append-only `kh.audit_events` and `kh audit list [--since] [--action] [--target] [--limit]` (JSON lines). `kh.approvers` holds the effective approvers: `kh setup apply` and every `kh directory sync` write them.
- `kh reindex [--doc ID] [--check]` queues `index_document` jobs (or lists documents without chunks and exits 1). `kh daily` deletes documents withdrawn more than `KH_DOCUMENT_PURGE_DAYS` days ago (default 90, 1 to 3650) with their revisions, chunks and S3 objects, and audits `purged`; `kh move` moves documents in the database, keeping their `doc:` id, and is audited. Panel: read endpoints `/api/authority` and `/api/policies` (with `in_sync`) and the operation `documents.reindex`.
- Migrations 0009 to 0023 (see the migration files for each); `S3BlobStore.put_new` and `knowledge_hub.revisions` (`submit`, `read_verified`).

### Changed

- `search` falls back to keyword-only results on any embedding connection failure, not only a timeout, and index jobs wait out an embedding outage (retried after 60 seconds) without using attempts (plan 118).
- Default container limits are hub 3g, postgres 2g and garage 512m, and `converter_cpus` is 4 instead of a fixed 6; `KHC_MEMORY_BYTES` follows `resources.converter_memory` (the limit minus 1 GiB).
- `khctl` finds its install directory from its own location (the directory that holds `releases/`), `KHCTL_HOME` still wins, `/opt/knowledge-hub` is the fallback; `khctl setup` refuses a second install of project `knowledge-hub` on one host; `khctl rollback` swaps in the pre-upgrade `deployment.yaml` (keeping `deployment.yaml.before-rollback`) when the previous release rejects the current one; in external mode `khctl upgrade` checks the embedding service first (plan 118, p9); it refuses an install directory, or a parent of it, that is not owned by root or is writable by group or others (`khctl: <home> must be owned by root and not writable by others`), and `rollback` swaps the file only when the render fails with the configuration error (exit 2) and shows the render error (fix-4). **Upgrade note:** `khctl` refuses to run (exit 2, `khctl: <dir> must be owned by root and not writable by others`) when the install directory or any parent, by its physical path, is not owned by root or is writable by group or others, and a relative `KHCTL_HOME`. Before upgrading an install under a user-owned parent, run `sudo chown root:root <dir>` and `sudo chmod go-w <dir>` on the install directory and each parent it names.
- Search hits now carry the published revision number (plan 116).
- The panel serves the admin build of the web application instead of its own static pages (plan 115): `admin.html` on every admin route, `/assets/` without a session, `/branding/` and `GET /api/ui/config`; the Hub keys page reads `kh.api_keys` over the migrator connection, so the migrator password file is no longer used only for the migrations check.
- Index jobs carry a lease (`claimed_at`, `lease_until`, migration 0018) that the worker extends while it runs: a job whose worker died is claimed again without admin action, and `reclaim_stuck` uses the lease. A worker can be limited to job kinds or exclude some, and the new `process_revision` kind has its own lane (the main lane skips it). `kh.revision_digest` covers the content type (#111).
- `search` ranks by authority: `min_authority` (empty means all categories) replaces `min_tier`, a new `authority` list narrows the searched categories, the score weight is the category's `weight`, and the overdue decay applies to every document. Hits carry `authority`, `source`, `source_url`, `revision` and `dataset_row`. When only lower-ranked items match, the error reads `only items below <min_authority> match; repeat with a lower min_authority to see them`.
- `get_doc` of a document answers `authority`, `state`, `revision`, `revision_id`, `source`, `source_ref`, `source_url`, `policy`, `submitted_by_type`, `approved_by`, `published_at` and `derived_from` (filtered by the caller's access); records and dataset rows answer `authority` instead of `tier`. `list_stale` no longer answers `repo` and `path`; `list_groups` no longer returns `repo` and `slack_channel`.
- `usage` names its fields by authority: `outranked_t0`, `asked_for_t0`, `t3_matches` become `outranked_authoritative`, `asked_for_authoritative`, `record_matches`; `usage_events.min_tier` becomes `min_authority`.
- The job worker runs whenever the database is configured. Browser sign-in tokens (`kh:read`, `kh:write`) now only read, mark records outdated and save queries. A bad settings file or `kh.yaml` makes the new commands exit 2.

### Removed

- The server-rendered review page and its cookie, form and key code (`/review` redirects to `/reviews`), and the panel's old pages under `panel/static/` (plan 115).
- Forgejo: the `forgejo` package, the `forgejo` and `tech` steps of `kh setup` (steps are now `postgres`, `labels`, `governance`, `ollama`, `s3`), the webhook `POST /webhooks/forgejo`, Git sync, tech-repo indexing and polling, the `git_push` job kind, the metric `kh_webhook_events_total`, and Forgejo handling in `kh group`, `kh person` and `kh move`.
- Tiers: `T0`, `T0a`, `T3`, `KH_TIER_WEIGHTS`, `min_tier` and the tier columns.
- Tools: `list_repos`, `propose_doc` and `propose_doc_deletion` (documents enter only through `sync_document`).
- Commands: `kh lint`, `kh rebuild`, `kh check` (replaced by `kh reindex`) and `kh repo`; in the panel the Repos tab, `repo.add`, `repo.set`, `repo.remove`, `repo.rebuild`, `/api/repos` and the health checks `alerts` and `indexed`.
- Settings and `kh.yaml` keys: `KH_FORGEJO_*`, `KH_WEBHOOK_HMAC_FILE`, `KH_TECH_POLL_MINUTES`, `KH_SETUP_FORGEJO_ADMIN_TOKEN_FILE`, `KH_SETUP_SLACK_WEBHOOKS_FILE`, `KH_PROPOSE_MAX_BYTES`, `KH_PROPOSE_MAX_OPEN`; `forgejo_web_url`, `bot_login`, `indexer_login`, `tech_org`, `tech_repos` and the group keys `repo` and `slack_channel` are refused. Deploy examples drop the Forgejo variables and secrets and list `KH_DB_REVIEW_PASSWORD_FILE` and `KH_REVIEW_KEY_FILE` as commented secrets.
- Pilot documents (source `legacy`) and records outside datasets, deleted by migration 0017 with their chunks, the record tombstones and the Git jobs (one `retired` audit event, target `reset-0017`, holds the counts).

## [0.10.1] - 2026-12-01

### Added

- `tech_repos.<repo>.origin_url`: the https URL of the original repository of a tech repo; `kh repo add|set --origin-url` sets it (`--origin-url ""` clears it) and `kh repo list` shows it.

### Changed

- The `source_link` of a T0a document no longer points to Forgejo: it is a link into the original repository from `origin_url` (empty until `origin_url` is set), and `search` returns it as `source_url` for T0a hits. T0 and T3 are unchanged.

## [0.10.0] - 2026-11-27

### Added

- `list_groups` and `list_repos`: read-only tools (scope `kh:read`, not limited by group) that list the groups with their approvers and the indexed repos with audience and index state. An existing hub key needs a new key (`kh key`) to get them.

## [0.9.0] - 2026-11-27

### Added

- `tech_repos.<repo>.audience` (default `all`) sets the group that reads a tech repo's T0a documents; `kh repo add|set --audience` sets it, and the panel's Repos tab shows it. Changing it on an indexed repo moves its documents in place on the next sync (their ids are kept; chunks and vectors are kept when the embedder treats both groups alike).

### Changed

- `kh move` refuses a T0a document (`a T0a document moves with its repo; run kh repo set <repo> --audience <group>`); the config check of `tech_repos` names the repo whose audience is missing or archived instead of `tech_repos needs the group all`.

## [0.8.0] - 2026-11-27

### Added

- The tool `propose_doc_deletion` (scope `kh:write`, hub keys allowed) opens a pull request that deletes a T0 document; an approver merges it and the indexer then removes the document. It refuses T0a documents, a document that another item names as its replacement or successor, and a second open deletion for the same document, and it lists the documents that become current again.
- The tool `delete_records` (hub keys only) hides the records of a source that the source no longer has, by `source_ref` or prefix; sending a hidden record again with `ingest_record` restores it.
- `kh records restore` makes records that `delete_records` hid live again (administrators only).
- The setting `KH_RECORD_PURGE_DAYS` (default 30) and the purge in `kh daily`, which deletes hidden records, their chunks and S3 bodies after that time.
- The settings `KH_REVIEW_OVERDUE_HALF_LIFE_DAYS` (default 0, off) and `KH_REVIEW_OVERDUE_FLOOR` (default 0.5): `search` can weight a T0 document by how long it is past its `review_by`, decaying toward the floor, instead of the flat `KH_STALE_WEIGHT`; T0a, T3, superseded and outdated hits are unchanged. Once enabled, a document a few days overdue ranks almost as if it were current, where today it is halved at once.
- The setting `KH_DEFAULT_REVIEW_DAYS` (default 365).

### Changed

- Migration `0008_record_delete.sql`: a new column `outdated_reason`; `kh.mark_record_outdated` and `kh.move_record` are redefined, and a person's mark cancels the purge; `kh move` refuses a record that was removed from its source.
- `kh daily` prints `; records purged: N`. Upgrading needs `kh migrate`, and there is no rollback script for 0008.
- `propose_doc`'s `review_by` is optional: left empty, the file gets the proposal date plus `KH_DEFAULT_REVIEW_DAYS`, also when it edits an existing document.
- Search cursors carry the search's reference date; cursors issued before the upgrade answer `CURSOR_FOREIGN` once.

## [0.7.1] - 2026-11-26

### Added

- Releases: the GHCR image is also built for linux/amd64 (under QEMU on the arm64 runner), and one tag `X.Y.Z` serves both platforms. The release dry run smoke-tests both images, and the real run checks that the pushed index holds both. The `release.yml` change reaches `main` as a protected-change pull request.

## [0.7.0] - 2026-11-23

### Added

- Structured datasets owned by the hub: migration `0007_datasets.sql` (catalog, a typed table per dataset in schema `kh_data` with forced row-level security, saved queries, sync state and BI role mapping) and the `kh dataset` commands (`create`, `add-column`, `rename-column`, `drop-column`, `set-flags`, `set-choices`, `set`, `import`, `list`, `show`, `bi-role`).
- Six tools: `list_datasets`, `query`, `save_query`, `upsert_rows`, `delete_rows` and `finish_sync` (the write tools are for hub keys only), with four settings `KH_QUERY_TIMEOUT_MS`, `KH_QUERY_MAX_ROWS`, `KH_DATASET_HISTORY_DAYS` and `KH_BI_ENABLED`.
- One T3 search hit per dataset row, with a `row` id that `get_doc` opens as `row:<dataset>:<uuid>`; `get_doc` answers `id must be doc:<uuid>, rec:<uuid> or row:<dataset>:<uuid>` for a malformed id.
- Opt-in dataset history, read with `query(as_of=...)` (a plain date means midnight UTC) and purged by `kh daily`.
- Read-only per-group BI database logins (`kh dataset bi-role`, off unless `KH_BI_ENABLED=true`), and `kh setup plan` lines for them.
- The panel's Datasets tab.
- `docs/guides/feeds.md`, a guide to feeding a dataset from n8n with the Salesforce reference recipe.
- `deploy/backup-kh.sh` also dumps the dataset catalog, saved queries, sync state, BI mapping and every table of `kh_data`.

### Changed

- Upgrading needs the NOLOGIN role `kh_bi` before `kh migrate`: run `kh setup apply --only postgres` with `KH_SETUP_PG_ADMIN_DSN_FILE`, or create it as an administrator. There is no rollback script for 0007.
- `ingest_record` refuses a `source` that starts with `dataset:`; `mark_record_outdated` and `kh move` refuse dataset row records.
- `kh daily` prints one more count: `; dataset history rows purged: N`.
- Documentation: the panel has six tabs, and the README, design, configuration, runbook and deployment guide describe datasets and BI access.

### Fixed

- `kh group remove` and `kh setup apply --prune` refuse a group that still owns saved queries, dataset syncs, BI roles or dataset rows (`group <g>: still used by ...`) instead of failing with a database error.
- `kh dataset bi-role drop` removes a mapping whose database role is gone, as after a restore into a new cluster.
- The panel accepts at most 50 choices for a dataset column.
- The runbook's restore steps hand the restored `kh_data` tables back to `kh_migrator`, and the design doc describes what `kh_app` sees of `datasets` and `columns`.

## [0.6.1] - 2026-11-20

### Changed

- **Breaking:** `move_item` is no longer an MCP tool. Move an item with `kh move` or the panel's "Move an item" form; an old OAuth token loses it at its next call, and `kh key create --tools move_item` now gives `key: unknown tool move_item`.
- **Breaking:** `ingest_record` is for hub keys only (n8n). Claude connectors lose it at their next call and any other caller is refused with `this tool is available to workflows only`. The default OAuth scopes stay `kh:read kh:write`; `kh:write` now covers `propose_doc` and `mark_record_outdated`.
- Documentation: new `docs/guides/deployment.md` (components and dependencies, secrets, where each command runs, scheduled jobs, first deploy, verify and upgrade). The runbooks, the configuration reference, the design notes and the compose example are corrected against the code, and the one-off rollout notes of 0.4.0 and 0.5.0 are removed from the runbook.

### Added

- `kh move ID --from G --to H --by EMAIL` moves a record or a document between groups; only an administrator (`admins` in `kh.yaml`) may, and exit 3 says a document's removal pull request still has to be opened.
- The panel's Pipeline tab has a "Move an item" form that runs `kh move` as the signed-in administrator.
- `kh check` ends the audience-drift line with `; run kh rebuild --repo <repo>`.

### Fixed

- After a repo is reassigned to another group, stored documents kept the old group until the file changed; the next sync or `kh rebuild --repo` now reads them again under the new group.
- With the http embedder, a search sent its query out even when a group it covered may not be embedded; it now runs on full text only and each `similarity` is null.

## [0.6.0] - 2026-11-19

### Added

- App wiring of authentication: `BearerResolver` (hub keys and OAuth access tokens, scope-limited tool allowlists, audiences from the live membership), `PublicHostGuard` (404 for non-public paths on the public host), `build_deps` building the OAuth stack when configured, and a membership refresh task in the app lifespan.
- OAuth routes (`oauth/routes.py`, `oauth/consent.py`): hub-owned authorization-server and protected-resource metadata, the SDK routes with limiters on `/register` and `/authorize`, `/oauth/callback` and `/oauth/consent`, and the consent page with its security headers. App wiring arrives in a later phase.
- OAuth authorization flow (`oauth/flow.py`): the upstream callback, the consent ticket and decision, and single-use authorization codes. The routes arrive in a later phase.
- `kh setup` and the admin commands build Forgejo teams from the effective membership (static plus directory snapshot); directory people without a Forgejo account or with a different account email are left out and reported, and a missing or stale snapshot prints `! directory: ...`.
- Google directory provider (`directory/google.py`): Directory API with domain-wide delegation, two read-only scopes, no Google client library.
- Keycloak directory provider (`directory/keycloak.py`): client-credentials token, group lookup by name or path, direct members (subgroups optional), and a `kh-test` realm fixture for a live test.
- Hub keys for workflows: `kh key create|list|revoke` (`auth/keys.py`, `auth/keys_cli.py`), keys `khk_<id>.<secret>` bound to one group and a tool list, and a tool allowlist in `tool_guard` that refuses a tool outside `Caller.tools` with `this credential may not call this tool`. The request path that accepts these keys arrives with the caller middleware.
- `directory/store.py`: the directory snapshot store, `MembershipCache` (fails closed to the static membership when the snapshot is missing, of another provider or older than `max_stale_seconds`) and `load_membership`; the gauge `kh_directory_snapshot_age_seconds`.
- `oauth/provider.py`: `HubAuthProvider`, the MCP SDK authorization-server provider (client registration with the redirect allowlist, authorize, single-use codes, hashed access and refresh tokens, refresh rotation with reuse detection, family revocation). The routes and the callback arrive with later phases.
- Migration `0006_identity.sql`: tables and `SECURITY DEFINER` functions for hub keys, the OAuth server state and the directory snapshot, and `deploy/rollback-0006.sql` to undo it. `kh daily` purges expired OAuth state through `jobs/daily.py` `purge_identity`.

- `kh directory sync [--once | --every N] [--accept-change]`, `plan`, `people [--json]` and `show` (`directory/sync.py`, `directory/cli.py`): the separate sync process that fetches directory groups, refuses a snapshot whose user count shrinks or grows too much (exit 3) and stores it as `kh_indexer`. `kh daily` also purges expired OAuth state and prints `identity rows purged`.

- The hub is its own OAuth authorization server with a consent page, and signs people in at an upstream OIDC provider through `KH_PUBLIC_URL` and `KH_OIDC_*`. Claude connects with OAuth; see `docs/guides/runbook-identity.md`.
- Directory groups from Google or Keycloak: providers `google` and `keycloak`, `kh directory sync|plan|people|show` and the `directory` keys of `kh.yaml` (`directory` and `groups.<g>.directory`). The sync runs as a separate service, `knowledge-hub-directory`, in `deploy/compose.example.yaml`.
- Hub keys for workflows: `kh key create|list|revoke`.
- Migration `0006_identity.sql`, applied by `kh migrate` or the postgres step of `kh setup apply`. `deploy/rollback-0006.sql` undoes it; run it before an older image is started.
- `docs/guides/runbook-identity.md`: sign-in, directory, hub keys and the move off PrivacyFence.

- Admin panel: `kh panel serve [--port 8081]`, a separate process of the same image with sign-in through the panel's own OIDC client (`KH_PANEL_*`), five tabs (Groups, Labels, Repos, Pipeline, Health), Preview and Apply for every change of labels, groups, people and technical repos through the existing admin commands, per-group figures, and health checks. See the runbook, "Admin panel".
- `admins` key in `kh.yaml`: lower-case emails of the panel's administrators (at most 50); not editable through the panel and ignored by the restart check.
- `kh rebuild --repo R --queue`: queue the sync of one repo for the hub's worker instead of running it in the process.
- `--if-sha256 HEX` on the admin commands (`kh label|group|person|repo`): refuse when `kh.yaml` changed since a preview; every command also checks the file again before it commits.
- The `knowledge-hub-panel` service and its secrets in `deploy/compose.example.yaml`.

### Changed

- `kh serve` and `kh directory sync --every` exit with code 75 when `kh.yaml` changes validly (a restart policy starts them again; set `KH_CONFIG_WATCH_SECONDS=0` to switch it off, default 10), so a change no longer needs a restart by hand. `/healthz` still answers `ok` and gains the header `X-KH-Config-Digest`. The drain on shutdown is 60 s.
- `kh.yaml` gains a `directory` section and `groups.<g>.directory` lists; `groups.<g>.approvers` may be empty when the group has directory approvers. New settings `KH_PUBLIC_URL`, `KH_OIDC_*`, `KH_OAUTH_*` and `KH_DIRECTORY_*` are read and validated.
- `/mcp` callers are now identified by a single bearer-token middleware (`auth/middleware.py`); a refused request is a 401 with a `WWW-Authenticate` header, also for GET and DELETE. The replay table `kh.claim_jti` and function `kh.claim_seen` are dropped by migration 0006. The metric `kh_claim_rejections_total` is renamed `kh_auth_rejections_total`. The `list_audiences` tool is removed, and the hub no longer builds the PrivacyFence claim verifier (`KH_PF_*` settings are no longer required).
- `groups.<g>.approvers` may be empty when the group has directory approvers; `kh setup` reads the effective membership (static plus directory snapshot) and prints new `i account` and `! directory` lines; `kh daily` purges identity rows instead of claims; the metric `kh_claim_rejections_total` is renamed `kh_auth_rejections_total`.

### Added

- `knowledge_hub.oauth.upstream`: the OIDC relying party for the upstream identity provider (discovery, PKCE, code exchange, strict ID-token validation: signature algorithm and key binding, issuer, audience, nonce, verified email, allowed and hosted domains). It is not wired into the app yet.

### Removed

- The PrivacyFence integration: the claim verifier and replay cache modules, the `KH_PF_ISSUER`, `KH_PF_AUDIENCE` and `KH_PF_JWKS_URL` settings (a leftover `KH_PF_*` variable is ignored), the audience-count limits in `kh.yaml` validation, the `pf-kh` network and `KH_PF_*` variables of `deploy/compose.example.yaml`, and `deploy/privacyfence-upstream.example.yaml`. `kh daily` no longer purges claim rows.
- Operators: move n8n workflows to hub keys and Claude to the hub connector before or right after the deploy; PrivacyFence-minted tokens and its connector stop working at the deploy.
- PrivacyFence: the claim header and verifier, the tool `list_audiences`, `KH_PF_ISSUER`, `KH_PF_AUDIENCE`, `KH_PF_JWKS_URL`, `deploy/privacyfence-upstream.example.yaml`, the `pf-kh` network of the compose example, PrivacyFence's audience-table limits and the replay table dropped by migration `0006`.

### Security

- The hub now serves a public OAuth surface (`/mcp`, `/authorize`, `/token`, `/register`, `/revoke`, the two `.well-known` documents, `/oauth/callback`, `/oauth/consent`); other paths answer 404 on the public name. The directory sync uses a service account with two read-only Google scopes (`admin.directory.group.member.readonly`, `admin.directory.user.readonly`).

- `kh repo list|add|set|remove`: edit the technical repos (`tech_repos`) of `kh.yaml` and apply the change; `remove` deletes the repo's indexed documents.
- `tech_repos.<r>.dirs`: the directories whose `.md` files are indexed (default `[docs]`); the root `CLAUDE.md` is always indexed.

## Older versions

Versions 0.5.1 and older are in [the changelog archive](docs/reference/changelog-archive.md).
