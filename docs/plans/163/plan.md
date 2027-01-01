# Plan #163: staged document processing and verified retrieval

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** An administrator describes processing in named profiles in `kh.yaml`, with Docling's own option names, and checks them with `kh processing validate`, `catalog` and `effective`. One stage can be repeated without new OCR (`kh processing rederive`, `reassess`, `reindex`). A policy can ask for a second reading by a local model; it waits in a queue (`kh enhancement status`, `pause`, `drain`) and gives a candidate that an approver compares, promotes or rolls back. A policy may allow automatic promotion; fixed conditions that no policy can remove apply first. Search hits and reads say `not_assessed`, `clear`, `uncertain` or `failed`, with reasons and pages. Every format is checked against its original; a policy may require text layers or no form controls.

**Scope:** Docling moves to 2.159.2 with pinned models. Recognition, assessment, chunking, index and promotion become separate stored results. Existing installations keep their present path; the upgrade reprocesses nothing. New: approving a converted document waits until its index is ready, and a new enhancement policy holds the native text unless it allows provisional text. The checks find doubt; they repair nothing and "clear" is not a proof. Starting the model server, a verifying model, the live upgrade and tests with private documents are not included. Descriptions of pictures by the present picture gate work only with the present conversion path. Issues 161 and 162 stay open.

**Security:** Profiles cannot set addresses, paths, code, downloads or limits; a separate file of the operator does. Full pages leave the converter only through a new gate to one approved endpoint. For local-only groups seven conditions must hold; pictures stay refused as today. Another machine is reached only over TLS with a key. A router's own routing needs a recorded statement of the administrator.

**Performance:** Kept indexes need about twice the chunk storage of a converted document. The second converter needs its own memory while enhancement is on.

**Review focus:** the reference and production profiles (3.6); publication and index in one transaction, and approvals that wait during an embedding outage (3.7); fixed conditions, verification and overrides (3.8, 3.9); the route to a second machine (3.10).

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
- `kh daily` fails at its first statement when a document has no review date (reproduced on 2026-12-31), so no later cleanup runs (`src/knowledge_hub/jobs/daily.py`).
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
| A12 | A configuration fingerprint, an attempt and a result are three different identities; later stages bind to the result (3.4) | one key from original and fingerprint: a second attempt collides with the write-once object of the first, and a derivation cannot say which of two readings it was made from | Models are not always deterministic, and a partial reading may be followed by a full one |
| A13 | Conditions for automatic promotion are fixed in the database; a policy can only add to them (3.9) | a policy lists all conditions: a short list would promote an uncertain text | The specification holds uncertain candidates, so no configuration may release one |
| A14 | A requirement of verification is met by a person's record only (3.9) | a clear assessment counts as verification | "Nothing found" is not "correct" |
| A15 | The two further conditions `source_text_layer` and `no_form_controls` read source facts in their own table, bound to document, result and original, with four states (3.17) | (a) a column of `kh.assessments`: a fact would be tied to one derivation and lost with a rederive; (b) infer them from the reading or from the absence of findings: a scanned page has recognized text, and a reader that missed a box finds no control | A fact is a statement about the original and the reading it was measured on; only `confirmed` meets, so missing, stale and doubtful evidence stay unmet |
| A16 | Applicability per format and pipeline is fixed in `kh.required_checks` with a reason for each check that does not apply; the checks compare with the source of their format (3.18) | (a) a check is not applicable when it could not run: a picture would be clear without its controls being looked at; (b) PDF only: every picture, Office file and HTML page stays uncertain forever | A check is not applicable only for a property the format lacks; everything else that gives no answer is not run and keeps the text uncertain |
| A17 | A derive version in the derived fingerprint before the first release (3.18) | add it when it is first needed: after a release it changes every derived fingerprint at once | The unique key of a rendition is made of the derived fingerprint, so a changed derivation must never reuse it |

### 3.3 Data model

All new tables use `FORCE ROW LEVEL SECURITY` and `kh_migrator_all`, and reference `kh.documents (id) ON DELETE CASCADE`. `EXECUTE` of every new function is revoked from `PUBLIC`. The worker role gets no more than it needs:

| Table | `kh_indexer` | `kh_app` | `kh_review` |
|---|---|---|---|
| `kh.recognitions`, `kh.index_builds`, `kh.staged_chunks`, `kh.enhancements` | select, insert, update, delete | select on the recognition that the active rendition of a readable document names; `kh.staged_chunks` only as in 3.9 | through definers |
| `kh.assessments` | select, insert | select for the active rendition of a readable document | through definers |
| `kh.source_facts` (3.17) | select, insert | select for the result of the active rendition of a readable document | through definers |
| `kh.fact_versions` (3.17) | select (written by migrations only) | none | none |
| `kh.promotions`, `kh.verifications`, `kh.required_checks` | select (written by definers or migrations only) | none | through definers |
| `kh.index_identity` | select, insert, update (only a process with `KH_WORKERS` writes it) | none | none |
| `kh.candidate_grants`, `kh.enhancement_control` | select (written by migrator definers only) | none; one boolean definer answers whether the caller holds a grant | none |

- **`kh.recognitions`**: one row per attempt. `id` (the identity of the attempt), `document_id`, `sha256` (original), `fingerprint` (configuration only), `attempt`, `job_id` (the job that works on it; null for an enhancement, whose lease is in `kh.enhancements`), `kind` (`native`, `enhanced`, `legacy`), `profile`, `effective` jsonb (redacted effective configuration), `versions` jsonb (Docling, core, parse, models with revisions, OCR engine and data), `state` (`running`, `succeeded`, `partial`, `failed`, `abandoned`), `pages` jsonb (per page outcome, numbers only), `diagnostics` jsonb (never content), `artifacts` jsonb (`document`: native Docling JSON), `native_sha256`, `result_id` (3.4), `created_at`, `finished_at`; unique `(document_id, sha256, fingerprint, attempt)`; at most one `running` per document, original and fingerprint. A trigger refuses a change of a finished row.
- **`kh.renditions`** gains `recognition_id` null, `derived_fingerprint` null, `derivation_id` null (3.4), `first_active_at` null, `origin` (`native`, `enhanced`), set by a trigger from the kind of the recognition, never by the caller. For new rows `config_hash` is `sha256(result_id | derived fingerprint | text gate)`, so the unique key and every definer stay valid, and a rendition always belongs to one exact reading. `first_active_at` is set by a trigger when `kh.documents.active_rendition` first names the row, whichever definer does it.
- **`kh.assessments`**: `id`, `rendition_id`, `recognition_id`, `result_id`, `derivation_id`, `chunks_sha256` (the exact texts that were checked), `compared_result_id` (the native result that `cross_recognition` read; null when there was none), `quality_version`, `applicable` (names of the checks that apply), `outcome` (`clear`, `uncertain`, `failed`), `checks` jsonb (list of `{check, version, outcome, reason, locators}`), `created_at`; unique nulls not distinct `(rendition_id, quality_version, compared_result_id)`; the newest row of the newest quality version counts; insert only; a trigger refuses a row whose `result_id`, `derivation_id` or `chunks_sha256` is not the one of its rendition. A rendition without a row is `not_assessed`; that word is never stored.
- **`kh.required_checks`** (`quality_version`, `content_type`, `pipeline`, `checks`, and from quality version 2 `not_applicable`, the checks that do not apply with their reasons, 3.18): written by migrations only. The database reads here which checks had to run, so a worker cannot leave one out unseen.
- **`kh.source_facts`** and **`kh.fact_versions`** (3.17): the measured facts of an original and a recognition result that the further conditions `source_text_layer` and `no_form_controls` read; insert only, written by `kh_indexer`, with the current version of each fact in `kh.fact_versions`.
- **`kh.verifications`** (append-only, written by a definer of the review role): `document_id`, `rendition_id`, `derivation_id`, `assessment_id`, `revision_digest`, `person`, `accepted_findings`, `note`, `created_at`. It says that a person compared this exact text with the original (3.9).
- **`kh.index_builds`**: `id`, `document_id`, `rendition_id`, `fingerprint`, `audience`, `embedded` (whether the group may be embedded), `embedding_model`, `dimension`, `chunks`, `chunks_sha256`, `state` (`building`, `ready`, `active`, `retired`, `failed`), `job_id`, `created_at`, `activated_at`; unique `(rendition_id, fingerprint, audience, embedded)`; partial unique index: one `active` per document. A retry sets a `failed` build back to `building`.
- **`kh.staged_chunks`**: the columns of `kh.chunks` a build needs plus `build_id` (cascade) and `embed_sha256`, the hash of the exact string that was embedded; a trigger refuses any change after the build is `ready`, and activation compares the number of rows. `kh_app` reads a row only when `kh.staged_visible(build_id)` holds: a definer that reads the document's **current** group and state, `kh.can_read` for it, and an unexpired grant whose person is the caller (`kh.caller_sub() = 'u:' || email`; hub keys and administrators never match).
- **`kh.index_identity`**: one row with the embedding provider, model, dimension and index schema version, written by the worker before its first job (without a row no build fits), so a definer can tell whether a build is current.
- **`kh.policies`** gains `processing`, `enhancement`, `enhancement_profile`, `provisional`, `verification`, `override_approvers`, `promotion`, `auto_requires`, written by `kh setup` from `kh.yaml`. `processing` is null by default: a document takes its policy's profile, else `defaults` for its content type, else `legacy-v1`.
- **Foreign keys.** Assessments and builds go with their rendition, staged chunks and grants with their build; a rendition refers to its recognition without a cascade, so a purge deletes renditions first and recognitions after.
- `kh_app` reads a rendition of a readable document only when it is the active one or has `first_active_at`, whatever its origin. A held native replacement is as invisible as an enhanced candidate. The migration sets `first_active_at` for old rows: the active one, every `superseded` one, and for a retired revision whose original has neither, the newest usable one that today's history shows. So the history of a document keeps working, and results that were never published disappear from it.
- **`kh.profile_state`**: per profile and content type the problems and the redacted effective configuration, with the recognition and derived fingerprints, and one row with the catalogue; written by the hub at start and by the job `validate_profiles`. A profile that a policy names as its enhancement profile, or that uses the `vlm` pipeline, is resolved by the enhancement converter when one is configured, every other profile by the native one; without an enhancement converter its row holds the problem `enhancement_disabled` and no fingerprint. A request for an enhancement and a preview read the fingerprints there and refuse with `profile_not_resolved` without them. The panel reads this table and queues the job, so it gets neither the converter's token nor its network. `kh_indexer` may select, insert, update and delete, no other role. The findings of a candidate are read through a definer that checks the grant or the approver.
- `kh_bi` and `PUBLIC` get no right on any new table or function. The worker role can still insert a false assessment, as it can write chunks today; this is an accepted remainder (O3).
- **`kh.enhancements`** (3.8), **`kh.enhancement_control`** (one row: `admission`, `paused`, `note`, `updated_by`, `probe` jsonb with `passed`, `code`, `configuration_hash`, `route_hash`, `checked_at`; written by migrator definers only, each write with an audit event), **`kh.candidate_grants`** (`build_id`, `email`, `granted_by`, `expires_at`), **`kh.promotions`** (append-only: document, from and to rendition and build, action `promote`, `reject`, `rollback`, `override` or `accept_native`, rule or person, evidence snapshot, time). `kh.promotions` and `kh.verifications` have a foreign key to the document only. They hold the ids of renditions, builds and assessments as plain values, with their own copy of the original's hash, the recognition fingerprint and the `derivation_id`. So the cleanup never fails on them, and a rejection still counts after its result was removed.

### 3.4 Fingerprints and identities

**Configuration fingerprints** say how a stage was asked to work. They are canonical JSON (sorted keys, no spaces, UTF-8, floats by `repr`, sets sorted) hashed with SHA-256, and they never name a result:

| Fingerprint | Input |
|---|---|
| recognition | contract major, content type, pipeline, resolved recognition options after presets and defaults, Docling, docling-core, docling-parse and docling-ibm-models versions, identity and revision of each model **used by that profile**, OCR engine version and data hashes, page cap |
| derived | recognition-independent: serializer, chunker, tokenizer identity and hash, token budget, normalization version, derive version (3.18), docling-core version |
| index | embedding provider and model, dimension, index schema version |
| assessment | `quality_version` (integer), check set version |

The security policy file and the converter instance are not part of any fingerprint. Secrets, URLs, tokens, timeouts, batch sizes and other values that cannot change the output are left out; the resolver returns them in a separate `operational` part. A changed unused model does not change a fingerprint. The gate route is represented by the attested model identity, never by its address.

**Attempts and results** say what happened. Each is hashed the same way:

| Identity | Made of | Used for |
|---|---|---|
| attempt | the random id of the row in `kh.recognitions` | the object path of the native document, leases, history |
| `native_sha256` | the canonical native document, before compression | integrity of each read |
| `result_id` | original hash, recognition fingerprint, final state, outcome of each page, `native_sha256` | what a derivation is made from |
| `derivation_id` | `result_id`, derived fingerprint, hash of the Markdown, hash of the chunk file (text, embedding text, headings, places) | what an assessment, a verification and a promotion speak about |
| build | `derivation_id`, index fingerprint, group, embedded or not | what search shows |

Rules:

- **Write-once objects.** The native document lies under its attempt, a derived file under its rendition with a hash of its bytes in the name. No two results can need the same name, so the storage never has to replace an object. `legacy-v1` keeps its folder, but every new file there also gets the hash of its bytes in its name, as files with picture descriptions do today.
- **Failed.** A failed attempt has a `result_id` without a native document and gives a `failed` rendition with the reason code and no files, so review, history and `--retry-failed` work as today. A retry is a new attempt; when it fails in the same way the same failed rendition is used again.
- **Changed original.** The original's hash is in the row and in `result_id`; nothing of an earlier original is reused.
- **Partial, then complete.** After `partial`, `failed` or `abandoned` the next request makes a new attempt with its own object. A complete result never shares a `result_id` with a partial one, even when the documents are equal byte for byte.
- **Two different complete results.** An administrator can ask for a new attempt (`kh reprocess --new-attempt`). When a model answers differently, both results stay, each with its own derivations and assessments. A job names the attempt it works on; without a name the newest succeeded one is used. A derivation never moves from one result to the other.
- **Equal results.** When an attempt gives a `result_id` that the document already has, its row points to the object of the first one and its own object is queued for deletion in the same transaction; the present rendition is used again.
- **Crash.** A row is written before its object. An attempt is taken over only when its job is no longer `running` with a live lease, when it is the worker's own job run again, or, for an enhancement, when the lease of its row ended. The worker that takes over marks the old attempt `abandoned`, queues its object for deletion and starts a new attempt; the late first worker can no longer finish its row and queues what it wrote. `kh daily` also removes objects under `derived/<document>/` that no row names, when they are older than a day and no job of the document runs.
- **Shared objects.** An object goes only when no row of a document that is not purged names it.

### 3.5 Stage contract v2 (converter)

Framed bodies both ways: 8-byte big-endian manifest length, a JSON manifest (at most 1 MiB, depth 32, no duplicate keys, no NaN) and the binary parts in manifest order, each with name, size and SHA-256. Part names are fixed per route, at most five, none twice; every size is checked against its cap before anything is allocated, the sizes must add up to the body, and nothing may follow. Standard library only; no multipart parser is added. Compressed parts are read through one bounded streaming decompressor (output cap 512 MiB for a native document, 128 MiB for chunks; a truncated stream and trailing data are errors), which also replaces the unbounded reads of the hub.

| Route | In | Out |
|---|---|---|
| `GET /v2/ready` | | whether the approved route answers now, and the configuration hash of the gate |
| `POST /v2/probe` | | runs the conformance probe of 3.10; codes and hashes only |
| `POST /v2/jobs/{id}/lease` | | renews the permission of a running job |
| `DELETE /v2/jobs/{id}` | job id sent with the request | kills the running child of that id and answers `terminated: true` only when its whole process group is gone |
| `GET /v2/info` | | contract, stages, formats, versions, model inventory with revisions, catalogue hash, limits |
| `GET /v2/catalog` | | the option catalogue: per format, stage and `kind` the JSON schema, presets, defaults, and the closed fields with their reason |
| `POST /v2/resolve` | profile (JSON) | effective configuration (redacted), the fingerprints' inputs, `sends_pages`, or errors `[{path, code, message}]` |
| `POST /v2/recognize` | original, profile | native Docling JSON, per page outcomes, diagnostics |
| `POST /v2/derive` | native Docling JSON, profile | Markdown, chunks with exact token counts |
| `POST /v2/evidence` | original, one or two native documents, Markdown, chunks | measurements with locators, no text |

`derive` and `resolve` import no recognizer. `recognize`, `derive` and `evidence`, decompression included, each run in the watched and killed child process of v1, never in the service process. `recognize` has one slot, the light stages have their own; a busy answer (429) costs the job no attempt. A native document whose image addresses are not `data:` URIs is refused.

**A job that sends pages needs a living permission.** Its answer also counts the model requests that were sent and that were answered in full. The hub renews its lease at each heartbeat, after the full check of 3.10. The converter kills the child when the last renewal is older than 90 seconds or the caller's connection is gone, so a dead worker cannot leave a child that keeps sending pages. A heartbeat that cannot read the database counts as permission removed.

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

**One way out only.** An API engine is accepted in one place: `vlm_options` of the `vlm` pipeline. Code, chart, layout, OCR and picture options with an API engine are refused. The resolver returns `sends_pages`; the hub makes the full check of 3.10 for every job where it is true. Such a profile can be used only as the `enhancement.profile` of a policy. As `processing` of a policy, in `defaults` or with `kh reprocess --profile` it is refused with `sends_pages_needs_enhancement`, by `kh processing validate` and again by the job. So every page goes through the queue of 3.8, and its result is always a candidate. A policy that wants only the model's reading writes `mode: automatic` and leaves `provisional` at `hold`. The native converter's security policy forbids it altogether.

**Security policy.** `KHC_SECURITY_FILE`, rendered by `khctl` from `deployment.yaml`, read-only in the converter: approved gate route, model inventory path, caps, and whether the VLM pipeline is available. No profile, document or API call can change it. A profile that asks for something it forbids fails with `forbidden_by_policy` and the path.

**Models.** `convert/models.json` pins each model by repository, commit and file hashes; the build downloads exactly those and fails on a difference. More models come from a read-only directory with the same manifest format, whose hash the security policy names; the service verifies the files at start and accepts only safetensors, ONNX, JSON and tokenizer files. Nothing is downloaded at run time. The Python packages of the image are installed with hashes. Docling's presets name the revision `main`; the resolver replaces it by the pinned commit.

**Text made by a model.** When a profile lets a provisioned local model describe pictures or charts, the derivation always adds today's marker "AI-generated, unverified" to that text. Picture descriptions through the present picture gate exist only with `legacy-v1`: `kh processing validate` prints `picture_descriptions_not_available` for a policy whose group uses them and which selects another profile.

**Reference profiles.** The configurations of the KH16 experiments are kept as two read-only reference profiles, `reference-kh16-native` and `reference-kh16-granite`. They exist to repeat the experiment, are listed under the heading "reference, not a recommendation" and are no default anywhere. Each has a committed file with its **complete** effective options, and a test compares every field, so an upgrade of Docling that changes a default is seen. Each value carries one source:

| Source | Meaning |
|---|---|
| `captured` | the owner read it in the original setup kit of the experiment (O11) |
| `derivation-r6` | chosen after the recognition, in R6 profile C, and used in R7b without a new recognition |
| `docling-default` | not written in the kit; resolved from Docling 2.159.2 and docling-core 2.110.0 for this plan |
| `pinned-here` | a revision or hash that this plan fixes; the kit does not prove that the experiment used the same one |

Recognition, native reference (`standard` pipeline, `PdfPipelineOptions`):

| Option | Value | Source |
|---|---|---|
| `do_ocr`, `ocr_options` | true, `TesseractCliOcrOptions` with best language data and the TSV configuration files | captured |
| `lang` | `[hun, eng]` | captured (the successful batch) |
| OCR `scale` | 4.0 | captured |
| `replace_broken_text_layer` | true | captured |
| `force_full_page_ocr` | false; in 2.159.2 this is a deprecated name for `mode: full_page`, so the profile writes `mode: default` | captured |
| `psm`, `embed_render_dpi` | unset, true | docling-default |
| `do_table_structure`, `table_structure_options` | true, `TableStructureV2Options` with `do_cell_matching: false` | captured |
| Layout | preset `layout_egret_large` | captured |
| `extract_form_fields`, `form_field_keying` | true, `classifier` | captured |
| PDF backend | the upstream default with its default options; no recognition repair of Knowledge Hub | captured |
| `enable_remote_services`, `allow_external_plugins` | false, false | captured |
| `generate_page_images`, `generate_picture_images` | false, false | captured |
| `images_scale` | 1.0 | docling-default |
| Heading hierarchy, enrichments and every other option | as 2.159.2 sets them | docling-default |
| Revisions of the layout, table and form models, commit of the language data | those of 3.13 | pinned-here |

Recognition, Granite reference (`vlm` pipeline, `VlmConvertOptions.from_preset("granite_docling_v2_2b")`):

| Option | Value | Source |
|---|---|---|
| Engine | `ApiVlmEngineOptions`, engine `api` | captured |
| Model, revision | ibm-granite/granite-docling-v2-2b at 1188de9c73d1944d15bbd03ea8691fffe9d1ac09 | captured |
| `max_tokens` of the request (`max_new_tokens` of the model) | 16384 | captured |
| `temperature` | 0.0 | captured |
| `skip_special_tokens`, `include_stop_str_in_output` | false, true | captured |
| `images_scale` of the pipeline | 2.0 | captured |
| `force_backend_text` | false | captured |
| `enable_remote_services` | true; in the product only through the gate of 3.10, set by the converter and not by the profile | captured |
| `allow_external_plugins`, `generate_page_images`, `generate_picture_images` | false, false, false | captured |
| Output | the DocLang document of the model without content repair | captured |
| Request timeout, concurrency | 600 seconds, 1 (operational, in no fingerprint) | captured |
| Prompt, stop strings | `<doclang>`; `</doclang>`, `<\|end_of_text\|>` | docling-default (preset) |
| `scale`, `max_size`, `batch_size` of `vlm_options` | 2.0, unset, 1 | docling-default (preset) |

Derivation. The recognition and the derivation of the experiment have different dates, so they are recorded apart:

| Derivation | Settings | Source |
|---|---|---|
| R3 and R3a, historical | hybrid chunker, `merge_peers: true`, `repeat_table_header: true`, bge-m3 tokenizer, 512 tokens | captured |
| | default table form, which is `TripletTableSerializer` in docling-core 2.110.0 | docling-default |
| R6 profile C and R7b, selected later | the same chunker with `MarkdownTableSerializer`, on the unchanged recognitions | derivation-r6 |

Both reference profiles carry the later derivation. The historical one is repeated by a profile that extends the reference and writes `serializer: {table: triplets}`; a test shows that this changes the derived fingerprint only, so no recognition runs again.

**Operational reference.** The successful batch ran with a document timeout of 5400 seconds, a converter timeout of the hub of 6000 seconds, and 10 GB of memory and 3 CPUs for the converter. These numbers are listed beside the profiles and in the guide. They are no production default, are not applied by selecting a reference profile, and are in no fingerprint. The largest values that an administrator may set must allow them, as today's limits of 7200 seconds do; the ceilings of the converter also admit OCR `scale` 4.0, `images_scale` 2.0 and 16384 new tokens as shipped.

**Reference and production differ on purpose.** The presets below are proposals and no results of the experiment:

| Option | Native reference | `native-quality` |
|---|---|---|
| `images_scale` | 1.0 | 2.0 |
| OCR `scale`, `mode` | 4.0, `default` | 3.0, `auto` |
| `replace_broken_text_layer` | true | false |
| `do_cell_matching` | false | true |
| `form_field_keying` | `classifier` | `geometric` |
| Heading hierarchy | off | on |
| PDF backend | default options | `enforce_same_font` |

`granite-full` asks the model for the same as the Granite reference; it differs in its operational values, which come from `deployment.yaml` (without one: 180 seconds and 4 requests of the preset). Whether a proposal is better than the reference on real documents is measured in ma3 and not claimed before.

