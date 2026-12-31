# Plan #163: staged document processing and verified retrieval

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** An administrator describes processing in named profiles in `kh.yaml`, with Docling's own option names, and checks them with `kh processing validate`, `catalog` and `effective`. One stage can be repeated without new OCR (`kh processing rederive`, `reassess`, `reindex`). A policy can ask for a second reading by a local model; it waits in a queue (`kh enhancement status`, `pause`, `drain`) and gives a candidate that an approver compares, promotes or rolls back. A policy may allow automatic promotion when every named proof is stored; the default is a person. Search hits and reads say `not_assessed`, `clear`, `uncertain` or `failed`, with reasons and pages.

**Scope:** Docling moves to 2.159.2 with pinned models. Recognition, assessment, chunking, index and promotion become separate stored results. Existing installations keep their present conversion path; the upgrade reprocesses nothing and turns nothing on. New: approving a converted document waits until its index is ready. The checks find doubt; they repair nothing and "clear" is not a proof. Starting the model server, a verifying model, the live upgrade and tests with private documents are not included. Descriptions of pictures by the present picture gate work only with the present conversion path. Issues 161 and 162 stay open.

**Security:** Profiles cannot set addresses, paths, code, downloads or limits; a separate file of the operator does. Full pages leave the converter only through a new gate to one approved endpoint. For local-only groups seven conditions must hold; pictures stay refused as today. A router's own routing cannot be proven by the hub and needs a recorded statement of the administrator.

**Performance:** Kept indexes need about twice the chunk storage of a converted document. The second converter needs its own memory while enhancement is on.

**Review focus:** the option rule that is open by type (3.6); publication and index in one transaction, and approvals that wait during an embedding outage (3.7); promotion rules (3.9); full pages of local-only groups (3.10).

## 1. Goal