**Built-in presets.** `legacy-v1` (today's converter path, custom table and repair code included, for comparison and unchanged upgrades), `native-standard` (upstream only: default layout, TableFormer, Tesseract, form extraction, Markdown table serializer), `native-quality` (Egret large, TableFormer V2, Tesseract best data, 2.0 scale), `granite-full` (VLM), and the two reference profiles. `kh processing profiles|catalog|show|validate|effective` and the panel read the same resolver.

### 3.7 The pipeline in the hub

`process_revision` becomes a resumable sequence. Each step looks for its finished output first:

1. **recognize** (skipped when a `succeeded` attempt exists), stores the native document and its `result_id`;
2. **derive** from that result (skipped when its rendition exists), then the text gate of today (`integrity.py`);
3. **assess** the reading and the stored Markdown and chunks: evidence from the converter, verdict in the hub;
4. **build**: embeds into `kh.staged_chunks`; a build is `ready` only when the hash of its stored rows and of the strings it embedded equals the chunk file that was assessed;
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
    verification: none           # none (default) | required: a person must have compared the text
    override_approvers: null     # a group that may publish against hold or required; null: nobody
    enhancement:
      mode: automatic            # off (default) | on_request | automatic
      profile: granite-full
      provisional: hold          # hold (default) | allow: may the native text be published before the enhancement
      promotion: review          # review (default) | auto
      auto_requires: []          # conditions on top of the fixed ones of 3.9
```

**What each kind of policy does by default:**

| Policy | Native text | Enhanced text |
|---|---|---|
| no `enhancement` block, or `mode: off` (every present policy) | published by today's rules; never called provisional | none |
| enhancement, `provisional` not written or `hold`: the enhancement is **required** | held with `awaiting_enhancement`; an earlier published text stays; when the enhancement fails it stays held with `enhancement_failed`. A finished, cancelled or rejected enhancement never releases the native text; only a promotion or an override does. For a content type that the enhancement profile does not take the reason is `enhancement_not_available`, and `kh processing validate` prints it per policy | becomes the published text by promotion |
| enhancement, `provisional: allow` written | published by today's rules and marked provisional until an enhanced text is promoted or a permitted person accepts the native one (below) | a candidate beside it |
| `verification: required`, with or without enhancement | held with `verification_required` until a person verified this exact text. The rule covers converted documents; authored Markdown and plain text follow `publish` and `on_update` as today, and `kh processing validate` prints `verification_not_for_authored_text` for a policy that accepts them | the same for the candidate |

**The state of the queue opens nothing.** A full queue, stopped admission, a runtime that is away, and a request that was cancelled, failed or whose candidate was rejected change neither a hold nor the provisional mark. The definers decide from the policy, `kh.promotions` and `kh.verifications`, never from the state of a row in `kh.enhancements`; that state only gives the reason that people see. Under `hold` the reason is `awaiting_enhancement` while a request is missing, `not_queued`, waits or runs, or its candidate waits for a decision, `enhancement_failed` after a failure and `enhancement_unresolved` after a cancellation or a rejection.

**Provisional ends in two ways only.** Either an enhanced text of the same original is promoted and is the active text, or a person who is an approver and a member of `override_approvers` accepts exactly this native text without the enhancement, with a written reason. That decision `accept_native` is stored in `kh.promotions` and in the audit log as `enhancement_waived`. An override counts the same only when it was made for the same `derivation_id` and its stored unmet requirements name the enhancement. Without `override_approvers` only a promotion ends it. A finished job alone ends nothing. An ordinary approval publishes under `allow` and leaves the mark. A new derivation or original is provisional again, and so is a native text after a rollback, whatever was decided before the rollback.

**A decision counts only for what it names.** The promotion of an enhanced text satisfies the enhancement requirement for that text only, never for a native text, also not for one of the same original. So under `hold` a native text that `kh.promote_candidate` or `kh.rollback_rendition` would make active is held like any other native text, and only an override publishes it. An override stores every requirement that was unmet, as the person saw them; when another one is unmet at that moment, it is refused. An override of `verification_required` does not end the provisional mark, and `accept_native` or an override of the enhancement never counts as a verification.

When an administrator turns the enhancement off in `kh.yaml`, the requirement is gone for that policy; this is audited as today and publishes nothing by itself. `kh.provisional(document)` answers this for search, reads and the panel.

`on_request` follows the same rows: without `provisional: allow` a text waits until somebody asks for its enhancement, and `kh processing validate` prints `on_request_holds`. `verification: required` together with `promotion: auto` is refused by the configuration check, because no automatic rule can stand for a person.

**Strict rules are not opened by an ordinary approval.** An approver can approve, accept a degraded text and promote as today, but not publish against `awaiting_enhancement`, `enhancement_failed`, `enhancement_unresolved`, `enhancement_not_available` or `verification_required`. That is an override: a separate decision, possible only when the policy names `override_approvers`, for a person who is an approver and a member of that group, with a written reason. It is stored in `kh.promotions` with the action `override` and in the audit log as `publication_overridden` with the unmet requirement, the person, the reason and the `derivation_id`. The answers keep showing the assessment as it is.

`kh.enhancements` holds one row per `(document, original, recognition fingerprint)`: state `not_queued`, `queued`, `running`, `waiting_runtime`, `succeeded`, `failed`, `cancelled`; `attempts`, `not_before`, `lease_until`, `lease_token`, `reason`, `requested_by`, `upstream` (`not_contacted`, `completed`, `unconfirmed`; see Drain below). Every update by a worker names its lease token, so a worker that lost its lease changes nothing. The lane runs only where `KH_WORKERS` is true (never on the local instance) and the enhancement address and token are not rendered for the local instance. Rules:

- Admission, pause, drain, cancel and retry are migrator-only definers, called by the command line and the admin panel, each with an audit event.
- Above `KH_ENHANCEMENT_MAX_QUEUED` automatic requests are refused with `queue_full`. The refusal ends no job and decides no publication: the native text is published only when its policy allows provisional text, and is held otherwise. The need is not lost: the refused request is kept as a row in state `not_queued`, which is outside the queue and its limit. The lane looks every 15 minutes, and when a place gets free, and moves such rows to `queued`, oldest first, while admission is on. `kh enhancement status` prints their number. Only refused requests come back this way; a policy that is switched on later requests nothing for texts that are already published.
- Admission off refuses new requests with the same consequences and the same later queueing; paused claims nothing; drain lets the running one finish and claims nothing.
- Before a claim the worker asks the enhancement converter, whose `/v2/ready` relays the readiness of the gate; the hub itself is not on the gate's network. Not ready moves nothing to failed and uses no attempt: a circuit breaker waits 1, 2, 4 up to 15 minutes. There is no fallback to any other route.
- When the runtime dies during a document, Docling does not fail: it returns pages without a result. So any page with an inference error while the route is not ready moves the request to `waiting_runtime` and nothing is stored as final. Otherwise it counts as an attempt; after `KH_ENHANCEMENT_MAX_ATTEMPTS` (3) it is `failed` and can be retried by hand.
- Leases, heartbeats and take-over work as in the job worker. Every heartbeat, and the store of the result, re-checks the document's group, zone mark, policy and state; a change that removes the permission kills the child and stores nothing. A partial result (a failed page, an output cut by the token limit, a repetition stop) is stored as `partial` and never promoted automatically.
- The enhanced recognition reads the same verified original bytes, not the native result. Then derive, assess and build run as for native; the outcome is a **candidate**.
- `provisional: hold` and `verification: required` are enforced by the definers and not by the application. The review page shows the reason and only the decisions the person may take.
- **Four different ends.** The status names them apart and never infers one from another:

| Statement | True when |
|---|---|
| `admission: off` | no new request enters the queue; running and waiting ones are untouched |
| `drained: true` | the queue is paused or draining and no row is `running`. A row whose lease ended more than 120 seconds ago goes back to `queued` with `upstream: unconfirmed` and `converter_child: unknown`, also while the queue is paused |
| `converter_child: terminated` | the converter confirmed that the process group of the job is gone |
| `upstream: completed` | the model server answered every request of the run in full |

  Before a run may contact the model its row is set to `unconfirmed`, and only a finished run whose answer counts as many full answers as requests sets `completed`. A cancelled, killed, timed out or crashed run stays `unconfirmed`: the model server may still be computing, and nothing in its interface could prove the opposite. `kh enhancement status` prints the number of such runs and the time of the last one, and the sentence "This says nothing about the memory or the load of the model server." An administrator who looked at the model server can note that with `kh enhancement acknowledge-upstream` (audited); the note is a person's statement and no measurement.
- Withdrawal, purge, a new original or a policy that turned off cancels queued and not queued rows; a finished result of an outdated original is kept as history and cannot be promoted.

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
| `cross_recognition` | differences between native and enhanced results by place: numbers, identifiers, controls, headings, cells, missing text | all |
| `derived_tables` | each cell of the reading appears in the Markdown and in a chunk together with its row label and its recognized headings; the same for the text that is embedded | D1, D2, D6, D7, D10 |
| `derived_headings` | the headings of a chunk are those of its place in the reading, and its embedding text begins with them | D12 |
| `derived_unknown_header` | a table without recognized headings says so in the Markdown, in every chunk and in the embedding text, and its first data row is nowhere presented as headings | D1 |
| `derived_coverage` | every text of the reading is in the Markdown and in at least one chunk; nothing was cut; no embedding text is above the budget. The upstream triplet form leaves out the heading of the first column; this is reported as `first_column_heading_absent` and not repaired | D4 |
| `derived_doubt` | each finding of the other checks lies on at least one chunk, or is stored as a finding of the whole page or document | all |

The first ten checks look at the reading, the five `derived_` checks at the stored Markdown, chunks and embedding texts of one exact derivation. Which of them apply to a format and pipeline, and what each compares with for a picture, an Office file or HTML, is in 3.18. They compare the derived text with the reading it was made from; they never compare it with a guess and never change it. Marking a table as "without recognized headings" adds a notice and moves no value.

**Differences between two readings.** `cross_recognition` asks at each difference what the page itself shows there: a readable text layer that `text_agreement` did not doubt, or the drawn state of a control. Only when that supports the enhanced reading and contradicts the native one is the difference resolved. Every other difference is an unresolved finding of the candidate. Spaces and line breaks are no difference.

A check that cannot run answers `not_run` with a reason. The verdict: any `failed` check gives `failed`; any finding gives `uncertain`; `clear` needs every applicable check to have run without a finding; everything else is `uncertain` with reason `incomplete_checks`. Agreement of two recognitions and a model's confidence can add doubt but never remove it. Where a recovery has no independent reference ("before and after" counts from the same damaged source), the figure is stored as `unavailable`, never as a verified recovery. A model that verifies readings is not built: the brief makes it optional, and no evidence yet shows that one would help. The check list has a place for such a check, which may only answer `agrees`, `disagrees` or `unsure` for a locator, would use the approved local route, and could add doubt but never remove it.

**Limits said openly.** The checks are heuristics. "Clear" means "these checks found nothing", not "correct"; the label carries that wording in every interface.

**Candidate evaluation.** `kh candidates grant --build … --email … --hours N` (administrators, through a migrator definer, audited; at most 168 hours) lets one person evaluate named builds. `kh candidates search --as <email>` and the review page run the normal search statement with an explicit chunk source: `build_search_query(filters, builds=[...])` replaces `kh.chunks` by the chunks of all other documents plus the staged rows of exactly the named builds. It runs in the person's own `caller_tx` with their present groups and the zone of the process, so access rules apply as always. A move, a withdrawal and a purge delete all builds with their staged rows and grants in the same transaction. The MCP tools and the normal search never pass `builds`, and a test asserts that their SQL names only `kh.chunks`.

**Promotion.** An enhanced rendition never activates through `kh.rendition_ready`. Three separate definers act: `kh.promote_candidate` and `kh.rollback_rendition` for `kh_review` only (the caller must be an approver of the document's policy in a zone that serves the group, and names the revision digest, rendition, build and assessment they saw), and `kh.promote_candidate_auto` for `kh_indexer`, which takes only the rendition and reads mode and requirements from `kh.policies`. `kh.publish_revision` and `kh.rendition_ready` refuse a rendition of origin `enhanced` unless it is the document's active one and has the revision's original (a change of title after a promotion must not undo it). `kh.revision_view` returns the active rendition for the same original, else the newest native one, and the candidate separately, so a finished enhancement never replaces what an approver is looking at. A rollback target must be of the published original, have the figures of the text check and never have been rejected. For a pending revision the automatic definer applies the same publication rules as `kh.rendition_ready` (publish rule, live submitter key, source, scope, content type, operation, authority ceiling) through one shared internal function, `kh.publication_rule`; when they ask for a person the candidate waits. It never repeats what a person rejected or rolled back for the same original and recognition fingerprint, and it reads the single checks, not only the stored outcome. Each promotion re-checks the current policy, group and zone classification, that the original is still the published or the newest pending one, and that the build and the assessment name the `derivation_id` of the rendition. Every promotion also needs the figures of the text check (`quality.metrics.text_integrity`) and a rendition of the same original; an `enhanced` rendition also needs its recognition, and only `kh.promote_candidate` takes a native one without a recognition row. `kh.promote_candidate` takes a `degraded` rendition only with the explicit accept decision, which records the approver as today; a `failed`, `queued` or `running` one is never promoted. Reject keeps the evidence. Every action writes `kh.promotions` and the audit log.

**Fixed conditions of an automatic promotion.** One internal function, `kh.auto_eligibility(rendition)`, returns the list of unmet conditions; the automatic definer promotes only on an empty list. No policy, setting or profile can remove one:

| Code | Condition |
|---|---|
| `recognition_incomplete` | the attempt is `succeeded` and every page succeeded, none cut or repeated |
| `not_passed` | the rendition is `passed` and has the figures of the text check |
| `evidence_missing` | there is an assessment for exactly this `derivation_id`, and every check that `kh.required_checks` names for the content type and pipeline ran, the derived ones included |
| `evidence_stale` | the assessment is of the newest quality version, its hashes are those of the rendition and of the build, and its `compared_result_id` is the `result_id` of the newest `succeeded` native attempt of the same document and original |
| `finding_open` | no check has a finding; the function reads the single checks and not only the stored outcome |
| `difference_unresolved` | every difference to the native reading is resolved as above; without a `succeeded` native reading of the same document and original this condition is not met |
| `verification_required` | the policy does not require verification |
| `person_decided` | no person rejected or rolled back a result of the same original and recognition fingerprint in this document, or accepted its native text instead (`accept_native`, `override`) |
| `outdated` | the original is still the published or the newest pending one |

**Further conditions of a policy** (`auto_requires`) can only be added: `source_text_layer` (every page has a readable text layer, so digits were compared with something other than OCR), `no_form_controls` (the document has no form fields or check boxes) and `recognitions_agree` (no difference to the native reading at all, resolved ones included). An empty list is allowed. The first two read the source facts of 3.17 and are met only by a `confirmed` fact of the current version for exactly this document, result and original.

Meeting all conditions means "nothing speaks against it", not "it is correct". The history names the rule and the evidence, the text keeps the word `clear` and is never called verified.

**What satisfies `verification: required`.** Only a row in `kh.verifications` of the same document: an approver of the document's policy states, for one `derivation_id` of this document, "I compared this text with the original", after the page showed them the original beside the text and every finding. Open findings must be accepted one by one. A passed conversion, a clear assessment, two readings that agree, a model's confidence, an ordinary approval, or a verification of another derivation or of another document, also with the same original, do not satisfy it. A new derivation or a new original needs a new verification; a new index, a new title, a move and a new assessment without a new finding do not. A new assessment **with** a new finding does not withdraw a published text, but the answers show the finding.

### 3.10 Confidential processing boundary

```text
hub --(convert)---------> kh-convert ----------(vlm)-----> kh-vlm-gate      (pictures, unchanged)
hub --(convert-enhance)-> kh-convert-enhance --(docvlm)--> kh-docvlm-gate --(docvlm-out)--> one approved endpoint
```

- `kh-convert-enhance` is the converter image as a second instance with its own token. It shares no network with the native converter, so a hostile file in one cannot use the other or the other's gate. Neither has internet, database or blob access.
- The gate (`knowledge_hub/docvlm_gate/`, standard library only) accepts one request shape, the one Docling's API engine sends: `model`, `messages` with one PNG data URL and one prompt whose hash is on the gate's list, `temperature`, `max_tokens`, `stop`, `skip_special_tokens`, `include_stop_str_in_output`; another key is refused. It passes the last two on unchanged, because the DocLang parser needs the closing tag and the special tokens. It answers 503 only before the endpoint was contacted; later failures get 424, which Docling does not repeat (it repeats 429 and 5xx five times). The converter sets the request timeout itself, because rebuilding Docling's options from a full dump loses the 180 seconds of the preset. It rebuilds the request; it never forwards a caller's body, header or address. It pins the resolved address (private ranges only), follows no redirect, uses no proxy, requires a key file, checks the model name of the answer, limits size, time and concurrency, replaces every upstream error text by a category, and logs status, category and time only.
- **Local-only groups.** `picture_description` stays refused for them. Full-document enhancement of a local-only group needs all of: `deployment.yaml` `converter.enhancement.confidential: true`; the endpoint listed by exact address in `confidential_endpoints`; with a router also `upstream` with a passed check; TLS with a pinned certificate authority, or `same_host: true` recorded by the administrator for an endpoint on the same machine; a key; a valid conformance probe; the group named in `converter.enhancement.groups`; the policy asking for it. The hub decides per document from `kh.yaml` **or** the database mark, the stricter wins. All these conditions reach the hub in one read-only file, `KH_ENHANCEMENT_ROUTE_FILE`, rendered from `deployment.yaml`; a missing file or key means refused. If one condition is missing the job is refused with a code, and no byte is sent.
- **Two machines.** The usual arrangement is a hub on one machine and the model server on another in the same private network. A model server that answers in plain text over the network is good enough for an experiment and never for this product: the gate refuses `http` to another machine for every group with `plaintext_route`, tunnels included, because the hub cannot see a tunnel. `same_host` is not taken on trust: with `http` the only accepted host names are `host.docker.internal`, which `khctl` renders as the host gateway of Docker, and `127.0.0.1` or `::1`. Every other name or address with `http` is refused, whatever `same_host` says. Supported are:

| Route | First hop | Second hop | Who proves it |
|---|---|---|---|
| direct | gate to a TLS proxy on the model machine: certificate of a private authority that the gate pins, and a key | proxy to the model server on the loopback address of the same machine | the gate, on every connection |
| router (Bifrost) on the hub's machine | gate to the router on the same machine (`same_host`) or over TLS, with a key limited to one provider and model | router to the same TLS proxy, with the authority set as `ca_cert_pem` in the provider's network settings; `insecure_skip_verify` stays off | first hop the gate; second hop the check below and the administrator's statement |

  `deploy/model-host/Caddyfile` is the tested example of the proxy: it listens with TLS, refuses a request without the key, forwards to the loopback address only, writes no body to its log. The model server itself must listen on the loopback address only. `converter.enhancement.upstream` names the address and authority of the second hop when a router is used. `khctl enhancement check` then runs `docvlm_gate.check_upstream` from the gate's network: the certificate must verify against that authority, a request without a key must be refused, and plain text at the same address must not be served. The result is part of the probe and of its hash. That the router really uses this address stays the administrator's statement.
- **What the hub cannot prove.** The gate sees one endpoint. If that endpoint is a router such as Bifrost, the hub cannot see where the router sends the request. A model name in an answer is a statement of that server, not a proof. Confidential use of a router therefore needs a recorded administrator attestation (`router_local_only: true`), which is trust and is named so. With `router: bifrost` the gate also sends the header that makes Bifrost pass unknown parameters on, sends an empty fallback list, and refuses an answer whose routing information is absent, names a fallback or names another provider than `KHD_ROUTER_PROVIDER`. According to Bifrost's documentation (read 2026-12-31, main branch) a virtual key can be limited to one provider and model and content logging can be switched off; the guide lists both as steps to verify, together with the logging of the model server.
- **Conformance probe.** `khctl enhancement check` sends a synthetic page and verifies the model name, the intact DocLang special tokens and closing tag, and that nothing was cut. Only its result, never page content, is stored. The gate computes the configuration hash and returns it with its readiness; the converter relays it. The pass is stored in `kh.enhancement_control` by the migrator definer `kh.enhancement_probe_put`. On each check of a route the hub compares the stored hash with the one `/v2/ready` reports now. The hash covers address, resolved address, SHA-256 of the key, model, router and gate settings; the pass expires after 30 days, and any change makes it invalid. The stored result also holds a hash of the endpoint, model and router in the hub's own route file, so a changed file with a gate that still runs on the old one is refused too.
- `kh serve`, `local_hub` and the zone rules stay as they are: the workers run where they run today, and readers of a local-only group still need the local instance.

### 3.11 Retrieval

Search hits, `get_doc` and the reader get `assessment` (`not_assessed`, `clear`, `uncertain`, `failed`; `null` for items that are not converted), `assessment_reasons` (at most five codes), `recognition` (`native`, `enhanced`, `legacy`) and `provisional`. Findings stay only in `kh.assessments`. Search and reads take the newest assessment of the chunk's rendition and report the findings whose page and box touch the chunk, so a new version of the checks reaches every hit without a new index. Doubt survives snippet cutting and section reads. A hit in a table without recognized headings has the reason `header_unknown`, also when the notice in the text was cut away; a finding of a derived check reaches the chunks it names. An answer reports only findings of the `derivation_id` it shows. `table_uncertain` keeps its meaning. `form_uncertain` is new. Citations and pages do not change.

### 3.12 Retention, backup, migration

- Native documents live under `derived/<document>/recognitions/<attempt id>/`, derived files under `derived/<document>/renditions/<rendition id>/` with a hash in the name, old ones where they are; the present prefix deletion covers all. The object queue treats a key named by any recognition or rendition as in use. Purge, retention purge, move and document history learn the new tables; a purge deletes each new row explicitly (the document row stays, so no cascade helps), is refused while an enhancement holds a lease, and a worker that wrote a file after a purge finds the document gone under its lock and queues the file for deletion. The promotion history of a purged document keeps no content hash.
- Kept: the active and the newest retired result, every accepted, promoted or cited one, and open candidates. `kh daily` removes other builds after `KH_PROCESSING_KEEP_DAYS` (30); recognitions go only with their last rendition; `partial`, `failed` and `abandoned` attempts without a rendition go after the same time.
- **The daily job works first.** Today `kh daily` stops at its first statement with a database error when any document has no review date (reproduced on 2026-12-31: `stale` is set to NULL), and every deletion after it is skipped. p0 corrects this one statement, and p37 proves the whole daily command on such a database.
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
| `profiles/presets.py`, `profiles/reference.py`, `profiles/resolve.py` | `PRESETS`; `REFERENCES` with the source of each value; `resolve(name, profiles, content_type, policy, inventory) -> Resolved`, `fingerprint_input(...)` |
| `stages.py` | the route table; each stage is loaded as `kh_convert.<module>:run` in the child; a missing module answers 501 `stage_unavailable` |
| `recognize.py`, `derive.py`, `evidence/__init__.py` | `run(manifest, parts, settings) -> tuple[dict, list[Part]]` |
| `evidence/tables.py`, `controls.py`, `text.py`, `headings.py`, `compare.py`, `derived.py`, `source.py` | one function per check of 3.9: `check(source, document) -> Measurement(check, version, status, items)`; an item is `{reason, page, box, numbers}`, never text |
| `evidence/raster.py`, `evidence/markup.py`, `evidence/markup_checks.py`, `evidence/facts.py` | `RasterSource`, `MarkupSource` (3.18); the base checks for markup; `facts(source, document, measurements) -> list[Fact]` (3.17); a check module names the source kinds it reads in `KINDS` |

**Hub** (`src/knowledge_hub/`)

| Module | Content |
|---|---|
| `processing/frames.py` | the same source as the converter's `frames.py`; a test compares the two files. `kh_convert/normalize.py` is likewise a copy of `processing/normalize.py` |
| `processing/contract_v2.py`, `processing/stage_client.py` | strict answer models `InfoV2`, `ResolvedV2`, `RecognitionV2`, `DerivedV2`, `EvidenceV2`; `StageClient.info/ready/catalog/resolve/recognize/derive/evidence/renew_lease/cancel` (p32 adds `probe`) |
| `processing/profiles.py` | `ProfilesConfig` (the `processing:` block; `ProcessingConfig` exists already and means the converter settings), `PRESET_NAMES`, `EnhancementPolicy`, `profile_for(content_type, policy) -> str` |
| `processing/fingerprints.py` | `canonical(value) -> bytes`, `recognition(...)`, `derived(...)`, `index(...)`, `assessment(...)`; `result_id(...)`, `derivation_id(...)`, `rendition_hash(...)` |
| `processing/stages.py` | `ensure_recognition`, `ensure_rendition`, `ensure_assessment`, `ensure_build`, each `(deps, ctx) -> row`, idempotent; each takes the identity of the result before it |
| `processing/assessment.py` | `QUALITY_VERSION = 1` (2 from p22h), `APPLICABLE`, `NOT_APPLICABLE`, `FACT_VERSIONS`, `assess(evidence, applicable) -> Assessment(outcome, checks)` |
| `processing/builds.py` | `build(deps, rendition_id, audience) -> build_id`, `rebuild_from_artifact`, job kind `build_index` |
| `processing/backfill.py` | `plan`, `apply(batch)`, `revert` |
| `enhancement/{queue,worker,route,auto}.py` | `request`, `claim`, `heartbeat`, `finish`, `wait_for_runtime`; the lane; `route_allowed(document, settings) -> Decision(code)`; `auto.try_promote(rendition_id)` |
| `candidates/service.py` | `list_candidates`, `search_as`, `compare` |
| `docvlm_gate/{settings,server,upstream,check_upstream}.py` | started as `python -m knowledge_hub.docvlm_gate`; `POST /v1/chat/completions`, `GET /v1/ready`, `GET /healthz` |
| `admin/processing_cmd.py`, `admin/enhancement_cmd.py`, `admin/candidates_cmd.py` | `kh processing`, `kh enhancement`, `kh candidates` |

**Migrations**, one per phase and never two at the same time: `0032_processing_stages.sql` (recognitions, renditions, assessments, required checks, policy columns), `0033_stage_builds.sql` (builds, staged chunks, index identity, queue, promotions, verifications, grants, profile state, job kinds), `0034_activation_functions.sql` (`kh.activate_build`, `kh.publication_rule`, `kh.refresh_active_build`), `0035_build_activation.sql` (`kh.rendition_ready`, `kh.publish_revision`, `kh.revision_view`, `kh.published_revision`), `0036_stage_lifecycle.sql` (move, withdraw, purge, deletion queue), `0037_enhancement_queue.sql`, `0038_promotion_eligibility.sql` (`kh.auto_eligibility`, `kh.verify_rendition`), `0039_candidate_promotion.sql`, `0040_publication_policy.sql` (hold, required, override), `0041_candidate_grants.sql` (grants, `kh.staged_visible`), `0042_source_facts.sql` (`kh.source_facts`, `kh.fact_versions`, `kh.auto_eligibility`), `0043_format_assessment.sql` (quality version 2 of `kh.required_checks`).

**Settings**: `KHC_SECURITY_FILE`, `KH_ENHANCEMENT_ROUTE_FILE`, `KH_ENHANCEMENT_MAX_QUEUED` (10000), `KH_CONVERTER_ENHANCE_URL`, `KH_CONVERTER_ENHANCE_TOKEN_FILE`, `KH_ENHANCEMENT_MAX_ATTEMPTS` (3), `KH_PROCESSING_KEEP_BUILDS` (1), `KH_PROCESSING_KEEP_DAYS` (30); the gate reads `KHD_ENDPOINT`, `KHD_API_KEY_FILE`, `KHD_TOKEN_FILE`, `KHD_MODEL`, `KHD_CA_FILE`, `KHD_SAME_HOST`, `KHD_ROUTER` (`none` or `bifrost`), `KHD_ROUTER_PROVIDER` (required with `bifrost`), `KHD_PROMPT_HASHES_FILE`, `KHD_TIMEOUT_SECONDS`, `KHD_MAX_IMAGE_BYTES`, `KHD_CONCURRENCY`.

### 3.15 Boundary to the management of the model runtime

Starting, stopping and scheduling the model server is not part of Knowledge Hub (KH18). The contract is: the gate's readiness says whether the runtime answers; `kh enhancement status --json` prints `waiting`, `running`, `oldest_wait_seconds`, `paused`, `admission`, `drained`, `converter_child` and the runs with an unconfirmed upstream request; `kh enhancement pause|drain|resume` are safe to call from outside. `drained` means that Knowledge Hub sends nothing more. It is no statement that the model server finished, freed its memory or may be stopped; a runtime manager must ask the model server itself.

**What the runtime side must bring before production.** 3.10 needs the model server on the loopback address of its machine, behind the protected proxy. A server or adapter that was set up for an experiment may listen on the network address instead. Changing that belongs to the runtime management (KH18): the bind address, its health checks, its runtime manifest and the proxy change together. It is a prerequisite of the hardware acceptance ma2 and of production, and of no phase of this plan: the phases use a synthetic model server, and neither the run nor ma1 waits for KH18.

### 3.16 Specification and architecture model

The specification change is `openspec/changes/staged-document-processing` (two new capabilities, seven changed ones; amendment 1 adds the requirements "Assessment compares with the source of each format" to document-indexing and "Further conditions read measured source facts" to document-enhancement). The architecture change is `sysml/changes/staged-document-processing` (amendment 1 changes the descriptions of `Converter`, `DocumentProcessing` and `CandidateReview`):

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

### 3.17 Source facts of the further conditions (amendment 1)

The owner decided on 2027-01-01 that `source_text_layer` and `no_form_controls` of `auto_requires` must work as 3.9 specifies. p28a merged them as always unmet, because no stored row said either thing. They become **source facts**: versioned statements about the original, measured from the original by the converter, bound to the exact recognition result and original, stored by the hub, and read by `kh.auto_eligibility`. They are not checks: they add nothing to the verdict of an assessment and are never shown as a finding.

**States.** Each fact has one of four states, for the document and, for paged formats, for each page:

| State | Meaning |
|---|---|
| `confirmed` | the original itself shows that the condition holds, by the evidence named below |
| `disproven` | the original itself shows that the condition does not hold |
| `unknown` | the evidence is missing, incomplete or doubtful; the reason says which |
| `not_applicable` | the format has no such property (a Word file has no pages with a text layer) |

Only `confirmed` meets a condition. `disproven`, `unknown`, `not_applicable`, a missing row and a row of an older version are unmet, and the code stays the name of the condition (`source_text_layer`, `no_form_controls`). `not_applicable` occurs only for formats that have no enhanced reading, so no automatic promotion is lost by it.

**`source_text_layer`** (version 1): every page has a readable text layer, so digits were compared with something other than OCR.

| Format | confirmed | disproven | unknown |
|---|---|---|---|
| PDF, per page | the page has words in its text layer (docling-parse, as `source.py` reads them), none with a replacement, control or private-use character (`text.UNREADABLE`), at least one of its lines was read by the independent OCR of `text_agreement` and no line of it was doubted | no word (`no_text_layer`), or an unreadable character (`unreadable_characters`) | OCR not available (`ocr_unavailable`), no line of the page read within the bound (`page_not_compared`), a line doubted by the OCR (`text_layer_doubted`), a page cut at `MAX_WORDS` (`page_truncated`) |
| PDF, document | every page of the original `confirmed`, and the page count of the original equals the pages of the reading | any page `disproven` (reason of the first such page) | otherwise (reason of the first page that is `unknown`) |
| Picture (PNG, JPEG, TIFF) | never | always: `raster_source` | never |
| DOCX, PPTX, XLSX, HTML | never | never | `source_unreadable` when the markup cannot be read; otherwise `not_applicable` with `no_pages` |

The text of the reading is never evidence for a text layer: a scanned page with a recognized text is `disproven` (`no_text_layer`). To compare every page, the fact reads one line of each page that `text_agreement` left unread by OCR (at most `MAX_FACT_AREAS = 200` more areas per document, the longest line of the page first); a page beyond that bound is `unknown` with `page_not_compared`. `text_agreement` itself is not changed.

**`no_form_controls`** (version 1): the document has no form fields or check boxes.

| Format | confirmed | disproven | unknown |
|---|---|---|---|
| PDF | no form field and no widget annotation (pypdfium2, the same reading as `control_state`), no check box glyph in the text layer (U+2610 to U+2612, U+25A1, U+2713 to U+2718, and the check box glyphs of `symbol_fonts.py`), no drawn square of control size (the squares that `control_state` finds), no check box or form item in the reading, and every page has a text layer | any of them found (`form_field`, `widget`, `box_glyph`, `drawn_box`, `recognized_control`, the first found) | a page without a text layer (`page_without_text_layer`: a scan can show a printed box that no vector reveals), a page cut at a bound (`page_truncated`), a form that cannot be read (`form_unreadable`) |
| Picture | never | a drawn box of control size found in the image (`drawn_box`) or a control in the reading (`recognized_control`) | otherwise `raster_source`: a picture cannot prove that no control is drawn |
| DOCX, PPTX, XLSX, HTML | no control element in the markup (DOCX `w14:checkbox`, `w:sdt` with a check box, `w:ffData`, fields `FORMCHECKBOX`, `FORMTEXT` and `FORMDROPDOWN`; PPTX `p:control`; XLSX parts `xl/ctrlProps/*` and `<control>` elements; HTML `input`, `select`, `textarea`, hidden inputs included), no check box glyph in the text, no embedded picture, no control in the reading | any control element, glyph or recognized control (`form_field`, `box_glyph`, `recognized_control`) | an embedded picture (`pictures_present`: it may show a form), markup that cannot be read (`source_unreadable`) |

The absence of controls in the reading is never evidence on its own: a reading without controls on a scanned page gives `unknown`, a drawn box or a field that the reader missed gives `disproven`.

**On the wire.** The evidence answer of 3.5 gains `facts`: a list of `{fact, version, state, reason, pages, numbers}` (`pages`: at most 2000 entries of `{page, state, reason}`; `numbers`: at most 20 counts such as fields, widgets, glyphs, boxes, pictures, pages compared and pages in all). Codes only, never a word. The facts speak about the part `original` and the reading `native0`, the rendition's own recognition. The manifest gains `content_type` (the content type the hub stored for the original) and `reading` (`{"pipeline": "standard" | "vlm" | "simple", "ocr_engine": <ocr_options.kind of the recognition's effective configuration, or null>}`); a converter that gets no `content_type` detects the format from the bytes, as before.

**Storage.** `kh.source_facts` (migration 0042): `id`, `document_id`, `recognition_id`, `result_id`, `sha256` (the original), `fact`, `version`, `state`, `reason`, `pages` jsonb, `numbers` jsonb, `created_at`; unique `(document_id, result_id, sha256, fact, version)`; insert only. A trigger refuses a row whose recognition is not of the same document, whose `result_id` and `sha256` are not those of the recognition, whose recognition is not `succeeded` or `partial`, whose fact is unknown or whose version is not the current one in `kh.fact_versions` (`fact`, `version`; written by migrations only). Rights as `kh.assessments`: `kh_indexer` select and insert, `kh_app` select for the result of the active rendition of a readable document, `kh_review` through definers, nothing for `kh_bi` and `PUBLIC`. The row is deleted with its recognition or its document.

**Collection.** `ensure_assessment` stores the facts of the answer in the transaction of its assessment row, only those of the current versions (`assessment.FACT_VERSIONS`, equal to `kh.fact_versions`, compared by a test); other names and versions are logged by name and dropped. An assessment row that exists is returned without a converter call only when both facts of the current versions exist for its document, result and original; otherwise evidence runs again and only the facts are added. Evidence that is not available stores no fact.

**Eligibility.** `kh.auto_eligibility` (new version in 0042, copied from its newest definition) meets `source_text_layer` and `no_form_controls` only when a row of `kh.source_facts` exists with the rendition's document, the `result_id` of its recognition, its original, the fact, the version of `kh.fact_versions`, and the state `confirmed`. Nothing else in the function changes. So a new attempt, a new original, another document with the same original, a new fact version, a fact that was never measured and every result that existed before 0042 stay unmet until evidence is collected again (`kh processing reassess`).

### 3.18 Format-aware assessment (amendment 1)

The owner decided on 2027-01-01 that pictures, Office documents and HTML must be able to reach a clear assessment. Today the evidence stage answers `source_not_pdf` for every check of a non-PDF original except the derived ones, while `kh.required_checks` requires some of them, so such a text can never be clear (deviation of p22). The checks keep their names and meaning; what changes is the **source** they compare the reading with, and the check set of the new **quality version 2**.

**Sources.** `evidence/__init__.py` chooses a source by `content_type` (else by the bytes) and checks the bytes against it (`source_mismatch` otherwise):

| Kind | Content types | What it reads | Module |
|---|---|---|---|
| `pdf` | `application/pdf` | words of the text layer with boxes, ruled lines, filled areas, form fields (as today) | `evidence/source.py` |
| `raster` | `image/png`, `image/jpeg`, `image/tiff` | page sizes from the reading, words with boxes from one independent Tesseract TSV reading per page, ruled lines from long straight dark runs, drawn boxes of control size with the share of ink inside | `evidence/raster.py` |
| `markup` | the DOCX, PPTX and XLSX types of `kh.required_checks`, `text/html` | tables with cells, grid positions, spans and header marks; headings with levels; text units (paragraphs, list items, cells, text boxes, slide texts, sheet cells, HTML blocks); controls; the number of embedded pictures | `evidence/markup.py` |

The readers use only what the image already has: Pillow and Tesseract for pictures; python-docx, python-pptx, openpyxl, beautifulsoup4 with `html.parser` and defusedxml for markup (pinned in `convert/requirements.txt` as dependencies of Docling; no new dependency). They read the original independently of Docling's backends, so a fault of a backend cannot hide itself, and they never change a value. Limits: at most 2000 zip parts, 64 MiB per part and 256 MiB in all after decompression, 200000 cells, 64 MiB of HTML, 50 picture pages, `Image.MAX_IMAGE_PIXELS` of 100 million pixels; beyond a limit every base check is `not_run` with `source_too_large`. A `SourcePage` gains `origin` (`text_layer` or `ocr`) and `has_words`; a check that needs word geometry asks `has_words`, a check about the text layer asks `has_text_layer`, so a PDF page behaves exactly as before.

**Applicability per format and pipeline (quality version 2).** A = applies; N = not applicable, with the reason stored in `kh.required_checks.not_applicable`:

| Check | PDF standard | PDF vlm | Picture standard | Picture vlm | DOCX, PPTX, XLSX, HTML (simple) |
|---|---|---|---|---|---|
| `table_text_coverage` | A (text layer) | A | A (OCR words in table areas) | A | A (source cell at each grid position; a value found at another position is `cell_moved`) |
| `table_header` | A | A | A | A | A (header marks of the source: DOCX `w:tblHeader`, HTML `th` rows and `thead`, PPTX first row flag, XLSX header rows of a defined table; a table whose source marks no header gives no item) |
| `table_groups` | A | A | A (ruled lines of the image) | A | A (spans and merged ranges; full-width label rows) |
| `table_boundary` | A | A | A | A | A (number and order of source tables; joined and split tables) |
| `table_alignment` | A | A | A (OCR lines, ruled lines of the image) | A | N `grid_from_source`: a markup cell has a grid position and no box; a shifted value is found by `table_text_coverage` |
| `control_state` | A | A | A (drawn boxes and their ink) | A | A (controls of the markup and their state) |
| `label_value` | A | A | A | A | A (label cell of the source row; key-value items) |
| `text_agreement` | A | A | A: needs an OCR independent of the reading, else `not_run` with `ocr_not_independent` | A (Tesseract against the model's reading) | A (digits and words of each source text unit against the reading) |
| `heading_scope` | A | A | A | A | A (heading marks of the source: DOCX outline levels and heading styles, HTML `h1` to `h6`, PPTX title placeholders, XLSX sheet names) |
| `cross_recognition` | N `no_second_reading` | A | N `no_second_reading` | A | N `no_second_reading` |
| the five `derived_` checks | A | A | A | A | A |

The PDF rows are the rows of quality version 1, unchanged, and the PDF measurements are byte for byte those of today (a golden test over the layout and form corpus, written before the first change, guards it). The check versions stay 1: a check did not run on these formats before, so an earlier measurement cannot be mistaken for a new one; the new check set is what the new quality version names.

**Not applicable and not run are different answers.** A check is not applicable only by the table above, fixed per quality version, content type and pipeline in a migration, with a reason that names a property the format does not have. Nothing that happens at run time makes a check not applicable. An applicable check that gives no answer is **not run** with its reason (`no_text_layer`, `no_ocr_words`, `ocr_unavailable`, `ocr_not_independent`, `reading_unknown`, `source_too_large`, `source_mismatch`, `not_installed`, `check_error`, `missing`, `unknown_version`) and the outcome is `uncertain` with `incomplete_checks`. A converter status `not_applicable` for an applicable check is stored as not run with its reason, as today, and never turns the check into a not applicable one. The assessment stores only the applicable checks in `applicable`; `kh processing effective` prints both lists for a profile, with the reasons. A check that does not apply but found something is kept, as today.

**What stays with the limits.** A picture under a standard profile whose OCR engine is Tesseract (both built-in presets) has no independent reference for its characters: `text_agreement` is `not_run` (`ocr_not_independent`) and the assessment stays `uncertain`. The same picture can be clear through the enhancement (the model reads, Tesseract is the witness) or a profile with another OCR engine. A PDF page without a text layer stays as today. Markup checks read the main story: page headers and footers, comments, notes, hidden sheets and text inside embedded pictures are not compared; a finding on a format without pages has no page and no box and is shown on every passage of the document. The checks find doubt and repair nothing; no rule of a document or a layout is added, and "clear" still means only that the applicable checks ran and found nothing.

**Existing rows.** Migration 0043 adds the rows of quality version 2 and the column `not_applicable` (default `{}` for version 1) and changes no assessment. Because `evidence_stale` asks for the newest quality version, every assessment of version 1 is stale for an automatic promotion from then on; an approver still sees it, reads still show it until a version 2 row exists, and `kh processing reassess` adds that row without recognition or derivation. Candidates therefore wait for an approver until they are assessed again. Nothing is reassessed by the migration (principle 5).

**Derive version.** The derived fingerprint gains `derive_version` (`resolve.DERIVE_VERSION = 1`, p22g). The phases of this amendment change no derived output, but fix-kv-items changed the Markdown and chunks without a new fingerprint, and adding the key after a release would change every derived fingerprint at once. From p22g on, every change of what `derive.py` writes raises `DERIVE_VERSION` in the same commit; before a release that is a rule, after a release it is required, because the unique key of a rendition is made of the derived fingerprint.

## 4. Order, checks and correction

| Wave | Phases |
|---|---|
| 1 | p0, p1, p2, p3, p5, p15, p26 |
| 2 | p1b, p15b, p16, p17 |
| 3 | p4, p6, p18 |
| 4 | p7, p18b |
| 5 | p7b, p19 |
| 6 | p8, p19b |
| 7 | p8b, p20 |
| 8 | p9, p21, p25 |
| 9 | p10, p11, p12, p31 |
| 10 | p13 |
| 11 | p13b |
| 12 | p14 |
| 13 | p14b |
| 14 | p22 |
| 15 | p23, p28a, p22b, p22c, p22g |
| 16 | p24, p28, p22d, p22e |
| 17 | p27, p28b, p28d |
| 18 | p28c, p22f |
| 19 | p28e, p29 |
| 20 | p22h, p27b |
| 21 | p30, p32 |
| 22 | p32b, p35, p37 |
| 23 | p35b |
| 24 | p33, p36 |
| 25 | p33b |
| 26 | p34 |
| 27 | p38 |
| 28 | p39 |
| 29 | p40 |

- The phases of amendment 1 (p22b to p22h, p28d, p28e) start after the merged p22 and p28a; p28 keeps migration 0039, p28b and p28c keep 0040 and 0041, and p28e and p22h take 0042 and 0043. Waves 15 to 17 list merged phases beside the new ones by their dependencies only.
- At most three phases run at once. Two phases that can run together share no file. All migrations are in one chain, because two phases that replace the same database function would silently drop each other's change.
- **Checkpoints.** Each phase is one merge into the feature branch, after its verify commands and `pytest -q`. A stopped run continues with the first phase that is not merged. Every checkout runs `.venv/bin/python -m pip install -e ".[dev]"` after the merge of p1, because the tests of the converter's profiles then need Docling's option models. Until p31 nothing new is reachable in a deployment; until a profile is chosen nothing changes in behaviour, except the prepared index of p19.
- **Real image checkpoints.** The unit tests of the converter use fakes, so four phases build and run the real image early: p1b after the dependency upgrade, p14b after the stages, p22f after the format-aware evidence and the source facts, p32b after the enhancement services. Each pushes its own branch; the workflow `converter-checkpoint.yml` that p1 adds runs for branches whose phase name ends in `-checkpoint`, revisions (`-rev<n>`) included, so it works before any pull request and before the file is on the main branch. The worker waits for the run of its commit, corrects faults within the limits below and records the run in `convert/checkpoints.json`. Where no run starts it uses a local Docker daemon. Later phases depend on each checkpoint, so a missing package or model stops the run at wave 2 and not at the end. No checkpoint waits for a person, and the final jobs of `ci.yml` stay.
- **Correction.** A phase that fails its checks or its review goes back to its worker at most twice; then it stops as `blocked` and the phases that do not depend on it go on. A deviation from this plan is written to `docs/plans/163/deviations.md` with its reason. A deviation that touches 3.3 (rights), 3.4 (identities), 3.6 (closed classes), 3.8 (strict rules), 3.9 (promotion) or 3.10 is not taken by a worker; it stops the phase.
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
| 5 independent second reading, separate identities | 3.3, 3.4, 3.7 | p15, p16, p18, p21, p27b |
| 6 technical outcome apart from the assessment | 3.9 | p12, p13, p13b, p22 |
| 7 isolated evaluation | 3.3, 3.9 | p15, p28c, p30, p35, p35b |
| 8 promotion, atomic publication, rollback | 3.7, 3.9 | p19, p28a, p28, p28b |
| 9 durable queue, no fallback | 3.8 | p25, p27b |
| 10 confidential full pages | 3.10 | p26, p27, p27b, p31, p32, p32b, p38 |
| 11 commands, panel, migration, boundary to KH18 | 3.12, 3.15 | p23, p24, p33 to p37, p39 |
| Acceptance: dependency and configuration | 3.6, 3.13 | p1, p1b, p6 to p8b, p14, p14b |
| Acceptance: recognition and positive controls | 3.9 | p2 to p4, p10 to p14 |
| Acceptance: negative controls | table above | p4, p12, p13, p13b, p22, p38 |
| Acceptance: lifecycle | 3.4, 3.7, 3.8, 3.12 | p0, p19 to p21, p25, p27b, p28, p37, p38 |
| Acceptance: governance and security | 3.3, 3.10 | p7, p9, p15, p15b, p20, p26, p27, p27b, p28a to p28c, p30, p35, p35b, p38 |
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

### Owner review of 2026-12-31

The architecture and the scope were approved. Eight findings had to be corrected before the run. All eight are accepted and worked in; none is deferred.

| Finding | Disposition | Where in the design | Phases | Acceptance tests |
|---|---|---|---|---|
| F01 identity of results | Configuration fingerprint, attempt, `result_id` and `derivation_id` are separate; objects lie under attempt or rendition and are never replaced; renditions, assessments and builds bind to the exact result | A12, 3.3, 3.4, 3.7, 3.12 | p15, p16, p18, p20, p21, p24, p37 | `test_result_identity.py` (changed original, partial then complete, two different results, equal results, crash at three points, late worker), `test_fingerprints.py`, shared objects in `test_document_purge.py`, `test_upgrade_0131.py` and `test_daily_lifecycle.py` |
| F02 promotion eligibility | Nine fixed conditions in one database function that no policy can remove; `auto_requires` only adds; verification is a person's record for one exact text | A13, A14, 3.8, 3.9 | p13, p15, p17, p28a, p28, p28b | `test_promotion_eligibility.py` (one case per condition, every combination of `auto_requires`, what does not count as verification), `test_candidate_promotion.py` |
| F03 derived content | Five checks on Markdown, chunks and embedding text; a notice for tables without headings that survives splitting and snippets; the build proves that it embedded the checked text | 3.4, 3.7, 3.9, 3.11 | p11, p13b, p18, p22, p29, p38 | `test_evidence_derived.py` (eight faults in derived files only), `test_index_builds.py` (`index_mismatch`), `test_search_assessment.py`, `test_e2e_failure_classes.py` |
| F04 transport and drain | Two supported routes to a second machine, direct and through Bifrost, both with TLS and a key on every hop between machines; plain text refused for every group; four separate statements about the end of work, an unanswered request stays unconfirmed | 3.8, 3.10, 3.15 | p9, p10, p25, p26, p27, p27b, p31, p32, p32b, p34, p39 | `ci_enhancement_route.sh` with the shipped Caddyfile, `test_docvlm_gate.py`, `test_enhancement_route.py`, `test_enhancement_queue.py`, `test_enhancement_worker.py`; real machines: ma2 |
| F05 policy defaults and isolation | Table of defaults; provisional text needs a written `allow` and stays marked until a promotion or an audited decision; no state of the queue opens a rule; an override needs a group that the policy names, a reason and an audit entry; a held native replacement is hidden like an enhanced candidate | 3.3, 3.8, 3.9 | p15, p17, p28b, p28c, p29, p35, p35b, p36 | `test_policy_holds.py`, `test_stage_tables.py`, `test_rest_confidentiality.py` (search, read, history, download, citation, count, for both kinds) |
| F06 early real images | Three automatic checkpoints with the real image, before any pull request | section 4 | p1, p1b, p14b, p32b | `convert/checkpoints.json` with the runs, `test_convert_checkpoints.py` |
| F07 KH16 references | Two read-only reference profiles with their complete effective options and the source of each value, apart from the production presets | 3.6 (Reference profiles) | p8b, p10, p14b, p39 | `test_reference_profiles.py` against two committed files; `test_kh_convert_recognize.py` for the request |
| F08 retention | The `documents.stale` error was reproduced; it stops the daily job before every deletion, so it is corrected first and alone; the whole daily command is then proven | 3.12 | p0, p37 | `test_daily.py`, `test_daily_lifecycle.py` |

**Owner decisions.**

| Decision | State | Content after the corrections |
|---|---|---|
| O1 upgrade | approved | Docling 2.159.2 with the two exceptions of 3.13 |
| O2 open options | approved | numbers open at once, other fields after a recorded review of the field (3.6) |
| O3 meaning of "clear" | approved, corrected by F02 and F03 | it never means verified; it covers reading and derived text; automatic promotion needs all fixed conditions. The worker role could still insert a false assessment, as it could write a false index today |
| O4 approvals wait for the index | approved | unchanged (3.7) |
| O5 override | approved, corrected by F05 | only for a group that the policy names, never through an ordinary approval (3.8) |
| O6 confidential route | approved, corrected by F04 | TLS and a key on every hop between machines; the statement about a router's routing stays trust and not proof (3.10) |
| O7 storage and way back | approved, corrected by F01 and F08 | one retired index is kept; going back to the old release after new results exist needs the backup made before the upgrade (3.12) |
| O8 left out | approved | no verifying model, no management of the model runtime |
| O9 issues 161 and 162 | approved | dispositions as above, nothing is closed before ma3 |
| O10 picture descriptions | approved | they stay with `legacy-v1` (3.6) |
| O11 values of the KH16 references | approved, confirmed from the original setup kit | the values marked `captured` in 3.6 replace the assumed defaults of the earlier version. What the kit does not write is resolved from Docling 2.159.2 and marked so. The historical derivation (R3, R3a) and the later one (R6 profile C, R7b) are kept apart |

**Final amendments of 2026-12-31.** The owner approved the architecture with commit `82f7bd2` and asked for three amendments, which are worked in:

| Amendment | Where in the design | Phases | Acceptance tests |
|---|---|---|---|
| O11, F07: actual reference configuration | 3.6 (Reference profiles, Operational reference, Reference and production) | p8b, p14b, p39 | `test_reference_profiles.py`, scenarios "Reference profile" and "Historical derivation" |
| F05: the state of the queue opens no rule; what ends the provisional mark | 3.8 (The state of the queue opens nothing, Provisional ends in two ways only) | p25, p27, p27b, p28b, p29, p35b, p36, p38 | `test_policy_holds.py` with hold and with allow, `test_enhancement_queue.py`, scenarios "Queue is full", "Room in the queue again", "Ended job leaves the text provisional" and "Native text is accepted" |
| Boundary to KH18: loopback address behind the proxy | 3.15, section 6 (ma2) | p39 | ma2, after the run |

No owner decision is open before the run.

### Amendment 1 of 2027-01-01

During the run (after p28a) the owner decided two additions and authorized them within the approved architecture and security boundaries; no further owner approval is needed. Completed work is kept: p12 to p14b, p22 and p28a stay as merged, and no merged migration is changed.

| Owner requirement | Where in the design | Phases | Acceptance tests |
|---|---|---|---|
| Store the two missing policy facts as versioned, source-derived evidence bound to the exact recognition result and original | 3.17 (Storage), A15 | p28d, p28e | `test_source_facts.py` (guard, binding, other result, other document), `test_evidence_facts.py` |
| States confirmed, disproven, unknown and not applicable | 3.17 (States) | p28d, p28e | `test_evidence_facts.py`, scenario "Text layer of every page" |
| No readable text layer inferred from recognized text | 3.17 (source_text_layer) | p28d | a page without words with a reading full of text is `disproven` |
| No absence of controls inferred from the recognizer | 3.17 (no_form_controls) | p28d | a scan without recognized controls is `unknown`; a field the reader missed is `disproven` |
| Missing, incomplete, stale or uncertain evidence stays unmet | 3.17 (Eligibility) | p28e | one test per state, missing row, old version, other result |
| Existing results stay safely unverified until evidence is collected again | 3.17 (Collection, Eligibility), 3.18 (Existing rows) | p28e, p22h | scenarios "Results without facts", "Existing assessments after the new check set" |
| Format-aware assessment for pictures, Office documents and HTML, reusing Docling's dependencies and structured source evidence | 3.18 (Sources) | p22b, p22c, p22d, p22e | `test_evidence_raster_source.py`, `test_evidence_markup_source.py` |
| Table, heading, content and derivation checks for non-PDF formats | 3.18 (Applicability) | p22d, p22e | `test_evidence_markup_checks.py`, `test_evidence_raster_checks.py` |
| Applicability per format and pipeline; inapplicable is not "could not run"; never inapplicable to obtain clear | 3.18 (Applicability, Not applicable and not run), A16 | p22h | `test_assessment.py`, scenario "Inapplicable and not run" |
| Mandatory promotion conditions preserved | 3.9 unchanged; 3.17 only replaces the two further conditions | p28e | the fixed codes stay in every answer |
| No document-specific repair heuristics | 3.18 (What stays with the limits), 3.1 | p22d, p22e, p22f | briefs and review; checks change no value |
| Positive and negative synthetic fixtures per format | 3.18 | p22b, p22c, p22d, p22e, p28d, p22f, p38 | `raster_docs.py`, `markup_docs.py`, `test_e2e_formats.py` |
| Existing PDF coverage preserved | 3.18 (PDF rows unchanged, golden test) | p22b to p22h | `test_evidence_pdf_regression.py`, PDF rows of version 2 equal version 1 |
| Clear keeps its meaning | 3.9 (Limits), 3.18 | p39 | guide text |
| Where evidence cannot be obtained, stay uncertain and document the limit | 3.18 (What stays with the limits), section 7 | p22e, p22f, p39 | `ocr_not_independent` for pictures under the built-in presets, the report of p22f |
| Rerun affected integration and security checks | section 4 (Checkpoints), p22f, p32b, p38 | p22f, p32b, p38, final review | checkpoint 3, checkpoint 4 extended, `test_e2e_formats.py`, the security review of the whole diff |

The dependency manifest does not change: every library the readers use is already pinned in `convert/requirements.txt` as a dependency of Docling. The specification and the architecture change are amended in the same commit as this section.

## 6. Manual steps

### Before implementation

None. The plan is approved, O11 included. Workers need the network the present environment has, plus `huggingface.co` (and GitHub's raw files for the Tesseract data) to read revisions and file hashes in p1; without it p1 stops as `blocked`.

### After implementation

**ma1, evidence and merge (about 30 minutes)**
1. Open the pull request of the feature branch and read the evidence block at its end.
2. Compare [the deviations](https://github.com/tkcs-lab/knowledge-hub/blob/claude/adoring-gauss-ythf06/docs/plans/163/deviations.md) with O1 to O11.
3. Merge, or write what is refused. Report: `ma1: pass` or `ma1: fail, <reason>`.

**ma2, real model server (half a day)**
Prerequisite, not part of this plan: the runtime side (KH18) has moved the model server to the loopback address behind the protected proxy, together with its health checks and its runtime manifest (3.15). Until then ma2 waits; ma1 does not.
1. On a test installation set `converter.enhancement` as in the guide `document-enhancement.md` that p39 adds.
2. Run `khctl enhancement check`; expect `passed`.
3. Enhance the synthetic PDFs, stop the model server in the middle, and check that `kh enhancement status` shows waiting and later finishes.
4. Set up the proxy on the model machine from `deploy/model-host/Caddyfile` and check from another machine that the model server itself does not answer over the network.
5. Verify on the router and on the model server that only one local provider is allowed, that the router checks the certificate of the second hop and that no content is logged.
6. Cancel one enhancement in the middle; status must say converter terminated and model server unconfirmed. Look at the model server and note how long it goes on.
7. Report: `ma2: pass`, with pages per minute and peak memory, or `ma2: fail, <step>`.

**ma3, private documents (one to two days)**
1. On the owner's own machine process the documents behind issues 161 and 162 with `native-quality` and with `reference-kh16-native`, then with the enhancement.
2. Compare each affected page with its original, for both native profiles: exact, marked as uncertain, or wrong without a mark.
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
- **A checkpoint cannot build.** The four checkpoints need GitHub Actions on a pushed branch or a local Docker daemon. If neither works p1b stops at the start of the run, and only p0, p2, p3, p5 and the database phases that do not need the image go on.
- **A strict policy also limits the way back.** With a required enhancement only an override can return to the native text. A policy without `override_approvers` leaves only withdrawal or an earlier enhanced text; the guide says so, and `kh processing validate` prints `no_way_back_to_native` for such a policy.
- **Not every reference value was captured.** The table in 3.6 marks what was resolved from Docling's defaults and which model revisions are pinned by this plan. A repeated run may therefore differ from the experiment in those places.
- **The production presets are not the validated configuration.** `native-quality` differs from the native reference in the options that 3.6 lists, among them cell matching and OCR scale. ma3 compares both; until then `legacy-v1` stays the default of every installation.
- **Automatic promotion will be rare.** The fixed conditions hold every open finding and every difference that the page itself does not decide. That is intended; most candidates go to an approver.
- **An unconfirmed model request stays unconfirmed.** No common interface of model servers can prove the end of a cancelled request, so only a person can note it.
- **Markup readers and Docling disagree.** The readers of 3.18 are independent of Docling's backends on purpose; where Docling's reading really differs from the source, the right fixture keeps its finding and the test lists it. A reader that cannot be made reliable for a part of a format answers `not_run`, which keeps that format uncertain and is reported as a limitation.
- **Pictures under the built-in presets stay uncertain.** Their OCR is Tesseract, so `text_agreement` has no independent witness (3.18). The enhancement or a profile with another OCR engine makes them assessable; a second engine in the image would be a new dependency and is not part of this plan.
- **Source facts are rarely confirmed.** A text layer that the OCR doubts on one line is `unknown`, and a PDF that draws one box has controls. A policy with these further conditions therefore promotes few documents automatically; that is intended.
- **Automatic promotion pauses after 0043.** Every assessment of quality version 1 is stale for the fixed conditions until `kh processing reassess` adds a version 2 row; approvers are not affected. The guide says so.
- **The run is long.** 65 phases in 29 waves; every merge is a safe place to stop.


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
  - "convert/checkpoints.json names four successful runs"
  - "The convert-image job of the pull request passes on both platforms, including the stage self-test without a network"
  - "The security-reviewer role reports no open blocking finding on the whole diff"
  - "No file under docs/plans/163, tests or src holds a real document, name, address or key"
phases:
  - id: p0-daily-stale
    title: "Let the daily job run with documents that have no review date"
    depends_on: []
    complexity: S
    touches:
      - src/knowledge_hub/jobs/daily.py
      - tests/integration/test_daily.py
    edit:
      - src/knowledge_hub/jobs/daily.py
      - tests/integration/test_daily.py
    read:
      - src/knowledge_hub/migrations/0012_submit_definers.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/runbook.md, and the named sections of docs/plans/163/plan.md
      Design: 3.12 (The daily job works first). A narrow correction and nothing else.
      1. First add the failing test: a published document with `review_by` null; `kh daily`, run through its function in cli.py, ends with a not-null violation today.
      2. jobs/daily.py run_daily: compute `coalesce(review_by < current_date, false)` in both places, as the publication definer does. No migration, no other statement changes.
      3. Tests: a null review date, one that was stale and lost its date, and the present cases; the whole command reaches and prints its last line.
      Stop with status=blocked if another statement of the daily command fails too; name it and change nothing more.
    acceptance:
      - "The new test fails without the change (pasted in the report) and passes with it"
      - "docs-changed: none; the report holds a changelog: line"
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
      - .github/workflows/converter-checkpoint.yml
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
      - .github/workflows/converter-checkpoint.yml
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
      7. .github/workflows/converter-checkpoint.yml: on `push` to branches that match `claude/*--*-checkpoint*`, permissions `contents: read`, no secret, time limit 120 minutes, amd64 and arm64: build Dockerfile.convert, run the self-test and the benchmark with --network none, then `scripts/checkpoint_extra.sh` when that file exists. The final jobs of ci.yml stay. The report names this file under Security.
      8. Report the line `environment: every checkout runs .venv/bin/python -m pip install -e ".[dev]" after this merge`.
      Stop with status=blocked if a model revision or file cannot be read because the host is refused, if the dev extra conflicts with the hub's own pins, or if a private name of step 6 is gone.
    acceptance:
      - "components.json and requirements.txt name the same Docling version"
      - "test_convert_models.py covers a wrong hash, an extra file and a branch name instead of a commit"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p1b-image-checkpoint
    title: "Checkpoint 1: build the real converter image after the upgrade"
    depends_on: [p1-docling-upgrade]
    complexity: M
    touches:
      - convert/checkpoints.json
      - Dockerfile.convert
      - convert/requirements.in
      - convert/requirements.txt
      - convert/requirements-torch.in
      - convert/requirements-torch.txt
      - convert/models.json
      - convert/fetch_models.py
      - src/kh_convert/selftest_expected.py
      - .github/workflows/converter-checkpoint.yml
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/table_chunks.py
      - src/kh_convert/selftest.py
      - tests/unit/test_convert_checkpoints.py
    edit:
      - convert/checkpoints.json
      - Dockerfile.convert
      - convert/requirements.in
      - convert/requirements.txt
      - convert/requirements-torch.in
      - convert/requirements-torch.txt
      - convert/models.json
      - convert/fetch_models.py
      - src/kh_convert/selftest_expected.py
      - .github/workflows/converter-checkpoint.yml
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/table_chunks.py
      - src/kh_convert/selftest.py
      - tests/unit/test_convert_checkpoints.py
    read:
      - scripts/release_metadata.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/architecture/release.md, and the named sections of docs/plans/163/plan.md
      Design: section 4 (Real image checkpoints) and 3.13.
      1. Push this branch. The workflow of p1 builds the image for amd64 and arm64 and runs the present self-test and benchmark without a network. Wait for the run of exactly your commit with `gh api` (at most 150 minutes, in the background).
      2. Correct what fails, only in the files of this phase and without a weaker check: a missing package, a wrong hash, a model folder that Docling does not find. selftest_expected.py may change only where the upgraded default models give another number; the report lists each old and new number, and names a changed workflow file under Security.
      3. Write convert/checkpoints.json: {checkpoint: 1, commit, run_id, conclusion, platforms, image_bytes, selftest: numbers}. The commit is the one that was tested; only this file may follow it.
      4. test_convert_checkpoints.py checks the form of the file and that no checkpoint is recorded without the conclusion success.
      5. If no run starts within 15 minutes, start a local Docker daemon and do the same for the platform at hand; record `platforms` honestly. Ask nobody.
      Stop with status=blocked if neither the workflow nor a local Docker can build, or after the second failed correction.
    acceptance:
      - "convert/checkpoints.json names a successful run of the tested commit"
      - "The real image runs its self-test with --network none on amd64 and arm64, or the report says which platform did not run and why"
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
    depends_on: [p1b-image-checkpoint, p2-layout-corpus, p3-form-corpus]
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
    depends_on: [p1b-image-checkpoint]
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
  - id: p8b-reference-profiles
    title: "Keep the KH16 configurations as reference profiles"
    depends_on: [p8-profile-resolve]
    complexity: S
    touches:
      - src/kh_convert/profiles/reference.py
      - src/kh_convert/profiles/presets.py
      - tests/unit/test_reference_profiles.py
      - tests/unit/test_profile_resolve.py
      - tests/fixtures/profiles/reference-kh16-native.json
      - tests/fixtures/profiles/reference-kh16-granite.json
    edit:
      - src/kh_convert/profiles/reference.py
      - src/kh_convert/profiles/presets.py
      - tests/unit/test_reference_profiles.py
      - tests/unit/test_profile_resolve.py
      - tests/fixtures/profiles/reference-kh16-native.json
      - tests/fixtures/profiles/reference-kh16-granite.json
    read:
      - src/kh_convert/profiles/resolve.py
      - src/kh_convert/profiles/walk.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.6 (Reference profiles, with its table).
      1. reference.py: both profiles as data in the profile format, and for each value of the table its source: `captured`, `derivation-r6`, `docling-default` or `pinned-here`, exactly as in 3.6. No preset and no default names them; the catalogue marks them "reference, not a recommendation". OPERATIONAL_REFERENCE holds the four operational numbers with their source; resolve() does not read it, show prints it. HISTORICAL_DERIVATION holds the R3 derivation.
      2. The two fixture files hold the complete effective options (every field of the pipeline, OCR, layout, table, model and chunking options, not only the changed ones) and the request parameters that reach the gate, each with its source. A default that was resolved is never marked `captured`.
      3. Tests: the effective configuration equals the file field by field; OCR scale 4.0, replaced broken text layer, OCR mode, cell matching off, both image scales, the four switches for images, services and plugins, request timeout 600, concurrency 1, generation budget, temperature, stop strings, `skip_special_tokens`, `include_stop_str_in_output`, prompt and answer format are asserted by name; a changed upstream default (patched in the test) fails with the name of the field; the differences between native-quality and the native reference, and between granite-full and the Granite reference, equal the table of 3.6; the sources in reference.py equal those of 3.6; the four operational numbers are in no fingerprint input and change no resolved option; the shipped ceilings accept both references; a profile that extends a reference with the triplet form gives the same recognition_input and another derived_input.
      4. The number of built-in names in test_profile_resolve.py becomes six.
      Stop with status=blocked if a value of the table cannot be expressed in 2.159.2; name it.
    acceptance:
      - "Named tests cover the scenarios \"Reference profile\", \"Historical derivation\""
      - "No default, preset or example configuration selects a reference profile"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p9-stage-routes
    title: "Stage contract v2 with a watched child for every stage"
    depends_on: [p5-frames, p8b-reference-profiles]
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
      3. server.py: the v2 routes behind the same token check; recognize has one slot, derive and evidence share two others; busy answers 429; DELETE /v2/jobs/{id} kills the child of that id and answers `terminated: true` only after its whole process group is gone; POST /v2/jobs/{id}/lease renews a job with sends_pages, whose child is killed 90 seconds after the last renewal or when the connection is gone; /v2/ready answers {ready, reason, configuration_hash}, the last one relayed from the gate, and is ready with a null hash without an approved route.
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
      - tests/fixtures/profiles/reference-kh16-granite.json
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
      2. vlm pipeline: the route and the token come only from the security policy; set the request timeout explicitly; set `enable_remote_services` in code; a page that ends with an inference error, the token limit or a repetition is listed with its code and the state is `partial`. The manifest counts `requests_sent` and `requests_answered` (answered in full).
      3. Before and after figures of an OCR recovery are `null` with the reason `no_reference` when the earlier layer was unreadable.
      4. Pages without text, a password, too many pages and too large images map to the codes of p9.
      5. Tests replace DocumentConverter by a fake that returns documents of native_docs.py: option objects arrive with the right classes; partial pages; a refused route never opens a socket (socket patched to raise); a DOCX, a PPTX, an HTML file and a PDF that name a remote image, an external relation or a link convert without a socket; no upstream error text in the manifest; the request of both reference profiles carries exactly the parameters of their fixture files; a page without an answer makes the two request counts differ; the same input gives the same bytes.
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
      4. Text that a model wrote (annotations of pictures and charts) always gets the marker of describe.py; a test covers it. A table without a recognized heading row gets the fixed notice "(table without recognized column headings)" and an empty heading row in the Markdown, in the text and in the embed_text of every chunk it reaches, and the chunk field `header_unknown`; its first data row is never written or repeated as a heading. The notice adds words of Knowledge Hub and moves or changes no value. For such tables a public subclass of the chosen table serializer writes the rows without using the first one as headings (upstream does use it when none is marked). When a document has such a table, HybridChunker gets the budget less the tokens of the notice and its line break; after chunking the notice is put before each chunk whose `meta.doc_items` names such a table and that lacks it, and the tokens are then counted against the full budget.
      5. Tests: exact row, heading and value relations for the 75 pairs, the matrix, two heading rows and the continued table, in Markdown and in triplets; repeated headings at split borders; a table without headings split into three chunks, in Markdown and in triplets; budgets 128 and 512 with a real tokenizer built in the test from a small vocabulary; importing derive loads neither docling.models nor torch (checked in a subprocess); equal input gives equal bytes.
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
      5. compare.py cross_recognition: with two documents, differences by place in numbers, identifiers, controls, headings, cells and missing text; each item says what the page supports (`enhanced`, `native`, `none`) by 3.9 (Differences between two readings); agreement gives no item and no credit; spaces give no item.
      6. Tests: wrong(D5), D8, D9, D10, D11 and D12 are found; right(page) stays clean; a selected, an unselected and an unanswered control are told apart; a disagreeing control is an item; a difference that a sound text layer decides for the enhanced reading, one it decides for the native reading, one on a scan (`none`) and one where the text layer itself is doubted (`none`); the OCR call is replaced by a fake, and a missing OCR engine gives `not_run`.
      Stop with status=blocked if D11 or D12 cannot be found without a rule that also marks a positive control.
    acceptance:
      - "One parametrized test covers D5, D8, D9, D10, D11 and D12 and the positive controls"
      - "A hidden field value appears in no output"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p13b-evidence-derived
    title: "Evidence checks for the Markdown, chunks and embedding text"
    depends_on: [p13-evidence-content, p11-derive]
    complexity: M
    touches:
      - src/kh_convert/evidence/derived.py
      - src/kh_convert/evidence/__init__.py
      - tests/unit/test_evidence_derived.py
    edit:
      - src/kh_convert/evidence/derived.py
      - src/kh_convert/evidence/__init__.py
      - tests/unit/test_evidence_derived.py
    read:
      - src/kh_convert/derive.py
      - src/kh_convert/evidence/source.py
      - tests/support/native_docs.py
      - tests/support/layout_truth.py
      - tests/support/form_truth.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.9 (the five `derived_` checks) and 3.5 (parts of /v2/evidence).
      1. derived.py: derived_tables, derived_headings, derived_unknown_header, derived_coverage and derived_doubt, each version 1. They read the native document, the Markdown and the chunk file, compare them and change nothing. The comparison reads the Markdown and the triplets back; it does not call derive.py, so that a fault there cannot hide itself.
      2. evidence/__init__.py passes the parts `markdown` and `chunks` and returns their SHA-256 with the measurements. Missing parts give `not_run`.
      3. Tests with the output of derive.py for every right(page), with budgets of 128 and 512: no item in Markdown; in triplets no item except `first_column_heading_absent` of derived_coverage, one per table whose first column has a heading. Then one deliberate fault each, made in the derived files only: a cell under another heading, a lost row label in the second chunk, a heading of the neighbour section, a first data row turned into headings, the notice removed from the embedding text only, a dropped sentence, an embedding text above the budget, a finding whose place no chunk covers. Each gives an item of the named check with its place.
      4. No measurement holds a word of the document.
      Stop with status=blocked if a right page cannot stay clean in one of the serializers; name page and serializer.
    acceptance:
      - "One parametrized test covers the eight faults and every right page in Markdown and in triplets, with first_column_heading_absent as the only permitted item in triplets"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p14-converter-selftest
    title: "Self-test of the stages in the image"
    depends_on: [p10-recognize, p13b-evidence-derived]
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
  - id: p14b-stages-checkpoint
    title: "Checkpoint 2: run the real stages in the real image"
    depends_on: [p14-converter-selftest]
    complexity: M
    touches:
      - convert/checkpoints.json
      - Dockerfile.convert
      - src/kh_convert/recognize.py
      - src/kh_convert/derive.py
      - src/kh_convert/evidence/source.py
      - src/kh_convert/evidence/text.py
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest_stages.py
      - scripts/checkpoint_extra.sh
      - tests/unit/test_convert_checkpoints.py
      - tests/unit/test_selftest_stages.py
      - .github/workflows/converter-checkpoint.yml
      - convert/models.json
      - convert/fetch_models.py
      - src/kh_convert/stages.py
      - src/kh_convert/child.py
      - src/kh_convert/profiles/presets.py
      - src/kh_convert/evidence/tables.py
      - src/kh_convert/evidence/controls.py
      - src/kh_convert/evidence/headings.py
      - src/kh_convert/evidence/compare.py
      - src/kh_convert/evidence/derived.py
    edit:
      - convert/checkpoints.json
      - Dockerfile.convert
      - src/kh_convert/recognize.py
      - src/kh_convert/derive.py
      - src/kh_convert/evidence/source.py
      - src/kh_convert/evidence/text.py
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest_stages.py
      - scripts/checkpoint_extra.sh
      - tests/unit/test_convert_checkpoints.py
      - tests/unit/test_selftest_stages.py
      - .github/workflows/converter-checkpoint.yml
      - convert/models.json
      - convert/fetch_models.py
      - src/kh_convert/stages.py
      - src/kh_convert/child.py
      - src/kh_convert/profiles/presets.py
      - src/kh_convert/evidence/tables.py
      - src/kh_convert/evidence/controls.py
      - src/kh_convert/evidence/headings.py
      - src/kh_convert/evidence/compare.py
      - src/kh_convert/evidence/derived.py
    read:
      - convert/requirements.txt
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/architecture/release.md, and the named sections of docs/plans/163/plan.md
      Design: section 4 (Real image checkpoints).
      1. scripts/checkpoint_extra.sh runs `kh_convert.selftest --stages` with --network none in the image just built: real layout, table, form and OCR models, the presets native-standard and native-quality and the native reference profile, then derive and evidence.
      2. Push, wait for the run of exactly your commit and correct faults as in p1b steps 1, 2 and 5, only in the files of this phase. A wrong cell without a mark is a fault and never becomes an expectation. An entry in EXPECTED_DOUBT needs the page, the check and the reason in the report.
      3. Add checkpoint 2 to convert/checkpoints.json with seconds and peak memory per stage.
      Stop with status=blocked as in p1b.
    acceptance:
      - "convert/checkpoints.json names a successful run of the stages with the real models"
      - "The report lists each entry of EXPECTED_DOUBT with its reason"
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
      - src/knowledge_hub/web/content.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0032_processing_stages.sql
      - tests/integration/test_stage_tables.py
      - tests/integration/test_rest_content.py
      - tests/integration/test_rls_policies.py
      - tests/integration/test_schema_tables.py
      - src/knowledge_hub/web/content.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0019_renditions.sql
      - src/knowledge_hub/migrations/0010_governance.sql
      - src/knowledge_hub/migrations/0028_text_check.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/design.md (roles and grants, Document processing), and the named sections of docs/plans/163/plan.md
      Design: 3.3.
      1. 0032_processing_stages.sql: kh.recognitions, kh.assessments, kh.required_checks with the rows of quality version 1 (all checks of 3.9 that apply per content type and pipeline, the derived ones included), the new columns of kh.renditions and kh.policies (defaults: processing null, enhancement 'off', provisional 'hold', verification 'none', override_approvers null, promotion 'review', auto_requires empty) and the foreign keys of 3.3.
      2. Rights exactly as the table of 3.3, FORCE ROW LEVEL SECURITY on each table. Replace the select policy of kh.renditions for kh_app by the rule of 3.3 (active, or with first_active_at), fill first_active_at for old rows as 3.3 says; recognitions and assessments only for the active rendition.
      3. Triggers: origin comes from the kind of the recognition; first_active_at is set when active_rendition first names a row; an assessment must name the result, derivation and chunk hash of its rendition; a finished recognition cannot be changed; an assessment cannot be updated, and is deleted only with its rendition.
      4. test_stage_tables.py: a matrix per role (kh_app, kh_indexer, kh_review, kh_bi, PUBLIC), table and verb; an enhanced result and a held native replacement beside the active one are invisible to kh_app in each table; two attempts with one fingerprint and different results live side by side; an assessment with a foreign derivation_id is refused; an insert with an enhanced recognition and no origin is stored as enhanced; old renditions read as before. test_rest_content.py: the content of a retired revision still works, also with an unused enhanced rendition and a held native one present, which are not shown; the same revision shows the same text before and after the migration. Add the tables to the lists of the other test files.
      5. web/content.py: for a retired revision take the active rendition when it is of the same original, else the newest one with first_active_at, the state `superseded` included.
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
      1. 0033_stage_builds.sql: kh.index_builds, kh.staged_chunks (the columns of kh.chunks that a build needs), kh.index_identity, kh.enhancements, kh.enhancement_control (one row), kh.promotions, kh.verifications, kh.candidate_grants, kh.profile_state, with keys, the partial unique index and the foreign keys of 3.3.
      2. Rights exactly as the table of 3.3. kh_app gets no right on staged_chunks yet.
      3. Trigger: staged rows cannot be inserted, updated or deleted singly after their build is ready; they go with the build.
      4. Extend the kind check of kh.index_jobs with 'build_index' and 'validate_profiles'.
      5. test_build_tables.py: the matrix per role, table and verb; the ready trigger; one active build per document; deleting a rendition and a build that a promotion or a verification names succeeds and keeps that row. Add the tables to the lists of the other test files.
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
      3. fingerprints.py: canonical(), the four configuration fingerprints and result_id, derivation_id and rendition_hash, by the two tables of 3.4. The hub computes the identities itself from the bytes it received.
      4. fake_stages.py: a Starlette service with the v2 routes, scripted outcomes (success, partial, another valid answer to the same request, busy, gone, wrong hash, oversize), `terminated` and the request counts,, a counter per route (the lease route too), a scripted configuration_hash from /v2/ready, and a mode without v2.
      5. Tests: each answer model against malformed input; hashes; busy; a fingerprint is stable over key order and changes for each listed input; it does not change for an address, token, timeout or instance; result_id differs for another original, a partial and a complete result with equal bytes, and one changed character; derivation_id differs for another result, Markdown or embedding text.
      Stop with status=blocked if httpx cannot stream with the caps.
    acceptance:
      - "test_fingerprints.py has one case per row of both tables in 3.4"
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
      1. profiles.py: ProfilesConfig {defaults, profiles}; PRESET_NAMES = ("legacy-v1", "native-standard", "native-quality", "granite-full", "reference-kh16-native", "reference-kh16-granite"); profile_for: the policy's profile, else defaults for the content type, else legacy-v1; names `[a-z0-9-]{1,40}`; a profile named like a preset is refused; the option trees stay opaque here and are checked by the converter's resolver; EnhancementPolicy with the keys and values of 3.8, extra keys refused.
      2. config.py KhConfig gains `processing`; PolicyConfig gains `processing`, `verification`, `override_approvers` and `enhancement` with the defaults of 3.8 (`provisional` not written means hold); the names of auto_requires are the three of 3.9 and the list may be empty; `verification: required` with `promotion: auto` is refused; `override_approvers` must be a known group; `mode` other than off without `profile` is refused; an unknown profile name is refused with its path.
      3. processing/config.py: the settings of 3.14 that begin with KH_ (declared in settings.py); the enhancement address without its token file is refused; RouteConditions is loaded strictly from KH_ENHANCEMENT_ROUTE_FILE and refuses on a missing file or key.
      4. setup/governance.py writes the new columns and includes them in the digest and the dry run output.
      5. Both example files: a commented `processing:` block, enhancement off.
      6. Tests: each row of the table of policies in 3.8; an enhancement block without `provisional` gives hold; defaults without the keys equal today's rows; round trip; each refusal; both reference names are accepted when written, refused as the name of a user's profile, and selected by no default.
      Stop with status=blocked if deploy/kh.example.yaml does not exist; report the real path.
    acceptance:
      - "Named tests cover the scenarios \"Upgrade changes nothing\", \"Permission for provisional text is not written\""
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
      1. builds.py build(): reads the chunk artifact of a rendition with the bounded gunzip, embeds it with the provider unless the group may not be embedded, writes kh.staged_chunks with the hash of each embedded string, reads the rows back, compares their hash and those of the strings with the chunk file, and marks the build ready in one transaction; a difference makes it `failed` with `index_mismatch`; a second call with the same key returns the same build; before the rows are stored it locks the document and stores nothing when it is withdrawn, purged or no longer in the build's group; a failure leaves `failed` and no rows, and a retry starts it again.
      2. rebuild_from_artifact(document): a build for the active rendition.
      3. Job kind build_index in the worker, retried like index_document; an embedding outage leaves the build `building`. The worker writes kh.index_identity before its first job.
      4. index_document.py uses the bounded gunzip for its artifact read. Its behaviour does not change in this phase.
      5. Tests: exact number of rows and vectors; the strings the fake embedder received equal the embed_text of the chunk file, one by one; a changed row, a cut string and a chunk file with another hash each give `index_mismatch`; idempotence under two concurrent calls; outage and recovery; a local-only group without a permitted provider gives embedded = false; nothing in kh.chunks changes.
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
      1. 0036_stage_lifecycle.sql: new versions of kh.move_document (five arguments), kh.withdraw_source_documents, kh.admin_withdraw_documents, kh.admin_purge_documents and kh.documents_purge, copied from their newest definition; each takes the advisory lock per document in the order of ids before its row lock. Move and withdraw delete all builds, the active one included, with staged rows and grants, and cancel open enhancements; withdraw also deletes queued build_index jobs; move queues build_index; purge deletes enhancements, queued build_index jobs, verifications, promotions' evidence, reasons and hashes, renditions (with assessments, builds, staged rows and grants) and then recognitions before it queues the prefix, and refuses with P0K16 while a conversion or an enhancement holds a lease.
      2. object_queue.py: a key or prefix is in use when a rendition or a recognition of a document that is not purged names it.
      3. lifecycle.py: `store_if_alive(document_id, key)`: after each artifact write lock the document and queue the key when it was purged or withdrawn for deletion.
      4. Tests: every new table is empty for a purged document; a withdrawal and a purge while build_index is embedding leave no row in kh.staged_chunks and kh.chunks; no object remains, also none of an abandoned or partial attempt; an object that two recognitions or an old rendition and a registered recognition name goes only with the last of them; a late write is queued and deleted; a move during a build; a withdrawal by a feed and by an administrator with staged rows and an open enhancement; group removal.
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
      - src/knowledge_hub/admin/reprocess_cmd.py
      - tests/integration/test_result_identity.py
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
      - src/knowledge_hub/admin/reprocess_cmd.py
      - tests/integration/test_result_identity.py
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
      1. stages.py: ensure_recognition, ensure_rendition, ensure_build with the rules of 3.4 (attempts, take-over, equal and different results); each finds its finished row by the identity of its input first; only a `succeeded` attempt is reused; the hash of the native document is checked on each read.
      2. process_revision.py: profile legacy-v1 keeps the v1 call and today's rules, except that `_artifact_name` always adds the hash; the assertion on the three file names in test_process_revision.py changes only in that; another profile runs resolve, recognize, derive, the text gate of integrity.py, build, kh.rendition_ready. A converter without v2 fails the job with `converter_too_old` and changes nothing published.
      3. worker.py: takes the stage client and the profiles; StageBusy puts the job back without an attempt, as an embedding outage does; the job validate_profiles and the start of the hub write kh.profile_state with both fingerprints. A partial native recognition gives a held (degraded) rendition with reason `partial_recognition`, a failed one a `failed` rendition with its code, and the code token_budget one with reason `token_budget`.
      4. artifacts.py: the paths of 3.12 and the bounded reads. reprocess_cmd.py gains `--new-attempt`, which queues a new attempt for named documents only.
      5. Tests of identity with a real write-once blob store: a changed original; partial, then complete, also with equal bytes; two complete attempts with different bytes (two results, two renditions, no overwritten object, each derivation reads its own document); two attempts with equal results (one object kept, one rendition); a crash before the object, between object and row, and after the row; a first worker that wakes after the take-over; a job that names an older attempt; an attempt whose worker is alive is not taken over; legacy-v1: a crash after the first object, then a retry with other bytes, succeeds.
      6. Tests with fake_stages: a crash after each stage continues with the next (counters prove it); a changed serializer calls recognize zero times and keeps the native document's hash; the same original twice; a newer original during a run; a wrong hash; an old converter; legacy-v1 gives the rows it gives today.
      Stop with status=blocked if a present test of legacy conversion changes its result.
    acceptance:
      - "Named tests cover the scenarios \"New serializer without recognition\", \"Interrupted conversion\", \"Partial result, then a complete one\", \"Two different results of one configuration\", \"Late worker\""
      - "These scenarios keep passing, for legacy-v1 and for native-quality: \"Auto policy publishes after a passed rendition\", \"Auto policy does not publish before conversion\", \"Degraded rendition is held\", \"Failed conversion keeps the published revision\", \"Pending update of a published document\", \"Approver accepts a degraded rendition\", \"Approval of a processed revision without a usable rendition is refused\", \"Reprocess with a new configuration activates a passed rendition\", \"Reprocess with an unchanged configuration queues nothing\", \"Reprocessing while an update is pending\", \"Failed reprocessing keeps the published text\""
      - "The counters of the fake prove zero recognizer calls after a serializer change"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p22-assessment
    title: "Assess converted text"
    depends_on: [p21-hub-stages, p14b-stages-checkpoint]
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
      1. assessment.py: QUALITY_VERSION, the list of checks applicable per content type and pipeline (a test compares it with kh.required_checks), assess() by the verdict rules of 3.9. Unknown checks and versions of the converter count as not run. The rules of quality.py (passed, degraded, failed) do not change.
      2. stages.ensure_assessment: sends the native document, the Markdown and the chunk file of one rendition, refuses an answer that names other hashes, stores one row per rendition, version and compared native result with result_id, derivation_id, chunks_sha256 and compared_result_id, queues a new assessment of an open candidate when a new native result was stored, and never changes a text or a chunk.
      3. process_revision.py runs it between derive and build. If evidence is not available the outcome is `uncertain` with `incomplete_checks`; publication follows the policy as before.
      4. test_assessment.py: one case per scenario below with measurements shaped like those of the converter; agreement of two readings alone never gives clear; an unavailable recovery figure never gives clear; each derived check alone turns clear into uncertain; a row for another derivation is refused.
      5. test_assessment_store.py: a new version adds a row and calls neither recognize nor derive.
      Stop with status=blocked if a check that applies has no page for its findings in a content type; list the types.
    acceptance:
      - "Named tests cover the scenarios \"Lost cell\", \"Missing headings, units or periods\", \"Group rows, joined tables and shifted rows\", \"State of a control\", \"Blank control and blank cell\", \"Valid characters that are wrong\", \"Value without its label or heading\", \"Check that could not run\", \"Sound document\", \"New version of the checks\", \"Fault in the derived text\", \"Assessment belongs to one text\""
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
      4. Register the module in COMMAND_MODULES of admin/cli.py and add `processing` to admin_commands in cli.py. process_revision.py and stages.py honour the start stage of the payload. validate also prints `picture_descriptions_not_available`, `sends_pages_needs_enhancement` (an error), `on_request_holds`, `no_way_back_to_native` (section 7), `enhancement_not_available` and `verification_not_for_authored_text` as 3.6 and 3.8 say, and `kh reprocess --profile` refuses a profile that sends pages. bench_cmd.py gains `--profile` and prints seconds per stage and counts.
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
      3. test_upgrade_0131.py: migrate to the head; searches, reads, citations, rights and zone results equal the ones taken before; hashes of originals and artifacts are equal; nothing is queued except build_index of the pending revision; approving it works; an index_document job that 0.13.1 left for a converted document ends with an active build and search shows the new text; the fake converter was not called; dry run changes nothing; an interrupted apply continues; revert; a rechunk of a registered document calls no recognizer; a registered recognition and its old rendition share one object, which stays until both are gone; a held native result of 0.13.1 is invisible to readers after the upgrade and its approver still sees it.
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
      1. 0037_enhancement_queue.sql: kh.enhancement_request (idempotent by document, original and recognition fingerprint; refuses while admission is off, for a withdrawn document and for a policy that is off) and kh.enhancement_control_set (admission, pause, drain, resume, cancel, retry) and kh.enhancement_probe_put(jsonb) (both migrator only, with an audit event each); `queue_full` above the limit of 3.14 for automatic requests, an answer and no error; an automatic request that is refused for this or for stopped admission leaves a row `not_queued`; a request by hand is refused without a row; the acknowledgement of unconfirmed upstream requests (audited).
      2. queue.py: request, admit_refused (moves rows from `not_queued` to `queued`, oldest first, while admission is on and there is room), claim (skip locked, one at a time, never while paused), heartbeat, finish, wait_for_runtime with 1, 2, 4 up to 15 minutes and no attempt; each update names the lease token.
      3. enhancement_cmd.py: `kh enhancement request --document <id>` (for the modes on_request and automatic; refused for off, and with `profile_not_resolved` when kh.profile_state has no fingerprint) and `kh enhancement status|admission on|off|pause|drain|resume|cancel <id>|retry <id>|acknowledge-upstream` with --json as in 3.15 and the four statements of 3.8, with its fixed sentence about the model server, and `not_queued`.
      4. Tests: two requesters give one row; two claimers get one row; a lost lease changes nothing; a runtime that is away for 10,000 simulated minutes uses no attempt and at most one check per 15 minutes; three real failures give failed and retry works; drain and pause; `drained` is false while one row runs; a crash during a drain, before and after the 120 seconds; a cancelled, killed, timed out and crashed run each stay `unconfirmed` although `drained` is true; no output contains a statement about free memory or a GPU; cancel of a running row; a process restart keeps everything; other roles cannot control and kh_indexer cannot write the probe; a request with on_request and with off; a full queue and stopped admission each refuse, the calling job goes on, nothing is published by the refusal, `not_queued` counts it, and admit_refused queues it once when there is room, never one that was cancelled or failed; a policy switched on later queues no published text.
      Stop with status=blocked if the audit definer cannot be called from the new one.
    acceptance:
      - "Named tests cover the scenarios \"Runtime is offline\", \"Same request twice\", \"Room in the queue again\", \"Drain\", \"Drained is not finished upstream\""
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
      - src/knowledge_hub/docvlm_gate/check_upstream.py
      - tests/unit/test_docvlm_gate.py
    edit:
      - src/knowledge_hub/docvlm_gate/__init__.py
      - src/knowledge_hub/docvlm_gate/__main__.py
      - src/knowledge_hub/docvlm_gate/settings.py
      - src/knowledge_hub/docvlm_gate/server.py
      - src/knowledge_hub/docvlm_gate/upstream.py
      - src/knowledge_hub/docvlm_gate/check_upstream.py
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
      1. settings.py: refuse a missing key, a public or multicast address, an http address unless `KHD_SAME_HOST=true` and the host is one of the three of 3.10, `plaintext_route` for http to another machine, a missing CA file for https to a private address, http with another host name than the three of 3.10 also when KHD_SAME_HOST is true, user info, a query.
      2. server.py: token, one request shape (3.10), body and image caps, PNG only and re-checked by its header, prompt hash list, bounded concurrency; answers are fixed codes.
      3. upstream.py: resolve once, connect to that address, verify the certificate, no redirect, no proxy, one attempt; check the model name; with KHD_ROUTER=bifrost send the header `x-bf-passthrough-extra-params: true` and an empty fallback list and refuse `extra_fields.routing_info` with `is_fallback` or another provider; 503 only before contact, 424 afterwards.
      4. GET /v1/ready asks the endpoint's model list with a short limit and returns {ready, reason, configuration_hash}; the hash is SHA-256 over address, resolved address, SHA-256 of the key, model, router and gate settings.
      5. check_upstream.py (`python -m knowledge_hub.docvlm_gate.check_upstream`): for the second hop of 3.10: the certificate verifies against the named authority, a request without a key is refused, plain text at the address is not served. It sends no page and prints a code.
      6. Tests with a local fake endpoint: a wrong authority, an expired certificate, another host name, http to another machine, also with KHD_SAME_HOST=true and without a connection; check_upstream against a server without a key check and one with plain text; each refusal of settings; an unknown body key; an altered prompt; a redirect (no second connection); a second address of the name; environment proxies ignored; a fallback answer, another provider, no routing information, no KHD_ROUTER_PROVIDER; another model; a canary text in a non-JSON answer, a wrong type, a refusal, an HTTP 500 and a cut stream appears in no log and no answer; the two token parameters reach the endpoint unchanged.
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
      1. route.py route_allowed(document, settings) -> Decision(code): every condition of 3.10 from RouteConditions, the zone mark of kh.yaml or of the database (the stricter wins), and with a router the passed check of the second hop, the stored probe compared with the hash that /v2/ready gives now, its age and the hash of the loaded route file. Codes: `ok`, `enhancement_disabled`, `route_not_confidential`, `group_not_enabled`, `probe_invalid`, `upstream_unprotected`, `local_instance`.
      2. worker.py and deps.py pass RouteConditions and the client of the enhancement converter to process_revision. worker.py resolves enhancement profiles through that client when it writes kh.profile_state, at start and in validate_profiles, as 3.3 says. process_revision.py: when Resolved.sends_pages is true the job ends with `sends_pages_needs_enhancement`, sends nothing and leaves what is published. It requests an enhancement after the native result for mode automatic; a refused request changes neither the job nor the decision of kh.rendition_ready.
      3. Tests: each condition removed one at a time gives its code and zero requests at the fake; a missing route file; an ordinary group; an expired and a changed probe; a changed route file with an unchanged gate; with a native fake that forbids sends_pages and an enhancement fake that allows it, kh.profile_state holds the fingerprint of granite-full and `kh enhancement request` creates one row, and without the enhancement converter it answers `profile_not_resolved`; a base profile that sends pages is refused by the job with zero requests at the fake.
      Stop with status=blocked if a condition of 3.10 is not in RouteConditions.
    acceptance:
      - "Named tests cover the scenarios \"Pages of a local-only group without an approved route\""
      - "These scenarios keep passing: \"Remote embedding never receives local-only text\", \"Pictures of a local-only group are never described\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p28a-promotion-eligibility
    title: "Fixed conditions of automatic promotion and verification by a person"
    depends_on: [p25-enhancement-queue, p22-assessment]
    complexity: M
    worker_level: strong
    worker_level_reason: "decides what may be published without a person"
    touches:
      - src/knowledge_hub/migrations/0038_promotion_eligibility.sql
      - tests/integration/test_promotion_eligibility.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0038_promotion_eligibility.sql
      - tests/integration/test_promotion_eligibility.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0032_processing_stages.sql
      - src/knowledge_hub/migrations/0033_stage_builds.sql
      - src/knowledge_hub/migrations/0037_enhancement_queue.sql
      - src/knowledge_hub/processing/assessment.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/governance.md, and the named sections of docs/plans/163/plan.md
      Design: 3.9 (Fixed conditions, Further conditions, What satisfies verification). Nothing calls these functions yet.
      1. 0038_promotion_eligibility.sql: kh.auto_eligibility(rendition) (internal, no role may execute it) returns the codes of all unmet conditions, fixed ones first, then those of auto_requires. It reads the single checks, kh.required_checks and the hashes; a missing, unknown or null value is an unmet condition. An unknown name in auto_requires is an unmet condition too.
      2. kh.verify_rendition (kh_review): only an approver of the policy, in a zone that serves the group, for the derivation, assessment and revision digest they saw; every open finding must be in accepted_findings; writes kh.verifications and the audit log. kh.is_verified(rendition) (internal) says whether a row with the document_id and the derivation_id of this rendition exists and no assessment with a finding that it did not accept is newer.
      3. Tests, one per condition: everything met gives an empty list; then each condition broken alone gives exactly its code, among them a partial recognition, a page cut by the token limit, a missing native check, a missing derived check, a check with `not_run`, a finding hidden behind a stored outcome `clear`, an old quality version, an assessment of an earlier derivation, a build with another chunk hash, an unresolved number, a resolved one, no native reading, a rejection, a rollback and an accepted native text, also followed by a new attempt with another result; a newer native result after the assessment gives `evidence_stale`, a partial native reading `difference_unresolved`. Every combination of auto_requires leaves the fixed codes in the answer.
      4. Tests of verification: a clear assessment, an ordinary approval and a verification of another derivation do not count; a new derivation needs a new one; a new title and a new index do not; two documents with the same original and equal derivation_id under two policies: a verification of one leaves the other unverified; an unaccepted finding is refused; the worker role cannot write one.
      Stop with status=blocked if a condition cannot be decided from stored rows.
    acceptance:
      - "Named tests cover the scenarios \"Fixed conditions\", \"Conditions cannot be configured away\", \"Outdated evidence\", \"Unresolved difference\", \"What counts as verification\""
      - "No role can execute kh.auto_eligibility"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p28-candidate-promotion
    title: "Promotion, rejection and rollback"
    depends_on: [p28a-promotion-eligibility]
    complexity: M
    worker_level: strong
    worker_level_reason: "the promotion definers decide what becomes company knowledge"
    touches:
      - src/knowledge_hub/migrations/0039_candidate_promotion.sql
      - src/knowledge_hub/enhancement/auto.py
      - src/knowledge_hub/review/service.py
      - tests/integration/test_candidate_promotion.py
      - tests/integration/test_rendition_definers.py
      - tests/unit/test_review_service.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0039_candidate_promotion.sql
      - src/knowledge_hub/enhancement/auto.py
      - src/knowledge_hub/review/service.py
      - tests/integration/test_candidate_promotion.py
      - tests/integration/test_rendition_definers.py
      - tests/unit/test_review_service.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0035_build_activation.sql
      - src/knowledge_hub/migrations/0038_promotion_eligibility.sql
      - src/knowledge_hub/processing/assessment.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/governance.md, docs/architecture/design.md (revisions and approval), and the named sections of docs/plans/163/plan.md
      Design: 3.9 (Promotion) and 3.7 (promoted_text_active).
      1. 0039_candidate_promotion.sql: kh.promote_candidate, kh.reject_candidate and kh.rollback_rendition for kh_review; kh.promote_candidate_auto(rendition) for kh_indexer; kh.promote_candidate also takes a native rendition held with `promoted_text_active`; kh.promote_candidate and kh.promote_candidate_auto check the rendition's state, the text check figures and the recognition's state as 3.9 says; kh.promote_candidate has the parameter for the accept decision from the start; kh.revision_view returns the candidate as 3.7 and 3.9 say; kh.rendition_ready holds with `promoted_text_active`. All use kh.activate_build, take the advisory lock first and write kh.promotions and the audit log.
      2. The automatic definer promotes only when the policy says auto, kh.auto_eligibility returns an empty list and, for a pending revision, kh.publication_rule asks for no person. It stores the evidence it read and answers with the unmet codes otherwise. No parameter can skip a condition.
      3. enhancement/auto.py: try_promote(rendition_id) calls the automatic definer and returns its answer. p27b calls it.
      4. review/service.py: decisions promote_candidate, reject_candidate and rollback with the ids the person saw.
      5. The policies of these tests write `provisional` explicitly. Tests: each scenario below; a degraded candidate, one without text check figures and one from a partial recognition, each with an empty and with a full auto_requires, promote nothing automatically; an approver can promote the degraded one only with accept and never the one without figures; publish by approval with automatic promotion, a revoked key and a lowered authority each hold; promote, then rederive and reprocess: the promoted text stays, and an approver can take the held native result, also one of legacy-v1 without a recognition row, while kh_indexer cannot; promote, then change the title: it stays; reject or roll back, then reassess to clear: nothing is promoted; promote, then move and change the model: the text stays and has the new index; kh_indexer cannot execute the first three definers; no approver, the public zone and a stale id each fail; a finished candidate of a pending revision does not change the review view; two promotions at once; promotion against a move; searches during promotion and rollback see one text; after a rollback the history of a retired revision with the same original shows the text that is active now.
      Stop with status=blocked if the review role cannot call a definer without a new right.
    acceptance:
      - "Named tests cover the scenarios \"Approver promotes\", \"Candidate changed since the review\", \"Automatic promotion\", \"Incomplete evidence\", \"Outdated candidate\", \"Rollback\", \"Rejected text\", \"New native result after a promotion\", \"New index of a promoted text\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p28b-publication-policy
    title: "Hold, verification and override rules of a policy"
    depends_on: [p28-candidate-promotion]
    complexity: M
    worker_level: strong
    worker_level_reason: "decides when a strict publication rule may be set aside"
    touches:
      - src/knowledge_hub/migrations/0040_publication_policy.sql
      - src/knowledge_hub/review/service.py
      - tests/integration/test_policy_holds.py
      - tests/integration/test_candidate_promotion.py
      - tests/unit/test_review_service.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0040_publication_policy.sql
      - src/knowledge_hub/review/service.py
      - tests/integration/test_policy_holds.py
      - tests/integration/test_candidate_promotion.py
      - tests/unit/test_review_service.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0039_candidate_promotion.sql
      - src/knowledge_hub/migrations/0038_promotion_eligibility.sql
      - src/knowledge_hub/migrations/0035_build_activation.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/governance.md, and the named sections of docs/plans/163/plan.md
      Design: 3.8 (What each kind of policy does, Strict rules) and 3.9 (What satisfies verification).
      1. 0040_publication_policy.sql: new versions of kh.rendition_ready, kh.publish_revision, kh.promote_candidate, kh.rollback_rendition and kh.revision_view, copied from their newest definition. They hold with `awaiting_enhancement`, `enhancement_failed`, `enhancement_unresolved`, `enhancement_not_available` or `verification_required` (kh.is_verified); the decision reads the policy, kh.promotions and kh.verifications and never the state of kh.enhancements, which only chooses the reason; a promotion of an enhanced text never satisfies the requirement for a native one, so kh.promote_candidate and kh.rollback_rendition hold a native text under `hold` too; kh.rendition_ready holds a native replacement of a published text by the same rules. A held publication raises P0K18 with the reason, also when the caller sent the accept decision for a degraded text. kh.revision_view computes `hold_reason` and `may_override`.
      2. kh.publish_with_override (kh_review): the person must be an approver and a member of the policy's override_approvers at that moment, the reason has at least ten characters, and all other checks stay (index, digest, zone, group, text check figures); writes `publication_overridden` as 3.8 says. It takes the list of unmet requirements that the person saw, refuses when the present list differs, and stores the list in the evidence snapshot of kh.promotions. It also takes a held native replacement and the target of a rollback. With override_approvers null it always refuses. kh.accept_native (kh_review) has the same conditions, works on a published provisional text and writes the action `accept_native` and the audit event `enhancement_waived`. kh.provisional(document) (kh_app, kh_review, kh_indexer; null for a document the caller cannot read) answers by 3.8.
      3. review/service.py: decisions verify, override and accept_native with the ids the person saw; allowed_decisions offers the last two only when `may_override`; P0K18 becomes `publication_held` with the reason.
      4. Tests: each row of the table of 3.8, for a new document, an update and a reprocess of a published text; the enhancement succeeds, fails, is cancelled, is rejected, does not take the content type, meets a full queue, stopped admission and a runtime that is away. Each of these runs with `hold` and with `allow`: under hold a repeated kh.rendition_ready publishes nothing and an earlier accepted text, native or enhanced, stays published; under allow the native text is published and kh.provisional stays true. It turns false only after a promotion, after accept_native or after an override of the same derivation that names the enhancement; an ordinary approval, a succeeded job without a promotion, a rollback and a new derivation leave or make it true; accept_native without the group, without a reason and with override_approvers null is refused. Under hold, after an enhanced text was promoted: an ordinary approver can neither take a new native result of the same original nor roll back to a native text, and an override does both. Under allow with verification required, an override of `verification_required` alone leaves kh.provisional true. With both requirements unmet, an override that names one is refused. Verification required holds in each of these states with both policies; a clear assessment with verification required still waits; an ordinary approval against each of the five reasons, a DOCX under a `vlm` enhancement profile included, raises P0K18 and publishes nothing, and an override by a permitted person publishes and is audited; an ordinary approver, the accept decision, an administrator identity, a hub key and a former group member cannot override; an override without a reason; the audit row names requirement, person, reason and derivation; `mode: off` behaves as in 0.13.1. In test_candidate_promotion.py the cases that make a native text active under an enhancement policy write `provisional: allow`; no assertion is weakened or removed.
      Stop with status=blocked if the membership of a group cannot be read in a definer without a new right.
    acceptance:
      - "Named tests cover the scenarios \"Provisional text is not allowed\", \"Verification is required\", \"Required enhancement fails\", \"Ordinary approval does not override\", \"Override\", \"Queue is full\", \"Ended job leaves the text provisional\", \"Native text is accepted\", \"Native text after a promotion\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p28c-candidate-grants
    title: "Grants for evaluation of a candidate"
    depends_on: [p28b-publication-policy]
    complexity: S
    worker_level: strong
    worker_level_reason: "the row policy for unapproved text is a confidentiality boundary"
    touches:
      - src/knowledge_hub/migrations/0041_candidate_grants.sql
      - tests/integration/test_candidate_grants.py
      - tests/integration/test_rls_policies.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0041_candidate_grants.sql
      - tests/integration/test_candidate_grants.py
      - tests/integration/test_rls_policies.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0033_stage_builds.sql
      - src/knowledge_hub/migrations/0039_candidate_promotion.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/governance.md, and the named sections of docs/plans/163/plan.md
      Design: 3.9 (Candidate evaluation) and 3.3 (staged_chunks).
      1. 0041_candidate_grants.sql: kh.candidate_grant_put and kh.candidate_grant_revoke for kh_migrator (at most 168 hours, audited); kh.staged_visible and the select policy of kh.staged_chunks for kh_app; kh.candidate_findings (checks the grant or the approver); kh.candidate_evaluated (audit event only). A grant can name the build of an enhanced candidate or of a held native replacement.
      2. Tests: a grantee, another member of the group, a hub key, an administrator identity, an expired grant, a move, a withdrawal, each for both kinds of candidate.
      Stop with status=blocked if kh.staged_visible cannot see the state of a document without a new right.
    acceptance:
      - "Every case of step 2 runs for an enhanced and for a held native candidate"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p22b-raster-source
    title: "Evidence source for pictures, and the choice of source by format"
    depends_on: [p22-assessment]
    complexity: M
    touches:
      - src/kh_convert/evidence/raster.py
      - src/kh_convert/evidence/source.py
      - src/kh_convert/evidence/__init__.py
      - src/kh_convert/evidence/compare.py
      - src/kh_convert/evidence/derived.py
      - tests/support/raster_docs.py
      - tests/unit/test_evidence_raster_source.py
      - tests/unit/test_evidence_pdf_regression.py
      - tests/fixtures/evidence/pdf_measurements.json
      - tests/unit/test_evidence_derived.py
    edit:
      - src/kh_convert/evidence/raster.py
      - src/kh_convert/evidence/source.py
      - src/kh_convert/evidence/__init__.py
      - src/kh_convert/evidence/compare.py
      - src/kh_convert/evidence/derived.py
      - tests/support/raster_docs.py
      - tests/unit/test_evidence_raster_source.py
      - tests/unit/test_evidence_pdf_regression.py
      - tests/fixtures/evidence/pdf_measurements.json
      - tests/unit/test_evidence_derived.py
    read:
      - src/kh_convert/evidence/text.py
      - src/kh_convert/evidence/tables.py
      - src/kh_convert/settings.py
      - tests/support/native_docs.py
      - tests/support/layout_truth.py
      - tests/support/form_truth.py
      - tests/unit/test_evidence_content.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.18 (Sources, What stays with the limits), 3.9 (Checks), 3.5 (/v2/evidence). No check changes its result for a PDF.
      1. First, before any other edit: tests/unit/test_evidence_pdf_regression.py runs `kh_convert.evidence.execute(Source(pdf), document)` for layout_truth.PDF with native_docs.right(p) of every page and native_docs.wrong(...) of every class with the arguments that tests/unit/test_evidence_tables.py and tests/unit/test_evidence_content.py use, and for form_truth.PDF with native_docs.right(p, "form") of every page, with `text.read_area` replaced as tests/unit/test_evidence_content.py replaces it, and compares the wire form of every measurement with tests/fixtures/evidence/pdf_measurements.json. The file is written by the same test when the environment variable KH_WRITE_GOLDEN=1 is set, and is committed from the code as it is at the start of this phase. Commit these two files on their own first.
      2. source.py: SourcePage gains `origin: str = "text_layer"` and `marks: list[Mark]` (default empty; `Mark(box: Box, ink: float)`, a drawn box of control size and the share of dark pixels inside it) and the property `has_words` (`bool(self.words)`); `has_text_layer` becomes `bool(self.words) and self.origin == "text_layer"`. `Source` gains `kind = "pdf"`.
      3. raster.py: `RasterSource(data: bytes, sizes: Mapping[int, tuple[float, float]], settings: Any)` with `kind = "raster"`, `pages`, `data`, `cache`, `page(n) -> SourcePage | None` (read once) and `close()`. Pillow opens the picture with `Image.MAX_IMAGE_PIXELS = 100_000_000`; each frame of a TIFF is a page, at most `MAX_PAGES = 50` (the pages above give `truncated=True` pages without words); a picture Pillow cannot open, or one above the pixel cap, raises `SourceError("source_unreadable")` or `SourceError("source_too_large")`. `sizes` are the page sizes of the reading (`document.pages[n].size`); every box is scaled from pixels to them, origin top left. Each page: the image reduced so its longer side is at most 3000 pixels, grayscale, dark below 128; words from one call of Tesseract with TSV output per page (command `settings.tesseract_cmd`, languages `settings.ocr_lang`, `--tessdata-dir settings.tessdata_path` when that folder exists, the PNG on standard input, timeout 60 seconds, words with confidence below 0 dropped, at most `MAX_WORDS`), `origin="ocr"`; a Tesseract that cannot be started or times out leaves the page without words and sets `cache["ocr"] = "unavailable"`. Ruled lines: horizontal runs of dark pixels at least max(40 px, 4 % of the width) long, rows within 4 px joined into one `Rule`; vertical the same. Marks: squares whose side is between 6 and 24 points, made of four dark runs each covering at least 80 % of the side, none continuing more than 2 px beyond a corner; `ink` is the share of dark pixels inside, 2 px in from the sides; at most 2000 per page.
      4. evidence/__init__.py: `CONTENT_TYPES` maps application/pdf to `pdf`; image/png, image/jpeg, image/tiff to `raster`; the DOCX, PPTX and XLSX types of kh.required_checks and text/html to `markup`. `source_kind(content_type, data) -> str`: the bytes must fit the kind (`%PDF-` after leading white space; PNG, JPEG and TIFF signatures; `PK\x03\x04` for DOCX, PPTX and XLSX; HTML bytes that decode as UTF-8 or Latin-1), else `mismatch`; without a content type the kind is read from the bytes in that order (HTML when the first character after white space and a byte order mark is `<`), else `unknown`. The manifest keys `content_type` and `reading` go to `source.cache["content_type"]` and `source.cache["reading"]`. `MODULES` keeps its rows and gains the row `markup_checks` with the nine base checks of 3.9 in their order. `MODULES_FOR = {"pdf": ("tables", "controls", "text", "headings", "compare", "derived"), "raster": (the same), "markup": ("markup_checks", "compare", "derived")}`. `execute(source, document, other, derived, only, kind="pdf")` runs the modules of `MODULES_FOR[kind]`; a loaded module whose attribute `KINDS` (default `("pdf",)`) does not hold `kind` gives `not_run` with `source_kind_unsupported` for each of its checks; a missing module gives `not_installed` as today. run(): `pdf` as today; `raster` builds RasterSource with the page sizes of native0 and runs execute with `kind="raster"`; `markup` imports `kh_convert.evidence.markup.MarkupSource` (p22c adds it; a missing module gives `not_installed` for every base check and runs only `derived` with no source), builds it from the original and the content type and runs execute with `kind="markup"`; a `SourceError` of a picture or markup gives `not_run` with its code for every base check and runs `derived` with no source; `mismatch` and `unknown` give `source_mismatch` and `source_unknown` the same way. The answer of a PDF is unchanged.
      5. compare.py gets `KINDS = ("pdf", "raster", "markup")`, derived.py `KINDS = ("pdf", "raster", "markup")`; derived.py receives `source=None` for markup (it maps boxes only with a source that has pages). Nothing else in them changes.
      6. tests/support/raster_docs.py: `picture(name) -> bytes` (PNG drawn with Pillow at 150 dpi: a ruled table with a header row, a group row and a subtotal, a heading line, one marked and one empty check box of 12 points, a line of digits; `tiff` with two such frames; `jpeg`), `right(name) -> DoclingDocument` built with docling-core as native_docs builds a page (cells, headings, check box items with boxes in the page size of the picture), `wrong(name, fault)` with the faults `cell_lost`, `header_lost`, `tables_joined`, `subtotal_moved`, `control_flipped`, `control_missing`, `heading_in_table`, `digit_changed`, and `tsv(name) -> str`, the Tesseract TSV of the drawn truth for a fake engine.
      7. tests/unit/test_evidence_raster_source.py: words scaled to the reading's page size; the ruled lines and both marks found with ink above 0.15 and below 0.03; two TIFF pages; a missing Tesseract leaves the page without words and `cache["ocr"]`; the pixel cap gives `source_too_large`; a PNG sent as application/pdf gives `source_mismatch` for every base check and the derived checks still run; a raster source runs compare and derived and answers `source_kind_unsupported` for the other base checks (until p22e).
      8. tests/unit/test_evidence_derived.py: the test with the original `PK\x03\x04 no pdf` asserts that every base check has the wire status not_applicable and the derived checks pass; it no longer names the reason.
      Stop with status=blocked if step 1 cannot produce the same golden file twice in a row (name the measurement that changes), or if the golden test fails after step 2 to 5.
    acceptance:
      - "tests/unit/test_evidence_pdf_regression.py passes and tests/fixtures/evidence/pdf_measurements.json is committed before any change of src/kh_convert/evidence"
      - "tests/unit/test_evidence_raster_source.py covers words, ruled lines, marks, TIFF pages, a missing OCR engine, the pixel cap and the content type mismatch"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p22c-markup-source
    title: "Evidence source for Word, PowerPoint, Excel and HTML originals"
    depends_on: [p22-assessment]
    complexity: M
    touches:
      - src/kh_convert/evidence/markup.py
      - tests/support/markup_docs.py
      - tests/unit/test_evidence_markup_source.py
    edit:
      - src/kh_convert/evidence/markup.py
      - tests/support/markup_docs.py
      - tests/unit/test_evidence_markup_source.py
    read:
      - src/kh_convert/recognize.py
      - convert/requirements.txt
      - tests/support/native_docs.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.18 (Sources, What stays with the limits), 3.17 (no_form_controls for markup). No Docling backend is called: the reader is independent of them.
      1. markup.py: `MarkupSource(data: bytes, content_type: str)` with `kind = "markup"`, `format` (`docx`, `pptx`, `xlsx`, `html`), `data`, `cache`, and the lists `tables: list[MTable]`, `headings: list[MHeading]`, `units: list[MUnit]`, `controls: list[MControl]`, `pictures: int`. `MTable(index, rows: list[list[MCell]], header_rows: frozenset[int] | None, sheet: str | None)` (None: the source marks no header); `MCell(text, row, col, row_span, col_span)`, where a spanned cell repeats its text at every grid position it covers, as Docling's grid does; `MHeading(text, level, order)`; `MUnit(text, kind, order)` with kind `paragraph`, `list_item`, `cell`, `text_box`, `slide_text`, `sheet_cell` or `html_block`; `MControl(kind, state, hidden, order)` with kind `checkbox`, `radio`, `text`, `choice` or `other` and state `selected`, `unselected`, `unanswered` or `unknown`. Texts are NFKC with white space collapsed; they stay inside these objects and never leave the module in a measurement.
      2. Limits before any parser runs: for a zip, at most 2000 members, 64 MiB per member and 256 MiB in all after decompression, read from the zip's own directory and enforced while reading; at most 200000 cells; HTML at most 64 MiB. Above a limit: `SourceError("source_too_large")` (`kh_convert.evidence.source.SourceError`, as it is on the main branch); a zip or document that cannot be read: `SourceError("source_unreadable")`.
      3. DOCX with python-docx: the paragraphs and tables of the body in order, nested tables after their parent, text boxes (`w:txbxContent`) as `text_box` units; headings from the style's outline level or a style named `Heading N`, `Title` as level 0; header rows from `w:tblHeader`; spans from `w:gridSpan` and `w:vMerge`; controls from `w14:checkbox` in `w:sdt` (state from `w14:checked`), `w:ffData` (`w:checkBox` with `w:default` and `w:checked`, `w:textInput`, `w:ddList`) and the fields `FORMCHECKBOX`, `FORMTEXT`, `FORMDROPDOWN`; pictures: the image relationships of the main part. Page headers, footers, comments and notes are not read.
      4. PPTX with python-pptx: slides in order; a title placeholder is a heading of level 1; tables of graphic frames with the first row flag as header row and `gridSpan`/`rowSpan`; text frames as `slide_text` units; `p:control` elements as controls of kind `other`, state `unknown`; picture shapes counted.
      5. XLSX with openpyxl (`data_only=True`, not read only): visible sheets in order; each sheet name is a heading of level 1; every non-empty cell a `sheet_cell` unit; one MTable per sheet holding the used range with merged ranges as spans and the header rows of each defined table (`ws.tables`, `headerRowCount`); controls: one of kind `other`, state `unknown`, per member `xl/ctrlProps/*.xml` (its `checked` attribute gives the state of a check box) and per `<control>` element of a sheet; pictures: the members under `xl/media/`.
      6. HTML with beautifulsoup4 and `html.parser`: the body without `script`, `style`, `template`, `noscript` and elements with the `hidden` attribute; `h1` to `h6` as headings; tables with `th`-only rows and `thead` rows as header rows, `colspan` and `rowspan` as spans (each capped at 1000); block elements as `html_block` units; `input` (type checkbox, radio, hidden or other), `select` and `textarea` as controls, a hidden input with `hidden=True` and never its value; `img`, `svg`, `canvas`, `object` and `embed` counted as pictures.
      7. Check box glyphs of the text (U+2610 to U+2612, U+25A1) are counted in `glyphs: int`.
      8. tests/support/markup_docs.py: `original(name) -> bytes` builds, with python-docx, python-pptx, openpyxl and a literal HTML string, the fixtures `docx_table` (a table with a marked header row, a merged group row, a subtotal, two headings, digits in a paragraph), `docx_form` (the same with a check box content control and a legacy check box), `docx_picture` (a picture), `pptx_table`, `xlsx_table` (a defined table with a header row and a merged range), `xlsx_form` (a `xl/ctrlProps` member added by rewriting the zip), `html_table`, `html_form`; `truth(name)` is what the builder wrote; `right(name) -> DoclingDocument` converts the original with `docling.document_converter.DocumentConverter` restricted to its format (no model is needed for these formats); `wrong(name, fault)` edits a copy of `right` with the faults `cell_lost`, `cell_moved`, `header_lost`, `span_lost`, `tables_joined`, `control_flipped`, `control_missing`, `heading_level`, `text_as_heading`, `digit_changed`, `paragraph_lost`, `label_lost`.
      9. tests/unit/test_evidence_markup_source.py: for each fixture the parsed tables, header rows, spans, headings, units, controls, glyphs and pictures equal `truth(name)`; a hidden input is counted and its value is in no attribute of the source; each limit gives `source_too_large` (limits lowered by monkeypatch); a broken zip and a zip without the main part give `source_unreadable`; `right(name)` converts each fixture in under 10 seconds.
      Stop with status=blocked if `right(name)` needs a model download or a network, or if python-docx, python-pptx, openpyxl, beautifulsoup4 or defusedxml is not importable in .venv (name it; no dependency is added by this phase).
    acceptance:
      - "tests/unit/test_evidence_markup_source.py compares every fixture with its truth and covers each limit"
      - "grep -rn \"import docling.backend\" src/kh_convert/evidence/markup.py prints nothing"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p22d-markup-checks
    title: "Table, control, text and heading checks for markup originals"
    depends_on: [p22b-raster-source, p22c-markup-source]
    complexity: M
    touches:
      - src/kh_convert/evidence/markup_checks.py
      - tests/unit/test_evidence_markup_checks.py
    edit:
      - src/kh_convert/evidence/markup_checks.py
      - tests/unit/test_evidence_markup_checks.py
    read:
      - src/kh_convert/evidence/__init__.py
      - src/kh_convert/evidence/markup.py
      - src/kh_convert/evidence/tables.py
      - src/kh_convert/evidence/text.py
      - tests/support/markup_docs.py
      - tests/unit/test_evidence_pdf_regression.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.18 (the markup column of the applicability table; Not applicable and not run), 3.9 (Checks). Every check detects; none changes the document, and no rule names a document, a layout or a word list of one.
      1. markup_checks.py: `KINDS = ("markup",)`, `VERSION = 1`, `check(source: MarkupSource, document) -> list[Measurement]` with the nine base checks in the order of 3.9. The recognized side is read with `text.read(document)` and the document's TableItems (`data.grid`, `column_header`, `row_header`, `row_span`, `col_span`), section headers, titles, check box items and key-value items. Every item: reason, `page=None`, `box=None`, numbers (table index, row, column or order; never text). Texts are compared NFKC with white space collapsed.
      2. table_text_coverage: source tables are paired with recognized tables in order (XLSX: each recognized table is placed in the sheet grid at the offset where most of its cells equal the sheet's cells; no offset with at least half of its cells equal gives `table_not_in_source`); for each grid position a source text missing from the recognized cell is `cell_moved` when it stands at another position of the same recognized table and `cell_not_in_reading` otherwise; a recognized text where the source cell is empty is `cell_filled_in_reading`.
      3. table_header: only for a table whose `header_rows` is not None: a source header row without `column_header` cells is `header_not_recognized`, a `column_header` row that the source does not mark is `data_as_header`; a paragraph directly before a table with at most 8 tokens that holds a unit or period token (the token test of tables.py `_header`) is `unit_line_outside_table`.
      4. table_groups: a span of the source that the recognized cell does not have, or the other way, is `span_differs`; a source row with one text over all columns that is not one spanned recognized cell is `group_row_lost`.
      5. table_boundary: a different number of tables is `table_count_differs` (numbers: source, recognized); a recognized table that holds the rows of two consecutive source tables is `tables_joined`; a source table whose rows are in two recognized tables is `table_split`.
      6. table_alignment: `not_run` with `grid_from_source`, always (3.18: it does not apply to markup; the hub's table does not require it).
      7. control_state: source controls that are not hidden are paired with recognized check boxes and form items in order; `control_not_recognized`, `control_state_differs`, `control_unreadable` (kind `other` or state `unknown`); a source check box glyph whose unit lost it in the reading is `box_glyph_lost`; hidden controls are counted in the numbers of one item `hidden_controls` and never paired.
      8. label_value: a recognized table row with a value cell and an empty first cell where the source row has a label is `value_without_label`; a key-value item with an empty key is `value_without_label`.
      9. text_agreement: each source unit is looked up in the recognized texts; a unit of which fewer than half of the words of four or more letters are found is `source_text_not_in_reading`; a digit run of a unit that the recognized text of the document does not hold (counted, each found run used once) is `number_not_in_reading`; replacement, control or private-use characters in the recognized text that the source does not have are `unreadable_characters`. At most 20000 units; beyond that one item `units_not_read` with the numbers.
      10. heading_scope: a source heading whose text is no recognized heading is `heading_not_recognized`; a recognized heading whose text is a source paragraph without heading mark is `text_recognized_as_heading`, one that is a source table cell is `heading_in_table`; when two headings keep their order but the source levels go up and the recognized ones go down, or the other way, `heading_level_differs`.
      11. tests/unit/test_evidence_markup_checks.py: for every fixture of markup_docs, `right(name)` through `evidence.run` with its content type gives no item from any check, except the differences listed in `KNOWN_READING_DIFFERENCES` (a new constant of the test: format, check, reason and why, each proven by comparing the reading with `truth(name)`); every fault of `wrong(name, fault)` gives an item of its check: cell_lost and cell_moved table_text_coverage, header_lost table_header, span_lost table_groups, tables_joined table_boundary, control_flipped and control_missing control_state, heading_level and text_as_heading heading_scope, digit_changed and paragraph_lost text_agreement, label_lost label_value; table_alignment is `not_run` with `grid_from_source`; the derived checks run on markup with `source=None`; a hidden input value is in no output; no measurement holds a word of a fixture (the check of tests/unit/test_evidence_tables.py); tests/unit/test_evidence_pdf_regression.py still passes.
      Stop with status=blocked if a right fixture gives an item where the reading equals the truth and no rule can keep it clean while its wrong twin is found; name the fixture and the check.
    acceptance:
      - "One parametrized test covers every fault of markup_docs on every fixture that holds it, and every right fixture"
      - "tests/unit/test_evidence_pdf_regression.py passes unchanged"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p22e-raster-checks
    title: "Table, control, text and heading checks for pictures"
    depends_on: [p22b-raster-source]
    complexity: M
    touches:
      - src/kh_convert/evidence/tables.py
      - src/kh_convert/evidence/controls.py
      - src/kh_convert/evidence/text.py
      - src/kh_convert/evidence/headings.py
      - tests/unit/test_evidence_raster_checks.py
    edit:
      - src/kh_convert/evidence/tables.py
      - src/kh_convert/evidence/controls.py
      - src/kh_convert/evidence/text.py
      - src/kh_convert/evidence/headings.py
      - tests/unit/test_evidence_raster_checks.py
    read:
      - src/kh_convert/evidence/__init__.py
      - src/kh_convert/evidence/raster.py
      - src/kh_convert/evidence/source.py
      - tests/support/raster_docs.py
      - tests/unit/test_evidence_pdf_regression.py
      - tests/unit/test_evidence_content.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.18 (the picture columns of the applicability table, What stays with the limits), 3.9 (Checks). A PDF gives exactly the measurements of today (tests/unit/test_evidence_pdf_regression.py).
      1. tables.py, controls.py, text.py and headings.py get `KINDS = ("pdf", "raster")`. In tables.py, headings.py and the label_value part of controls.py every test of `has_text_layer` that decides whether words can be used becomes `has_words`; the reason of a page without words stays `no_text_layer` for a PDF page and is `no_ocr_words` for a raster page (`page.origin == "ocr"`). Their versions stay 1.
      2. controls.py control_state for a raster source: the recognized check boxes of the page (`text.read(document)` with their boxes) are paired with `page.marks` by overlap, or a mark that ends at most one mark width left of the control's box; a mark with ink of at least 0.15 is selected, at most 0.03 unselected, between the two `mark_unreadable`; `control_state_differs`, `control_not_recognized` (a mark without a recognized control), `control_without_mark` (a recognized control without a mark); a page without words or marks because it was not read gives `page_not_read`. The form field and widget part of control_state runs for a PDF only.
      3. text.py text_agreement for a raster source: runs only when the reading is independent of the OCR engine of the evidence: `source.cache["reading"]["pipeline"] == "vlm"`, or its `ocr_engine` is a string other than `tesseract`; otherwise `not_run` with `ocr_not_independent`, and without `reading` `not_run` with `reading_unknown`. When it runs: the OCR words of the page are grouped into lines (word centres within half a line height); a digit run of an OCR line that the recognized page does not hold (each held run used once) is `ocr_number_not_in_reading` with the line's box; replacement, control or private-use characters in the recognized text are `unreadable_characters`; pages of the source that were not read give one item `areas_not_read` with the numbers. `cache["ocr"] == "unavailable"` gives `not_run` with `ocr_unavailable`. The PDF path and `read_area` are not changed.
      4. tests/unit/test_evidence_raster_checks.py with the pictures of raster_docs and their `tsv` as the fake Tesseract: `right(name)` gives no item from any check with `reading = {"pipeline": "vlm", "ocr_engine": null}`; with `{"pipeline": "standard", "ocr_engine": "tesseract"}` the same except text_agreement, which is `not_run` with `ocr_not_independent`; each fault gives an item of its check: cell_lost table_text_coverage, header_lost table_header, tables_joined table_boundary, subtotal_moved table_alignment, control_flipped and control_missing control_state, heading_in_table heading_scope, digit_changed text_agreement (vlm reading); a picture without OCR words gives `no_ocr_words` for the word checks; tests/unit/test_evidence_pdf_regression.py passes.
      Stop with status=blocked if the golden PDF test changes, or if a right picture cannot stay clean while its wrong twin is found; name the pair.
    acceptance:
      - "One parametrized test covers every fault of raster_docs and every right picture with both readings"
      - "tests/unit/test_evidence_pdf_regression.py passes unchanged"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p28d-source-facts
    title: "Measure the source facts of a text layer and of form controls"
    depends_on: [p22d-markup-checks, p22e-raster-checks]
    complexity: M
    touches:
      - src/kh_convert/evidence/facts.py
      - src/kh_convert/evidence/__init__.py
      - src/kh_convert/evidence/controls.py
      - src/knowledge_hub/processing/contract_v2.py
      - tests/unit/test_evidence_facts.py
      - tests/unit/test_processing_contract.py
    edit:
      - src/kh_convert/evidence/facts.py
      - src/kh_convert/evidence/__init__.py
      - src/kh_convert/evidence/controls.py
      - src/knowledge_hub/processing/contract_v2.py
      - tests/unit/test_evidence_facts.py
      - tests/unit/test_processing_contract.py
    read:
      - src/kh_convert/evidence/text.py
      - src/kh_convert/evidence/source.py
      - src/kh_convert/evidence/raster.py
      - src/kh_convert/evidence/markup.py
      - src/kh_convert/symbol_fonts.py
      - tests/support/native_docs.py
      - tests/support/layout_truth.py
      - tests/support/form_truth.py
      - tests/support/raster_docs.py
      - tests/support/markup_docs.py
      - tests/unit/test_evidence_content.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.17 (States, source_text_layer, no_form_controls, On the wire). The facts change no measurement and no verdict.
      1. controls.py: a public `form_inventory(source: Source) -> FormInventory(fields: int, widgets: int, hidden: int, readable: bool)` from the same pypdfium2 reading that control_state uses (no second reading of a different kind), and a public `drawn_boxes(source, number) -> int` counting the squares of control size that control_state finds on a page. control_state gives the same measurements as before (golden test).
      2. facts.py: `VERSIONS = {"source_text_layer": 1, "no_form_controls": 1}`, `MAX_FACT_AREAS = 200`, `MAX_PAGES = 2000`, `BOX_GLYPHS` (U+2610, U+2611, U+2612, U+25A1, U+2713 to U+2718) and the check box glyphs of `symbol_fonts.py`; `facts(source, document, measurements) -> list[Fact]` with `Fact(fact, version, state, reason, pages: tuple[FactPage, ...], numbers: tuple[float, ...])` and `FactPage(page, state, reason)`, each with `wire()`. It implements the two tables of 3.17 exactly, in the order of their columns; the reason of the document is that of the first page that decides it. For a PDF the text layer of a page is judged from `text.line_readings(source, document)` (the lines of text_agreement, read once) and, for each page without a read line, one more `text.read_area` of its longest line, at most MAX_FACT_AREAS; a page above MAX_PAGES makes the document `unknown` with `pages_truncated` unless a page is `disproven`. A page of the original that the reading does not have counts as `unknown` with `page_not_in_reading`. The recognized controls are the check box items and the form items of the reading (`text.read(document)`).
      3. evidence/__init__.py run(): after the measurements, `facts` of the source kind (pdf, raster, markup; a source that could not be built gives both facts `unknown` with its code, `source_text_layer` of a picture excepted, which is `disproven` with `raster_source`), validated by `validate_facts` (keys exactly fact, version, state, reason, pages, numbers; codes by CODE; states of 3.17; at most MAX_PAGES pages and 20 numbers), in the answer as `facts`.
      4. contract_v2.py: `FactPage(_Strict)` with `page: Page`, `state: Literal["confirmed", "disproven", "unknown", "not_applicable"]`, `reason: Code | None`; `SourceFact(_Strict)` with `fact: Code`, `version: int` (1 to 10000), `state` (the same literal), `reason: Code | None`, `pages: list[FactPage]` (at most 2000), `numbers: list[float]` (at most 20); `EvidenceV2.facts: list[SourceFact] = Field(default=[], max_length=10)`. An answer without `facts` stays valid.
      5. tests/unit/test_evidence_facts.py, with read_area replaced as in test_evidence_content.py: the form corpus gives `no_form_controls` disproven with `form_field`; a PDF made of the layout corpus pages without check boxes (pypdfium2 `import_pages` into a new document in the test) with an agreeing fake OCR gives `source_text_layer` confirmed and `no_form_controls` confirmed; the same PDF with a reading that has a check box item gives `recognized_control`; page 20 with its digits swapped gives `source_text_layer` unknown with `text_layer_doubted`; a page without words with a reading full of text gives `disproven` with `no_text_layer` (never confirmed); a scanned page with a reading without controls gives `no_form_controls` unknown with `page_without_text_layer`; a missing OCR engine gives `unknown` with `ocr_unavailable`; MAX_FACT_AREAS lowered to 1 gives `page_not_compared`; pictures give `source_text_layer` disproven `raster_source` and `no_form_controls` unknown `raster_source`, or disproven `drawn_box` for the picture with check boxes; `docx_table` and `html_table` give `no_form_controls` confirmed and `source_text_layer` not_applicable `no_pages`, `docx_form`, `xlsx_form` and `html_form` disproven `form_field`, `docx_picture` unknown `pictures_present`; a broken zip gives both `unknown` with `source_unreadable`. No fact holds a word (the same check as for measurements).
      6. tests/unit/test_processing_contract.py: an answer with facts parses; an unknown state, a text in a reason and 2001 pages are refused; an answer without facts parses.
      Stop with status=blocked if a fact can only be confirmed from the text of the reading, or if the golden PDF test changes.
    acceptance:
      - "tests/unit/test_evidence_facts.py covers every state and reason of the two tables of 3.17 that a synthetic fixture can produce"
      - "tests/unit/test_evidence_pdf_regression.py passes unchanged"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p22g-derive-version
    title: "A derive version in the derived fingerprint"
    depends_on: [p22-assessment]
    complexity: S
    touches:
      - src/kh_convert/profiles/resolve.py
      - src/kh_convert/derive.py
      - tests/unit/test_profile_resolve.py
    edit:
      - src/kh_convert/profiles/resolve.py
      - src/kh_convert/derive.py
      - tests/unit/test_profile_resolve.py
    read:
      - tests/unit/test_fingerprints.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.18 (Derive version), 3.4 (derived fingerprint).
      1. resolve.py: below `NORMALIZATION_VERSION = 1` add `DERIVE_VERSION = 1  # raised with every change of what derive.py writes (plan 163, 3.18)` and the key `"derive_version": DERIVE_VERSION` in the derived input, after `normalization_version`. The legacy derived input (`{"legacy": True}`) does not change.
      2. derive.py: in the module docstring add the sentence "Any change of the Markdown or of the chunk file this module writes raises `profiles.resolve.DERIVE_VERSION` in the same commit (plan 163, 3.18)." No code changes.
      3. tests/unit/test_profile_resolve.py: the derived input holds `derive_version` equal to `DERIVE_VERSION`; a monkeypatched `DERIVE_VERSION = 2` changes the derived input and not the recognition input.
      Stop with status=blocked if a test outside this phase's files fails because it holds a fixed derived fingerprint; name it.
    acceptance:
      - "grep -n \"derive_version\" src/kh_convert/profiles/resolve.py prints the key"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p22f-formats-checkpoint
    title: "Checkpoint 3: format-aware evidence and source facts in the real image"
    depends_on: [p22d-markup-checks, p22e-raster-checks, p28d-source-facts, p22g-derive-version]
    complexity: M
    touches:
      - convert/checkpoints.json
      - scripts/checkpoint_extra.sh
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest_stages.py
      - tests/unit/test_selftest_stages.py
      - tests/unit/test_convert_checkpoints.py
      - Dockerfile.convert
      - .github/workflows/converter-checkpoint.yml
      - src/kh_convert/evidence/__init__.py
      - src/kh_convert/evidence/source.py
      - src/kh_convert/evidence/raster.py
      - src/kh_convert/evidence/markup.py
      - src/kh_convert/evidence/markup_checks.py
      - src/kh_convert/evidence/facts.py
      - src/kh_convert/evidence/tables.py
      - src/kh_convert/evidence/controls.py
      - src/kh_convert/evidence/text.py
      - src/kh_convert/evidence/headings.py
      - tests/support/raster_docs.py
      - tests/support/markup_docs.py
    edit:
      - convert/checkpoints.json
      - scripts/checkpoint_extra.sh
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest_stages.py
      - tests/unit/test_selftest_stages.py
      - tests/unit/test_convert_checkpoints.py
      - Dockerfile.convert
      - .github/workflows/converter-checkpoint.yml
      - src/kh_convert/evidence/__init__.py
      - src/kh_convert/evidence/source.py
      - src/kh_convert/evidence/raster.py
      - src/kh_convert/evidence/markup.py
      - src/kh_convert/evidence/markup_checks.py
      - src/kh_convert/evidence/facts.py
      - src/kh_convert/evidence/tables.py
      - src/kh_convert/evidence/controls.py
      - src/kh_convert/evidence/text.py
      - src/kh_convert/evidence/headings.py
      - tests/support/raster_docs.py
      - tests/support/markup_docs.py
    read:
      - convert/requirements.txt
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/architecture/release.md, and the named sections of docs/plans/163/plan.md
      Design: section 4 (Real image checkpoints), 3.17, 3.18. The branch of this phase ends in `-checkpoint`, so converter-checkpoint.yml runs for it.
      1. selftest_stages.py: `APPLICABLE_V2`, the applicability table of 3.18 as data (content type and pipeline to applicable checks, and to not applicable checks with their reasons). The stage self-test also builds in the image, with the libraries the image has, the fixtures of tests/support/raster_docs.py and tests/support/markup_docs.py (their builder code moves into selftest_stages.py as data and functions; the two support modules import it from there), runs recognize with native-standard (pictures with the real layout models and Tesseract; markup with the simple pipeline), derive and evidence with the manifest keys `content_type` and `reading`, and checks: every applicable check of APPLICABLE_V2 ran (wire status other than not_applicable), except `EXPECTED_NOT_RUN = {("image/*", "standard", "text_agreement"): "ocr_not_independent"}`; a wrong value without an item is a fault as in p14b; the facts have the states that 3.17 gives for each fixture, where the real OCR may turn a `confirmed` text layer into `unknown` (`text_layer_doubted`), which the report lists by page. It prints numbers and codes, never text.
      2. scripts/checkpoint_extra.sh runs it with --network none after the present stage self-test.
      3. Push, wait for the run of exactly your commit and correct faults as in p1b steps 1, 2 and 5, only in the files of this phase. A correction never makes a check not applicable, never adds an entry to EXPECTED_NOT_RUN and never names a fixture in a rule; a check that cannot be made reliable on a format answers `not_run` with a reason, and the report says so as a limitation.
      4. Add checkpoint 3 (this run) to convert/checkpoints.json with seconds and peak memory per format and stage; test_convert_checkpoints.py accepts four checkpoints, in the order p1b, p14b, p22f, p32b.
      5. test_selftest_stages.py: APPLICABLE_V2 holds every known check for every row, either applicable or not applicable with a reason; the comparison code fails on a not run applicable check that is not in EXPECTED_NOT_RUN.
      Stop with status=blocked as in p1b, or if a format needs a network or a model that convert/models.json does not pin.
    acceptance:
      - "convert/checkpoints.json names a successful run of checkpoint 3 with DOCX, PPTX, XLSX, HTML, PNG, JPEG and TIFF originals"
      - "The report lists every limitation found in the real image by format, check and reason"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p28e-source-facts-store
    title: "Store the source facts and let the further conditions read them"
    depends_on: [p28c-candidate-grants, p28d-source-facts, p27-enhancement-route]
    complexity: M
    worker_level: strong
    worker_level_reason: "decides which further conditions of an automatic promotion are met"
    touches:
      - src/knowledge_hub/migrations/0042_source_facts.sql
      - src/knowledge_hub/processing/stages.py
      - src/knowledge_hub/processing/stage_client.py
      - src/knowledge_hub/processing/assessment.py
      - tests/support/fake_stages.py
      - tests/integration/test_source_facts.py
      - tests/integration/test_promotion_eligibility.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/unit/test_stage_client.py
    edit:
      - src/knowledge_hub/migrations/0042_source_facts.sql
      - src/knowledge_hub/processing/stages.py
      - src/knowledge_hub/processing/stage_client.py
      - src/knowledge_hub/processing/assessment.py
      - tests/support/fake_stages.py
      - tests/integration/test_source_facts.py
      - tests/integration/test_promotion_eligibility.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/unit/test_stage_client.py
    read:
      - src/knowledge_hub/migrations/0032_processing_stages.sql
      - src/knowledge_hub/migrations/0038_promotion_eligibility.sql
      - src/knowledge_hub/migrations/0041_candidate_grants.sql
      - src/knowledge_hub/processing/contract_v2.py
      - tests/integration/test_assessment_store.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/governance.md, docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.17 (Storage, Collection, Eligibility), 3.3, 3.9 (Further conditions). Pattern commits: 1ff7054 (p28a) for the function and its tests, 35680eb (p22) for ensure_assessment.
      1. 0042_source_facts.sql: `kh.fact_versions (fact text PRIMARY KEY, version int NOT NULL CHECK (version >= 1))` with the rows (`source_text_layer`, 1) and (`no_form_controls`, 1); `kh.source_facts` with the columns of 3.17 (`state` CHECK in confirmed, disproven, unknown, not_applicable; `reason` NULL or matching `^[a-z][a-z0-9_]{0,63}$`; `pages` and `numbers` jsonb arrays), `document_id` REFERENCES kh.documents ON DELETE CASCADE, `recognition_id` REFERENCES kh.recognitions ON DELETE CASCADE, unique `(document_id, result_id, sha256, fact, version)`; the guard trigger `kh.source_facts_guard` (SECURITY DEFINER, as kh.assessments_guard of 0032): no UPDATE; DELETE only when the recognition is gone; INSERT only when the recognition exists, is of `document_id`, is `succeeded` or `partial`, its `result_id` and `sha256` equal the row's, and the fact and version are a row of kh.fact_versions, else error 23514. FORCE ROW LEVEL SECURITY and the rights of 3.3 and 3.17 (kh_migrator_all; kh_indexer select and insert on kh.source_facts, select on kh.fact_versions; kh_app select on kh.source_facts only for a row whose document's active rendition has a recognition with the row's result_id and the row's sha256; nothing else for any role, PUBLIC revoked).
      2. The same migration: kh.auto_eligibility copied from its newest definition (`grep -l "FUNCTION kh.auto_eligibility" src/knowledge_hub/migrations/*.sql | sort | tail -1`), with only the branch of `source_text_layer` and `no_form_controls` replaced: the name is unmet unless a row of kh.source_facts exists with `document_id = rn.document_id`, `result_id = rec.result_id`, `sha256 = rn.sha256`, the fact, the version of kh.fact_versions for it and `state = 'confirmed'`; a null recognition or result is unmet. The comment block at its head says so. EXECUTE stays revoked from PUBLIC.
      3. assessment.py: `FACT_VERSIONS = {"source_text_layer": 1, "no_form_controls": 1}` and `FACT_STATES`.
      4. stage_client.py: `evidence(..., content_type: str | None = None, reading: dict[str, Any] | None = None)` puts both into the manifest when given.
      5. stages.py ensure_assessment: sends `content_type=ctx.content_type` and `reading = {"pipeline": <the pipeline it already computes>, "ocr_engine": <effective.recognition.options.ocr_options.kind of the rendition's recognition, else None>}`; stores the facts of the answer whose name and version are in FACT_VERSIONS, in the transaction of the assessment row, `ON CONFLICT DO NOTHING`, and logs the names of the others; a found assessment row is returned without a converter call only when both facts of FACT_VERSIONS exist for the rendition's document, result and original; otherwise evidence runs, the found assessment row stays, and only the facts are stored. A busy, unreachable or refused stage and an answer with other hashes store no fact.
      6. tests/support/fake_stages.py: the fake evidence answers with the facts it is given (default: both `confirmed`).
      7. tests/integration/test_source_facts.py: the guard (update refused; a row for another document, another result, another original, a failed recognition, an unknown fact and an old version refused; deletion with the recognition and with a purge); kh_app sees the facts of the active rendition only and kh_bi none; with `auto_requires` [source_text_layer], [no_form_controls] and both, and all fixed conditions met: confirmed facts give an empty list; each of disproven, unknown, not_applicable, no row, a row of another attempt's result, a row of another document with the same original, and a row of version 1 after the test (as migrator) sets kh.fact_versions to 2, gives exactly the name; the fixed codes stay in every answer; a rendition assessed before this migration (assessment row, no fact) is unmet until `kh processing reassess`, which stores the facts without a new recognition, derivation or assessment row; a stage that is unavailable stores no fact.
      8. tests/integration/test_promotion_eligibility.py: the test that expects both names always unmet now expects them unmet without a confirmed fact and met with one.
      9. tests/unit/test_stage_client.py: the manifest holds `content_type` and `reading` when given and neither when not.
      10. test_migrate_runner.py and test_migration_0017.py: the new migration counted as the earlier phases did.
      Stop with status=blocked if a fact cannot be bound to the exact result and original from stored rows, or if a definer of 0039 to 0041 replaced kh.auto_eligibility in a way that the copy would undo (name the migration).
    acceptance:
      - "Named tests cover the scenarios \"Text layer of every page\", \"No form controls\", \"Facts bound to one result\", \"Results without facts\" of document-enhancement"
      - "No role can execute kh.auto_eligibility; kh_bi and PUBLIC have no right on kh.source_facts or kh.fact_versions"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p22h-quality-version-2
    title: "Quality version 2: the check set per format and pipeline"
    depends_on: [p28e-source-facts-store, p22f-formats-checkpoint]
    complexity: M
    worker_level: strong
    worker_level_reason: "the required checks decide what clear means and whether an automatic promotion has its evidence"
    touches:
      - src/knowledge_hub/migrations/0043_format_assessment.sql
      - src/knowledge_hub/processing/assessment.py
      - src/knowledge_hub/admin/processing_cmd.py
      - tests/support/fake_stages.py
      - tests/unit/test_assessment.py
      - tests/unit/test_processing_cmd.py
      - tests/integration/test_assessment_store.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    edit:
      - src/knowledge_hub/migrations/0043_format_assessment.sql
      - src/knowledge_hub/processing/assessment.py
      - src/knowledge_hub/admin/processing_cmd.py
      - tests/support/fake_stages.py
      - tests/unit/test_assessment.py
      - tests/unit/test_processing_cmd.py
      - tests/integration/test_assessment_store.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
    read:
      - src/knowledge_hub/migrations/0032_processing_stages.sql
      - src/knowledge_hub/migrations/0042_source_facts.sql
      - src/knowledge_hub/processing/stages.py
      - src/kh_convert/selftest_stages.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.18 (Applicability, Not applicable and not run, Existing rows), 3.9 (verdict).
      1. 0043_format_assessment.sql: `ALTER TABLE kh.required_checks ADD COLUMN not_applicable jsonb NOT NULL DEFAULT '{}'` with the constraints `jsonb_typeof(not_applicable) = 'object'` and `NOT (not_applicable ?| checks)`; the rows of quality version 2 for the twelve (content type, pipeline) pairs of version 1, from the table of 3.18: PDF as version 1 (standard with `{"cross_recognition": "no_second_reading"}`); pictures with all nine base checks and the derived ones, vlm with cross_recognition, standard with `{"cross_recognition": "no_second_reading"}`; DOCX, PPTX, XLSX and HTML simple with the base checks except table_alignment and the derived ones, and `{"table_alignment": "grid_from_source", "cross_recognition": "no_second_reading"}`. No assessment is changed or added.
      2. assessment.py: `QUALITY_VERSION = 2`; `APPLICABLE` and a new `NOT_APPLICABLE` (same keys, check to reason) equal to the rows of version 2; `not_applicable_checks(content_type, pipeline) -> Mapping[str, str]`; CHECK_VERSIONS and the verdict rules stay; a converter answer `not_applicable` for an applicable check stays not run with its reason.
      3. processing_cmd.py: `kh processing effective` prints for the profile's content type and pipeline `checks: {applicable: [...], not_applicable: {check: reason}}` of QUALITY_VERSION, also in `--json`.
      4. tests/support/fake_stages.py: the fake evidence measures the checks of APPLICABLE for the content type it is given.
      5. tests/unit/test_assessment.py: every known check is, for each row of version 2, applicable or not applicable with a reason, never both; the PDF rows equal version 1; APPLICABLE equals `kh_convert.selftest_stages.APPLICABLE_V2`; for DOCX, PPTX, XLSX, HTML, PNG vlm and PDF, measurements of every applicable check without an item give clear; each applicable check answered `not_applicable` with `grid_from_source`, `source_kind_unsupported`, `ocr_not_independent` or `no_ocr_words` gives uncertain with `incomplete_checks` and that reason; PNG standard with text_agreement `ocr_not_independent` is uncertain; a table_alignment measurement with a finding on a DOCX is kept and makes it uncertain.
      6. tests/integration/test_assessment_store.py: the rows of version 2 equal APPLICABLE and NOT_APPLICABLE; an assessment of version 1 made before 0043 gives `evidence_stale` in kh.auto_eligibility after it and is still returned by the read of the rendition's assessment; `kh processing reassess` adds a version 2 row and calls neither recognize nor derive; a DOCX and a PNG (vlm) rendition reach clear with the fake evidence; scenarios "Office document and HTML", "Picture", "Inapplicable and not run", "Existing assessments after the new check set".
      7. tests/unit/test_processing_cmd.py: the two lists for a PDF, a DOCX and a PNG profile.
      8. test_migrate_runner.py and test_migration_0017.py: the new migration counted.
      Stop with status=blocked if a row of version 2 would list a check as not applicable that 3.18 does not, or if the PDF rows differ from version 1.
    acceptance:
      - "Named tests cover the scenarios \"Office document and HTML\", \"Picture\", \"Inapplicable and not run\", \"Existing assessments after the new check set\" of document-indexing"
      - "The PDF rows of quality version 2 equal those of version 1 (test)"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p29-retrieval-fields
    title: "Show doubt in search, reads and citations"
    depends_on: [p28c-candidate-grants, p2-layout-corpus]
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
      - src/knowledge_hub/migrations/0040_publication_policy.sql
      - tests/integration/test_search_leaks.py
      - tests/support/layout_truth.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/architecture/ai-consumption.md, docs/architecture/design.md (Search), and the named sections of docs/plans/163/plan.md
      Design: 3.11.
      1. sql.py and snippet.py: assessment, assessment_reasons (at most five), recognition, provisional (from kh.provisional of 0040) and form_uncertain for each hit; the newest assessment of the chunk's rendition is joined, and the findings whose page and box touch the chunk are reported on that hit, before the snippet is cut; a finding without a page (Word, PowerPoint, Excel and HTML originals have none, 3.18) is reported on every hit of its rendition; `build_search_query(filters, builds=None)` as in 3.9 with builds unused by the tools.
      2. tools/search.py and tools/docs.py: the same fields for hits, sections and whole reads; null for records, datasets and authored text; "not_assessed" without a row. Values that exist keep their names and meaning.
      3. The server instructions gain two sentences: what uncertain asks of the reader (say so and point to the page) and that clear means only that the stated checks found nothing.
      4. api/models.py (its answers forbid unknown fields) gets the fields; then `.venv/bin/kh api openapi --which hub --out web/openapi.json` and `npm --prefix web run gen:api`.
      5. Tests with raw MCP calls: fixed queries on the seeded layout corpus with ranked hits; a doubt beside the hit; a cut snippet; a hit in the third chunk of a table without headings, with the notice cut away, still says `header_unknown`; a finding of a derived check reaches its chunk; findings of another derivation are not shown; section and whole read; citation page and link; the governing edition ranks above the reference edition; selected and general benefit stay apart; after a reassess the hit shows the new reason without a new build; the size in bytes and tokens of each answer is recorded in the test output; no key of the truth files is in an index. Normal search and read never name kh.staged_chunks and find nothing of an enhanced candidate or of a held native replacement.
      Stop with status=blocked if the client limit in ai-consumption.md is exceeded by the new fields.
    acceptance:
      - "Named tests cover the scenarios \"Provisional text is allowed\", \"Normal search\", \"Uncertain passage\", \"Table without headings in an answer\", \"Old extraction\", \"Uncertain control\", \"Clear is explained\""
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
      1. enhancement/worker.py: a lane that runs only with KH_WORKERS and an enhancement address; asks /v2/ready before a claim; calls queue.admit_refused every 15 minutes and after each finished run; reads the same verified original; runs recognize, derive and evidence on the enhancement instance, then build; the native rows are not touched.
      2. Each heartbeat (30 seconds) and the store of the result repeat route_allowed and check the document's state, original and policy; then the lease is renewed. A change, or a database that cannot be read, calls cancel and stores nothing. The row is `unconfirmed` before the first request can leave and `completed` only when the finished answer counts as many full answers as requests; `converter_child` is `terminated` only on the converter's own statement. An inference error while /v2/ready is false means wait_for_runtime and stores nothing.
      3. When the build of an enhanced rendition is ready, in the lane or in a later build_index job, call auto.try_promote(rendition_id) and never kh.rendition_ready.
      4. Deps in mcp/server.py gains `enhancement_worker: Any = None`; deps.py builds it, app.py runs it. Register the command in admin/cli.py and add `enhancement` to admin_commands in cli.py.
      5. Tests: a cancel whose converter answers `terminated` while the fake model server still computes: child terminated, upstream unconfirmed; an unreachable converter: child unknown; both recognitions with their own identity and the native hash equal; worker death and take-over; cancel; a new original meanwhile; the runtime dies on page 2; withdrawal during the run; a policy with auto promotes without a person, also after an embedding outage in between, and one with review promotes nothing; native conversion continues while the queue waits or is paused; the worker is killed while pages are sent and the group is marked local-only: no page arrives after the lease; the same with an unreachable database.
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
      - src/knowledge_hub/migrations/0041_candidate_grants.sql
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
      1. config.py `converter.enhancement`: enabled (false), endpoint, model, router (none|bifrost), router_local_only, upstream (endpoint, ca_file; required with a router), confidential (false), confidential_endpoints, same_host, ca_file, groups, max_image_bytes, timeout_seconds; every incomplete or public combination is refused with its key; http only for the three host names of 3.10.
      2. render.py: the security file of the enhancement converter (the native one gets none, its built-in default forbids sends_pages), the hub's route file with every condition of 3.10, the gate's environment, the prompt hash list from the granite-full preset; the enhancement address and token are never written to local.env.
      3. compose.yaml: services kh-convert-enhance and kh-docvlm-gate in the profile `enhancement`; networks convert-enhance, docvlm (internal) and docvlm-out; read-only root, no capabilities, limits as the present converter and gate; the gate has `extra_hosts: host.docker.internal:host-gateway`; separate secrets for both tokens and the key.
      4. khctl: both tokens go to RECREATABLE_SECRETS, the endpoint key to EXTERNAL_SECRETS; an upgrade of an installation without them passes.
      5. Tests on the rendered files: disabled gives the same output as before; the two converters share no network and no secret; only the gate is on docvlm-out; the hub is not on docvlm; local.env holds none of the new keys; the default model name is not in the product (the example uses a placeholder).
      Stop with status=blocked if the golden files of the disabled case change.
    acceptance:
      - "Named tests cover the scenarios \"Disabled\""
      - "The rendered output without enhancement equals the output of main"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p32-enhancement-check
    title: "Check the endpoint before confidential use"
    depends_on: [p31-gate-distribution, p27b-enhancement-lane, p28e-source-facts-store]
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
      3. khctl first runs docvlm_gate.check_upstream from the gate's network when a router is configured. `kh enhancement check` calls the probe and stores both results with kh.enhancement_probe_put; `khctl enhancement check` runs that command; status prints `enhancement: ready|waiting|probe needed|off`.
      4. The probe expires after 30 days or when the hash changes; route_allowed then answers probe_invalid.
      5. Tests: a good fake; special tokens removed; a cut answer; with a router a failed check of the second hop; another model; a changed endpoint or key after a pass (probe_invalid without a new probe); an expired probe; the token of one service is refused by the other.
      Stop with status=blocked if the gate's readiness answer has no configuration hash.
    acceptance:
      - "Named tests cover the scenarios \"Separation\", \"Endpoint check\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p32b-enhancement-checkpoint
    title: "Checkpoint 4: the protected route, the shipped services, and the assessment of candidates with real images"
    depends_on: [p32-enhancement-check, p14b-stages-checkpoint, p22f-formats-checkpoint, p22h-quality-version-2]
    complexity: M
    worker_level: strong
    worker_level_reason: "proves the only supported way for confidential pages to another machine"
    touches:
      - deploy/model-host/Caddyfile
      - scripts/ci_enhancement_route.sh
      - scripts/checkpoint_extra.sh
      - scripts/fake_model_server.py
      - convert/checkpoints.json
      - tests/fixtures/distribution/deployment.enhancement.yaml
      - tests/unit/test_model_host_example.py
      - tests/unit/test_convert_checkpoints.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/khctl
      - src/kh_convert/probe.py
      - src/knowledge_hub/docvlm_gate/upstream.py
      - src/knowledge_hub/docvlm_gate/check_upstream.py
      - .github/workflows/converter-checkpoint.yml
    edit:
      - deploy/model-host/Caddyfile
      - scripts/ci_enhancement_route.sh
      - scripts/checkpoint_extra.sh
      - scripts/fake_model_server.py
      - convert/checkpoints.json
      - tests/fixtures/distribution/deployment.enhancement.yaml
      - tests/unit/test_model_host_example.py
      - tests/unit/test_convert_checkpoints.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/khctl
      - src/kh_convert/probe.py
      - src/knowledge_hub/docvlm_gate/upstream.py
      - src/knowledge_hub/docvlm_gate/check_upstream.py
      - .github/workflows/converter-checkpoint.yml
    read:
      - scripts/ci_distribution.sh
      - scripts/ci_distribution_upgrade.sh
      - src/knowledge_hub/docvlm_gate/settings.py
      - src/knowledge_hub/migrations/0042_source_facts.sql
      - src/knowledge_hub/migrations/0043_format_assessment.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/guides/local-confidential.md, docs/reference/distribution.md, and the named sections of docs/plans/163/plan.md
      Design: 3.10 (Two machines), 3.17, 3.18 and section 4 (Real image checkpoints).
      1. deploy/model-host/Caddyfile: the TLS proxy of 3.10 with places for the address, certificate and key file; the key is read from a file, no body is logged, only the loopback address is a target.
      2. scripts/fake_model_server.py (standard library): the two routes a model server needs, answers DocLang for the synthetic page, can be slow, cut its answer or drop the special tokens.
      3. scripts/ci_enhancement_route.sh: makes a throwaway authority; starts the fake model server and the proxy with exactly that Caddyfile (image pinned by digest) in a network of their own, as the second machine; installs the real stack with enhancement on; runs `khctl enhancement check` and enhances one synthetic PDF. Both routes of 3.10 run, the router as a small stand-in that uses the second hop. Then each of these must be refused with its code and without a request for a page: http to the other machine, with and without `same_host: true`, a wrong authority, a missing key, a model server without a key check behind the router, a changed endpoint after the check. A cancel during a slow answer must report child terminated and upstream unconfirmed. After the enhancement of the synthetic PDF, and of one synthetic PNG of the stage self-test, the script reads the database with psql in the postgres container, as scripts/ci_distribution_upgrade.sh does, and requires for each candidate: an assessment of quality version 2 that lists every check of kh.required_checks for its content type and the pipeline vlm and none of them `not_run`; both rows of kh.source_facts with the version of kh.fact_versions, bound to the candidate's result and original (for the PNG `source_text_layer` is `disproven` with `raster_source`); and kh.auto_eligibility for a policy with `auto_requires` [source_text_layer, no_form_controls] names no fixed condition that the fake model's answer does not explain and names each of the two further conditions exactly when its fact is not `confirmed`.
      4. checkpoint_extra.sh runs the script on amd64 after the stage self-test. Push, wait and correct as in p1b steps 1, 2 and 5; add checkpoint 4 to convert/checkpoints.json.
      5. test_model_host_example.py checks the example without Docker: TLS on, key required, loopback target, no body log.
      Stop with status=blocked as in p1b.
    acceptance:
      - "Named tests cover the scenarios \"Two machines\", \"Plain text to another machine\""
      - "convert/checkpoints.json names a successful run of the shipped enhancement services with the real converter image"
      - "The run of checkpoint 4 shows the quality version 2 assessment and both source facts of the PDF and the PNG candidate"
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
      3. Tests: a reader gets no sign of an enhanced candidate or of a held native replacement in any route (each test runs for both), also not through search, section and whole read, citations, counts, history (`content?revision=` of a retired revision), downloads or caching headers; the local-only document on the public instance; a person who loses the group between two requests of one session gets nothing from search, section, citation and download.
      Stop with status=blocked if document history shows renditions of a candidate to readers.
    acceptance:
      - "test_rest_confidentiality.py covers search, read, history, download, citation and count for an enhanced candidate and for a held native replacement, for a reader and for the public zone"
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
      - src/knowledge_hub/migrations/0039_candidate_promotion.sql
      - src/knowledge_hub/migrations/0041_candidate_grants.sql
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/guides/governance.md, and the named sections of docs/plans/163/plan.md
      Design: 3.8 (hold) and 3.9.
      1. The review answer has `candidate` {rendition, build, assessment, differences, allowed_decisions} for approvers only, `index_ready` and `hold_reason`; decisions promote, reject, verify, override, accept_native and roll back with the ids the person saw; a stale id answers 409.
      2. Regenerate the hub contract as in p29.
      3. Tests: 409; the CSRF check on each decision; a person who loses the approver right between two requests sees nothing and cannot promote; a non-approver.
      Stop with status=blocked if the review session cannot call the definers of 0038 to 0040.
    acceptance:
      - "test_rest_reviews.py covers each decision, a stale id and a lost approver right"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p33-panel-reads
    title: "Panel routes that show profiles, stages, queue and candidates"
    depends_on: [p35b-candidate-api, p32b-enhancement-checkpoint]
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
      1. Read routes: profiles with problems and effective configuration and the catalogue, both from kh.profile_state; stages and assessment per document; queue state and rows with the four statements of 3.8; candidates with numbers. Titles of local-only documents are masked as today; no document text in any answer.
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
      2. EnhancementQueue: state, counts, oldest wait, admission, pause, drain, resume, cancel, retry; an absent runtime reads "Waiting for the model runtime", never "failed"; "Drained", "Converter stopped" and "Model server not confirmed" are separate lines, and none says that the model server is free.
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
      1. Assessment: the words "Not assessed", "No problem found by the checks", "Uncertain" and "Failed", the reasons in plain words, the pages with links to the original, and "Provisional: the second reading that the policy asks for is not accepted yet" when provisional, also after a failed or cancelled request.
      2. Search: the same mark on a hit whose passage has a doubt.
      3. CandidateCompare on the review page: both texts as a difference, findings of both, promote, reject and roll back with a confirmation; verify with the original beside the text, the sentence of 3.9 and each finding to accept; override only for a person who may, with a reason field and the name of the rule that is set aside; "Accept without the second reading" under the same conditions for a provisional text; "The index of this text is being prepared. Try again in a moment." when index_ready is false, without an approve button; the hold reason in words.
      4. Tests for each state and for a person without approver rights.
      Stop with status=blocked if the present difference component cannot show a table row.
    acceptance:
      - "Named tests cover the scenarios \"Reader sees a doubt\", \"Approver compares\", \"Index is being prepared\""
      - "npm --prefix web run verify exits 0; the worker runs it and pastes the result"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p37-retention-metrics
    title: "Retention, metrics, backup and restore"
    depends_on: [p30-candidate-evaluation, p0-daily-stale]
    complexity: M
    touches:
      - src/knowledge_hub/jobs/daily.py
      - src/knowledge_hub/metrics.py
      - src/knowledge_hub/distribution/backup.py
      - src/knowledge_hub/distribution/restore.py
      - src/knowledge_hub/cli.py
      - tests/integration/test_daily.py
      - tests/integration/test_daily_lifecycle.py
      - tests/integration/test_metrics.py
      - tests/integration/test_distribution_restore.py
      - tests/unit/test_distribution_backup.py
      - src/knowledge_hub/blobs/s3.py
      - tests/support/blobs.py
      - tests/unit/test_blobs.py
    edit:
      - src/knowledge_hub/jobs/daily.py
      - src/knowledge_hub/metrics.py
      - src/knowledge_hub/distribution/backup.py
      - src/knowledge_hub/distribution/restore.py
      - src/knowledge_hub/cli.py
      - tests/integration/test_daily.py
      - tests/integration/test_daily_lifecycle.py
      - tests/integration/test_metrics.py
      - tests/integration/test_distribution_restore.py
      - tests/unit/test_distribution_backup.py
      - src/knowledge_hub/blobs/s3.py
      - tests/support/blobs.py
      - tests/unit/test_blobs.py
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
      1. blobs/s3.py gains `list_objects(prefix) -> list[tuple[str, datetime]]` with the time of the last change from ListObjectsV2, all pages; `list_keys` stays; MemoryBlobStore gets the same method with a time that the test can set. daily.py: removes builds and renditions that 3.12 does not keep, recognitions only with their last rendition, attempts without a rendition, objects without a row (3.4, Crash) and expired grants; files through the deletion queue; `--dry-run` prints numbers. cli.py calls it in `kh daily`.
      2. metrics.py: gauges for the queue by state and oldest wait, counters for stages by outcome, assessments by outcome and promotions by action; labels are fixed words, never a title, group or id.
      3. backup.py and restore.py: the present object check learns the paths of recognitions; restore checks at most one active build per converted document, that an active build belongs to the active rendition, and that a published document without one still has chunks or a queued build_index job.
      4. Tests: kept and removed sets, also with a shared artifact; a restore with a candidate, a rolled back promotion and waiting requests; an interrupted restore.
      5. test_daily_lifecycle.py runs the whole `kh daily` command, not single functions, three times with a moved clock on a database that holds: a document without a review date, an upload, native and enhanced results, a promotion and a rollback, a held native replacement, a partial and an abandoned attempt, an object without a row, shared objects, an expired grant and a withdrawn document. After each run the exact set of rows and objects is compared, search and reads still work, and a rollback to the kept result works. A failing object deletion is tried again by the next run and stops no other step.
      Stop with status=blocked if a kept rendition would lose an artifact.
    acceptance:
      - "Named tests cover the scenarios \"Restore\", \"Daily cleanup\""
      - "docs-changed: none; the report holds a changelog: line"
  - id: p38-end-to-end
    title: "End to end proof of classes, lifecycle and confidentiality"
    depends_on: [p14-converter-selftest, p34-panel-pages, p36-reader-pages, p37-retention-metrics, p22h-quality-version-2]
    complexity: M
    touches:
      - tests/support/stage_app.py
      - tests/integration/test_e2e_failure_classes.py
      - tests/integration/test_e2e_lifecycle.py
      - tests/integration/test_e2e_confidential.py
      - tests/integration/test_e2e_formats.py
      - scripts/ci_distribution_check.py
      - scripts/ci_distribution_upgrade_0131.sh
      - .github/workflows/ci.yml
    edit:
      - tests/support/stage_app.py
      - tests/integration/test_e2e_failure_classes.py
      - tests/integration/test_e2e_lifecycle.py
      - tests/integration/test_e2e_confidential.py
      - tests/integration/test_e2e_formats.py
      - scripts/ci_distribution_check.py
      - scripts/ci_distribution_upgrade_0131.sh
      - .github/workflows/ci.yml
    read:
      - tests/support/native_docs.py
      - tests/support/raster_docs.py
      - tests/support/markup_docs.py
      - src/kh_convert/evidence/facts.py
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
      Design: 3.7 to 3.11, 3.17 and 3.18. This phase holds tests only. Report a product fault with its failing test and the phase that made it; the orchestrator then starts a correction worker on this phase with the files of that phase, at most two rounds, each listed in the deviations file.
      1. stage_app.py: the real derive and evidence code behind the v2 routes with recognition from native_docs, the hub, the fake embedding service and a fake model endpoint.
      2. test_e2e_failure_classes.py: for each of D1 to D12, right and wrong: the raw answer of search and get_doc is exact or says uncertain with a reason on that passage; never a wrong value without a mark; for D1, D2, D10 and D12 also with the fault made in the derived files only. Classes that a check cannot find on scans are listed in `KNOWN_LIMITS` and asserted as not clear.
      3. test_e2e_lifecycle.py: upload, native, provisional answer, a cancelled enhancement that leaves it provisional, enhancement, evaluation, promotion, rollback, daily cleanup, purge, with a restart after every step and exact hashes of the frozen recognition.
      4. test_e2e_confidential.py: ordinary and local-only groups through both instances, a second person without rights, a group moved meanwhile, a document whose text gives instructions (it reaches the MCP answer only as data and changes no other field), a malicious redirect; the fake endpoint receives nothing it should not.
      5. test_e2e_formats.py: stage_app with the recognition of raster_docs and markup_docs (markup read by its real Docling reading) and the real evidence code: for DOCX, PPTX, XLSX, HTML, PNG, JPEG and TIFF, each right fixture is `clear` in the raw answer of search and get_doc, except pictures under a standard profile with Tesseract, which are `uncertain` with `ocr_not_independent` and listed in `KNOWN_LIMITS`; each wrong fixture says uncertain with a reason on the passage or, for a format without pages, on every passage of the document; never a wrong value without a mark. A PDF without controls whose text layer the fake OCR confirms is promoted automatically under a policy with `auto_requires` [source_text_layer, no_form_controls], a form PDF and a scan are not, with the names in the answer; a candidate assessed before 0043 is not promoted until it is reassessed.
      6. scripts/ci_distribution_upgrade_0131.sh (from scripts/ci_distribution_upgrade.sh, which stays) upgrades 0.13.1 and compares search results; ci.yml runs it beside the present upgrade job; the distribution job runs scripts/ci_enhancement_route.sh. The report names ci.yml under Security.
      Stop with status=blocked after the second correction round.
    acceptance:
      - "One parametrized test covers D1 to D12 through the raw MCP answer"
      - "test_e2e_lifecycle.py restarts the worker after each step"
      - "test_e2e_formats.py covers a right and a wrong fixture of each of the seven non-PDF content types and the two further conditions"
      - "docs-changed: none; the report holds a changelog: line"
  - id: p39-guides
    title: "Guides and reference for operators"
    depends_on: [p38-end-to-end, p22h-quality-version-2]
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
      - src/knowledge_hub/processing/assessment.py
      - src/kh_convert/evidence/facts.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/README.md, docs/guides/document-processing.md, and the named sections of docs/plans/163/plan.md
      Design: 3.6 to 3.13, 3.15, 3.17 and 3.18.
      1. processing-profiles.md: the profile format, presets, discovery, validation, the effective configuration, the two example profiles of 3.6, the reference profiles with their sources, the two derivations of the experiment, its operational numbers and the differences to the production presets, what is closed and why, how to add a provisioned model, what a new Docling version needs.
      2. document-enhancement.md: enabling, the policy block, the queue, evaluation, promotion, rollback; the security conditions; the steps to verify on a router and on the model server (one provider and model, no content log, no public route); the arrangement with two machines, direct and through a router, step by step with the Caddyfile, the authority, the keys and `ca_cert_pem`; what drained, terminated and unconfirmed mean; the contract of 3.15; what only a test on real hardware can show, and the prerequisite of 3.15 on the runtime side; what ends the provisional mark, what a full queue does, and the way back under a strict policy.
      3. document-processing.md: stages, the four words of the assessment and their limits, commands to repeat a stage, and that picture descriptions need legacy-v1; the applicability table of 3.18 for each format and pipeline with the reasons of the checks that do not apply, the difference between not applicable and not run, what each check compares with for a picture, an Office file and HTML, and the limits of 3.18 (pictures under the built-in presets stay uncertain; headers, footers, comments, notes, hidden sheets and text inside pictures are not compared; a finding without a page is shown on every passage); that clear means only that the applicable checks ran and found nothing; that after the upgrade to quality version 2 `kh processing reassess` is needed before an automatic promotion. document-enhancement.md: the two further conditions, the four states and reasons of each fact per format (3.17), that only `confirmed` meets, and that results from before the upgrade meet neither until reassessed. docs/reference/processing.md: all new settings, keys and commands. processing-profiles.md also has the sections "Upgrade and backfill" (with the way back by the backup) and "Return from an experimental replay converter" (pause the sync, back up, backfill, select a supported profile, reprocess, check, resume). runbook.md, configuration.md: one link each; no file may pass 400 lines (tests/unit/test_docs_links.py). The other files: new fields and the memory of the second converter.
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
      1. docs/architecture/design.md: rewrite the parts on document processing, search, roles, zones and retention to what was built, with a link to the new docs/architecture/processing.md, which holds the stages, the data model, the confidential route, the source facts and the format-aware assessment (plan 3.17, 3.18) and the decisions A1 to A17 of plan section 3.2 with their rejected alternatives. No file may pass 400 lines. release.md: the model pins and the inventory.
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