A converted document is read once, checked, cut into passages, indexed and published in steps that are stored and repeated on their own. Doubt about a table, a control or a character stays visible from the check to the answer of an assistant. Administrators can use what Docling offers without a new Knowledge Hub setting for each option, and can add a slow, better local model without risking what is published ([issue 163](https://github.com/tkcs-lab/knowledge-hub/issues/163)).

Two definitions of done are kept apart. **Implementation done**: all phases merged into the feature branch, every runnable check passed, reviews without an open blocking finding, limits and manual items listed. **Production accepted**: items ma1 to ma5, which only the owner can do.

**Before this plan is run** the owner reviews it as a whole (section 5, Owner review). After that one `implement` call runs all phases; none needs a person.

## 2. Current state

- The converter does everything in one call: `src/kh_convert/worker.py` builds hard-coded pipeline options, converts, repairs tables and text with its own rules and returns Markdown and chunks. A new serializer needs new OCR.
- One hash stands for the converter, its models, the table rules and the normalization (`src/knowledge_hub/processing/config.py`). A change of an unused model changes it.
- `kh.rendition_ready` publishes and then queues `index_document` (`src/knowledge_hub/migrations/0028_text_check.sql`). Until that job ran, reads give the new text and search the old one.
- `kh.revision_view` shows the newest rendition and `kh.publish_revision` accepts any passed one (`0026_trust_zone.sql`, `0028_text_check.sql`). A second result of another kind would replace what an approver looks at.
- Quality is `passed`, `degraded` or `failed`, plus `table_uncertain` per chunk. "Nothing was checked" and "nothing was found" look alike.
- Job retries stop after five attempts within minutes (`src/knowledge_hub/indexer/worker.py`). A model server that is off for a night would fail every job.
- `kh-vlm-gate` sends single pictures and is refused for local-only groups. No path exists for full pages.
- A purge keeps the document row (`0031_admin_purge.sql`), so new tables are not emptied by a cascade.
- Docling is 2.156.0. In 2.159.2 a misspelled option is ignored without an error, and an option group given as a map loses its class (tried on 2026-12-31), so the check must be ours.
- Issues 161 and 162 have plans that were never merged. Both add more repair rules to the converter; their fixtures and findings are used here (section 5).


## 3. Design

### 3.1 Principles

1. Recognition, evidence and assessment, derivation (serialization and chunking), index building and promotion are five separate steps. Each step reads immutable input, writes one immutable output and has its own identity. A step repeats without the steps before it.
2. Docling's public interfaces do the document understanding. Knowledge Hub adds thin adapters, detection of doubt, and governance. No new rule may move, invent or repair a value.
3. Doubt is data. "Not assessed", "clear under the stated checks", "uncertain" and "failed" are four different answers from the database to the MCP result; an unknown is never shown as clear.
4. The hub never trusts the converter or a model. Publication stays in Postgres definers.
5. An upgrade changes no behaviour until an administrator selects a new profile or enables enhancement.

### 3.2 Decisions and the alternatives compared

| # | Decision | Alternatives compared | Why |
|---|---|---|---|
| A1 | New tables `kh.recognitions`, `kh.assessments`, `kh.index_builds`, `kh.staged_chunks`; `kh.renditions` stays and becomes the derived result of one recognition (`recognition_id`, null for old rows) | (a) more columns on `kh.renditions` only: one row still mixes OCR and chunking, so a serializer change needs a new recognition; (b) replace `kh.renditions` by new tables: rewrites every governance definer, the review page and all old rows | The rendition is already "the text a person approves"; approval, citations and the review page keep binding to it. Old rows stay readable and mean "legacy, not assessed" |
| A2 | Identity by stage fingerprints (3.4) | one hash over everything (today) | A serializer change must not repeat OCR; a new embedding model must not repeat chunking |
| A3 | Converter stage contract v2 beside v1, chosen by capability (`GET /v2/info`) | (a) change v1 in place: a new hub with an old converter breaks during an upgrade; (b) new parameters on `/v1/convert`: cannot take a stored document back in | v1 stays for the legacy profile and for mixed versions |
| A4 | Profiles are declarative and resolved against Docling's own option models inside the converter | (a) a Knowledge Hub field per option: the narrow whitelist the owner refused; (b) free YAML handed to Docling: Docling ignores unknown keys silently and its base-typed fields lose the subclass | Checked on 2.159.2: `PdfPipelineOptions(do_ocrr=True)` is accepted in silence, and a dict for `ocr_options` becomes the base `OcrOptions`, which no engine accepts. So the resolver walks the models itself |
| A5 | Every option of the catalogued models can be set; bounded numbers are open at once; switches, fixed words, texts and structures after a recorded review of the field, which is not a Knowledge Hub setting; dangerous classes never (3.6) | (a) a list of allowed options: the refused whitelist; (b) open unless the name looks dangerous: the review found upstream fields such as `model_filename` and `recog_network` that no name rule catches | Every reviewed option works without code of its own, and an upgrade names the few new fields to review; nothing that can hold a path, address or code opens unseen |
| A6 | The chunks of a build are written once into `kh.staged_chunks`, a table no normal statement reads. `kh.chunks` is only the projection of the active build; one internal definer, `kh.activate_build`, replaces it in the transaction that moves the pointer. It costs about twice the chunk storage for kept builds | (0) move rows between the two tables: old chunks have no build to move to; (a) a flag on `kh.chunks`: every reader must remember the filter, one miss leaks a candidate; (b) build after publishing (today): the text and the index disagree until the job ran | Fail-safe isolation and one atomic switch |
| A7 | Enhancement has its own durable table, lane and converter instance | reuse `kh.index_jobs`: five attempts then failed, no pause, no waiting for a runtime; one converter: a long model run blocks native conversion (one conversion at a time) | An offline runtime must neither spin nor fail, and native work must not wait |
| A8 | A separate gate `kh-docvlm-gate` for full pages, with its own token, route and network | widen `kh-vlm-gate` and its `local_only` rule | The picture rule stays as strict as it is; full pages need stronger conditions (3.10) |
| A9 | The gate talks to one administrator-approved private endpoint. Bifrost with a local provider is preferred when the conformance probe passes; otherwise the local model server directly | Bifrost always; direct always | See 3.10: the DocLang output depends on two request parameters and unmodified special tokens; the probe decides, not an assumption |
| A10 | Checks run in the converter as content-free measurements; the verdict is computed in the hub | verdict in the converter | The hub does not trust the converter, and a new verdict version needs no converter run |
| A11 | Authored Markdown and plain text keep today's path | move them to builds too | They have no recognition and no candidates; their index job already replaces chunks in one transaction. The short delay after publication stays and is written down |

### 3.3 Data model

All new tables use `FORCE ROW LEVEL SECURITY` and `kh_migrator_all`, and reference `kh.documents (id) ON DELETE CASCADE`. `EXECUTE` of every new function is revoked from `PUBLIC`. The worker role gets no more than it needs:

| Table | `kh_indexer` | `kh_app` | `kh_review` |
|---|---|---|---|
| `kh.recognitions`, `kh.index_builds`, `kh.staged_chunks`, `kh.enhancements` | select, insert, update, delete | select on the recognition that the active rendition of a readable document names; `kh.staged_chunks` only as in 3.9 | through definers |
| `kh.assessments` | select, insert | select for the active rendition of a readable document | through definers |
| `kh.promotions` | select (written by definers only) | none | through definers |
| `kh.index_identity` | select, insert, update (only a process with `KH_WORKERS` writes it) | none | none |
| `kh.candidate_grants`, `kh.enhancement_control` | select (written by migrator definers only) | none; one boolean definer answers whether the caller holds a grant | none |

- **`kh.recognitions`**: `id`, `document_id`, `sha256` (original), `fingerprint`, `attempt`, `kind` (`native`, `enhanced`, `legacy`), `profile`, `effective` jsonb (redacted effective configuration), `versions` jsonb (Docling, core, parse, models with revisions, OCR engine and data), `state` (`running`, `succeeded`, `partial`, `failed`), `pages` jsonb (per page outcome, numbers only), `diagnostics` jsonb (never content), `artifacts` jsonb (`document`: native Docling JSON), `created_at`, `finished_at`; unique `(document_id, sha256, fingerprint, attempt)`. Only a `succeeded` row is reused by itself; after `partial` or `failed` the next request makes a new attempt. A trigger refuses a change of a finished row.
- **`kh.renditions`** gains `recognition_id` null, `derived_fingerprint` null, `origin` (`native`, `enhanced`), set by a trigger from the kind of the recognition, never by the caller. For new rows `config_hash` is `sha256(recognition fingerprint | derived fingerprint | text gate)`, so the unique key and every definer stay valid.
- **`kh.assessments`**: `id`, `rendition_id`, `recognition_id`, `quality_version`, `outcome` (`clear`, `uncertain`, `failed`), `checks` jsonb (list of `{check, version, outcome, reason, locators}`), `created_at`; unique `(rendition_id, quality_version)`; insert only. A rendition without a row is `not_assessed`; that word is never stored.
- **`kh.index_builds`**: `id`, `document_id`, `rendition_id`, `fingerprint`, `audience`, `embedded` (whether the group may be embedded), `embedding_model`, `dimension`, `chunks`, `state` (`building`, `ready`, `active`, `retired`, `failed`), `job_id`, `created_at`, `activated_at`; unique `(rendition_id, fingerprint, audience, embedded)`; partial unique index: one `active` per document. A retry sets a `failed` build back to `building`.
- **`kh.staged_chunks`**: the columns of `kh.chunks` a build needs plus `build_id` (cascade); a trigger refuses any change after the build is `ready`, and activation compares the number of rows. `kh_app` reads a row only when `kh.staged_visible(build_id)` holds: a definer that reads the document's **current** group and state, `kh.can_read` for it, and an unexpired grant whose person is the caller (`kh.caller_sub() = 'u:' || email`; hub keys and administrators never match).
- **`kh.index_identity`**: one row with the embedding provider, model, dimension and index schema version, written by the worker before its first job (without a row no build fits), so a definer can tell whether a build is current.
- **`kh.policies`** gains `processing`, `enhancement`, `enhancement_profile`, `provisional`, `verification`, `promotion`, `auto_requires`, written by `kh setup` from `kh.yaml`. `processing` is null by default: a document takes its policy's profile, else `defaults` for its content type, else `legacy-v1`.
- **Foreign keys.** Assessments and builds go with their rendition, staged chunks and grants with their build; a rendition refers to its recognition without a cascade, so a purge deletes renditions first and recognitions after.
- `kh_app` reads a rendition of a readable document when it is the active one, when its origin is `native` (as today, so the history of a document keeps working), or when it was active before (`superseded`). An enhanced rendition that was never active is invisible.
- **`kh.profile_state`**: per profile and content type the problems and the redacted effective configuration, with the recognition and derived fingerprints, and one row with the catalogue; written by the hub at start and by the job `validate_profiles`. A profile that a policy names as its enhancement profile, or that uses the `vlm` pipeline, is resolved by the enhancement converter when one is configured, every other profile by the native one; without an enhancement converter its row holds the problem `enhancement_disabled` and no fingerprint. A request for an enhancement and a preview read the fingerprints there and refuse with `profile_not_resolved` without them. The panel reads this table and queues the job, so it gets neither the converter's token nor its network. `kh_indexer` may select, insert, update and delete, no other role. The findings of a candidate are read through a definer that checks the grant or the approver.
- `kh_bi` and `PUBLIC` get no right on any new table or function. The worker role can still insert a false assessment, as it can write chunks today; this is an accepted remainder (O3).
- **`kh.enhancements`** (3.8), **`kh.enhancement_control`** (one row: `admission`, `paused`, `note`, `updated_by`, `probe` jsonb with `passed`, `code`, `configuration_hash`, `route_hash`, `checked_at`; written by migrator definers only, each write with an audit event), **`kh.candidate_grants`** (`build_id`, `email`, `granted_by`, `expires_at`), **`kh.promotions`** (append-only: document, from and to rendition and build, action `promote`, `reject` or `rollback`, rule or person, evidence snapshot, time).

### 3.4 Fingerprints

Canonical JSON (sorted keys, no spaces, UTF-8, floats by `repr`, sets sorted) hashed with SHA-256:

| Fingerprint | Input |
|---|---|
| recognition | contract major, content type, pipeline, resolved recognition options after presets and defaults, Docling, docling-core, docling-parse and docling-ibm-models versions, identity and revision of each model **used by that profile**, OCR engine version and data hashes, page cap |
| derived | recognition-independent: serializer, chunker, tokenizer identity and hash, token budget, normalization version, docling-core version |
| index | chunk artifact hash, embedding provider and model, dimension, index schema version |
| assessment | `quality_version` (integer), check set version, verifier identity when used |

The security policy file and the converter instance are not part of any fingerprint. Secrets, URLs, tokens, timeouts, batch sizes and other values that cannot change the output are left out; the resolver returns them in a separate `operational` part. A changed unused model does not change a fingerprint. The gate route is represented by the attested model identity, never by its address.

### 3.5 Stage contract v2 (converter)

Framed bodies both ways: 8-byte big-endian manifest length, a JSON manifest (at most 1 MiB, depth 32, no duplicate keys, no NaN) and the binary parts in manifest order, each with name, size and SHA-256. Part names are fixed per route, at most four, none twice; every size is checked against its cap before anything is allocated, the sizes must add up to the body, and nothing may follow. Standard library only; no multipart parser is added. Compressed parts are read through one bounded streaming decompressor (output cap 512 MiB for a native document, 128 MiB for chunks; a truncated stream and trailing data are errors), which also replaces the unbounded reads of the hub.

| Route | In | Out |
|---|---|---|
| `GET /v2/ready` | | whether the approved route answers now, and the configuration hash of the gate |
| `POST /v2/probe` | | runs the conformance probe of 3.10; codes and hashes only |
| `POST /v2/jobs/{id}/lease` | | renews the permission of a running job |
| `DELETE /v2/jobs/{id}` | job id sent with the request | kills the running child of that id |
| `GET /v2/info` | | contract, stages, formats, versions, model inventory with revisions, catalogue hash, limits |
| `GET /v2/catalog` | | the option catalogue: per format, stage and `kind` the JSON schema, presets, defaults, and the closed fields with their reason |
| `POST /v2/resolve` | profile (JSON) | effective configuration (redacted), the fingerprints' inputs, `sends_pages`, or errors `[{path, code, message}]` |
| `POST /v2/recognize` | original, profile | native Docling JSON, per page outcomes, diagnostics |
| `POST /v2/derive` | native Docling JSON, profile | Markdown, chunks with exact token counts |
| `POST /v2/evidence` | original, one or two native documents | measurements with locators, no text |

`derive` and `resolve` import no recognizer. `recognize`, `derive` and `evidence`, decompression included, each run in the watched and killed child process of v1, never in the service process. `recognize` has one slot, the light stages have their own; a busy answer (429) costs the job no attempt. A native document whose image addresses are not `data:` URIs is refused.

**A job that sends pages needs a living permission.** The hub renews its lease at each heartbeat, after the full check of 3.10. The converter kills the child when the last renewal is older than 90 seconds or the caller's connection is gone, so a dead worker cannot leave a child that keeps sending pages. A heartbeat that cannot read the database counts as permission removed.

 **No content in diagnostics.** Docling writes parts of model answers into its log and its error texts (checked in 2.159.2). In v2 the child drops the records of `docling`, `pydantic` and `urllib3`, its error output is only counted, and each Docling error becomes a fixed code with a page number; `error_message` never leaves the child.

The hub validates every answer with strict models, checks each hash, and recomputes nothing it cannot verify: it requires `normalize(text) == text` for each chunk, so the token counts of the converter are the counts of the stored `embed_text`.

### 3.6 Profiles, discovery and the security boundary

A profile is data in `kh.yaml` under `processing.profiles`:

```yaml
processing:
  defaults: {application/pdf: native-quality, image/png: native-quality}
  profiles:
    native-quality:
      extends: native-standard          # a built-in named preset
      recognition:
        application/pdf:
          pipeline: standard
          options:                      # Docling's own names, checked against Docling's own models
            images_scale: 2.0
            extract_form_fields: true
            form_field_keying: geometric
            heading_hierarchy_options: {enabled: true}   # no Knowledge Hub field exists for this
            ocr_options: {kind: tesseract, lang: [hun, eng], mode: auto}
            layout_options: {kind: layout_object_detection, preset: layout_egret_large}
            table_structure_options: {kind: docling_tableformer_v2}
          backend: {enforce_same_font: true}
      derivation:
        chunker: {kind: hybrid, merge_peers: true, repeat_table_header: true, max_tokens: 512}
        serializer: {kind: chunking, table: markdown, params: {compact_tables: true}}
        tokenizer: {id: bge-m3}
    granite-full:
      recognition:
        application/pdf:
          pipeline: vlm
          options:
            images_scale: 2.0
            vlm_options:
              preset: granite_docling_v2_2b
              engine_options: {engine_type: api}
              model_spec: {max_new_tokens: 16384, temperature: 0.0}
      derivation: {extends: native-quality}
```

**Resolution.** (1) merge `extends`; (2) walk the value with the upstream model: a key that is not in `model_fields` is `unknown_option` with its path; (3) a base-typed field needs `kind` (or `engine_type`), looked up in the map of concrete subclasses; an unknown kind is `unknown_kind` with the known ones listed; (4) `preset` calls the upstream preset registry; (5) the security filter; (6) upstream validation, errors mapped to profile paths; (7) availability: the engine is registered, its models are in the inventory, the platform can run it, the format takes that pipeline (`unsupported_combination` otherwise, for example `vlm` for DOCX); (8) the redacted effective configuration and the fingerprints. Resolution happens on validation, on start and on each job; a job never runs with an unresolved profile.

**Which options are open.** The decision is made per field, at any depth, from its type:

| Type of the field | Rule |
|---|---|
| Number | open at once; numbers that cost memory or time obey the ceilings below |
| Switch, enumeration or fixed word | open once it is in `REVIEWED_SWITCHES`; all of 2.159.2 are reviewed in this plan's run. The most dangerous switches (`enable_remote_services`, `allow_external_plugins`) sit on an ordinary pipeline model, so no kind of model is exempt |
| Text, list, map, tuple, `Any` | needs a recorded class in `kh_convert/profiles/classes.py`: `open`, `typed` (a key table with types, for example for `generation_config`, `extra_generation_config`, `extra_processor_kwargs`, `rapidocr_params`), or `closed` with its reason |

A field without a needed class answers `unclassified_option` and fails the classification test, so an upgrade shows the work instead of hiding it. The catalogue lists every closed field with its reason. The closed classes, all owned by the administrator's security policy or always off:

| Class | Examples in 2.159.2 |
|---|---|
| Addresses, headers, credentials | `url`, `headers`, `headers_allowed_origins`, `grpc_metadata`, `grpc_channel_args`, `grpc_use_tls`, `params`, `password`, `source_uri` |
| Commands, paths and file names | `tesseract_cmd`, `path`, `artifacts_path`, `model_storage_directory`, `model_filename`, `*_model_path`, `layout_file` |
| Code loading | `allow_external_plugins`, `trust_remote_code`, `model_impl`, `recog_network`, `custom_stopping_criteria`, `tikz_engine*`, experimental kinds |
| Fetching | `enable_remote_services`, `enable_remote_fetch`, `enable_local_fetch`, `fetch_images`, `render_page`, `download_enabled` |
| Models that are not provisioned | `repo_id`, `default_repo_id`, `revision` outside the inventory |
| Whole kinds | KServe engines, and the options of formats the hub does not accept (LaTeX, EBCDIC, XBRL, audio, video) |

**Ceilings.** The security policy caps `document_timeout`, threads, `images_scale`, OCR `scale`, batch and queue sizes, `parser_threads`, `concurrency`, `max_image_pixels`, `max_new_tokens`, pages and archive sizes. A higher value is refused with `over_limit`, never reduced in silence.

**One way out only.** An API engine is accepted in one place: `vlm_options` of the `vlm` pipeline. Code, chart, layout, OCR and picture options with an API engine are refused. The resolver returns `sends_pages`; the hub makes the full check of 3.10 for every job where it is true, whether the profile is a base profile or an enhancement. The native converter's security policy forbids it altogether.

**Security policy.** `KHC_SECURITY_FILE`, rendered by `khctl` from `deployment.yaml`, read-only in the converter: approved gate route, model inventory path, caps, and whether the VLM pipeline is available. No profile, document or API call can change it. A profile that asks for something it forbids fails with `forbidden_by_policy` and the path.

**Models.** `convert/models.json` pins each model by repository, commit and file hashes; the build downloads exactly those and fails on a difference. More models come from a read-only directory with the same manifest format, whose hash the security policy names; the service verifies the files at start and accepts only safetensors, ONNX, JSON and tokenizer files. Nothing is downloaded at run time. The Python packages of the image are installed with hashes. Docling's presets name the revision `main`; the resolver replaces it by the pinned commit.

**Text made by a model.** When a profile lets a provisioned local model describe pictures or charts, the derivation always adds today's marker "AI-generated, unverified" to that text. Picture descriptions through the present picture gate exist only with `legacy-v1`: `kh processing validate` prints `picture_descriptions_not_available` for a policy whose group uses them and which selects another profile.

**Built-in presets.** `legacy-v1` (today's converter path, custom table and repair code included, for comparison and unchanged upgrades), `native-standard` (upstream only: default layout, TableFormer, Tesseract, form extraction, Markdown table serializer), `native-quality` (Egret large, TableFormer V2, Tesseract best data, 2.0 scale), `granite-full` (VLM). `kh processing profiles|catalog|show|validate|effective` and the panel read the same resolver.

### 3.7 The pipeline in the hub

`process_revision` becomes a resumable sequence. Each step looks for its finished output by fingerprint first:

1. **recognize** (skipped when a `succeeded` recognition exists), stores the native document;
2. **derive** (skipped when the rendition exists), then the text gate of today (`integrity.py`);
3. **assess**: evidence from the converter, verdict in the hub;
4. **build**: embeds into `kh.staged_chunks`;
5. **ready**: `kh.rendition_ready` decides, publishes and switches.

A crash after any step repeats only the open one. With `legacy-v1` steps 1 to 3 are the v1 call and today's quality rules; steps 4 and 5 are the same for all.

**Atomic visibility.** `kh.activate_build(document, revision, build)` is internal (no role may call it): in one transaction it marks the old build `retired` and the new one `active`, deletes the document's rows of `kh.chunks` and inserts those of the build under the revision that is published now, after the publication, so the owner trigger copies the current labels, authority and group. Every other definer uses it. It raises an error unless the document is `published` at that moment, so nothing can write chunks for a draft or a withdrawn document. The transaction that stores staged rows locks the document first and stores nothing when it was withdrawn, purged or moved to another group since the build began.

`kh.rendition_ready` first applies all of today's checks. When it would publish or activate, it needs a build of that rendition in state `ready`, `active` or `retired` that fits the document's current group and `kh.index_identity`; without one it queues `build_index` and answers `awaiting_index`. A metadata-only revision and one that restores an authority reuse the active build and get their chunks rewritten under the new revision. It does not replace a text that a promotion or a rollback made active for the same original: a new native result is `held` with the reason `promoted_text_active` until an approver takes it with `kh.promote_candidate`, which accepts such a native rendition of the published original under the same checks; `kh.revision_view` then returns the newest usable native rendition that is neither active nor rejected as `candidate`, with its origin. The automatic definer never takes a native rendition. Search sees the old text or the new text, never a mix. 

**Refreshing an index is not publishing.** `kh.refresh_active_build(build)` (for `kh_indexer`) takes the document's advisory lock and row, then acts only when the document is `published`, its published revision has the same original as the build's rendition, and the build belongs to the rendition that is already active and fits the group and the index identity. Otherwise it changes nothing and answers `none`. It ignores the quality state and origin of that rendition, publishes nothing and calls `kh.activate_build`, also when the build is already active, so `kh reindex` repairs lost chunks. The job `build_index` ends with it for the active rendition, with the automatic rule of 3.9 for an enhanced one, and with `kh.rendition_ready` otherwise. A job `index_document` that exists for a converted document, for example from the old release, runs as `build_index` and is never dropped. `kh.publish_revision` for a processed revision needs the same and otherwise answers `P0K17` (index not ready); a publication that a policy holds (3.8) answers `P0K18` with the reason. The review service then queues the build in its own transaction and the page says "The index of this text is being prepared. Try again in a moment."

Builds are made for every passed or degraded rendition, so an approver normally never sees that. After the upgrade a pass at the start of the hub queues builds, without conversion, for pending revisions that already have a usable rendition; it can run any number of times. During an embedding outage an approval of a converted document therefore waits, which is new; the reason is that approving without an index would publish a text that search cannot find or, worse, finds in its old form (owner decision O4).

Documents published before the upgrade have chunks without a build. They stay as they are until something new is activated; their first rollback target is rebuilt from the stored chunks. `kh reindex` and a model change use `build_index` for converted documents. A move relabels the active chunks in place, as today, deletes all builds of the document, the active one included, with their staged rows and grants, cancels its open enhancements and queues a new build; until that is active the document is in the state of one from before the upgrade. A withdrawal deletes the same and the queued index jobs. One lock order holds everywhere: the document's advisory lock first, then its row; definers that lock the row first today are changed. Activation gets a local statement limit of 30 seconds; a test measures the largest allowed document (5,000 chunks).

**Metadata-only revisions** reuse the active rendition of the same original even when the converter changed since, so an upgrade never converts by the way.

**Rollback.** `kh.rollback_rendition` (3.9 names who may call it) activates a retired build of the same original that fits the present group and index identity; otherwise it queues a rebuild from the stored chunks and refuses until it is ready. `KH_PROCESSING_KEEP_BUILDS` (default 1) retired builds are kept per document.

**Re-running one stage.** `kh processing rederive` (serializer, chunker, tokenizer), `reassess` (quality version) and `reindex` (embedding) start at step 2, 3 and 4. A test with a spying converter proves that `rederive` calls `recognize` zero times.

### 3.8 Enhancement

Off by default, twice: `deployment.yaml` must enable the runtime and a policy must ask for it. A policy (`kh.yaml`) gains:

```yaml
policies:
  contracts:
    processing: native-quality
    enhancement:
      mode: automatic            # off (default) | on_request | automatic
      profile: granite-full
      provisional: allow         # allow | hold: may the native text be searched before the enhancement
      verification: none         # none | required: hold publication until an assessment is clear or accepted
      promotion: review          # review (default) | auto
      auto_requires: [assessment_clear, no_new_uncertainty, text_complete, form_state_consistent]
```

`kh.enhancements` holds one row per `(document, original, recognition fingerprint)`: state `queued`, `running`, `waiting_runtime`, `succeeded`, `failed`, `cancelled`; `attempts`, `not_before`, `lease_until`, `lease_token`, `reason`, `requested_by`. Every update by a worker names its lease token, so a worker that lost its lease changes nothing. The lane runs only where `KH_WORKERS` is true (never on the local instance) and the enhancement address and token are not rendered for the local instance. Rules:

- Admission, pause, drain, cancel and retry are migrator-only definers, called by the command line and the admin panel, each with an audit event.
- Above `KH_ENHANCEMENT_MAX_QUEUED` automatic requests are refused with `queue_full`; native publication goes on.
- Admission off refuses new requests; paused claims nothing; drain lets the running one finish and claims nothing.
- Before a claim the worker asks the enhancement converter, whose `/v2/ready` relays the readiness of the gate; the hub itself is not on the gate's network. Not ready moves nothing to failed and uses no attempt: a circuit breaker waits 1, 2, 4 up to 15 minutes. There is no fallback to any other route.
- When the runtime dies during a document, Docling does not fail: it returns pages without a result. So any page with an inference error while the route is not ready moves the request to `waiting_runtime` and nothing is stored as final. Otherwise it counts as an attempt; after `KH_ENHANCEMENT_MAX_ATTEMPTS` (3) it is `failed` and can be retried by hand.
- Leases, heartbeats and take-over work as in the job worker. Every heartbeat, and the store of the result, re-checks the document's group, zone mark, policy and state; a change that removes the permission kills the child and stores nothing. A partial result (a failed page, an output cut by the token limit, a repetition stop) is stored as `partial` and never promoted automatically.
- The enhanced recognition reads the same verified original bytes, not the native result. Then derive, assess and build run as for native; the outcome is a **candidate**.
- `provisional: hold` and `verification: required` are enforced by `kh.rendition_ready` (held with `awaiting_enhancement` or `verification_required`), not by the application. When the enhancement ends without a promotable result the revision waits for an approver. The same holds for a candidate: with `verification: required` the automatic definer promotes only when the single checks prove a clear assessment, whatever `auto_requires` says, and a person needs the accept decision. The review page shows the reason, and an approver may publish against either rule only with the explicit "accept" decision that exists for degraded text; the audit event says `verification_overridden`.
- Withdrawal, purge, a new original or a policy that turned off cancels queued rows; a finished result of an outdated original is kept as history and cannot be promoted.

### 3.9 Evidence, assessment, candidates and promotion

**Checks** (detection only; each has an identity, a version, a reason and page and box locators):

| Check | What it measures | Classes |
|---|---|---|
| `table_text_coverage` | words of the page inside a table that are in no cell; ink in a cell recorded as empty | D1, D4 |
| `table_header` | no header recorded, a header that is really data, a unit or period line above the table that no cell holds | D1 |
| `table_groups` | full-width or label-only rows without a group mark, vertical labels, spans against ruled lines | D2, D7 |
| `table_boundary` | a second header or a change of column pattern inside one table; two tables joined | D3 |
| `table_alignment` | the box of a cell against the text line and the ruled row it is on | D6, D7 |
| `control_state` | field value, appearance state and drawn mark of a control against the recognized state; controls without a result | D5, D8, D9 |
| `label_value` | a value, amount or period without a label in the same block or row | D10 |
| `text_agreement` | digits and words of the text layer against an independent OCR of the same area; unreadable and suspicious characters | D11 |
| `heading_scope` | a heading inside a table area, a column label line used as heading, a jump in level | D12 |
| `cross_recognition` | differences between native and enhanced results by place | all, as a hint |

A check that cannot run answers `not_run` with a reason. The verdict: any `failed` check gives `failed`; any finding gives `uncertain`; `clear` needs every applicable check to have run without a finding; everything else is `uncertain` with reason `incomplete_checks`. Agreement of two recognitions and a model's confidence can add doubt but never remove it. Where a recovery has no independent reference ("before and after" counts from the same damaged source), the figure is stored as `unavailable`, never as a verified recovery. A model that verifies readings is not built: the brief makes it optional, and no evidence yet shows that one would help. The check list has a place for it: a check that may only answer `agrees`, `disagrees` or `unsure` for a locator, uses the approved local route, and can add doubt but never remove it.

**Limits said openly.** The checks are heuristics. "Clear" means "these checks found nothing", not "correct"; the label carries that wording in every interface.

**Candidate evaluation.** `kh candidates grant --build … --email … --hours N` (administrators, through a migrator definer, audited; at most 168 hours) lets one person evaluate named builds. `kh candidates search --as <email>` and the review page run the normal search statement with an explicit chunk source: `build_search_query(filters, builds=[...])` replaces `kh.chunks` by the chunks of all other documents plus the staged rows of exactly the named builds. It runs in the person's own `caller_tx` with their present groups and the zone of the process, so access rules apply as always. A move, a withdrawal and a purge delete all builds with their staged rows and grants in the same transaction. The MCP tools and the normal search never pass `builds`, and a test asserts that their SQL names only `kh.chunks`.

**Promotion.** An enhanced rendition never activates through `kh.rendition_ready`. Three separate definers act: `kh.promote_candidate` and `kh.rollback_rendition` for `kh_review` only (the caller must be an approver of the document's policy in a zone that serves the group, and names the revision digest, rendition, build and assessment they saw), and `kh.promote_candidate_auto` for `kh_indexer`, which takes only the rendition and reads mode and requirements from `kh.policies`. `kh.publish_revision` and `kh.rendition_ready` refuse a rendition of origin `enhanced` unless it is the document's active one and has the revision's original (a change of title after a promotion must not undo it). `kh.revision_view` returns the active rendition for the same original, else the newest native one, and the candidate separately, so a finished enhancement never replaces what an approver is looking at. A rollback target must be of the published original, have the figures of the text check and never have been rejected. For a pending revision the automatic definer applies the same publication rules as `kh.rendition_ready` (publish rule, live submitter key, source, scope, content type, operation, authority ceiling) through one shared internal function, `kh.publication_rule`; when they ask for a person the candidate waits. It never repeats what a person rejected or rolled back for the same original and recognition fingerprint, and it reads the single checks, not only the stored outcome. Each promotion re-checks the current policy, group, zone classification, that the original is still the published or the newest pending one, that the assessment is of the current quality version and that each `auto_requires` item is proven from stored evidence. Every promotion also needs the figures of the text check (`quality.metrics.text_integrity`) and a rendition of the same original; an `enhanced` rendition also needs its recognition, and only `kh.promote_candidate` takes a native one without a recognition row. The automatic definer takes only a rendition in state `passed` whose recognition is `succeeded`, whatever `auto_requires` says; anything else waits for an approver with the reason `not_passed`. `kh.promote_candidate` takes a `degraded` rendition only with the explicit accept decision, which records the approver as today; a `failed`, `queued` or `running` one is never promoted. Anything missing, unknown or uncertain holds for review with the reason. A lower gain in one place is not hidden by a gain elsewhere: `no_new_uncertainty` compares by locator. Reject keeps the evidence. Every action writes `kh.promotions` and the audit log.

### 3.10 Confidential processing boundary

```text
hub --(convert)---------> kh-convert ----------(vlm)-----> kh-vlm-gate      (pictures, unchanged)
hub --(convert-enhance)-> kh-convert-enhance --(docvlm)--> kh-docvlm-gate --(docvlm-out)--> one approved endpoint
```

- `kh-convert-enhance` is the converter image as a second instance with its own token. It shares no network with the native converter, so a hostile file in one cannot use the other or the other's gate. Neither has internet, database or blob access.
- The gate (`knowledge_hub/docvlm_gate/`, standard library only) accepts one request shape, the one Docling's API engine sends: `model`, `messages` with one PNG data URL and one prompt whose hash is on the gate's list, `temperature`, `max_tokens`, `stop`, `skip_special_tokens`, `include_stop_str_in_output`; another key is refused. It passes the last two on unchanged, because the DocLang parser needs the closing tag and the special tokens. It answers 503 only before the endpoint was contacted; later failures get 424, which Docling does not repeat (it repeats 429 and 5xx five times). The converter sets the request timeout itself, because rebuilding Docling's options from a full dump loses the 180 seconds of the preset. It rebuilds the request; it never forwards a caller's body, header or address. It pins the resolved address (private ranges only), follows no redirect, uses no proxy, requires a key file, checks the model name of the answer, limits size, time and concurrency, replaces every upstream error text by a category, and logs status, category and time only.
- **Local-only groups.** `picture_description` stays refused for them. Full-document enhancement of a local-only group needs all of: `deployment.yaml` `converter.enhancement.confidential: true`; the endpoint listed by exact address in `confidential_endpoints`; TLS with a pinned certificate authority, or `same_host: true` recorded by the administrator for an endpoint on the same machine; a key; a valid conformance probe; the group named in `converter.enhancement.groups`; the policy asking for it. The hub decides per document from `kh.yaml` **or** the database mark, the stricter wins. All these conditions reach the hub in one read-only file, `KH_ENHANCEMENT_ROUTE_FILE`, rendered from `deployment.yaml`; a missing file or key means refused. If one condition is missing the job is refused with a code, and no byte is sent.
- **What the hub cannot prove.** The gate sees one endpoint. If that endpoint is a router such as Bifrost, the hub cannot see where the router sends the request. A model name in an answer is a statement of that server, not a proof. Confidential use of a router therefore needs a recorded administrator attestation (`router_local_only: true`), which is trust and is named so. With `router: bifrost` the gate also sends the header that makes Bifrost pass unknown parameters on, sends an empty fallback list, and refuses an answer whose routing information is absent, names a fallback or names another provider than `KHD_ROUTER_PROVIDER`. According to Bifrost's documentation (read 2026-12-31, main branch) a virtual key can be limited to one provider and model and content logging can be switched off; the guide lists both as steps to verify, together with the logging of the model server.
- **Conformance probe.** `khctl enhancement check` sends a synthetic page and verifies the model name, the intact DocLang special tokens and closing tag, and that nothing was cut. Only its result, never page content, is stored. The gate computes the configuration hash and returns it with its readiness; the converter relays it. The pass is stored in `kh.enhancement_control` by the migrator definer `kh.enhancement_probe_put`. On each check of a route the hub compares the stored hash with the one `/v2/ready` reports now. The hash covers address, resolved address, SHA-256 of the key, model, router and gate settings; the pass expires after 30 days, and any change makes it invalid. The stored result also holds a hash of the endpoint, model and router in the hub's own route file, so a changed file with a gate that still runs on the old one is refused too.
- `kh serve`, `local_hub` and the zone rules stay as they are: the workers run where they run today, and readers of a local-only group still need the local instance.

### 3.11 Retrieval

Search hits, `get_doc` and the reader get `assessment` (`not_assessed`, `clear`, `uncertain`, `failed`; `null` for items that are not converted), `assessment_reasons` (at most five codes), `recognition` (`native`, `enhanced`, `legacy`) and `provisional`. Findings stay only in `kh.assessments`. Search and reads take the newest assessment of the chunk's rendition and report the findings whose page and box touch the chunk, so a new version of the checks reaches every hit without a new index. Doubt survives snippet cutting and section reads. `table_uncertain` keeps its meaning. `form_uncertain` is new. Citations and pages do not change.

### 3.12 Retention, backup, migration

- Artifacts live under `derived/<document>/recognitions/<fingerprint>/` and `derived/<document>/<sha256>/<config hash>/`, so the present prefix deletion covers both. The object queue treats a key named by any recognition or rendition as in use. Purge, retention purge, move and document history learn the new tables; a purge deletes each new row explicitly (the document row stays, so no cascade helps), is refused while an enhancement holds a lease, and a worker that wrote a file after a purge finds the document gone under its lock and queues the file for deletion. The promotion history of a purged document keeps no content hash.
- Kept: the active and the newest retired result, every accepted, promoted or cited one, and open candidates. `kh daily` removes other builds after `KH_PROCESSING_KEEP_DAYS` (30); recognitions go only with their last rendition.
- Backup and restore cover the new tables without a change (whole database, whole bucket); a restore test proves the pointers and builds.
- **Migrations are additive.** They create empty tables and change definers. The opt-in `kh processing backfill --dry-run|--apply|--revert` registers stored native documents of old renditions as `legacy` recognitions, so they can be rechunked without OCR; it converts nothing, activates nothing and marks nothing as assessed. It works in batches and continues after an interruption. `kh reprocess --profile` plans before it queues; nothing reprocesses the corpus by itself.
- Going back to the old release after new rows exist needs the pre-upgrade backup, as `khctl rollback` does today; the guide says so.

### 3.13 Docling and dependency decision

| Package | Now | Proposed | Note |
|---|---|---|---|
| docling-slim | 2.156.0 | **2.159.2** | newest stable on 2026-12-31, equal to the experimental baseline |
| docling-core | 2.110.0 | **2.110.0** | newest stable; the chunker is unchanged |
| docling-parse | 7.28.0 | **7.29.1** | newest stable |
| docling-ibm-models | 4.0.5 | **4.0.6** | newest stable |
| doclang | 0.11.0 | **newest 0.11.x** | documented exception: docling-core 2.110.0 requires a version below 0.12 |
| transformers | as locked | **5.27.1** | Granite Docling V2 needs 5.23.0 or later |
| torch, torchvision | 2.15.0, 0.29.2 | **2.15.0, 0.29.2** | documented exception: torch 2.16.0 has no matching torchvision release |
| Tesseract data | Debian packages | unchanged for `legacy-v1`; best data for `eng` and `hun` and the missing TSV configuration for the new presets, in their own folder | pinned by commit and hash |
| MLX | none | none | not needed on Linux |

| Model or data | Source | Revision | Use |
|---|---|---|---|
| Layout default (Heron) | docling-project/docling-layout-heron | 8f39ad3c0b4c58e9c2d2c84a38465abf757272d8 | legacy-v1, native-standard |
| Layout Egret large | docling-project/docling-layout-egret-large | fff417c78abd6bab338c87706c95a8d79dc68f1e | native-quality |
| TableFormer | docling-project/docling-models | fc0f2d45e2218ea24bce5045f58a389aed16dc23 (tag v2.3.0, which Docling 2.159.2 asks for; not the main branch) | legacy-v1, native-standard |
| TableFormer V2 | docling-project/TableFormerV2 | e41ba5da7ef69004f4b329168791c2987abf917c | native-quality |
| Form field classifier | docling-project/docling-form-field-classifier | 4f29a8a99a3fe1a549078e354df2dc5ef3c67466 | form extraction |
| Tokenizer | BAAI/bge-m3 (tokenizer files only) | 5617a9f61b028005a4858fdac845db406aefb181 | all |
| Granite Docling V2 2B | ibm-granite/granite-docling-v2-2b | 1188de9c73d1944d15bbd03ea8691fffe9d1ac09 | granite-full; runs on the model server, not in the image |
| Tesseract best data | github.com/tesseract-ocr/tessdata_best, `eng.traineddata`, `hun.traineddata` | 62367fe704461011109aafb29855b0ebb74b6f3d | native presets |
| Tesseract TSV configuration | github.com/tesseract-ocr/tesseract, `tessdata/configs/tsv` | 0cd9f8158087cb892631d6030c2ba0bb1ef0aa92 | native presets |

The revisions were read from the repositories on 2026-12-31. p1 adds the SHA-256 and size of each file.

If the resolver of the package index refuses one of the four companion pins, the phase takes the newest version that docling-slim 2.159.2 accepts and records it as a deviation; docling-slim and docling-core are fixed.

**Compatibility facts.** 2.159.2 offers `get_visible_text_cells()` publicly, which the custom PDF backend reads through a private name today. The private chunker methods used by `table_chunks.py` exist in 2.110.0. Both stay used by `legacy-v1` only, and the self-test fails when one is gone. `legacy-v1` keeps the path, not the bytes: Docling and the default models under it are upgraded. It keeps the Debian language data, and a comparison of its results on the synthetic corpus before and after the upgrade is part of the self-test output. The new hash means documents are offered for reprocessing; nothing starts by itself.

### 3.14 Names and signatures

Every phase uses exactly these names.

**Converter** (`src/kh_convert/`)

| Module | Content |
|---|---|
| `frames.py` | `Part(name, data)`, `FrameLimits(manifest_bytes, parts, part_bytes, body_bytes)`, `encode(manifest: dict, parts: list[Part]) -> bytes`, `decode(body: bytes, limits, names: frozenset[str]) -> tuple[dict, dict[str, bytes]]`, `gunzip(data: bytes, cap: int) -> bytes`, `FrameError(code)` with codes `frame_length`, `frame_manifest`, `frame_parts`, `frame_size`, `frame_hash`, `frame_trailing`, `gzip_invalid`, `gzip_too_large` |
| `profiles/model.py` | `Problem(path, code, message)`, `ProfileError(problems)`, `Resolved(profile, content_type, pipeline, options, operational, sends_pages, models, effective, recognition_input, derived_input)` |
| `profiles/walk.py` | `merge(name, profiles) -> dict`, `build(model, value, path) -> BaseModel`: unknown keys, `kind`, `engine_type`, presets, error mapping |
| `profiles/classes.py`, `profiles/security.py` | `CLASSES`, `REVIEWED_SWITCHES`, `classify(model, field)`; `SecurityPolicy.load(path)`, `check(options, policy) -> list[Problem]` |
| `profiles/inventory.py` | `Inventory.load(paths, extra_manifest_sha256)`, `verify()`, `pin(repo_id) -> revision` |
| `profiles/catalog.py` | `catalog(policy, inventory) -> dict`, `catalog_hash()` |
| `profiles/presets.py`, `profiles/resolve.py` | `PRESETS`; `resolve(name, profiles, content_type, policy, inventory) -> Resolved`, `fingerprint_input(...)` |
| `stages.py` | the route table; each stage is loaded as `kh_convert.<module>:run` in the child; a missing module answers 501 `stage_unavailable` |
| `recognize.py`, `derive.py`, `evidence/__init__.py` | `run(manifest, parts, settings) -> tuple[dict, list[Part]]` |
| `evidence/tables.py`, `controls.py`, `text.py`, `headings.py`, `compare.py`, `source.py` | one function per check of 3.9: `check(source, document) -> Measurement(check, version, status, items)`; an item is `{reason, page, box, numbers}`, never text |

**Hub** (`src/knowledge_hub/`)

| Module | Content |
|---|---|
| `processing/frames.py` | the same source as the converter's `frames.py`; a test compares the two files. `kh_convert/normalize.py` is likewise a copy of `processing/normalize.py` |
| `processing/contract_v2.py`, `processing/stage_client.py` | strict answer models `InfoV2`, `ResolvedV2`, `RecognitionV2`, `DerivedV2`, `EvidenceV2`; `StageClient.info/ready/catalog/resolve/recognize/derive/evidence/renew_lease/cancel` (p32 adds `probe`) |
| `processing/profiles.py` | `ProfilesConfig` (the `processing:` block; `ProcessingConfig` exists already and means the converter settings), `PRESET_NAMES`, `EnhancementPolicy`, `profile_for(content_type, policy) -> str` |
| `processing/fingerprints.py` | `canonical(value) -> bytes`, `recognition(...)`, `derived(...)`, `index(...)`, `assessment(...)` |
| `processing/stages.py` | `ensure_recognition`, `ensure_rendition`, `ensure_assessment`, `ensure_build`, each `(deps, ctx) -> row`, idempotent by fingerprint |
| `processing/assessment.py` | `QUALITY_VERSION = 1`, `assess(evidence, applicable) -> Assessment(outcome, checks)` |
| `processing/builds.py` | `build(deps, rendition_id, audience) -> build_id`, `rebuild_from_artifact`, job kind `build_index` |
| `processing/backfill.py` | `plan`, `apply(batch)`, `revert` |
| `enhancement/{queue,worker,route,auto}.py` | `request`, `claim`, `heartbeat`, `finish`, `wait_for_runtime`; the lane; `route_allowed(document, settings) -> Decision(code)`; `auto.try_promote(rendition_id)` |
| `candidates/service.py` | `list_candidates`, `search_as`, `compare` |
| `docvlm_gate/{settings,server,upstream}.py` | started as `python -m knowledge_hub.docvlm_gate`; `POST /v1/chat/completions`, `GET /v1/ready`, `GET /healthz` |
| `admin/processing_cmd.py`, `admin/enhancement_cmd.py`, `admin/candidates_cmd.py` | `kh processing`, `kh enhancement`, `kh candidates` |

**Migrations**, one per phase and never two at the same time: `0032_processing_stages.sql` (recognitions, renditions, assessments, policy columns), `0033_stage_builds.sql` (builds, staged chunks, index identity, queue, promotions, grants, profile state, job kinds), `0034_activation_functions.sql` (`kh.activate_build`, `kh.publication_rule`, `kh.refresh_active_build`), `0035_build_activation.sql` (`kh.rendition_ready`, `kh.publish_revision`, `kh.revision_view`, `kh.published_revision`), `0036_stage_lifecycle.sql` (move, withdraw, purge, deletion queue), `0037_enhancement_queue.sql`, `0038_candidate_promotion.sql`, `0039_candidate_grants.sql` (grants, `kh.staged_visible`, hold and required).

**Settings**: `KHC_SECURITY_FILE`, `KH_ENHANCEMENT_ROUTE_FILE`, `KH_ENHANCEMENT_MAX_QUEUED` (10000), `KH_CONVERTER_ENHANCE_URL`, `KH_CONVERTER_ENHANCE_TOKEN_FILE`, `KH_ENHANCEMENT_MAX_ATTEMPTS` (3), `KH_PROCESSING_KEEP_BUILDS` (1), `KH_PROCESSING_KEEP_DAYS` (30); the gate reads `KHD_ENDPOINT`, `KHD_API_KEY_FILE`, `KHD_TOKEN_FILE`, `KHD_MODEL`, `KHD_CA_FILE`, `KHD_SAME_HOST`, `KHD_ROUTER` (`none` or `bifrost`), `KHD_ROUTER_PROVIDER` (required with `bifrost`), `KHD_PROMPT_HASHES_FILE`, `KHD_TIMEOUT_SECONDS`, `KHD_MAX_IMAGE_BYTES`, `KHD_CONCURRENCY`.

### 3.15 Boundary to the management of the model runtime

Starting, stopping and scheduling the model server is not part of Knowledge Hub (KH18). The contract is: the gate's readiness says whether the runtime answers; `kh enhancement status --json` prints `waiting`, `running`, `oldest_wait_seconds`, `paused` and `admission`; `kh enhancement pause|drain|resume` are safe to call from outside. A runtime manager needs nothing else.

### 3.16 Specification and architecture model

The specification change is `openspec/changes/staged-document-processing` (two new capabilities, seven changed ones). The architecture change is `sysml/changes/staged-document-processing`:

```text
added part def Ingestion::CandidateReview
changed part def Ingestion::Converter
added part def Ingestion::DocumentGate
changed part def Ingestion::DocumentProcessing
added part def Ingestion::Enhancement
added part def Ingestion::ProfileResolver
added dependency Ingestion::dependency(CandidateReview->Adapters::Persistence)
added dependency Ingestion::dependency(CandidateReview->HubRuntime::AuthOAuth)
added dependency Ingestion::dependency(CandidateReview->HubRuntime::Governance)
added dependency Ingestion::dependency(Converter->DocumentGate)
added dependency Ingestion::dependency(Converter->ProfileResolver)
added dependency Ingestion::dependency(Enhancement->Adapters::EmbedBlobs)
added dependency Ingestion::dependency(Enhancement->Adapters::Observability)
added dependency Ingestion::dependency(Enhancement->Adapters::Persistence)
added dependency Ingestion::dependency(Enhancement->Converter)
added dependency Ingestion::dependency(Enhancement->DocumentProcessing)
added dependency Ingestion::dependency(Indexer->Enhancement)
```

## 4. Order, checks and correction

| Wave | Phases |
|---|---|
| 1 | p1, p2, p3, p5, p15, p26 |
| 2 | p4, p6, p15b, p16, p17 |
| 3 | p7, p18 |
| 4 | p7b, p18b |
| 5 | p8, p19 |
| 6 | p9, p19b |
| 7 | p10, p11, p12, p20, p31 |
| 8 | p13, p21, p25 |
| 9 | p14, p22 |
| 10 | p23, p28 |
| 11 | p24, p28b |
| 12 | p27, p29 |
| 13 | p27b |
| 14 | p30, p32 |
| 15 | p35, p37 |
| 16 | p35b |
| 17 | p33, p36 |
| 18 | p33b |
| 19 | p34 |
| 20 | p38 |
| 21 | p39 |
| 22 | p40 |

- At most three phases run at once. Two phases that can run together share no file. All migrations are in one chain, because two phases that replace the same database function would silently drop each other's change.
- **Checkpoints.** Each phase is one merge into the feature branch, after its verify commands and `pytest -q`. A stopped run continues with the first phase that is not merged. Every checkout runs `.venv/bin/python -m pip install -e ".[dev]"` after the merge of p1, because the tests of the converter's profiles then need Docling's option models. Until p31 nothing new is reachable in a deployment; until a profile is chosen nothing changes in behaviour, except the prepared index of p19.
- **Correction.** A phase that fails its checks or its review goes back to its worker at most twice; then it stops as `blocked` and the phases that do not depend on it go on. A deviation from this plan is written to `docs/plans/163/deviations.md` with its reason. A deviation that touches 3.3 (rights), 3.6 (closed classes), 3.9 (promotion) or 3.10 is not taken by a worker; it stops the phase.
- **Independent reviews.** The architecture and the security review of this design are done (their findings are in the text). During the run each phase is reviewed by a reader who did not write it, and at the end the security review of the whole diff blocks.
- **Never during the run:** a release, a deployment, a migration of a live system, private documents, an operator host, closing an issue, a skipped or weakened test, a manual item marked as passed.

## 5. Traceability and owner review

### Failure classes

| Class | Fixture | Found by | Proven in | What stays with a person |
|---|---|---|---|---|
| D1 missing headings, units, periods | layout 1-3, 18 | table_header, table_text_coverage | p12, p22, p38 | headings that the page itself leaves out |
| D2 group rows | layout 9, 18 | table_groups | p12, p22, p38 | groups shown only by meaning |
| D3 joined tables | layout 4-5, 14-15 | table_boundary | p12, p22, p38 | joined tables with equal columns |
| D4 lost cells | layout 10, 17 | table_text_coverage | p12, p22, p38 | scans: ink is found, words are not known |
| D5 false check box | layout 6 | control_state | p13, p22, p38 | |
| D6 subtotal on another row | layout 7-8 | table_alignment | p12, p22, p38 | scans without lines |
| D7 wrong span | layout 9 | table_groups, table_alignment | p12, p22, p38 | spans without lines or space |
| D8 inverted control | form 1-3, layout 11 | control_state | p13, p22, p38 | marks drawn by hand |
| D9 missing control | form 1-3, layout 11-12 | control_state | p13, p22, p38 | marks drawn by hand |
| D10 value without label or period | layout 13 | label_value | p13, p22, p38 | |
| D11 wrong but valid characters | layout 20 | text_agreement | p13, p22, p38 | a digit that OCR reads wrongly in the same way |
| D12 wrong heading | layout 19 | heading_scope | p13, p22, p38 | headings that only the meaning shows |

The last column is documented for users in p39 and is the reason for ma3.

### Requirements of the brief

| Requirement | Design | Phases |
|---|---|---|
| 1 upstream interfaces, no repair rules, legacy path kept | 3.1, 3.6, 3.13 | p1, p10, p11 |
| 2 quality first, no silent reduction | 3.6 (ceilings refuse, presets) | p7, p8, p10 |
| 3 open profiles, discovery, security boundary | 3.6 | p6, p7, p7b, p8, p17, p23, p33, p33b, p34 |
| 4 enhancement optional, provisional text | 3.8 | p17, p25, p27b, p28b |
| 5 independent second reading, separate identities | 3.3, 3.4, 3.7 | p16, p18, p21, p27b |
| 6 technical outcome apart from the assessment | 3.9 | p12, p13, p22 |
| 7 isolated evaluation | 3.9 | p28b, p30, p35b |
| 8 promotion, atomic publication, rollback | 3.7, 3.9 | p19, p28 |
| 9 durable queue, no fallback | 3.8 | p25, p27b |
| 10 confidential full pages | 3.10 | p26, p27, p27b, p31, p32, p38 |
| 11 commands, panel, migration, boundary to KH18 | 3.12, 3.15 | p23, p24, p33 to p37, p39 |
| Acceptance: dependency and configuration | 3.6, 3.13 | p1, p6 to p8, p14 |
| Acceptance: recognition and positive controls | 3.9 | p2 to p4, p10 to p14 |
| Acceptance: negative controls | table above | p4, p12, p13, p22, p38 |
| Acceptance: lifecycle | 3.7, 3.8, 3.12 | p19 to p21, p25, p27b, p28, p37, p38 |
| Acceptance: governance and security | 3.3, 3.10 | p7, p9, p15, p15b, p20, p26, p27, p27b, p28b, p30, p35, p35b, p38 |
| Acceptance: index and retrieval | 3.7, 3.11 | p18, p19, p29, p38 |
| Acceptance: migration and recovery | 3.12 | p24, p37, p38 |

### Issues 161 and 162 (proposal only, nothing is closed)

| Requirement of the old plan | Here |
|---|---|
| 161: native text, field values and symbols are kept, or the page is held | p10 (upstream form extraction), p13, p22; the custom reconstruction is replaced |
| 161: loss is judged by place and not by count; an unknown reference is no recovery | p10, p13, 3.9 |
| 161: value and appearance that disagree are unclear; hidden values never appear; incomplete evidence fails closed | p3, p13, p22 |
| 161: harmless differences are not held | positive controls in p13, p38 |
| 161: counts per page without content | p9, p10 |
| 162: twenty synthetic pages with an exact truth | p2, rebuilt with the added classes |
| 162: matrix, 75 pairs, true blanks and selected controls stay exact | p2, p11, p12, p38 |
| 162: doubt survives snippets, sections and cuts; a mark for forms | p29 |
| 162: repair modules for shading, readings, label pairs and marks | not built; brief requirement 1 forbids new repair rules |
| Acceptance with the private originals | ma3 |

Proposed when ma3 passed: 161 and 162 are superseded by 163, with a link to the result per class; anything ma3 finds becomes an issue of its own.

### Option coverage

| Family | Set by configuration | Test |
|---|---|---|
| OCR engine, languages, options | yes, for the engines in the image; others say `unavailable` | p8 |
| Layout and table model and settings | yes, for models in the inventory | p8 |
| Form extraction, images, page scale | yes | p8 |
| Model preset, generation and pipeline options | yes, through the approved route | p8, p10 |
| Tokenizer, chunker, serializer | yes | p8, p11 |
| Options without a Knowledge Hub setting | yes, for example `heading_hierarchy_options` | p6 |
| Excluded | addresses, credentials, commands, paths, code, plugins, downloads, models outside the inventory, KServe engines, formats the hub does not accept, custom stop objects | p7 |

### Owner review before the run

One review of the whole plan, not of single phases. The decisions that need the owner's agreement:

1. **O1, upgrade.** Docling 2.159.2 with the two exceptions of 3.13 (torch, doclang).
2. **O2, open options.** Numbers open at once; every other field after a recorded review of that field, which is a list of reviewed upstream fields and not a set of Knowledge Hub settings (3.6). This is the reading of "no narrow fixed whitelist" that the security review accepts.
3. **O3, meaning of "clear".** It never means verified; automatic promotion is possible only where a policy says so and stored evidence proves each named requirement (3.9). The worker role could insert a false assessment, as it could write a false index today.
4. **O4, approvals wait for the index.** New behaviour for converted documents during an embedding outage (3.7).
5. **O5, override.** An approver may publish against `hold` or `required` with an explicit decision that the audit log names (3.8).
6. **O6, confidential route.** TLS with a pinned authority, or a recorded exception for the same machine; a router needs a recorded statement of the administrator, which is trust and not proof (3.10).
7. **O7, storage and way back.** One retired index is kept; going back to the old release after new results exist needs the backup made before the upgrade (3.12).
8. **O8, left out.** A verifying model and the management of the model runtime are not built (3.9, 3.15).
9. **O9, issues 161 and 162.** The dispositions above.
10. **O10, picture descriptions.** They stay with `legacy-v1`; a policy that moves to a new profile gives them up, and the validation says so (3.6).

## 6. Manual steps

### Before implementation

None. The review above is a decision and not a step of the run. Workers need the network the present environment has, plus `huggingface.co` (and GitHub's raw files for the Tesseract data) to read revisions and file hashes in p1; without it p1 stops as `blocked`.

### After implementation

**ma1, evidence and merge (about 30 minutes)**
1. Open the pull request of the feature branch and read the evidence block at its end.
2. Compare [the deviations](https://github.com/tkcs-lab/knowledge-hub/blob/claude/adoring-gauss-ythf06/docs/plans/163/deviations.md) with O1 to O10.
3. Merge, or write what is refused. Report: `ma1: pass` or `ma1: fail, <reason>`.

**ma2, real model server (half a day)**
1. On a test installation set `converter.enhancement` as in the guide `document-enhancement.md` that p39 adds.
2. Run `khctl enhancement check`; expect `passed`.
3. Enhance the synthetic PDFs, stop the model server in the middle, and check that `kh enhancement status` shows waiting and later finishes.
4. Verify on the router and on the model server that only one local provider is allowed and that no content is logged.
5. Report: `ma2: pass`, with pages per minute and peak memory, or `ma2: fail, <step>`.

**ma3, private documents (one to two days)**
1. On the owner's own machine process the documents behind issues 161 and 162 with `native-quality`, then with the enhancement.
2. Compare each affected page with its original: exact, marked as uncertain, or wrong without a mark.
3. Run the fixed questions through the MCP tools and compare the raw answers.
4. Report only counts per class, no content: `ma3: pass`, or `ma3: fail, <class>: <number>`. One value that is wrong without a mark is a fail.

**ma4, upgrade rehearsal (two hours)**
1. Restore a backup on a separate machine as [the runbook](https://github.com/tkcs-lab/knowledge-hub/blob/claude/adoring-gauss-ythf06/docs/guides/runbook.md) describes.
2. Upgrade it, compare some searches, run `kh processing backfill --dry-run`, then `--apply`, then `--revert`.
3. Go back with `khctl rollback`. Report: `ma4: pass` or `ma4: fail, <step>`.

**ma5, production (owner's decision)**
1. Decide after ma2 to ma4 whether to release and upgrade.
2. Choose a profile for one policy first; the others keep `legacy-v1`.
3. Report: `ma5: accepted` or `ma5: refused, <reason>`.

## 7. Risks and open questions

- **A model revision or a companion pin cannot be resolved.** p1 stops; it never pins a branch name.
- **The checks mark too much.** The positive controls of p2 must stay clean; if a check cannot keep them clean it answers `not_run`, and the class is listed as a limit.
- **Real models differ from the synthetic truth.** The image self-test accepts a marked doubt, never a wrong cell without a mark. A quality gain of the new presets is a hypothesis until ma3; `legacy-v1` therefore stays the default for existing installations.
- **A new Docling version changes the option models.** The classification test names each new field; until it has a class it is refused.
- **`CREATE OR REPLACE` drops an earlier change.** Each migration copies the newest definition and the definer tests of all earlier phases run in each phase.
- **Bifrost was read from its documentation only.** The probe of p32 and step 4 of ma2 decide; the direct endpoint is the other way.
- **Activation of a very long document is slow.** p19 measures 5,000 chunks; above 30 seconds the phase stops.
- **The real image is built late.** The image job of the CI runs only for a pull request, and the environment of the workers may have no Docker. A fault of the real converter may therefore show only when the final pull request opens; it is then corrected there like any failed check.
- **A present daily job reports an error for `documents.stale`.** It is a separate matter and not changed here.
- **The run is long.** 48 phases in 22 waves; every merge is a safe place to stop.


## Implementation manifest

```yaml
plan_slug: staged-document-processing
manifest_version: 2
feature_branch: claude/adoring-gauss-ythf06
tracking_issue: 163
spec_change: staged-document-processing
sysml_change: staged-document-processing
max_parallel: 3
manual_before: []
manual_after:
  - id: ma1-owner-merge-review
    title: "Read the evidence block of the pull request and decide on the merge"
    why: "the merge publishes nothing by itself, but it is the last point to refuse the design as built"
  - id: ma2-hardware
    title: "Run the enhancement with a real model server"
    why: "mocks cannot show the quality, speed, memory use and drain behaviour of a real runtime"
  - id: ma3-private-documents
    title: "Compare private originals with the new text page by page"
    why: "the corpus of the plan is synthetic; the defects of real documents can only be judged by their owner"
  - id: ma4-upgrade-rehearsal
    title: "Rehearse the upgrade, backup, restore and rollback on a copy"
    why: "the tests use a seeded database and not the real one"
  - id: ma5-production-gate
    title: "Decide on the live upgrade and on each policy that uses a new profile"
    why: "deployment and migration of the live installation are not part of this plan"
verify_after_merge:
  - .venv/bin/python -m pytest -q
final_checks:
  - "tld plan deviations check --file docs/plans/163/deviations.md --plan docs/plans/163/plan.md --all exits 0"
  - "CHANGELOG.md has entries under \"## [Unreleased]\" and no new version heading"
  - "tld ops docs-index check --profile .tld/toolkit.yaml exits 0"
  - "tld ops spec validate --profile .tld/toolkit.yaml exits 0 and openspec/changes/staged-document-processing does not exist"
  - "tld ops sysml render --check --profile .tld/toolkit.yaml and tld ops sysml check --profile .tld/toolkit.yaml exit 0 and sysml/changes/staged-document-processing does not exist"
  - "npm --prefix web run verify exits 0"
  - "The convert-image job of the pull request passes on both platforms, including the stage self-test without a network"
  - "The security-reviewer role reports no open blocking finding on the whole diff"
  - "No file under docs/plans/163, tests or src holds a real document, name, address or key"
phases:
  - id: p1-docling-upgrade
    title: "Upgrade Docling and pin every model"
    depends_on: []
    complexity: M
    touches:
      - convert/requirements.in
      - convert/requirements.txt
      - convert/requirements-torch.in
      - convert/requirements-torch.txt
      - convert/models.json
      - convert/fetch_models.py
      - Dockerfile.convert
      - src/knowledge_hub/distribution/components.json
      - pyproject.toml
      - tests/unit/test_kh_convert_requirements.py
      - tests/unit/test_components.py
      - tests/unit/test_convert_models.py
    edit:
      - convert/requirements.in
      - convert/requirements.txt
      - convert/requirements-torch.in
      - convert/requirements-torch.txt
      - convert/models.json
      - convert/fetch_models.py
      - Dockerfile.convert
      - src/knowledge_hub/distribution/components.json
      - pyproject.toml
      - tests/unit/test_kh_convert_requirements.py
      - tests/unit/test_components.py
      - tests/unit/test_convert_models.py
    read:
      - src/knowledge_hub/distribution/versions.py
      - scripts/release_metadata.py
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/table_chunks.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/architecture/release.md, and the named sections of docs/plans/163/plan.md
      Design: 3.13 and "Models" in 3.6.
      1. Set the pins of the 3.13 table in the two .in files, compile the .txt files with `--generate-hashes`, and make Dockerfile.convert install with `--require-hashes`. docling-slim 2.159.2 and docling-core 2.110.0 are fixed. If the index refuses a companion pin, take the newest version docling-slim 2.159.2 accepts and report a deviation line.
      2. components.json: converter.docling "2.159.2" and build_epoch 2; add convert/models.json and convert/fetch_models.py to its inputs.
      3. convert/models.json: a list of {repo_id, revision (40 hex), files: [{path, sha256, size}], use}. Entries: the default layout model, docling-layout-egret-large, the TableFormer model, TableFormer V2, the form field classifier (revision 4f29a8a99a3fe1a549078e354df2dc5ef3c67466) and the bge-m3 tokenizer files, plus the Tesseract best data for eng and hun and the TSV configuration by commit and SHA-256. Granite Docling V2 (revision 1188de9c73d1944d15bbd03ea8691fffe9d1ac09) is listed with use "external" and no files. Use the revisions of the model table in plan section 3.13 as they are; p1 adds the file hashes only.
      4. convert/fetch_models.py (standard library and huggingface_hub): downloads exactly the listed files, checks size and SHA-256, writes the inventory manifest, fails on any difference or extra file. Dockerfile.convert calls it instead of `docling-tools models download`; the new Tesseract data goes to /opt/kh/tessdata-best, the Debian data stays.
      5. pyproject.toml, extra dev: add `docling-slim[convert-core,feat-chunking,format-pdf,format-docx,format-pptx,format-xlsx,format-html]==2.159.2`. The hub's own dependencies do not change and tests/unit/test_import_boundary.py stays unchanged and green.
      6. Tests: every pin of requirements.txt has a hash; models.json holds only 40 character revisions; a fake download with a wrong hash or an extra file fails; the private names used by pdf_backend.py and table_chunks.py exist.
      7. Report the line `environment: every checkout runs .venv/bin/python -m pip install -e ".[dev]" after this merge`.
      Stop with status=blocked if a model revision or file cannot be read because the host is refused, if the dev extra conflicts with the hub's own pins, or if a private name of step 6 is gone.
    acceptance:
      - "components.json and requirements.txt name the same Docling version"
      - "test_convert_models.py covers a wrong hash, an extra file and a branch name instead of a commit"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p2-layout-corpus
    title: "Synthetic layout corpus with an exact truth"
    depends_on: []
    complexity: M
    touches:
      - scripts/make_layout_pdf.py
      - src/kh_convert/selftest-layout.pdf
      - tests/support/layout_truth.py
      - tests/unit/test_layout_corpus.py
    edit:
      - scripts/make_layout_pdf.py
      - src/kh_convert/selftest-layout.pdf
      - tests/support/layout_truth.py
      - tests/unit/test_layout_corpus.py
    read:
      - scripts/make_selftest_pdf.py
      - scripts/make_tables_pdf.py
      - tests/unit/test_selftest_pdf.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.9 (classes D1 to D12).
      1. Write scripts/make_layout_pdf.py like scripts/make_tables_pdf.py: standard library only, deterministic, invented content, `import make_selftest_pdf as base`. Pages: 1-3 one indexation table on dots, on cross-hatch and on dark hatch; 4-5 two adjacent tables with different columns; 6 a table on dots without any control; 7-8 an offer with an empty option above the subtotal, ruled and unruled; 9 vertical group labels over several rows; 10 monthly payments with one true blank cell; 11 drawn check boxes, selected and not; 12 typed signs; 13 payment labels with values and periods; 14-15 a continued table with repeated headings, then one with a changed column set; 16 the paired progressive table with 75 percentage pairs; 17 a four by four matrix with dash, blank and zero and repeated equal values; 18 a table with two heading rows, units and periods; 19 a column label line above a list that looks like a heading; 20 valid characters where the text layer holds another digit than the drawn glyph; 21 an edition of a rule marked "reference" and page 22 the governing one with another value; 23 a table heading for a "selected" option and one for a "general" option.
      2. Commit the output as src/kh_convert/selftest-layout.pdf.
      3. tests/support/layout_truth.py: the exact cells, spans, headings, controls and label-value pairs per page, `D_CLASS` (page to class) and `layout_report(document) -> {wrong, unresolved}`; wrong is any cell, state or pair that differs, unresolved one that is absent.
      4. Tests: a fresh run equals the committed bytes; the 75 pairs and the 16 matrix cells are in the truth; layout_report finds each of five deliberate changes.
      Stop with status=blocked if the file is larger than 400 KB.
    acceptance:
      - "A fresh run of the script equals the committed PDF"
      - "test_layout_corpus.py asserts the 75 pairs and the matrix by row, heading and value"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p3-form-corpus
    title: "Synthetic form, scan and mixed corpus"
    depends_on: []
    complexity: M
    touches:
      - scripts/make_form_pdf.py
      - src/kh_convert/selftest-form.pdf
      - src/kh_convert/selftest-mixed.pdf
      - tests/support/form_truth.py
      - tests/unit/test_form_corpus.py
    edit:
      - scripts/make_form_pdf.py
      - src/kh_convert/selftest-form.pdf
      - src/kh_convert/selftest-mixed.pdf
      - tests/support/form_truth.py
      - tests/unit/test_form_corpus.py
    read:
      - scripts/make_selftest_pdf.py
      - scripts/make_broken_pdf.py
      - tests/unit/test_selftest_pdf.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.9 (control_state, label_value, text_agreement).
      1. scripts/make_form_pdf.py writes two deterministic files with the standard library. selftest-form.pdf: page 1 a filled form whose text layer is unreadable, with leader lines, five filled fields, one hidden field and four boxes; page 2 a sound form with a yes and no option group whose value is inherited, a selected, an unselected and an unanswered control; page 3 a control whose value and appearance state disagree and a drawn mark in an unselected field; page 4 an unreadable layer with one sentence in very light print.
      2. selftest-mixed.pdf: page 1 a scanned Hungarian and English page (image only), page 2 text beside a picture that holds text, page 3 no text at all.
      3. tests/support/form_truth.py: fields with label, value, state and visibility, the lost sentence, the expected page kinds and `form_report(document) -> {wrong, unresolved, leaked_hidden}`.
      4. Tests: fresh run equals the committed bytes; the truth lists each control once; form_report finds a swapped state, a missing control and a leaked hidden value.
      Stop with status=blocked if the standard library cannot draw the scanned page within 300 KB.
    acceptance:
      - "A fresh run of the script equals both committed PDFs"
      - "test_form_corpus.py proves that a hidden value in the output is reported"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p4-native-documents
    title: "Recognized documents, right and wrong, for each failure class"
    depends_on: [p1-docling-upgrade, p2-layout-corpus, p3-form-corpus]
    complexity: M
    touches:
      - tests/support/native_docs.py
      - tests/unit/test_native_docs.py
    edit:
      - tests/support/native_docs.py
      - tests/unit/test_native_docs.py
    read:
      - tests/support/layout_truth.py
      - tests/support/form_truth.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.9 (the table of checks).
      1. tests/support/native_docs.py builds DoclingDocument objects with docling-core from the truth files: `right(page)` for each corpus page and `wrong(d_class)` for D1 to D12, one deliberate fault each: D1 no heading row and the unit line outside; D2 a group row as a plain row; D3 two tables joined; D4 one cell emptied; D5 an empty cell reported as a check box; D6 the subtotal one row lower; D7 a vertical label owning one row too few; D8 a selected control inverted; D9 a selected control missing; D10 the value without its label and period; D11 another valid digit; D12 the column label line as a heading of the next block.
      2. `partial(page)` (a failed page) and `oversize(cells)` for the limits.
      3. Tests: layout_report and form_report are clean for every right(page) and find exactly the one fault of every wrong(d_class); each document survives a JSON round trip byte for byte after canonical serialization.
      Stop with status=blocked if docling-core cannot express a control or a span of the truth.
    acceptance:
      - "One parametrized test covers D1 to D12, right and wrong"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p5-frames
    title: "Bounded frames and one normalization for both services"
    depends_on: []
    complexity: S
    touches:
      - src/kh_convert/frames.py
      - src/kh_convert/normalize.py
      - src/knowledge_hub/processing/frames.py
      - tests/unit/test_stage_frames.py
    edit:
      - src/kh_convert/frames.py
      - src/kh_convert/normalize.py
      - src/knowledge_hub/processing/frames.py
      - tests/unit/test_stage_frames.py
    read:
      - src/knowledge_hub/processing/normalize.py
      - src/knowledge_hub/processing/contract.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/architecture/design.md (Document processing), and the named sections of docs/plans/163/plan.md
      Design: 3.5 (first paragraph) and 3.14 (frames.py).
      1. Write kh_convert/frames.py with the names of 3.14, standard library only. Check order in decode: manifest length against the limit, manifest JSON (depth 32, no duplicate keys, no NaN), part names against `names` without repetition, sizes against the caps before any slice, the sum against the body, the hashes.
      2. gunzip reads with zlib.decompressobj in steps of 1 MiB, stops at the cap, refuses a truncated stream and trailing data.
      3. Copy the file to knowledge_hub/processing/frames.py and processing/normalize.py to kh_convert/normalize.py, unchanged.
      4. Tests: round trip; a length of 2^63, a duplicate part, a short body, trailing bytes, a wrong hash, JSON of depth 1000, a gzip bomb of 1 GiB with a peak below 200 MiB (tracemalloc); both pairs of files are equal.
      Stop with status=blocked if processing/normalize.py imports a module of the hub.
    acceptance:
      - "Each malformed frame has a test that names its error code"
      - "A test asserts that both copies are equal"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p6-profile-walk
    title: "Check profiles against Docling's own option models"
    depends_on: [p1-docling-upgrade]
    complexity: M
    touches:
      - src/kh_convert/profiles/__init__.py
      - src/kh_convert/profiles/model.py
      - src/kh_convert/profiles/walk.py
      - tests/unit/test_profile_walk.py
    edit:
      - src/kh_convert/profiles/__init__.py
      - src/kh_convert/profiles/model.py
      - src/kh_convert/profiles/walk.py
      - tests/unit/test_profile_walk.py
    read:
      - src/kh_convert/worker.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.6 (Resolution, steps 1 to 4 and 6) and 3.14.
      1. model.py: Problem, ProfileError and Resolved.
      2. walk.merge: follows `extends` (cycle and unknown parent are problems), merges maps, replaces lists and scalars.
      3. walk.build: walks the value with `model_fields` at every depth; `unknown_option` with the dotted path; a field typed by a base class needs `kind` or `engine_type`, looked up in a map made from the concrete subclasses of BaseOptions and of the engine option classes; `unknown_kind` lists the known ones; `preset` uses the upstream preset registry and the remaining keys override it; upstream validation errors become `invalid_value` with the profile's path. Never import a table or layout factory (they need torch).
      4. Tests with Docling 2.159.2: a misspelled key at depth 1 and 3; `ocr_options: {kind: tesseract}` gives the Tesseract class and not the base class; `layout_options` with preset layout_egret_large; `heading_hierarchy_options` (no Knowledge Hub field) reaches PdfPipelineOptions; a value of a wrong type; an `extends` cycle; a round trip of build and dump. Scenario names: see acceptance.
      Stop with status=blocked if a field typed by a base class has two concrete classes with one kind.
    acceptance:
      - "Named tests cover the scenarios \"Misspelled option\", \"Option without a field of its own\""
      - "No list of allowed option names exists in walk.py"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p7-profile-security
    title: "Security policy and classification of options"
    depends_on: [p6-profile-walk]
    complexity: M
    worker_level: strong
    worker_level_reason: "the boundary that keeps addresses, paths and code out of an open option tree is security sensitive"
    touches:
      - src/kh_convert/profiles/classes.py
      - src/kh_convert/profiles/security.py
      - tests/unit/test_profile_security.py
    edit:
      - src/kh_convert/profiles/classes.py
      - src/kh_convert/profiles/security.py
      - tests/unit/test_profile_security.py
    read:
      - src/kh_convert/profiles/walk.py
      - src/kh_convert/profiles/model.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, docs/guides/local-confidential.md, and the named sections of docs/plans/163/plan.md
      Design: 3.6 from "Which options are open" to "Models".
      1. classes.py: classify(model, field) by type as the first table says; CLASSES holds each text, list, map, tuple or Any field of the accepted formats as open, typed (with its key table) or closed (with its reason); REVIEWED_SWITCHES holds each reviewed switch and fixed-word field of every accepted model at any depth; another one answers `unclassified_option`. Match exact field names, never parts of names. The closed table of 3.6 is the minimum.
      2. security.py: SecurityPolicy (strict: vlm_available, gate_route, model_paths, extra_manifest_sha256, ceilings) loaded from JSON; the built-in default forbids sends_pages; check() descends into every nested model, `engine_overrides` and `api_overrides` and returns `forbidden_by_policy`, `unclassified_option` or `over_limit` with the path. An API engine is legal only at vlm_options of the vlm pipeline.
      3. Tests: a synthetic upstream model with each dangerous shape (text address, map of text, list of tuples, Any, path, a new switch and a new fixed word on a subclass of PipelineOptions) fails the classification; every field of the accepted models is classified; each example of the closed table in a profile is refused with its path; an API engine in code, chart, layout, OCR and picture options, a KServe engine and one hidden in `engine_overrides` or `api_overrides` are refused with their path; one over-limit value per ceiling.
      Stop with status=blocked if more than 60 text or map fields need a class that 3.6 does not settle; list them.
    acceptance:
      - "Named tests cover the scenarios \"Forbidden option\", \"New upstream option that needs review\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p7b-profile-catalogue
    title: "Model inventory and catalogue of options"
    depends_on: [p7-profile-security]
    complexity: M
    touches:
      - src/kh_convert/profiles/inventory.py
      - src/kh_convert/profiles/catalog.py
      - tests/unit/test_profile_catalog.py
    edit:
      - src/kh_convert/profiles/inventory.py
      - src/kh_convert/profiles/catalog.py
      - tests/unit/test_profile_catalog.py
    read:
      - src/kh_convert/profiles/classes.py
      - src/kh_convert/profiles/security.py
      - src/kh_convert/profiles/walk.py
      - convert/models.json
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.6 (Models, and the catalogue in "Which options are open").
      1. inventory.py: loads the manifests, verifies the files at start, accepts only safetensors, ONNX, JSON and tokenizer files (and the form classifier's .npz, read without pickle), pins the revision of a preset, `model_unavailable` otherwise.
      2. catalog.py: per content type, pipeline and stage the kinds, presets, defaults, JSON schemas and closed fields with reasons; the discriminator is added because the upstream schema omits it.
      3. Tests: every field of the accepted models appears once, as open, typed or closed; an altered weight, an extra .py or .bin and a changed manifest stop the start; a model outside the inventory is a problem and no download function is called.
      Stop with status=blocked if a model of models.json needs a pickle file.
    acceptance:
      - "Named tests cover the scenarios \"Catalogue\", \"Model that is not provisioned\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p8-profile-resolve
    title: "Presets, effective configuration and fingerprint inputs"
    depends_on: [p7b-profile-catalogue]
    complexity: M
    touches:
      - src/kh_convert/profiles/presets.py
      - src/kh_convert/profiles/resolve.py
      - tests/unit/test_profile_resolve.py
    edit:
      - src/kh_convert/profiles/presets.py
      - src/kh_convert/profiles/resolve.py
      - tests/unit/test_profile_resolve.py
    read:
      - src/kh_convert/profiles/walk.py
      - src/kh_convert/profiles/security.py
      - src/kh_convert/profiles/inventory.py
      - src/kh_convert/worker.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.4 and 3.6 (Resolution steps 5, 7 and 8, Built-in presets).
      1. presets.py: legacy-v1 (marker only, no options accepted), native-standard, native-quality, granite-full as data in the profile format; a test asserts exactly these four names.
      2. resolve.py: resolve() runs steps 1 to 8 and returns Resolved. `unsupported_combination` for a pipeline that the content type does not take. effective replaces the route by the model identity. operational takes timeouts, threads and batch sizes. recognition_input and derived_input hold exactly the rows of 3.4.
      3. The transformers engine is set to `load_in_8bit: false` in the preset; the revision `main` of every upstream preset is replaced by the inventory's commit.
      4. Tests, one per option family of the brief, each by configuration only: OCR engine, languages and options; layout model; table model and its settings; form extraction; image scale; VLM preset, generation and pipeline options; tokenizer, chunker, serializer (Markdown and triplets), merge_peers, repeated headings, token budget. Further: a serializer change leaves recognition_input equal; an unused model change leaves both equal; a DOCX with vlm is refused; no effective output holds an address, header or key; the native default policy refuses granite-full.
      Stop with status=blocked if a preset of 2.159.2 named in 3.6 does not exist.
    acceptance:
      - "Named tests cover the scenarios \"Engine and models change by configuration\", \"Unsupported combination\", \"Secrets are not shown\", \"Serializer change\", \"Unused model changes\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p9-stage-routes
    title: "Stage contract v2 with a watched child for every stage"
    depends_on: [p5-frames, p8-profile-resolve]
    complexity: M
    worker_level: strong
    worker_level_reason: "process isolation and content-free errors are security sensitive"
    touches:
      - src/kh_convert/server.py
      - src/kh_convert/settings.py
      - src/kh_convert/stages.py
      - src/kh_convert/child.py
      - tests/unit/test_kh_convert_server.py
      - tests/unit/test_kh_convert_stages.py
    edit:
      - src/kh_convert/server.py
      - src/kh_convert/settings.py
      - src/kh_convert/stages.py
      - src/kh_convert/child.py
      - tests/unit/test_kh_convert_server.py
      - tests/unit/test_kh_convert_stages.py
    read:
      - src/kh_convert/worker.py
      - src/kh_convert/frames.py
      - src/kh_convert/profiles/resolve.py
      - src/kh_convert/profiles/catalog.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, docs/architecture/design.md (Document processing), and the named sections of docs/plans/163/plan.md
      Design: 3.5 and 3.14 (stages.py). The v1 routes and their tests stay unchanged.
      1. child.py: move the watched child of server.run_child here (kill on time and memory, own process group); server.run_child calls it. For v2 the child drops the log records of docling, pydantic and urllib3, sends its error output to a byte counter, and answers with fixed codes: `recognition_failed`, `document_password`, `document_invalid`, `page_inference_error`, `page_truncated`, `page_repetition`, `timeout`, `memory`, `stage_unavailable`, `internal`.
      2. stages.py: the table of the routes of 3.5 with allowed part names and caps; loads `kh_convert.<module>:run` inside the child; 501 for a missing module.
      3. server.py: the v2 routes behind the same token check; recognize has one slot, derive and evidence share two others; busy answers 429; DELETE /v2/jobs/{id} kills the child of that id; POST /v2/jobs/{id}/lease renews a job with sends_pages, whose child is killed 90 seconds after the last renewal or when the connection is gone; /v2/ready answers {ready, reason, configuration_hash}, the last one relayed from the gate, and is ready with a null hash without an approved route.
      4. settings.py: KHC_SECURITY_FILE; the service does not start with an unreadable or invalid file.
      5. Tests with fake stage modules: a stage that prints, logs and raises a canary text leaks it nowhere; a crash and a memory overrun in each stage give a contract failure and the next call works; cancel; no renewal and a dropped connection each end the whole process group; 429; every malformed frame answers 400 without a child; the token is required on each route.
      Stop with status=blocked if a v1 test needs a change of its expectation.
    acceptance:
      - "The v1 tests in test_kh_convert_server.py pass unchanged"
      - "The canary test covers log, answer and error of each stage"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p10-recognize
    title: "Recognition stage with native and page image pipelines"
    depends_on: [p9-stage-routes, p4-native-documents]
    complexity: M
    touches:
      - src/kh_convert/recognize.py
      - tests/unit/test_kh_convert_recognize.py
    edit:
      - src/kh_convert/recognize.py
      - tests/unit/test_kh_convert_recognize.py
    read:
      - src/kh_convert/stages.py
      - src/kh_convert/worker.py
      - src/kh_convert/profiles/resolve.py
      - src/kh_convert/settings.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.5, 3.6 and the example profiles.
      1. recognize.run: verifies the hash of the original, resolves the profile, builds the format options of the content type from Resolved, converts with upstream classes only (no custom PDF backend, no text or table repair), and returns the part `document` (canonical JSON of the DoclingDocument, gzip with a zero time stamp) and a manifest with per page outcome, codes and numbers, versions, models and effective configuration.
      2. vlm pipeline: the route and the token come only from the security policy; set the request timeout explicitly; set `enable_remote_services` in code; a page that ends with an inference error, the token limit or a repetition is listed with its code and the state is `partial`.
      3. Before and after figures of an OCR recovery are `null` with the reason `no_reference` when the earlier layer was unreadable.
      4. Pages without text, a password, too many pages and too large images map to the codes of p9.
      5. Tests replace DocumentConverter by a fake that returns documents of native_docs.py: option objects arrive with the right classes; partial pages; a refused route never opens a socket (socket patched to raise); a DOCX, a PPTX, an HTML file and a PDF that name a remote image, an external relation or a link convert without a socket; no upstream error text in the manifest; the same input gives the same bytes.
      Stop with status=blocked if DocumentConverter cannot be built without torch even with a fake; report the import.
    acceptance:
      - "Named tests cover the scenarios \"Unknown reference\""
      - "A grep finds no import of tables.py, table_chunks.py, table_marks.py, text_repair.py or symbol_fonts.py in recognize.py"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p11-derive
    title: "Derivation stage: serializer, chunker and exact token counts"
    depends_on: [p9-stage-routes, p4-native-documents]
    complexity: M
    touches:
      - src/kh_convert/derive.py
      - tests/unit/test_kh_convert_derive.py
    edit:
      - src/kh_convert/derive.py
      - tests/unit/test_kh_convert_derive.py
    read:
      - src/kh_convert/chunks.py
      - src/kh_convert/describe.py
      - src/kh_convert/normalize.py
      - src/kh_convert/profiles/resolve.py
      - tests/support/native_docs.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.4, 3.5 and the derivation part of the example profile.
      1. derive.run: reads the native document through gunzip and DoclingDocument, refuses image addresses other than `data:`, imports no recognizer.
      2. A public ChunkingSerializerProvider returns ChunkingDocSerializer(doc, table_serializer) with MarkdownTableSerializer or TripletTableSerializer and the MarkdownParams of the profile; HybridChunker gets tokenizer, merge_peers, repeat_table_header, omit_header_on_overflow and that provider. No private chunker method is used.
      3. Each chunk: text, embed_text (headings plus text), headings, page_from, page_to, boxes, table numbers, all after normalize(); the token count is taken from the stored embed_text with the profile's tokenizer. A chunk above the budget is split by the upstream plain text splitter; if it is still above, the stage fails with `token_budget`.
      4. Text that a model wrote (annotations of pictures and charts) always gets the marker of describe.py; a test covers it. A table without a recognized heading row is marked `header: unknown`; its first data row is never called a heading.
      5. Tests: exact row, heading and value relations for the 75 pairs, the matrix, two heading rows and the continued table, in Markdown and in triplets; repeated headings at split borders; budgets 128 and 512 with a real tokenizer built in the test from a small vocabulary; importing derive loads neither docling.models nor torch (checked in a subprocess); equal input gives equal bytes.
      Stop with status=blocked if the public interface cannot keep one chunk below the budget without a private method.
    acceptance:
      - "Named tests cover the scenarios \"Budget holds\""
      - "The subprocess test proves that no recognizer module is imported"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p12-evidence-tables
    title: "Evidence checks for tables"
    depends_on: [p9-stage-routes, p4-native-documents]
    complexity: M
    touches:
      - src/kh_convert/evidence/__init__.py
      - src/kh_convert/evidence/source.py
      - src/kh_convert/evidence/tables.py
      - tests/unit/test_evidence_tables.py
    edit:
      - src/kh_convert/evidence/__init__.py
      - src/kh_convert/evidence/source.py
      - src/kh_convert/evidence/tables.py
      - tests/unit/test_evidence_tables.py
    read:
      - src/kh_convert/stages.py
      - src/kh_convert/tables.py
      - tests/support/native_docs.py
      - tests/support/layout_truth.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.9 (the first five checks) and 3.14.
      1. source.py: from the original with docling-parse and pypdfium2: words with boxes, ruled lines, filled areas, page size; public interfaces only. A page without a text layer gives `not_run` with reason `no_text_layer` for the checks that need it.
      2. evidence/__init__.py run(): executes the registered checks (`tables`, `controls`, `text`, `headings`, `compare`; a missing module gives `not_run`, reason `not_installed`), validates that no item holds text, and returns the measurements.
      3. tables.py: table_text_coverage, table_header, table_groups, table_boundary, table_alignment, each version 1, each reading the document and never changing it. Every item: reason code, page, box, numbers.
      4. Tests on native_docs: wrong(D1), D2, D3, D4, D6 and D7 each give an item of the listed check on the right page; right(page) of all positive controls gives none; a true blank, a dash and a zero give none; a document hash before and after is equal; a scan gives `not_run`.
      Stop with status=blocked if a positive control cannot stay clean while its wrong twin is found; name the pair.
    acceptance:
      - "One parametrized test covers D1, D2, D3, D4, D6 and D7 and all positive table controls"
      - "No measurement holds a word of the document (checked over the whole corpus)"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p13-evidence-content
    title: "Evidence checks for controls, text, headings and two readings"
    depends_on: [p12-evidence-tables]
    complexity: M
    touches:
      - src/kh_convert/evidence/controls.py
      - src/kh_convert/evidence/text.py
      - src/kh_convert/evidence/headings.py
      - src/kh_convert/evidence/compare.py
      - tests/unit/test_evidence_content.py
    edit:
      - src/kh_convert/evidence/controls.py
      - src/kh_convert/evidence/text.py
      - src/kh_convert/evidence/headings.py
      - src/kh_convert/evidence/compare.py
      - tests/unit/test_evidence_content.py
    read:
      - src/kh_convert/evidence/__init__.py
      - src/kh_convert/evidence/source.py
      - tests/support/native_docs.py
      - tests/support/form_truth.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.9 (the last five checks).
      1. controls.py control_state: compares field value, appearance state and drawn mark with the recognized control; hidden fields are counted and never named; inconsistent or unreadable evidence is an item, not a guess.
      2. controls.py label_value: a value, amount or period without a label in the same block or row.
      3. text.py text_agreement: digits and words of the text layer against an OCR reading of the same area (Tesseract through the settings' command, bounded to 200 areas per document, the figure of unread areas is reported); unreadable characters; loss judged by place and not by count.
      4. headings.py heading_scope: a heading inside a table area, a column label line used as heading, a jump in level.
      5. compare.py cross_recognition: with two documents, differences by place; agreement gives no item and no credit.
      6. Tests: wrong(D5), D8, D9, D10, D11 and D12 are found; right(page) stays clean; a selected, an unselected and an unanswered control are told apart; a disagreeing control is an item; the OCR call is replaced by a fake, and a missing OCR engine gives `not_run`.
      Stop with status=blocked if D11 or D12 cannot be found without a rule that also marks a positive control.
    acceptance:
      - "One parametrized test covers D5, D8, D9, D10, D11 and D12 and the positive controls"
      - "A hidden field value appears in no output"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p14-converter-selftest
    title: "Self-test of the stages in the image"
    depends_on: [p10-recognize, p11-derive, p13-evidence-content]
    complexity: M
    touches:
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest_stages.py
      - Dockerfile.convert
      - .github/workflows/ci.yml
      - tests/unit/test_selftest_stages.py
    edit:
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest_stages.py
      - Dockerfile.convert
      - .github/workflows/ci.yml
      - tests/unit/test_selftest_stages.py
    read:
      - src/kh_convert/selftest_expected.py
      - convert/models.json
      - src/kh_convert/stages.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/architecture/release.md, docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.13 (Compatibility facts), 3.6 (Built-in presets).
      1. selftest_stages.py: runs recognize, derive and evidence on the committed synthetic PDFs, a DOCX, a PPTX and a PNG made in the test, with native-standard and native-quality; checks that layout, table and OCR engines are registered; compares with the truth: a cell may be right or marked by a check, never wrong and unmarked. A DOCX, a PPTX, an HTML file and a PDF that name a remote image or an external relation run through the real recognize with socket.connect and getaddrinfo patched to record and raise; the record must stay empty. Prints numbers per page and no text. A wrong unmarked cell fails.
      2. Known misses of the real models are listed in `EXPECTED_DOUBT` by page and check, never as passed cells.
      3. selftest.py: `--stages` runs it after the v1 self-test; the v1 result of legacy-v1 is printed as a comparison with the numbers in selftest_expected.py.
      4. ci.yml, job convert-image: add the `--stages` run with `--network none`; keep the time limit of 90 minutes. The report names this file under Security.
      5. Dockerfile.convert copies the new packages; the truth files needed at run time move into selftest_stages.py as data.
      6. Unit tests run the comparison code against native_docs right and wrong.
      Stop with status=blocked if the image needs a network at run time.
    acceptance:
      - "A unit test reads ci.yml and finds the --stages run with --network none for both platforms"
      - "The report says whether Docker was available and the image self-test ran, or `not run`"
      - "The unit test proves that a wrong unmarked cell fails the self-test"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p15-stage-tables
    title: "Tables for recognitions and assessments"
    depends_on: []
    complexity: M
    worker_level: strong
    worker_level_reason: "row policies and grants are the confidentiality boundary"
    touches:
      - src/knowledge_hub/migrations/0032_processing_stages.sql
      - tests/integration/test_stage_tables.py
      - tests/integration/test_rest_content.py
      - tests/integration/test_rls_policies.py
      - tests/integration/test_schema_tables.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0032_processing_stages.sql
      - tests/integration/test_stage_tables.py
      - tests/integration/test_rest_content.py
      - tests/integration/test_rls_policies.py
      - tests/integration/test_schema_tables.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0019_renditions.sql
      - src/knowledge_hub/migrations/0010_governance.sql
      - src/knowledge_hub/web/content.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (roles and grants, Document processing), and the named sections of docs/plans/163/plan.md
      Design: 3.3.
      1. 0032_processing_stages.sql: kh.recognitions, kh.assessments, the new columns of kh.renditions and kh.policies (defaults: processing null, enhancement 'off', provisional 'allow', verification 'none', promotion 'review', auto_requires empty) and the foreign keys of 3.3.
      2. Rights exactly as the table of 3.3, FORCE ROW LEVEL SECURITY on each table. Replace the select policy of kh.renditions for kh_app by the rule of 3.3 (active, native, or active before); recognitions and assessments only for the active rendition.
      3. Triggers: origin comes from the kind of the recognition; a finished recognition cannot be changed; an assessment cannot be updated, and is deleted only with its rendition.
      4. test_stage_tables.py: a matrix per role (kh_app, kh_indexer, kh_review, kh_bi, PUBLIC), table and verb; an enhanced result beside the active one is invisible to kh_app in each table; an insert with an enhanced recognition and no origin is stored as enhanced; old renditions read as before. test_rest_content.py: the content of a retired revision still works, also with an unused enhanced rendition present, which is not shown. Add the tables to the lists of the other test files.
      Stop with status=blocked if a reader other than web/content.py needs a rendition that the new rule hides; name it.
    acceptance:
      - "The matrix test covers each role, table and verb"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p15b-build-tables
    title: "Tables for builds, queue, promotions and grants"
    depends_on: [p15-stage-tables]
    complexity: M
    worker_level: strong
    worker_level_reason: "grants decide what the worker role can forge"
    touches:
      - src/knowledge_hub/migrations/0033_stage_builds.sql
      - tests/integration/test_build_tables.py
      - tests/integration/test_rls_policies.py
      - tests/integration/test_schema_tables.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0033_stage_builds.sql
      - tests/integration/test_build_tables.py
      - tests/integration/test_rls_policies.py
      - tests/integration/test_schema_tables.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0032_processing_stages.sql
      - src/knowledge_hub/migrations/0018_job_lanes.sql
      - src/knowledge_hub/migrations/0017_drop_git.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (roles and grants, Indexer), and the named sections of docs/plans/163/plan.md
      Design: 3.3 and the row of kh.enhancements in 3.8.
      1. 0033_stage_builds.sql: kh.index_builds, kh.staged_chunks (the columns of kh.chunks that a build needs), kh.index_identity, kh.enhancements, kh.enhancement_control (one row), kh.promotions, kh.candidate_grants, kh.profile_state, with keys, the partial unique index and the foreign keys of 3.3.
      2. Rights exactly as the table of 3.3. kh_app gets no right on staged_chunks yet.
      3. Trigger: staged rows cannot be inserted, updated or deleted singly after their build is ready; they go with the build.
      4. Extend the kind check of kh.index_jobs with 'build_index' and 'validate_profiles'.
      5. test_build_tables.py: the matrix per role, table and verb; the ready trigger; one active build per document. Add the tables to the lists of the other test files.
      Stop with status=blocked if kh.chunks has a column whose value only its trigger knows and that a build would need.
    acceptance:
      - "Named tests cover the scenarios \"Worker role\""
      - "The matrix test covers each role, table and verb"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p16-hub-stage-client
    title: "Hub side of the stage contract"
    depends_on: [p5-frames]
    complexity: M
    touches:
      - src/knowledge_hub/processing/contract_v2.py
      - src/knowledge_hub/processing/stage_client.py
      - src/knowledge_hub/processing/fingerprints.py
      - tests/support/fake_stages.py
      - tests/unit/test_stage_client.py
      - tests/unit/test_fingerprints.py
    edit:
      - src/knowledge_hub/processing/contract_v2.py
      - src/knowledge_hub/processing/stage_client.py
      - src/knowledge_hub/processing/fingerprints.py
      - tests/support/fake_stages.py
      - tests/unit/test_stage_client.py
      - tests/unit/test_fingerprints.py
    read:
      - src/knowledge_hub/processing/client.py
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/frames.py
      - tests/support/fake_converter.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/architecture/design.md (Document processing), and the named sections of docs/plans/163/plan.md
      Design: 3.4, 3.5 and 3.14.
      1. contract_v2.py: strict models (no unknown keys, bounded lists and texts, finite numbers); error texts are only the fixed codes; refuse chunks where normalize(text) != text and token counts above the budget.
      2. stage_client.py: StageClient with httpx, no proxy from the environment, no redirect, token file, caps before reading, a job id per call and renew_lease(job_id); a renewal for an unknown job is an error the caller sees; error classes StageBusy (429), StageUnavailable, StageRejected(code).
      3. fingerprints.py: canonical() and the four functions, by 3.4.
      4. fake_stages.py: a Starlette service with the v2 routes, scripted outcomes (success, partial, busy, gone, wrong hash, oversize), a counter per route (the lease route too), a scripted configuration_hash from /v2/ready, and a mode without v2.
      5. Tests: each answer model against malformed input; hashes; busy; a fingerprint is stable over key order and changes for each listed input; it does not change for an address, token, timeout or instance.
      Stop with status=blocked if httpx cannot stream with the caps.
    acceptance:
      - "test_fingerprints.py has one case per row of the table in 3.4"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p17-hub-config
    title: "Configuration of profiles and enhancement policies"
    depends_on: [p15-stage-tables]
    complexity: M
    touches:
      - src/knowledge_hub/processing/profiles.py
      - src/knowledge_hub/processing/config.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/config.py
      - src/knowledge_hub/policy/model.py
      - src/knowledge_hub/setup/governance.py
      - deploy/kh.example.yaml
      - src/knowledge_hub/distribution/bundle/kh.example.yaml
      - tests/unit/test_processing_config.py
      - tests/unit/test_settings.py
      - tests/unit/test_policy_model.py
      - tests/integration/test_governance_setup.py
    edit:
      - src/knowledge_hub/processing/profiles.py
      - src/knowledge_hub/processing/config.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/config.py
      - src/knowledge_hub/policy/model.py
      - src/knowledge_hub/setup/governance.py
      - deploy/kh.example.yaml
      - src/knowledge_hub/distribution/bundle/kh.example.yaml
      - tests/unit/test_processing_config.py
      - tests/unit/test_settings.py
      - tests/unit/test_policy_model.py
      - tests/integration/test_governance_setup.py
    read:
      - src/knowledge_hub/migrations/0032_processing_stages.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/reference/configuration.md, docs/guides/governance.md, and the named sections of docs/plans/163/plan.md
      Design: 3.6 (example), 3.8 (policy block) and 3.14 (Settings).
      1. profiles.py: ProfilesConfig {defaults, profiles}; PRESET_NAMES = ("legacy-v1", "native-standard", "native-quality", "granite-full"); profile_for: the policy's profile, else defaults for the content type, else legacy-v1; names `[a-z0-9-]{1,40}`; a profile named like a preset is refused; the option trees stay opaque here and are checked by the converter's resolver; EnhancementPolicy with the keys and values of 3.8, extra keys refused.
      2. config.py KhConfig gains `processing`; PolicyConfig gains `processing` and `enhancement`; `auto` without auto_requires is refused; `mode` other than off without `profile` is refused; an unknown profile name is refused with its path.
      3. processing/config.py: the settings of 3.14 that begin with KH_ (declared in settings.py); the enhancement address without its token file is refused; RouteConditions is loaded strictly from KH_ENHANCEMENT_ROUTE_FILE and refuses on a missing file or key.
      4. setup/governance.py writes the new columns and includes them in the digest and the dry run output.
      5. Both example files: a commented `processing:` block, enhancement off.
      6. Tests: defaults without the keys equal today's rows; round trip; each refusal.
      Stop with status=blocked if deploy/kh.example.yaml does not exist; report the real path.
    acceptance:
      - "Named tests cover the scenarios \"Upgrade changes nothing\""
      - "A kh.yaml without the new keys gives the same policy rows as before plus the defaults"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p18-index-builds
    title: "Build an index beside the active one"
    depends_on: [p15b-build-tables, p16-hub-stage-client]
    complexity: M
    touches:
      - src/knowledge_hub/processing/builds.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/indexer/index_document.py
      - src/knowledge_hub/deps.py
      - tests/integration/test_index_builds.py
      - tests/integration/test_job_lanes.py
    edit:
      - src/knowledge_hub/processing/builds.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/indexer/index_document.py
      - src/knowledge_hub/deps.py
      - tests/integration/test_index_builds.py
      - tests/integration/test_job_lanes.py
    read:
      - src/knowledge_hub/migrations/0033_stage_builds.sql
      - src/knowledge_hub/processing/artifacts.py
      - src/knowledge_hub/processing/fingerprints.py
      - src/knowledge_hub/indexer/process_revision.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (Indexer, Document processing), and the named sections of docs/plans/163/plan.md
      Design: 3.3 (index_builds, staged_chunks, index_identity) and 3.7.
      1. builds.py build(): reads the chunk artifact of a rendition with the bounded gunzip, embeds it with the provider unless the group may not be embedded, writes kh.staged_chunks and marks the build ready in one transaction; a second call with the same key returns the same build; before the rows are stored it locks the document and stores nothing when it is withdrawn, purged or no longer in the build's group; a failure leaves `failed` and no rows, and a retry starts it again.
      2. rebuild_from_artifact(document): a build for the active rendition.
      3. Job kind build_index in the worker, retried like index_document; an embedding outage leaves the build `building`. The worker writes kh.index_identity before its first job.
      4. index_document.py uses the bounded gunzip for its artifact read. Its behaviour does not change in this phase.
      5. Tests: exact number of rows and vectors; idempotence under two concurrent calls; outage and recovery; a local-only group without a permitted provider gives embedded = false; nothing in kh.chunks changes.
      Stop with status=blocked if kh.chunks has a column that the artifact cannot provide.
    acceptance:
      - "A test asserts that kh.chunks is unchanged while a build is made"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p18b-activation-functions
    title: "Database functions that switch an index"
    depends_on: [p18-index-builds]
    complexity: M
    worker_level: strong
    worker_level_reason: "these functions write what every reader sees"
    touches:
      - src/knowledge_hub/migrations/0034_activation_functions.sql
      - tests/integration/test_activation_functions.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0034_activation_functions.sql
      - tests/integration/test_activation_functions.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0028_text_check.sql
      - src/knowledge_hub/migrations/0033_stage_builds.sql
      - src/knowledge_hub/migrations/0017_drop_git.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (Indexer, revisions and approval), and the named sections of docs/plans/163/plan.md
      Design: 3.7 (Atomic visibility, Refreshing an index). Nothing calls these functions yet.
      1. 0034_activation_functions.sql: kh.activate_build (no role may execute it), kh.refresh_active_build (kh_indexer) and kh.publication_rule (internal; the publication checks of today's kh.rendition_ready, copied: publish rule, live submitter key, source, scope, content type, operation, authority ceiling). The advisory lock comes first, then the document row.
      2. Both build functions check the document's state as 3.7 says.
      3. Tests: refresh for a passed, an accepted degraded and an old unchecked rendition, and after chunks were deleted; a draft, a withdrawn and a moved document change nothing; an outdated index identity; the labels, authority and group of the new chunks are the current ones; a wrong number of staged rows raises; kh.publication_rule gives the same answer as kh.rendition_ready on every case of test_rendition_definers.py.
      Stop with status=blocked if the checks of kh.rendition_ready cannot be copied without its side effects.
    acceptance:
      - "No role can execute kh.activate_build and kh.publication_rule"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p19-atomic-activation
    title: "Publish the text and its index in one transaction"
    depends_on: [p18b-activation-functions]
    complexity: M
    worker_level: strong
    worker_level_reason: "the publication definers are the governance boundary and the locking is subtle"
    touches:
      - src/knowledge_hub/migrations/0035_build_activation.sql
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/indexer/index_document.py
      - src/knowledge_hub/processing/builds.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/review/service.py
      - tests/integration/test_atomic_activation.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_rendition_definers.py
      - tests/integration/test_publish_definers.py
      - tests/integration/test_reprocess.py
      - tests/integration/test_metrics.py
      - tests/integration/test_index_document.py
      - tests/integration/test_review_actions.py
      - tests/integration/test_rest_reviews.py
      - tests/integration/test_confidential_matrix.py
      - tests/unit/test_review_service.py
      - tests/support/processed.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0035_build_activation.sql
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/indexer/index_document.py
      - src/knowledge_hub/processing/builds.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/review/service.py
      - tests/integration/test_atomic_activation.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_rendition_definers.py
      - tests/integration/test_publish_definers.py
      - tests/integration/test_reprocess.py
      - tests/integration/test_metrics.py
      - tests/integration/test_index_document.py
      - tests/integration/test_review_actions.py
      - tests/integration/test_rest_reviews.py
      - tests/integration/test_confidential_matrix.py
      - tests/unit/test_review_service.py
      - tests/support/processed.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0034_activation_functions.sql
      - src/knowledge_hub/migrations/0028_text_check.sql
      - src/knowledge_hub/migrations/0026_trust_zone.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (Document processing, revisions and approval), docs/guides/governance.md, and the named sections of docs/plans/163/plan.md
      Design: 3.7 (Atomic visibility, Refreshing an index, Metadata-only revisions).
      1. 0035_build_activation.sql: new versions of kh.rendition_ready, kh.publish_revision, kh.revision_view and kh.published_revision, copied from their newest definition and changed only as 3.7 and 3.9 say: a fitting build is needed (`awaiting_index`, `P0K17`); origin 'enhanced' only as the active rendition of the same original; activation runs after kh.revision_make_published; kh.rendition_ready uses kh.publication_rule; the views add `assessment`, `index_ready`, `hold_reason` and `candidate` (both null for now). kh.publish_revision takes the advisory lock before kh.revision_for_decision locks the row.
      2. worker.py passes the embedder to process_revision, which builds the index before kh.rendition_ready for a passed or degraded rendition. build_index ends as 3.7 says. A metadata-only revision reuses the active rendition.
      3. index_document.py: for a converted document it runs the build_index path; it never drops the job.
      4. review/service.py: on P0K17 queue build_index in a new transaction and answer `index_not_ready` with the text of 3.7.
      5. First run the whole suite with only the migration applied. A present test that asserts an index_document job or a second drain for a converted document changes only in that assertion.
      6. test_atomic_activation.py: 200 searches and reads in threads during 20 switches see only one text each; a metadata-only approval and a restored authority; an outage keeps the old text; two activations, an approval and a move in parallel without a deadlock; a withdrawal by a feed and by an administrator between the end of a build and its refresh: kh.chunks stays empty and search finds nothing.
      Stop with status=blocked if a present test of the governance definers must change its meaning, except where it expected chunks to appear after publication.
    acceptance:
      - "Named tests cover the scenarios \"Search during a change\", \"Embedding is unavailable\", \"Approval waits for the index\", \"Withdrawal during indexing\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p19b-reindex-and-upgrade
    title: "Reindex, model change and pending revisions with builds"
    depends_on: [p19-atomic-activation]
    complexity: S
    touches:
      - src/knowledge_hub/admin/reindex_cmd.py
      - src/knowledge_hub/jobs/requeue.py
      - src/knowledge_hub/indexer/worker.py
      - tests/integration/test_reindex.py
      - tests/integration/test_requeue_stale_model.py
      - tests/integration/test_atomic_activation.py
    edit:
      - src/knowledge_hub/admin/reindex_cmd.py
      - src/knowledge_hub/jobs/requeue.py
      - src/knowledge_hub/indexer/worker.py
      - tests/integration/test_reindex.py
      - tests/integration/test_requeue_stale_model.py
      - tests/integration/test_atomic_activation.py
    read:
      - src/knowledge_hub/processing/builds.py
      - src/knowledge_hub/migrations/0035_build_activation.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (Indexer), docs/guides/embedding.md, and the named sections of docs/plans/163/plan.md
      Design: 3.7 (the paragraph after "Builds are made").
      1. reindex_cmd.py and jobs/requeue.py queue build_index for converted documents and index_document for authored text.
      2. At the start of the worker queue build_index for pending revisions that have a usable rendition and no fitting build; the pass is idempotent and calls no converter.
      3. Tests: reindex and a model change for a passed, an accepted degraded and an old document; a pending revision seeded without a build is approved after the pass; a second pass queues nothing; the activation of a document with 5,000 chunks takes less than 30 seconds and its time is printed.
      Stop with status=blocked if the measured time is above 30 seconds.
    acceptance:
      - "The 5,000 chunk test prints its time"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p20-stage-lifecycle
    title: "Move, withdraw and purge all stage results"
    depends_on: [p19b-reindex-and-upgrade]
    complexity: M
    worker_level: strong
    worker_level_reason: "deletion of confidential content across tables and files"
    touches:
      - src/knowledge_hub/migrations/0036_stage_lifecycle.sql
      - src/knowledge_hub/revisions/object_queue.py
      - src/knowledge_hub/revisions/lifecycle.py
      - src/knowledge_hub/admin/move.py
      - tests/integration/test_stage_lifecycle.py
      - tests/integration/test_document_purge.py
      - tests/integration/test_object_queue.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0036_stage_lifecycle.sql
      - src/knowledge_hub/revisions/object_queue.py
      - src/knowledge_hub/revisions/lifecycle.py
      - src/knowledge_hub/admin/move.py
      - tests/integration/test_stage_lifecycle.py
      - tests/integration/test_document_purge.py
      - tests/integration/test_object_queue.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0012_submit_definers.sql
      - src/knowledge_hub/migrations/0016_admin_definers.sql
      - src/knowledge_hub/migrations/0031_admin_purge.sql
      - src/knowledge_hub/migrations/0030_admin_withdraw.sql
      - src/knowledge_hub/migrations/0026_trust_zone.sql
      - src/knowledge_hub/migrations/0029_object_deletions.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (withdrawal and purge, zones), and the named sections of docs/plans/163/plan.md
      Design: 3.3, 3.7 (move) and 3.12.
      1. 0036_stage_lifecycle.sql: new versions of kh.move_document (five arguments), kh.withdraw_source_documents, kh.admin_withdraw_documents, kh.admin_purge_documents and kh.documents_purge, copied from their newest definition; each takes the advisory lock per document in the order of ids before its row lock. Move and withdraw delete all builds, the active one included, with staged rows and grants, and cancel open enhancements; withdraw also deletes queued build_index jobs; move queues build_index; purge deletes enhancements, queued build_index jobs, promotions' evidence and hashes, renditions (with assessments, builds, staged rows and grants) and then recognitions before it queues the prefix, and refuses with P0K16 while a conversion or an enhancement holds a lease.
      2. object_queue.py: a key or prefix is in use when a rendition or a recognition of a document that is not purged names it.
      3. lifecycle.py: `store_if_alive(document_id, key)`: after each artifact write lock the document and queue the key when it was purged or withdrawn for deletion.
      4. Tests: every new table is empty for a purged document; a withdrawal and a purge while build_index is embedding leave no row in kh.staged_chunks and kh.chunks; no object remains; a shared artifact of another document stays; a late write is queued and deleted; a move during a build; a withdrawal by a feed and by an administrator with staged rows and an open enhancement; group removal.
      Stop with status=blocked if a purge would need a right that kh_migrator lacks.
    acceptance:
      - "Named tests cover the scenarios \"Late file after a purge\", \"Purge waits for an enhancement\""
      - "These scenarios keep passing: \"Purge a withdrawn document\", \"Purge refuses a published document\", \"Purge waits for a conversion\", \"Source stays blocked until retention\""
      - "test_document_purge.py asserts zero rows in each new table and zero objects under the prefix"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p21-hub-stages
    title: "Run conversion as resumable stages"
    depends_on: [p20-stage-lifecycle, p17-hub-config]
    complexity: M
    touches:
      - src/knowledge_hub/processing/stages.py
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/processing/artifacts.py
      - src/knowledge_hub/deps.py
      - tests/integration/test_processing_stages.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_job_lanes.py
      - tests/integration/test_processing_artifacts.py
    edit:
      - src/knowledge_hub/processing/stages.py
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/processing/artifacts.py
      - src/knowledge_hub/deps.py
      - tests/integration/test_processing_stages.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_job_lanes.py
      - tests/integration/test_processing_artifacts.py
    read:
      - src/knowledge_hub/processing/builds.py
      - src/knowledge_hub/processing/stage_client.py
      - src/knowledge_hub/processing/profiles.py
      - src/knowledge_hub/revisions/lifecycle.py
      - tests/support/fake_stages.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (Document processing), and the named sections of docs/plans/163/plan.md
      Design: 3.7 and 3.12 (artifact paths).
      1. stages.py: ensure_recognition, ensure_rendition, ensure_build; each finds its finished row by fingerprint first; only a `succeeded` recognition is reused; the native document is stored once, its hash is checked on each read.
      2. process_revision.py: profile legacy-v1 keeps the v1 call and today's rules; another profile runs resolve, recognize, derive, the text gate of integrity.py, build, kh.rendition_ready. A converter without v2 fails the job with `converter_too_old` and changes nothing published.
      3. worker.py: takes the stage client and the profiles; StageBusy puts the job back without an attempt, as an embedding outage does; the job validate_profiles and the start of the hub write kh.profile_state with both fingerprints. A partial native recognition gives a held (degraded) rendition with reason `partial_recognition`, and the code token_budget one with reason `token_budget`.
      4. artifacts.py: the paths of 3.12 and the bounded reads.
      5. Tests with fake_stages: a crash after each stage continues with the next (counters prove it); a changed serializer calls recognize zero times and keeps the native document's hash; the same original twice; a newer original during a run; a wrong hash; an old converter; legacy-v1 gives the rows it gives today.
      Stop with status=blocked if a present test of legacy conversion changes its result.
    acceptance:
      - "Named tests cover the scenarios \"New serializer without recognition\", \"Interrupted conversion\""
      - "These scenarios keep passing, for legacy-v1 and for native-quality: \"Auto policy publishes after a passed rendition\", \"Auto policy does not publish before conversion\", \"Degraded rendition is held\", \"Failed conversion keeps the published revision\", \"Pending update of a published document\", \"Approver accepts a degraded rendition\", \"Approval of a processed revision without a usable rendition is refused\", \"Reprocess with a new configuration activates a passed rendition\", \"Reprocess with an unchanged configuration queues nothing\", \"Reprocessing while an update is pending\", \"Failed reprocessing keeps the published text\""
      - "The counters of the fake prove zero recognizer calls after a serializer change"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p22-assessment
    title: "Assess converted text"
    depends_on: [p21-hub-stages]
    complexity: M
    touches:
      - src/knowledge_hub/processing/assessment.py
      - src/knowledge_hub/processing/stages.py
      - src/knowledge_hub/indexer/process_revision.py
      - tests/unit/test_assessment.py
      - tests/integration/test_assessment_store.py
    edit:
      - src/knowledge_hub/processing/assessment.py
      - src/knowledge_hub/processing/stages.py
      - src/knowledge_hub/indexer/process_revision.py
      - tests/unit/test_assessment.py
      - tests/integration/test_assessment_store.py
    read:
      - src/knowledge_hub/processing/contract_v2.py
      - src/knowledge_hub/processing/quality.py
      - tests/support/fake_stages.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.9 (Checks, verdict, Limits).
      1. assessment.py: QUALITY_VERSION, the list of checks applicable per content type and pipeline, assess() by the verdict rules of 3.9. Unknown checks and versions of the converter count as not run. The rules of quality.py (passed, degraded, failed) do not change.
      2. stages.ensure_assessment: calls evidence, stores one row per rendition and version, and never changes a text or a chunk.
      3. process_revision.py runs it between derive and build. If evidence is not available the outcome is `uncertain` with `incomplete_checks`; publication follows the policy as before.
      4. test_assessment.py: one case per scenario below with measurements shaped like those of the converter; agreement of two readings alone never gives clear; an unavailable recovery figure never gives clear.
      5. test_assessment_store.py: a new version adds a row and calls neither recognize nor derive.
      Stop with status=blocked if a check that applies has no page for its findings in a content type; list the types.
    acceptance:
      - "Named tests cover the scenarios \"Lost cell\", \"Missing headings, units or periods\", \"Group rows, joined tables and shifted rows\", \"State of a control\", \"Blank control and blank cell\", \"Valid characters that are wrong\", \"Value without its label or heading\", \"Check that could not run\", \"Sound document\", \"New version of the checks\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p23-processing-commands
    title: "Commands for profiles and for repeating one stage"
    depends_on: [p22-assessment]
    complexity: M
    touches:
      - src/knowledge_hub/admin/processing_cmd.py
      - src/knowledge_hub/admin/cli.py
      - src/knowledge_hub/cli.py
      - src/knowledge_hub/admin/reprocess_cmd.py
      - src/knowledge_hub/admin/bench_cmd.py
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/processing/stages.py
      - tests/unit/test_processing_cmd.py
      - tests/integration/test_processing_repeat.py
      - tests/integration/test_bench_cmd.py
    edit:
      - src/knowledge_hub/admin/processing_cmd.py
      - src/knowledge_hub/admin/cli.py
      - src/knowledge_hub/cli.py
      - src/knowledge_hub/admin/reprocess_cmd.py
      - src/knowledge_hub/admin/bench_cmd.py
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/processing/stages.py
      - tests/unit/test_processing_cmd.py
      - tests/integration/test_processing_repeat.py
      - tests/integration/test_bench_cmd.py
    read:
      - src/knowledge_hub/processing/stage_client.py
      - src/knowledge_hub/admin/renditions_cmd.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/reference/configuration.md (commands), docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.6 (last paragraph), 3.7 (Re-running one stage).
      1. `kh processing profiles|catalog|show <name>|validate [file]|effective <name> --type <mime>` with `--json`; validate exits 1 and prints `path: code: message` per problem.
      2. `kh processing rederive|reassess|reindex (--all | --document <id> | --group <name>) [--dry-run] [--limit N]`: prints numbers per action first, queues jobs with the start stage in the payload, never converts. `--all` needs --confirm with the digest of the dry run, as kh document purge does.
      3. reprocess_cmd.py gains `--profile`; without it nothing changes; it never queues an enhanced result.
      4. Register the module in COMMAND_MODULES of admin/cli.py and add `processing` to admin_commands in cli.py. process_revision.py and stages.py honour the start stage of the payload. validate also prints `picture_descriptions_not_available` as 3.6 says. bench_cmd.py gains `--profile` and prints seconds per stage and counts.
      5. Tests: output and exit codes; rederive calls recognize zero times; reindex calls neither recognize nor derive; the digest; the commands run through knowledge_hub.cli.main; content of local-only groups is not printed.
      Stop with status=blocked if the job payload cannot carry a start stage without a schema change.
    acceptance:
      - "Named tests cover the scenarios \"New embedding without chunking\""
      - "kh processing validate names the path of a misspelled option"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p24-backfill
    title: "Register old results and prove the upgrade from 0.13.1"
    depends_on: [p23-processing-commands]
    complexity: M
    touches:
      - src/knowledge_hub/processing/backfill.py
      - src/knowledge_hub/admin/processing_cmd.py
      - tests/support/seed_0131.py
      - tests/integration/test_upgrade_0131.py
    edit:
      - src/knowledge_hub/processing/backfill.py
      - src/knowledge_hub/admin/processing_cmd.py
      - tests/support/seed_0131.py
      - tests/integration/test_upgrade_0131.py
    read:
      - tests/support/legacy_seed.py
      - tests/support/processed.py
      - src/knowledge_hub/processing/stages.py
      - src/knowledge_hub/migrations/0035_build_activation.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/runbook.md (upgrade), docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.12 (Migrations are additive).
      1. seed_0131.py: a database migrated only to 0031 and an object store with an accepted, a held, a failed, a withdrawn and a pending converted document, a repaired one, one with picture descriptions, a local-only one, and an authored text, all synthetic, written with the statements of that release.
      2. backfill.py: plan, apply in batches of 100 with a marker, revert (removes only its own rows and only while nothing depends on them). `kh processing backfill --dry-run|--apply|--revert`.
      3. test_upgrade_0131.py: migrate to the head; searches, reads, citations, rights and zone results equal the ones taken before; hashes of originals and artifacts are equal; nothing is queued except build_index of the pending revision; approving it works; an index_document job that 0.13.1 left for a converted document ends with an active build and search shows the new text; the fake converter was not called; dry run changes nothing; an interrupted apply continues; revert; a rechunk of a registered document calls no recognizer.
      Stop with status=blocked if a stored native document of 0.13.1 cannot be read by docling-core 2.110.0.
    acceptance:
      - "Named tests cover the scenarios \"Dry run\", \"Registration and way back\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p25-enhancement-queue
    title: "Durable queue for the second recognition"
    depends_on: [p20-stage-lifecycle, p17-hub-config]
    complexity: M
    touches:
      - src/knowledge_hub/migrations/0037_enhancement_queue.sql
      - src/knowledge_hub/enhancement/__init__.py
      - src/knowledge_hub/enhancement/queue.py
      - src/knowledge_hub/admin/enhancement_cmd.py
      - tests/integration/test_enhancement_queue.py
      - tests/integration/test_rls_policies.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0037_enhancement_queue.sql
      - src/knowledge_hub/enhancement/__init__.py
      - src/knowledge_hub/enhancement/queue.py
      - src/knowledge_hub/admin/enhancement_cmd.py
      - tests/integration/test_enhancement_queue.py
      - tests/integration/test_rls_policies.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0033_stage_builds.sql
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/admin/document_cmd.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (jobs), docs/guides/runbook.md, and the named sections of docs/plans/163/plan.md
      Design: 3.8 and 3.15. Do not edit admin/cli.py; p27b registers the command.
      1. 0037_enhancement_queue.sql: kh.enhancement_request (idempotent by document, original and recognition fingerprint; refuses while admission is off, for a withdrawn document and for a policy that is off) and kh.enhancement_control_set (admission, pause, drain, resume, cancel, retry) and kh.enhancement_probe_put(jsonb) (both migrator only, with an audit event each); `queue_full` above the limit of 3.14 for automatic requests.
      2. queue.py: request, claim (skip locked, one at a time, never while paused), heartbeat, finish, wait_for_runtime with 1, 2, 4 up to 15 minutes and no attempt; each update names the lease token.
      3. enhancement_cmd.py: `kh enhancement request --document <id>` (for the modes on_request and automatic; refused for off, and with `profile_not_resolved` when kh.profile_state has no fingerprint) and `kh enhancement status|admission on|off|pause|drain|resume|cancel <id>|retry <id>` with --json as in 3.15.
      4. Tests: two requesters give one row; two claimers get one row; a lost lease changes nothing; a runtime that is away for 10,000 simulated minutes uses no attempt and at most one check per 15 minutes; three real failures give failed and retry works; drain and pause; cancel of a running row; a process restart keeps everything; other roles cannot control and kh_indexer cannot write the probe; a request with on_request and with off; a full queue refuses and native publication goes on.
      Stop with status=blocked if the audit definer cannot be called from the new one.
    acceptance:
      - "Named tests cover the scenarios \"Runtime is offline\", \"Same request twice\", \"Drain\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p26-document-gate
    title: "Gate for full pages"
    depends_on: []
    complexity: M
    worker_level: strong
    worker_level_reason: "the gate is the confidentiality boundary for full pages"
    touches:
      - src/knowledge_hub/docvlm_gate/__init__.py
      - src/knowledge_hub/docvlm_gate/__main__.py
      - src/knowledge_hub/docvlm_gate/settings.py
      - src/knowledge_hub/docvlm_gate/server.py
      - src/knowledge_hub/docvlm_gate/upstream.py
      - tests/unit/test_docvlm_gate.py
    edit:
      - src/knowledge_hub/docvlm_gate/__init__.py
      - src/knowledge_hub/docvlm_gate/__main__.py
      - src/knowledge_hub/docvlm_gate/settings.py
      - src/knowledge_hub/docvlm_gate/server.py
      - src/knowledge_hub/docvlm_gate/upstream.py
      - tests/unit/test_docvlm_gate.py
    read:
      - src/knowledge_hub/vlm_gate/settings.py
      - src/knowledge_hub/vlm_gate/server.py
      - src/knowledge_hub/vlm_gate/upstream.py
      - tests/unit/test_vlm_gate.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/picture-descriptions.md, docs/guides/local-confidential.md, and the named sections of docs/plans/163/plan.md
      Design: 3.10 (the gate, the router, the probe) and 3.14 (KHD settings). vlm_gate stays unchanged.
      1. settings.py: refuse a missing key, a public or multicast address, an http address unless `KHD_SAME_HOST=true`, a missing CA file for https to a private address, user info, a query.
      2. server.py: token, one request shape (3.10), body and image caps, PNG only and re-checked by its header, prompt hash list, bounded concurrency; answers are fixed codes.
      3. upstream.py: resolve once, connect to that address, verify the certificate, no redirect, no proxy, one attempt; check the model name; with KHD_ROUTER=bifrost send the header `x-bf-passthrough-extra-params: true` and an empty fallback list and refuse `extra_fields.routing_info` with `is_fallback` or another provider; 503 only before contact, 424 afterwards.
      4. GET /v1/ready asks the endpoint's model list with a short limit and returns {ready, reason, configuration_hash}; the hash is SHA-256 over address, resolved address, SHA-256 of the key, model, router and gate settings.
      5. Tests with a local fake endpoint: each refusal of settings; an unknown body key; an altered prompt; a redirect (no second connection); a second address of the name; environment proxies ignored; a fallback answer, another provider, no routing information, no KHD_ROUTER_PROVIDER; another model; a canary text in a non-JSON answer, a wrong type, a refusal, an HTTP 500 and a cut stream appears in no log and no answer; the two token parameters reach the endpoint unchanged.
      Stop with status=blocked if the standard library cannot verify a certificate against a pinned address with its name.
    acceptance:
      - "Named tests cover the scenarios \"Endpoint misbehaves\""
      - "The canary test covers log, answer and error"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p27-enhancement-route
    title: "Decide whether full pages may be sent"
    depends_on: [p25-enhancement-queue, p24-backfill]
    complexity: M
    worker_level: strong
    worker_level_reason: "decides whether confidential pages may leave the converter"
    touches:
      - src/knowledge_hub/enhancement/route.py
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/deps.py
      - tests/unit/test_enhancement_route.py
      - tests/integration/test_enhancement_route.py
    edit:
      - src/knowledge_hub/enhancement/route.py
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/deps.py
      - tests/unit/test_enhancement_route.py
      - tests/integration/test_enhancement_route.py
    read:
      - src/knowledge_hub/enhancement/queue.py
      - src/knowledge_hub/processing/stages.py
      - src/knowledge_hub/processing/stage_client.py
      - src/knowledge_hub/processing/config.py
      - tests/support/fake_stages.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (zones), docs/guides/local-confidential.md, and the named sections of docs/plans/163/plan.md
      Design: 3.10 (Local-only groups, Conformance probe) and 3.8.
      1. route.py route_allowed(document, settings) -> Decision(code): every condition of 3.10 from RouteConditions, the zone mark of kh.yaml or of the database (the stricter wins), and the stored probe compared with the hash that /v2/ready gives now, its age and the hash of the loaded route file. Codes: `ok`, `enhancement_disabled`, `route_not_confidential`, `group_not_enabled`, `probe_invalid`, `local_instance`.
      2. worker.py and deps.py pass RouteConditions and the client of the enhancement converter to process_revision. worker.py resolves enhancement profiles through that client when it writes kh.profile_state, at start and in validate_profiles, as 3.3 says. process_revision.py: when Resolved.sends_pages is true it calls route_allowed before the recognition and at each heartbeat, renews the lease only after `ok`, and otherwise cancels and stores nothing; a refused job ends with the code and leaves what is published. It requests an enhancement after the native result for mode automatic.
      3. Tests: each condition removed one at a time gives its code and zero requests at the fake; a missing route file; an ordinary group; an expired and a changed probe; a changed route file with an unchanged gate; with a native fake that forbids sends_pages and an enhancement fake that allows it, kh.profile_state holds the fingerprint of granite-full and `kh enhancement request` creates one row, and without the enhancement converter it answers `profile_not_resolved`; a base profile that sends pages is checked like an enhancement.
      Stop with status=blocked if a condition of 3.10 is not in RouteConditions.
    acceptance:
      - "Named tests cover the scenarios \"Pages of a local-only group without an approved route\""
      - "These scenarios keep passing: \"Remote embedding never receives local-only text\", \"Pictures of a local-only group are never described\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p28-candidate-promotion
    title: "Promotion, rejection and rollback"
    depends_on: [p25-enhancement-queue, p22-assessment]
    complexity: M
    worker_level: strong
    worker_level_reason: "the promotion definers decide what becomes company knowledge"
    touches:
      - src/knowledge_hub/migrations/0038_candidate_promotion.sql
      - src/knowledge_hub/enhancement/auto.py
      - src/knowledge_hub/review/service.py
      - tests/integration/test_candidate_promotion.py
      - tests/integration/test_rendition_definers.py
      - tests/unit/test_review_service.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0038_candidate_promotion.sql
      - src/knowledge_hub/enhancement/auto.py
      - src/knowledge_hub/review/service.py
      - tests/integration/test_candidate_promotion.py
      - tests/integration/test_rendition_definers.py
      - tests/unit/test_review_service.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0035_build_activation.sql
      - src/knowledge_hub/migrations/0037_enhancement_queue.sql
      - src/knowledge_hub/processing/assessment.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/governance.md, docs/architecture/design.md (revisions and approval), and the named sections of docs/plans/163/plan.md
      Design: 3.9 (Promotion) and 3.7 (promoted_text_active).
      1. 0038_candidate_promotion.sql: kh.promote_candidate, kh.reject_candidate and kh.rollback_rendition for kh_review; kh.promote_candidate_auto(rendition) for kh_indexer; kh.promote_candidate also takes a native rendition held with `promoted_text_active`; kh.promote_candidate and kh.promote_candidate_auto check the rendition's state, the text check figures and the recognition's state as 3.9 says; kh.promote_candidate has the parameter for the accept decision from the start; kh.revision_view returns the candidate as 3.7 and 3.9 say; kh.rendition_ready holds with `promoted_text_active`. All use kh.activate_build, take the advisory lock first and write kh.promotions and the audit log.
      2. The automatic definer uses kh.publication_rule for a pending revision, refuses after a person's reject or rollback of the same original and recognition fingerprint, and proves each requirement from stored rows: assessment_clear (from the single checks), no_new_uncertainty (no finding without a native finding at the same page and overlapping box), text_complete (all pages succeeded, the coverage check ran), form_state_consistent. A missing row is not proof.
      3. enhancement/auto.py: try_promote(rendition_id) calls the automatic definer and returns its answer. p27b calls it.
      4. review/service.py: decisions promote_candidate, reject_candidate and rollback with the ids the person saw.
      5. Tests: each scenario below; a degraded candidate, one without text check figures and one from a partial recognition, each with form_state_consistent as the only requirement and proven, promote nothing automatically; an approver can promote the degraded one only with accept and never the one without figures; publish by approval with automatic promotion, a revoked key and a lowered authority each hold; promote, then rederive and reprocess: the promoted text stays, and an approver can take the held native result, also one of legacy-v1 without a recognition row, while kh_indexer cannot; promote, then change the title: it stays; reject or roll back, then reassess to clear: nothing is promoted; promote, then move and change the model: the text stays and has the new index; kh_indexer cannot execute the first three definers; no approver, the public zone and a stale id each fail; a finished candidate of a pending revision does not change the review view; two promotions at once; promotion against a move; searches during promotion and rollback see one text.
      Stop with status=blocked if a requirement cannot be proven from stored rows.
    acceptance:
      - "Named tests cover the scenarios \"Approver promotes\", \"Candidate changed since the review\", \"Automatic promotion\", \"Incomplete evidence\", \"Outdated candidate\", \"Rollback\", \"Rejected text\", \"New native result after a promotion\", \"New index of a promoted text\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p28b-hold-and-grants
    title: "Hold rules of a policy and grants for evaluation"
    depends_on: [p28-candidate-promotion]
    complexity: M
    worker_level: strong
    worker_level_reason: "the row policy for unapproved text is a confidentiality boundary"
    touches:
      - src/knowledge_hub/migrations/0039_candidate_grants.sql
      - src/knowledge_hub/review/service.py
      - tests/integration/test_candidate_grants.py
      - tests/integration/test_policy_holds.py
      - tests/integration/test_rls_policies.py
      - tests/unit/test_review_service.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0039_candidate_grants.sql
      - src/knowledge_hub/review/service.py
      - tests/integration/test_candidate_grants.py
      - tests/integration/test_policy_holds.py
      - tests/integration/test_rls_policies.py
      - tests/unit/test_review_service.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0038_candidate_promotion.sql
      - src/knowledge_hub/migrations/0035_build_activation.sql
      - src/knowledge_hub/migrations/0033_stage_builds.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/governance.md, and the named sections of docs/plans/163/plan.md
      Design: 3.8 (hold and required), 3.9 (Candidate evaluation) and 3.3 (staged_chunks).
      1. 0039_candidate_grants.sql: kh.candidate_grant_put and kh.candidate_grant_revoke for kh_migrator (at most 168 hours, audited); kh.staged_visible and the select policy of kh.staged_chunks for kh_app; kh.candidate_findings (checks the grant or the approver); kh.candidate_evaluated (audit event only).
      2. New versions of kh.rendition_ready, kh.publish_revision, kh.promote_candidate, kh.promote_candidate_auto and kh.revision_view, copied from their newest definition. The first two are held with `awaiting_enhancement` or `verification_required`; kh.publish_revision without the accept decision raises P0K18 with the reason. With `verification: required` kh.promote_candidate_auto answers `verification_required` unless the single checks prove a clear assessment, whatever auto_requires says, and kh.promote_candidate needs the accept decision. An override writes the audit field `verification_overridden`. kh.revision_view computes `hold_reason` from the current policy, the enhancement row and the newest assessment.
      3. review/service.py: allowed_decisions offers accept with the hold reason also for a passed text; P0K18 becomes `publication_held` with that reason.
      4. Tests: hold and required with success, failure, cancellation and an override; required with automatic promotion and without assessment_clear promotes nothing on an uncertain candidate; a grantee, another member of the group, a hub key, an administrator identity, an expired grant, a move, a withdrawal.
      Stop with status=blocked if kh.staged_visible cannot see the state of a document without a new right.
    acceptance:
      - "Named tests cover the scenarios \"Provisional text is not allowed\", \"Verification is required\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p29-retrieval-fields
    title: "Show doubt in search, reads and citations"
    depends_on: [p28b-hold-and-grants, p2-layout-corpus]
    complexity: M
    touches:
      - src/knowledge_hub/search/sql.py
      - src/knowledge_hub/search/snippet.py
      - src/knowledge_hub/tools/search.py
      - src/knowledge_hub/tools/docs.py
      - src/knowledge_hub/mcp/server.py
      - src/knowledge_hub/read/documents.py
      - src/knowledge_hub/api/models.py
      - tests/integration/test_search_assessment.py
      - tests/integration/test_rest_documents.py
      - tests/unit/test_search_sql.py
      - tests/unit/test_search_snippet.py
      - tests/unit/test_tool_schemas.py
      - tests/unit/test_api_contract.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
    edit:
      - src/knowledge_hub/search/sql.py
      - src/knowledge_hub/search/snippet.py
      - src/knowledge_hub/tools/search.py
      - src/knowledge_hub/tools/docs.py
      - src/knowledge_hub/mcp/server.py
      - src/knowledge_hub/read/documents.py
      - src/knowledge_hub/api/models.py
      - tests/integration/test_search_assessment.py
      - tests/integration/test_rest_documents.py
      - tests/unit/test_search_sql.py
      - tests/unit/test_search_snippet.py
      - tests/unit/test_tool_schemas.py
      - tests/unit/test_api_contract.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
    read:
      - src/knowledge_hub/processing/assessment.py
      - tests/integration/test_search_leaks.py
      - tests/support/layout_truth.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/ai-consumption.md, docs/architecture/design.md (Search), and the named sections of docs/plans/163/plan.md
      Design: 3.11.
      1. sql.py and snippet.py: assessment, assessment_reasons (at most five), recognition, provisional and form_uncertain for each hit; the newest assessment of the chunk's rendition is joined, and the findings whose page and box touch the chunk are reported on that hit, before the snippet is cut; `build_search_query(filters, builds=None)` as in 3.9 with builds unused by the tools.
      2. tools/search.py and tools/docs.py: the same fields for hits, sections and whole reads; null for records, datasets and authored text; "not_assessed" without a row. Values that exist keep their names and meaning.
      3. The server instructions gain two sentences: what uncertain asks of the reader (say so and point to the page) and that clear means only that the stated checks found nothing.
      4. api/models.py (its answers forbid unknown fields) gets the fields; then `.venv/bin/kh api openapi --which hub --out web/openapi.json` and `npm --prefix web run gen:api`.
      5. Tests with raw MCP calls: fixed queries on the seeded layout corpus with ranked hits; a doubt beside the hit; a cut snippet; section and whole read; citation page and link; the governing edition ranks above the reference edition; selected and general benefit stay apart; after a reassess the hit shows the new reason without a new build; the size in bytes and tokens of each answer is recorded in the test output; no key of the truth files is in an index. Normal search and read never name kh.staged_chunks and find nothing of a candidate.
      Stop with status=blocked if the client limit in ai-consumption.md is exceeded by the new fields.
    acceptance:
      - "Named tests cover the scenarios \"Provisional text is allowed\", \"Normal search\", \"Uncertain passage\", \"Old extraction\", \"Uncertain control\", \"Clear is explained\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p27b-enhancement-lane
    title: "Run the second recognition and make a candidate"
    depends_on: [p27-enhancement-route, p29-retrieval-fields]
    complexity: M
    worker_level: strong
    worker_level_reason: "keeps permission and result of a long run consistent while either can change"
    touches:
      - src/knowledge_hub/enhancement/worker.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/processing/builds.py
      - src/knowledge_hub/mcp/server.py
      - src/knowledge_hub/app.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/admin/cli.py
      - src/knowledge_hub/cli.py
      - tests/integration/test_enhancement_worker.py
      - tests/unit/test_wiring_workers.py
      - tests/unit/test_serve_shutdown.py
    edit:
      - src/knowledge_hub/enhancement/worker.py
      - src/knowledge_hub/indexer/worker.py
      - src/knowledge_hub/processing/builds.py
      - src/knowledge_hub/mcp/server.py
      - src/knowledge_hub/app.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/admin/cli.py
      - src/knowledge_hub/cli.py
      - tests/integration/test_enhancement_worker.py
      - tests/unit/test_wiring_workers.py
      - tests/unit/test_serve_shutdown.py
    read:
      - src/knowledge_hub/enhancement/queue.py
      - src/knowledge_hub/enhancement/route.py
      - src/knowledge_hub/enhancement/auto.py
      - src/knowledge_hub/processing/stages.py
      - src/knowledge_hub/processing/stage_client.py
      - tests/support/fake_stages.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (jobs, zones), docs/guides/local-confidential.md, and the named sections of docs/plans/163/plan.md
      Design: 3.8.
      1. enhancement/worker.py: a lane that runs only with KH_WORKERS and an enhancement address; asks /v2/ready before a claim; reads the same verified original; runs recognize, derive and evidence on the enhancement instance, then build; the native rows are not touched.
      2. Each heartbeat (30 seconds) and the store of the result repeat route_allowed and check the document's state, original and policy; then the lease is renewed. A change, or a database that cannot be read, calls cancel and stores nothing. An inference error while /v2/ready is false means wait_for_runtime and stores nothing.
      3. When the build of an enhanced rendition is ready, in the lane or in a later build_index job, call auto.try_promote(rendition_id) and never kh.rendition_ready.
      4. Deps in mcp/server.py gains `enhancement_worker: Any = None`; deps.py builds it, app.py runs it. Register the command in admin/cli.py and add `enhancement` to admin_commands in cli.py.
      5. Tests: both recognitions with their own identity and the native hash equal; worker death and take-over; cancel; a new original meanwhile; the runtime dies on page 2; withdrawal during the run; a policy with auto promotes without a person, also after an embedding outage in between, and one with review promotes nothing; native conversion continues while the queue waits or is paused; the worker is killed while pages are sent and the group is marked local-only: no page arrives after the lease; the same with an unreachable database.
      Stop with status=blocked if the lane would delay the native lane.
    acceptance:
      - "Named tests cover the scenarios \"Both results are kept\", \"Worker dies\", \"Cancel\", \"Group becomes local-only during an enhancement\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p30-candidate-evaluation
    title: "Evaluate a candidate under a person's own rights"
    depends_on: [p29-retrieval-fields, p27b-enhancement-lane]
    complexity: M
    touches:
      - src/knowledge_hub/candidates/__init__.py
      - src/knowledge_hub/candidates/service.py
      - src/knowledge_hub/admin/candidates_cmd.py
      - src/knowledge_hub/admin/cli.py
      - src/knowledge_hub/cli.py
      - tests/integration/test_candidate_evaluation.py
      - tests/unit/test_candidates_cmd.py
    edit:
      - src/knowledge_hub/candidates/__init__.py
      - src/knowledge_hub/candidates/service.py
      - src/knowledge_hub/admin/candidates_cmd.py
      - src/knowledge_hub/admin/cli.py
      - src/knowledge_hub/cli.py
      - tests/integration/test_candidate_evaluation.py
      - tests/unit/test_candidates_cmd.py
    read:
      - src/knowledge_hub/admin/eval_cmd.py
      - src/knowledge_hub/search/sql.py
      - src/knowledge_hub/migrations/0039_candidate_grants.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/governance.md, docs/guides/local-confidential.md, and the named sections of docs/plans/163/plan.md
      Design: 3.9 (Candidate evaluation).
      1. service.py: list_candidates, search_as(email, query, builds), compare(rendition) (differences by section, findings of both, numbers). Groups come from the person's present membership, the zone from the process, never from an argument.
      2. `kh candidates list|show <id>|grant --build <id> --email <e> --hours N|revoke|search --as <e> --build <id> <query>|compare <id>` with --json. The output marks every row as candidate. Add `candidates` to COMMAND_MODULES and to admin_commands in cli.py.
      3. Tests: the scenarios below; two grants of one document do not mix; one person with a grant through the public and the local instance; a second member of the group without a grant; a removed group membership; the public instance with a local-only document; an expired grant; a hub key or administrator identity equal to the address is refused; search_as writes no usage event and one audit event `candidate_evaluated`.
      Stop with status=blocked if caller_tx cannot take a person's groups without a new right.
    acceptance:
      - "Named tests cover the scenarios \"Evaluation keeps access rights\", \"Grant ends\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p31-gate-distribution
    title: "Ship the enhancement services, off by default"
    depends_on: [p26-document-gate, p9-stage-routes, p17-hub-config]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/bundle/khctl
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_bundle.py
      - tests/unit/test_khctl_upgrade.py
    edit:
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/bundle/khctl
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_bundle.py
      - tests/unit/test_khctl_upgrade.py
    read:
      - src/knowledge_hub/docvlm_gate/settings.py
      - src/kh_convert/settings.py
      - src/kh_convert/profiles/security.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/reference/distribution.md, docs/guides/local-confidential.md, and the named sections of docs/plans/163/plan.md
      Design: 3.10 and "Security policy" in 3.6.
      1. config.py `converter.enhancement`: enabled (false), endpoint, model, router (none|bifrost), router_local_only, confidential (false), confidential_endpoints, same_host, ca_file, groups, max_image_bytes, timeout_seconds; every incomplete or public combination is refused with its key.
      2. render.py: the security file of the enhancement converter (the native one gets none, its built-in default forbids sends_pages), the hub's route file with every condition of 3.10, the gate's environment, the prompt hash list from the granite-full preset; the enhancement address and token are never written to local.env.
      3. compose.yaml: services kh-convert-enhance and kh-docvlm-gate in the profile `enhancement`; networks convert-enhance, docvlm (internal) and docvlm-out; read-only root, no capabilities, limits as the present converter and gate; separate secrets for both tokens and the key.
      4. khctl: both tokens go to RECREATABLE_SECRETS, the endpoint key to EXTERNAL_SECRETS; an upgrade of an installation without them passes.
      5. Tests on the rendered files: disabled gives the same output as before; the two converters share no network and no secret; only the gate is on docvlm-out; the hub is not on docvlm; local.env holds none of the new keys; the default model name is not in the product (the example uses a placeholder).
      Stop with status=blocked if the golden files of the disabled case change.
    acceptance:
      - "Named tests cover the scenarios \"Disabled\""
      - "The rendered output without enhancement equals the output of main"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p32-enhancement-check
    title: "Check the endpoint before confidential use"
    depends_on: [p31-gate-distribution, p27b-enhancement-lane]
    complexity: M
    touches:
      - src/kh_convert/probe.py
      - src/kh_convert/server.py
      - src/knowledge_hub/processing/stage_client.py
      - src/knowledge_hub/admin/enhancement_cmd.py
      - src/knowledge_hub/distribution/status.py
      - src/knowledge_hub/distribution/bundle/khctl
      - tests/unit/test_kh_convert_probe.py
      - tests/unit/test_khctl.py
      - tests/unit/test_distribution_status.py
      - tests/integration/test_enhancement_probe.py
    edit:
      - src/kh_convert/probe.py
      - src/kh_convert/server.py
      - src/knowledge_hub/processing/stage_client.py
      - src/knowledge_hub/admin/enhancement_cmd.py
      - src/knowledge_hub/distribution/status.py
      - src/knowledge_hub/distribution/bundle/khctl
      - tests/unit/test_kh_convert_probe.py
      - tests/unit/test_khctl.py
      - tests/unit/test_distribution_status.py
      - tests/integration/test_enhancement_probe.py
    read:
      - src/knowledge_hub/enhancement/route.py
      - src/kh_convert/stages.py
      - src/knowledge_hub/docvlm_gate/server.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/reference/distribution.md, docs/guides/local-confidential.md, and the named sections of docs/plans/163/plan.md
      Design: 3.10 (Conformance probe).
      1. probe.py: makes a synthetic page with a table and a check box, sends it through the gate and checks the model name, the opening and closing document tags, the special tokens and that nothing was cut. Result: {passed, code, configuration_hash, checked_at}; no text.
      2. server.py: POST /v2/probe runs it; the result carries the configuration hash that the gate reported before and after the probe; two different hashes fail it; the hub adds the hash of its route file when it stores the result.
      3. `kh enhancement check` calls it and stores the result with kh.enhancement_probe_put; `khctl enhancement check` runs that command; status prints `enhancement: ready|waiting|probe needed|off`.
      4. The probe expires after 30 days or when the hash changes; route_allowed then answers probe_invalid.
      5. Tests: a good fake; special tokens removed; a cut answer; another model; a changed endpoint or key after a pass (probe_invalid without a new probe); an expired probe; the token of one service is refused by the other.
      Stop with status=blocked if the gate's readiness answer has no configuration hash.
    acceptance:
      - "Named tests cover the scenarios \"Separation\", \"Endpoint check\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p35-reader-api
    title: "Reader API with places of findings"
    depends_on: [p30-candidate-evaluation]
    complexity: M
    touches:
      - src/knowledge_hub/web/content.py
      - src/knowledge_hub/web/reads.py
      - src/knowledge_hub/web/routes.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/api/contract.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - tests/integration/test_rest_content.py
      - tests/integration/test_rest_confidentiality.py
      - tests/integration/test_rest_documents.py
      - tests/unit/test_api_contract.py
    edit:
      - src/knowledge_hub/web/content.py
      - src/knowledge_hub/web/reads.py
      - src/knowledge_hub/web/routes.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/api/contract.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - tests/integration/test_rest_content.py
      - tests/integration/test_rest_confidentiality.py
      - tests/integration/test_rest_documents.py
      - tests/unit/test_api_contract.py
    read:
      - src/knowledge_hub/tools/docs.py
      - src/knowledge_hub/migrations/0032_processing_stages.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (browser application and its session), and the named sections of docs/plans/163/plan.md
      Design: 3.9 and 3.11.
      1. The document answer carries the findings with page and box beside the fields of p29.
      2. Regenerate the hub contract as in p29.
      3. Tests: a reader gets no sign of a candidate in any route, also not through counts, history (`content?revision=` of a retired revision), downloads or caching headers; the local-only document on the public instance; a person who loses the group between two requests of one session gets nothing from search, section, citation and download.
      Stop with status=blocked if document history shows renditions of a candidate to readers.
    acceptance:
      - "test_rest_confidentiality.py covers candidate text, count, history and download for a reader and for the public zone"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p35b-candidate-api
    title: "Review API for candidates"
    depends_on: [p35-reader-api]
    complexity: M
    touches:
      - src/knowledge_hub/web/reviews.py
      - src/knowledge_hub/web/routes.py
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/candidates/service.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/api/contract.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - tests/integration/test_rest_reviews.py
      - tests/unit/test_api_contract.py
      - tests/unit/test_review_service.py
    edit:
      - src/knowledge_hub/web/reviews.py
      - src/knowledge_hub/web/routes.py
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/candidates/service.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/api/contract.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - tests/integration/test_rest_reviews.py
      - tests/unit/test_api_contract.py
      - tests/unit/test_review_service.py
    read:
      - src/knowledge_hub/migrations/0038_candidate_promotion.sql
      - src/knowledge_hub/migrations/0039_candidate_grants.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/governance.md, and the named sections of docs/plans/163/plan.md
      Design: 3.8 (hold) and 3.9.
      1. The review answer has `candidate` {rendition, build, assessment, differences, allowed_decisions} for approvers only, `index_ready` and `hold_reason`; decisions promote, reject and roll back with the ids the person saw; a stale id answers 409.
      2. Regenerate the hub contract as in p29.
      3. Tests: 409; the CSRF check on each decision; a person who loses the approver right between two requests sees nothing and cannot promote; a non-approver.
      Stop with status=blocked if the review session cannot call the definers of 0038 and 0039.
    acceptance:
      - "test_rest_reviews.py covers each decision, a stale id and a lost approver right"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p33-panel-reads
    title: "Panel routes that show profiles, stages, queue and candidates"
    depends_on: [p35b-candidate-api, p32-enhancement-check]
    complexity: M
    touches:
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/api/admin_models.py
      - src/knowledge_hub/api/contract.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - tests/unit/test_panel_read_api.py
      - tests/unit/test_admin_api_contract.py
      - tests/integration/test_panel_reads.py
    edit:
      - src/knowledge_hub/panel/api_read.py
      - src/knowledge_hub/api/admin_models.py
      - src/knowledge_hub/api/contract.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - tests/unit/test_panel_read_api.py
      - tests/unit/test_admin_api_contract.py
      - tests/integration/test_panel_reads.py
    read:
      - src/knowledge_hub/panel/masking.py
      - src/knowledge_hub/migrations/0033_stage_builds.sql
      - src/knowledge_hub/enhancement/queue.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (administration), and the named sections of docs/plans/163/plan.md
      Design: 3.3 (profile_state), 3.6, 3.8 and 3.9 as seen by an administrator.
      1. Read routes: profiles with problems and effective configuration and the catalogue, both from kh.profile_state; stages and assessment per document; queue state and rows; candidates with numbers. Titles of local-only documents are masked as today; no document text in any answer.
      2. Models in api/admin_models.py and routes in api/contract.py; then `.venv/bin/kh api openapi --which admin --out web/openapi-admin.json` and `npm --prefix web run gen:api`.
      3. Tests: masking; a canary text of a document is in no answer; the panel has no converter address.
      Stop with status=blocked if the panel's database role cannot read kh.profile_state.
    acceptance:
      - "No answer of the new routes holds document text (checked with a canary)"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p33b-panel-operations
    title: "Panel operations for profiles, stages and queue"
    depends_on: [p33-panel-reads]
    complexity: M
    touches:
      - src/knowledge_hub/panel/ops.py
      - src/knowledge_hub/panel/pipeline_ops.py
      - src/knowledge_hub/panel/api_ops.py
      - src/knowledge_hub/api/admin_models.py
      - src/knowledge_hub/api/contract.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - tests/unit/test_panel_ops.py
      - tests/unit/test_panel_api_ops.py
      - tests/unit/test_admin_api_contract.py
      - tests/integration/test_panel_pipeline_ops.py
    edit:
      - src/knowledge_hub/panel/ops.py
      - src/knowledge_hub/panel/pipeline_ops.py
      - src/knowledge_hub/panel/api_ops.py
      - src/knowledge_hub/api/admin_models.py
      - src/knowledge_hub/api/contract.py
      - web/openapi-admin.json
      - web/src/shared/api/admin-schema.d.ts
      - tests/unit/test_panel_ops.py
      - tests/unit/test_panel_api_ops.py
      - tests/unit/test_admin_api_contract.py
      - tests/integration/test_panel_pipeline_ops.py
    read:
      - src/knowledge_hub/admin/processing_cmd.py
      - src/knowledge_hub/admin/enhancement_cmd.py
      - src/knowledge_hub/admin/candidates_cmd.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (administration), and the named sections of docs/plans/163/plan.md
      Design: 3.3 (profile_state), 3.6, 3.8 and 3.9.
      1. Operations through the present allowlist and runner: validate a profile (queues validate_profiles and waits at most 30 seconds for its row), save it (the present kh.yaml editing path with its confirmation, only after a validation without problems of exactly that text), rederive, reassess, reindex and backfill with preview and digest, request an enhancement (the fingerprint comes from kh.profile_state), the queue controls, grant and revoke. Promotion and rollback are not panel operations; they belong to approvers.
      2. Regenerate the admin contract as in p33.
      3. Tests: each operation needs the present session and CSRF checks; an invalid profile and a profile changed after its validation save nothing; the argument rules refuse extra words.
      Stop with status=blocked if saving a profile needs a write path that the panel does not have.
    acceptance:
      - "Named tests cover the scenarios \"Edit a profile\", \"Preview of a repetition\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p34-panel-pages
    title: "Administration pages"
    depends_on: [p33b-panel-operations]
    complexity: M
    touches:
      - web/src/admin/pages/Processing.tsx
      - web/src/admin/pages/Processing.test.tsx
      - web/src/admin/pages/Pipeline.tsx
      - web/src/admin/pages/Pipeline.test.tsx
      - web/src/admin/components/ProfileEditor.tsx
      - web/src/admin/components/ProfileEditor.test.tsx
      - web/src/admin/components/EnhancementQueue.tsx
      - web/src/admin/components/EnhancementQueue.test.tsx
    edit:
      - web/src/admin/pages/Processing.tsx
      - web/src/admin/pages/Processing.test.tsx
      - web/src/admin/pages/Pipeline.tsx
      - web/src/admin/pages/Pipeline.test.tsx
      - web/src/admin/components/ProfileEditor.tsx
      - web/src/admin/components/ProfileEditor.test.tsx
      - web/src/admin/components/EnhancementQueue.tsx
      - web/src/admin/components/EnhancementQueue.test.tsx
    read:
      - web/src/shared/api/admin-schema.d.ts
      - web/src/admin/pages/Documents.tsx
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/architecture/design.md (browser application), and the named sections of docs/plans/163/plan.md
      Design: 3.6 and 3.8.
      1. ProfileEditor: a list of presets, the effective configuration, an advanced editor (plain text area, YAML) with the catalogue beside it, problems listed by path; Save is off until validation passed.
      2. EnhancementQueue: state, counts, oldest wait, admission, pause, drain, resume, cancel, retry; an absent runtime reads "Waiting for the model runtime", never "failed".
      3. Processing.tsx: stages and assessment numbers and the repeat actions with a preview. Pipeline.tsx: the stage of each job.
      4. Use the present components, wording style and accessibility rules; colour is never the only sign.
      5. Tests for each state: loading, empty, error, waiting, disabled.
      Stop with status=blocked if a text needs a field that the API lacks.
    acceptance:
      - "Named tests cover the scenarios \"Queue state\""
      - "npm --prefix web run verify exits 0; the worker runs it and pastes the result"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p36-reader-pages
    title: "Reader and review pages"
    depends_on: [p35b-candidate-api]
    complexity: M
    touches:
      - web/src/reader/pages/Document.tsx
      - web/src/reader/pages/Document.test.tsx
      - web/src/reader/pages/Search.tsx
      - web/src/reader/pages/Search.test.tsx
      - web/src/reader/pages/Review.tsx
      - web/src/reader/pages/Review.test.tsx
      - web/src/reader/components/Assessment.tsx
      - web/src/reader/components/Assessment.test.tsx
      - web/src/reader/components/CandidateCompare.tsx
      - web/src/reader/components/CandidateCompare.test.tsx
    edit:
      - web/src/reader/pages/Document.tsx
      - web/src/reader/pages/Document.test.tsx
      - web/src/reader/pages/Search.tsx
      - web/src/reader/pages/Search.test.tsx
      - web/src/reader/pages/Review.tsx
      - web/src/reader/pages/Review.test.tsx
      - web/src/reader/components/Assessment.tsx
      - web/src/reader/components/Assessment.test.tsx
      - web/src/reader/components/CandidateCompare.tsx
      - web/src/reader/components/CandidateCompare.test.tsx
    read:
      - web/src/shared/api/schema.d.ts
      - web/src/reader/components/DocumentPanel.tsx
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/architecture/design.md (browser application and its session), docs/guides/governance.md, and the named sections of docs/plans/163/plan.md
      Design: 3.9 and 3.11.
      1. Assessment: the words "Not assessed", "No problem found by the checks", "Uncertain" and "Failed", the reasons in plain words, the pages with links to the original, and "Provisional: a second reading is planned" when provisional.
      2. Search: the same mark on a hit whose passage has a doubt.
      3. CandidateCompare on the review page: both texts as a difference, findings of both, promote, reject and roll back with a confirmation; "The index of this text is being prepared. Try again in a moment." when index_ready is false, without an approve button; the hold reason in words beside the accept decision.
      4. Tests for each state and for a person without approver rights.
      Stop with status=blocked if the present difference component cannot show a table row.
    acceptance:
      - "Named tests cover the scenarios \"Reader sees a doubt\", \"Approver compares\", \"Index is being prepared\""
      - "npm --prefix web run verify exits 0; the worker runs it and pastes the result"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p37-retention-metrics
    title: "Retention, metrics, backup and restore"
    depends_on: [p30-candidate-evaluation]
    complexity: M
    touches:
      - src/knowledge_hub/jobs/daily.py
      - src/knowledge_hub/metrics.py
      - src/knowledge_hub/distribution/backup.py
      - src/knowledge_hub/distribution/restore.py
      - tests/integration/test_daily.py
      - tests/integration/test_metrics.py
      - tests/integration/test_distribution_restore.py
      - tests/unit/test_distribution_backup.py
    edit:
      - src/knowledge_hub/jobs/daily.py
      - src/knowledge_hub/metrics.py
      - src/knowledge_hub/distribution/backup.py
      - src/knowledge_hub/distribution/restore.py
      - tests/integration/test_daily.py
      - tests/integration/test_metrics.py
      - tests/integration/test_distribution_restore.py
      - tests/unit/test_distribution_backup.py
    read:
      - src/knowledge_hub/revisions/object_queue.py
      - src/knowledge_hub/processing/builds.py
      - src/knowledge_hub/enhancement/queue.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/runbook.md (backup, alerts), docs/architecture/design.md (retention), and the named sections of docs/plans/163/plan.md
      Design: 3.12.
      1. daily.py: removes builds and renditions that 3.12 does not keep, recognitions only with their last rendition, expired grants; files through the deletion queue; `--dry-run` prints numbers.
      2. metrics.py: gauges for the queue by state and oldest wait, counters for stages by outcome, assessments by outcome and promotions by action; labels are fixed words, never a title, group or id.
      3. backup.py and restore.py: the present object check learns the paths of recognitions; restore checks at most one active build per converted document, that an active build belongs to the active rendition, and that a published document without one still has chunks or a queued build_index job.
      4. Tests: kept and removed sets, also with a shared artifact; a restore with a candidate, a rolled back promotion and waiting requests; an interrupted restore.
      The daily failure of issue text "documents.stale" is another matter: do not touch it.
      Stop with status=blocked if a kept rendition would lose an artifact.
    acceptance:
      - "Named tests cover the scenarios \"Restore\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p38-end-to-end
    title: "End to end proof of classes, lifecycle and confidentiality"
    depends_on: [p14-converter-selftest, p34-panel-pages, p36-reader-pages, p37-retention-metrics]
    complexity: M
    touches:
      - tests/support/stage_app.py
      - tests/integration/test_e2e_failure_classes.py
      - tests/integration/test_e2e_lifecycle.py
      - tests/integration/test_e2e_confidential.py
      - scripts/ci_distribution_check.py
      - scripts/ci_distribution_upgrade_0131.sh
      - .github/workflows/ci.yml
    edit:
      - tests/support/stage_app.py
      - tests/integration/test_e2e_failure_classes.py
      - tests/integration/test_e2e_lifecycle.py
      - tests/integration/test_e2e_confidential.py
      - scripts/ci_distribution_check.py
      - scripts/ci_distribution_upgrade_0131.sh
      - .github/workflows/ci.yml
    read:
      - tests/support/native_docs.py
      - tests/support/fake_stages.py
      - tests/support/seed_0131.py
      - src/kh_convert/derive.py
      - src/kh_convert/evidence/__init__.py
      - tests/integration/test_confidential_matrix.py
      - scripts/ci_distribution_upgrade.sh
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/document-processing.md, docs/guides/local-confidential.md, and the named sections of docs/plans/163/plan.md
      Design: 3.7 to 3.11. This phase holds tests only. Report a product fault with its failing test and the phase that made it; the orchestrator then starts a correction worker on this phase with the files of that phase, at most two rounds, each listed in the deviations file.
      1. stage_app.py: the real derive and evidence code behind the v2 routes with recognition from native_docs, the hub, the fake embedding service and a fake model endpoint.
      2. test_e2e_failure_classes.py: for each of D1 to D12, right and wrong: the raw answer of search and get_doc is exact or says uncertain with a reason on that passage; never a wrong value without a mark. Classes that a check cannot find on scans are listed in `KNOWN_LIMITS` and asserted as not clear.
      3. test_e2e_lifecycle.py: upload, native, provisional answer, enhancement, evaluation, promotion, rollback, purge, with a restart after every step and exact hashes of the frozen recognition.
      4. test_e2e_confidential.py: ordinary and local-only groups through both instances, a second person without rights, a group moved meanwhile, a document whose text gives instructions (it reaches the MCP answer only as data and changes no other field), a malicious redirect; the fake endpoint receives nothing it should not.
      5. scripts/ci_distribution_upgrade_0131.sh (from scripts/ci_distribution_upgrade.sh, which stays) upgrades 0.13.1 and compares search results; ci.yml runs it beside the present upgrade job; the smoke test starts the enhancement services with a fake endpoint. The report names ci.yml under Security.
      Stop with status=blocked after the second correction round.
    acceptance:
      - "One parametrized test covers D1 to D12 through the raw MCP answer"
      - "test_e2e_lifecycle.py restarts the worker after each step"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p39-guides
    title: "Guides and reference for operators"
    depends_on: [p38-end-to-end]
    complexity: M
    touches:
      - docs/guides/document-processing.md
      - docs/guides/processing-profiles.md
      - docs/guides/document-enhancement.md
      - docs/reference/processing.md
      - docs/guides/local-confidential.md
      - docs/guides/governance.md
      - docs/guides/runbook.md
      - docs/guides/capacity.md
      - docs/reference/configuration.md
      - docs/reference/distribution.md
      - docs/architecture/ai-consumption.md
      - tests/unit/test_guide_examples.py
    edit:
      - docs/guides/document-processing.md
      - docs/guides/processing-profiles.md
      - docs/guides/document-enhancement.md
      - docs/reference/processing.md
      - docs/guides/local-confidential.md
      - docs/guides/governance.md
      - docs/guides/runbook.md
      - docs/guides/capacity.md
      - docs/reference/configuration.md
      - docs/reference/distribution.md
      - docs/architecture/ai-consumption.md
      - tests/unit/test_guide_examples.py
    read:
      - docs/guides/picture-descriptions.md
      - src/knowledge_hub/admin/processing_cmd.py
      - src/knowledge_hub/admin/enhancement_cmd.py
      - src/knowledge_hub/admin/candidates_cmd.py
      - src/kh_convert/profiles/resolve.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/README.md, docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.6 to 3.13 and 3.15.
      1. processing-profiles.md: the profile format, presets, discovery, validation, the effective configuration, the two example profiles of 3.6, what is closed and why, how to add a provisioned model, what a new Docling version needs.
      2. document-enhancement.md: enabling, the policy block, the queue, evaluation, promotion, rollback; the security conditions; the steps to verify on a router and on the model server (one provider and model, no content log, no public route); the contract of 3.15; what only a test on real hardware can show.
      3. document-processing.md: stages, the four words of the assessment and their limits, commands to repeat a stage, and that picture descriptions need legacy-v1. docs/reference/processing.md: all new settings, keys and commands. processing-profiles.md also has the sections "Upgrade and backfill" (with the way back by the backup) and "Return from an experimental replay converter" (pause the sync, back up, backfill, select a supported profile, reprocess, check, resume). runbook.md, configuration.md: one link each; no file may pass 400 lines (tests/unit/test_docs_links.py). The other files: new fields and the memory of the second converter.
      4. test_guide_examples.py loads every YAML example of the two new guides through the resolver or the configuration models.
      5. Do not edit docs/README.md; report the three new files with docs-changed: lines.
      Stop with status=blocked if an example does not validate.
    acceptance:
      - "test_guide_examples.py validates each example"
      - "docs-changed: docs/guides/processing-profiles.md, docs/guides/document-enhancement.md and docs/reference/processing.md added; the report holds a changelog: line"
  - id: p40-retire
    title: "Archive the changes and close the documentation"
    depends_on: [p39-guides]
    complexity: M
    touches:
      - docs/README.md
      - docs/architecture/design.md
      - docs/architecture/processing.md
      - docs/architecture/release.md
      - docs/architecture.md
      - docs/architecture.svg
      - CHANGELOG.md
      - "openspec/**"
      - "sysml/**"
    edit:
      - docs/README.md
      - docs/architecture/design.md
      - docs/architecture/processing.md
      - docs/architecture/release.md
      - docs/architecture.md
      - docs/architecture.svg
      - CHANGELOG.md
      - openspec/changes/staged-document-processing/proposal.md
      - openspec/changes/staged-document-processing/specs/admin-panel-and-ops/spec.md
      - openspec/changes/staged-document-processing/specs/distribution/spec.md
      - openspec/changes/staged-document-processing/specs/document-enhancement/spec.md
      - openspec/changes/staged-document-processing/specs/document-indexing/spec.md
      - openspec/changes/staged-document-processing/specs/knowledge-governance/spec.md
      - openspec/changes/staged-document-processing/specs/mcp-search-and-read/spec.md
      - openspec/changes/staged-document-processing/specs/processing-profiles/spec.md
      - openspec/changes/staged-document-processing/specs/trust-zones/spec.md
      - openspec/changes/staged-document-processing/specs/web-ui/spec.md
      - openspec/specs/admin-panel-and-ops/spec.md
      - openspec/specs/distribution/spec.md
      - openspec/specs/document-enhancement/spec.md
      - openspec/specs/document-indexing/spec.md
      - openspec/specs/knowledge-governance/spec.md
      - openspec/specs/mcp-search-and-read/spec.md
      - openspec/specs/processing-profiles/spec.md
      - openspec/specs/trust-zones/spec.md
      - openspec/specs/web-ui/spec.md
      - sysml/changes/staged-document-processing/model/ingestion.sysml
      - sysml/changes/staged-document-processing/proposal.md
      - sysml/model/ingestion.sysml
    read:
      - docs/guides/processing-profiles.md
      - docs/guides/document-enhancement.md
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/README.md, docs/architecture/design.md, docs/architecture/release.md, and the named sections of docs/plans/163/plan.md
      1. docs/architecture/design.md: rewrite the parts on document processing, search, roles, zones and retention to what was built, with a link to the new docs/architecture/processing.md, which holds the stages, the data model, the confidential route and the decisions A1 to A11 of plan section 3.2 with their rejected alternatives. No file may pass 400 lines. release.md: the model pins and the inventory.
      2. docs/README.md: rows for guides/processing-profiles.md (read when you write or change a processing profile) , guides/document-enhancement.md (read when you enable, operate or review the second recognition), reference/processing.md (read when you look up a processing setting, key or command) and architecture/processing.md (read when you change a stage, its data or the promotion rules); correct the rows of document-processing.md, local-confidential.md, governance.md and release.md. Run `tld ops docs-index check --profile .tld/toolkit.yaml` until it exits 0.
      3. CHANGELOG.md, under `## [Unreleased]`: the changelog lines of all phase reports, grouped; no version heading.
      4. Specs: (1) reconcile openspec/changes/staged-document-processing/ with the deviations file; (2) `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs` must exit 0, otherwise stop with status=blocked; (3) `tld ops spec archive --profile .tld/toolkit.yaml staged-document-processing`; (4) `tld ops spec validate --profile .tld/toolkit.yaml` exits 0; (5) `grep -rn "TBD" openspec/specs` prints nothing; (6) commit.
      5. Architecture model: (1) reconcile sysml/changes/staged-document-processing/ with the deviations file; (2) `tld ops sysml archive --profile .tld/toolkit.yaml staged-document-processing`; a `changed since` finding means stop with status=blocked and name the file; (3) `tld ops sysml check --profile .tld/toolkit.yaml` and `tld ops sysml render --check --profile .tld/toolkit.yaml` exit 0; (4) commit the moved change, the model and the drawn docs. A conflict in docs/architecture.md or docs/architecture.svg is resolved by `tld ops sysml render --profile .tld/toolkit.yaml`, never by hand.
      6. Write the evidence block of the pull request: every command that ran with its exit code, test counts, skipped tests with reasons and the commit; what did not run and why; the known limits; the unchecked manual items ma1 to ma5; the proposed dispositions of issues 161 and 162 (plan section 5) as a proposal. Close no issue.
    acceptance:
      - "The model holds the part defs ProfileResolver, Enhancement, DocumentGate and CandidateReview"
      - "openspec/changes/staged-document-processing and sysml/changes/staged-document-processing do not exist"
      - "docs/README.md has a row for each of the four new docs"
```
