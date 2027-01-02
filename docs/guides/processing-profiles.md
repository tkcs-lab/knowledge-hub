# Processing profiles

A processing profile says how the converter reads an original and how the reading becomes Markdown and chunks. Profiles are data in `kh.yaml` under `processing`; the converter checks them against Docling's own models. Nothing changes until an administrator names a profile: every policy and every content type still uses `legacy-v1`, today's converter path.
The stages and the assessment are in [document processing](document-processing.md), the model reading of whole pages in [document enhancement](document-enhancement.md), every setting and command in the [processing reference](../reference/processing.md).

## The format

```yaml
processing:
  defaults: {application/pdf: hungarian-scans}   # a profile per content type; a policy's own `processing` wins
  profiles:
    hungarian-scans:
      extends: native-quality          # a built-in preset or another profile of this file
      recognition:
        application/pdf:
          pipeline: standard           # standard | vlm | simple (DOCX, PPTX, XLSX, HTML)
          options:                     # Docling's own option names
            images_scale: 2.0
            ocr_options: {kind: tesseract, lang: [hun, eng], mode: default, scale: 3.0}
            table_structure_options: {kind: docling_tableformer_v2, do_cell_matching: false}
            form_field_keying: classifier
          backend: {enforce_same_font: true}
      derivation:
        chunker: {max_tokens: 384}     # chunker, serializer and tokenizer; what is not written is inherited
```

A profile holds `extends`, `recognition` (per content type: `pipeline`, `options`, `backend`) and `derivation` (`chunker`, `serializer`, `tokenizer`). The name is 1 to 40 of `a-z`, `0-9` and `-`, is no built-in name (a profile named like a preset is refused), and a file holds at most 50. The option names are those of Docling 2.159.2: the guide does not list them, `kh processing catalog` does. A policy selects a profile with `processing: <name>`; without it the default of its content type applies, else `legacy-v1`.

`extends` merges first. A key that Docling does not know is `unknown_option` with its path, a base-typed option needs its `kind` (an unknown one is `unknown_kind` and lists the known kinds), `preset` calls Docling's preset registry, and the result is held to the security policy and the model inventory. Every problem names the dotted path of your value.

## Built-in profiles

| Name | What it is |
|---|---|
| `legacy-v1` | today's converter path with its table and repair code; the default; accepts no options; the only profile that supports [picture descriptions](picture-descriptions.md) |
| `native-standard` | upstream only: default layout model, TableFormer, Tesseract (`hun`, `eng`), form extraction, Markdown tables |
| `native-quality` | layout Egret large, TableFormer V2, Tesseract at OCR scale 3.0, `images_scale` 2.0, geometric form keying, heading hierarchy, `enforce_same_font` |
| `granite-full` | the vlm pipeline with Granite Docling V2 2B through the gate; it sends pages, so it can only be an `enhancement.profile` |
| `reference-kh16-native`, `reference-kh16-granite` | the two experiments below; "reference, not a recommendation", no default anywhere |

The presets are proposals. Whether one is better than `legacy-v1` on your documents is measured with the [benchmark](document-processing.md), not claimed here. The native presets cover PDF, pictures and the four simple formats; `granite-full` covers PDF and pictures only.

## Discover, validate, read the effective configuration

- `kh processing profiles` lists the built-in and your profiles and where each is used (`processing.defaults.<type>`, `policies.<name>.processing`, `policies.<name>.enhancement.profile`).
- `kh processing show NAME` prints a profile as written; `kh processing catalog` asks the converter for its options (`--json` gives the whole catalogue) and lists, per content type, the pipelines that are available.
- `kh processing validate [FILE]` checks `processing` and the policies against the converter's resolver. It **fails (exit 1) only on errors**; the codes `on_request_holds`, `no_way_back_to_native`, `enhancement_not_available`, `verification_not_for_authored_text` and `picture_descriptions_not_available` are warnings. `sends_pages_needs_enhancement` is an error: a profile that sends pages is refused as `processing` of a policy, in `defaults` and with `kh reprocess --profile`; it may only be an `enhancement.profile`.
- `kh processing effective NAME --type application/pdf` prints the fingerprints, whether the profile sends pages, the checks of the current quality version that apply and those that do not (with the reason), and the resolved options without any secret. The panel reads the same resolver.

The panel (Processing, tab Profiles) saves a profile with `kh profile set NAME 'JSON' --by EMAIL`. The panel's container has no converter, so the command queues a job, `validate_profiles`, that the processing worker of `kh serve` runs; **the worker must be running**, or the save times out after 60 seconds and writes nothing. A write needs `--dry-run` first (it prints a digest of name, text and file) and then `--confirm DIGEST`; a changed text or a changed `kh.yaml` in between refuses it. Only `processing.profiles.<name>` changes.

## Two examples

The first is the profile above. The second describes whole pages with a model and is used only as the enhancement profile of a policy ([enhancement guide](document-enhancement.md)):

```yaml
processing:
  profiles:
    granite-pages:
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

An API engine is accepted in one place: `vlm_options` of the `vlm` pipeline. The address and the key are not in the profile; they come from `converter.enhancement` in `deployment.yaml`, and every page carries that block's `model` name, whatever the preset names.

## Reference profiles of the experiment

The configurations of the KH16 experiments are kept so the experiment can be repeated. Each has a committed file with its complete effective options (`tests/fixtures/profiles/`), and a test compares every field, so a Docling upgrade that changes a default is seen. Each value has one source: `captured` (read in the original setup kit), `derivation-r6` (chosen after the recognition, for R6 profile C and R7b), `docling-default` (resolved from Docling 2.159.2 and docling-core 2.110.0) or `pinned-here` (a revision this release fixes; the kit does not prove the experiment used it).

| Reference | Pipeline and options |
|---|---|
| native | Tesseract `hun+eng` at OCR scale 4.0, `replace_broken_text_layer`, mode `default` (captured); TableFormer V2 without cell matching, layout Egret large, form keying `classifier` (captured); `images_scale` 1.0 (docling-default) |
| Granite | `vlm` pipeline, API engine, 16384 new tokens, temperature 0.0, `images_scale` 2.0 (captured); prompt `<doclang>` and its stop strings (docling-default, preset) |

Derivation and recognition have different dates, so they are recorded apart. Both profiles carry the later derivation (hybrid chunker, 512 tokens, bge-m3 tokenizer, Markdown tables: `derivation-r6`). The historical one (R3, R3a) used the triplet form of tables, and this profile repeats it without a new recognition, because the serializer is in the derived fingerprint only:

```yaml
processing:
  profiles:
    historical-triplets:
      extends: reference-kh16-native
      derivation: {serializer: {table: triplets}}
```

**Operational numbers.** The successful batch ran with a document timeout of 5400 seconds, a converter timeout of the hub of 6000 seconds, and 10 GB of memory and 3 CPUs for the converter. They are no production default, selecting a reference profile does not apply them and they are in no fingerprint. The largest values you may set admit them: `document_timeout` up to 7200, `KH_CONVERTER_TIMEOUT_SECONDS` up to 7200 (above `KH_PROCESSING_DOCUMENT_TIMEOUT`), `resources.converter_memory: 10g`, `resources.converter_cpus: 3.0`. The converter's ceilings also admit OCR `scale` 4.0, `images_scale` 4.0 and 16384 new tokens. The Granite reference's request timeout (600 seconds, one request at a time) is operational as well.

**The reference and `native-quality` differ on purpose:**

| Option | Native reference | `native-quality` |
|---|---|---|
| `images_scale` | 1.0 | 2.0 |
| OCR `scale` | 4.0 | 3.0 (mode is `default` in both: Docling 2.159.2 has no `auto`) |
| `replace_broken_text_layer` | true | false |
| `do_cell_matching` | false | true |
| `form_field_keying` | `classifier` | `geometric` |
| heading hierarchy | off | on |
| PDF backend | default options | `enforce_same_font` |

`granite-full` asks the model for what the Granite reference asks, but differs in operational values, which come from `deployment.yaml`: the request timeout `converter.enhancement.timeout_seconds` (180) and one request at a time at the gate.

## What is closed, and why

Options are open per field, by type: numbers at once (those that cost memory or time obey ceilings, and a higher value is refused with `over_limit`, never reduced), switches once reviewed, and texts, lists and maps only with a recorded class (`open`, `typed` or `closed` with a reason). A field without a class is `unclassified_option`. The closed classes belong to the administrator's security policy or are always off:

| Closed | Why |
|---|---|
| addresses, headers, credentials (`url`, `headers`, `password`, …) | a profile must not name where data goes |
| commands, paths, file names (`tesseract_cmd`, `artifacts_path`, `*_model_path`, …) | the image decides what runs and where models are |
| code loading (`allow_external_plugins`, `trust_remote_code`, …) | no code comes from a profile |
| fetching (`enable_remote_services`, `fetch_images`, `render_page`, …) | the converter has no internet; an original cannot make it fetch |
| models that are not provisioned (`repo_id`, `revision` outside the inventory) | nothing is downloaded at run time |
| whole kinds (KServe engines; formats the hub does not accept) | not offered |

`kh processing catalog --json` lists every closed field with its reason. The converter's security policy (`KHC_SECURITY_FILE`, read-only) decides whether the `vlm` pipeline exists and which gate route is approved; a profile that asks for more fails with `forbidden_by_policy` and the path. `khctl` renders that file only with `converter.enhancement`; otherwise the built-in default policy forbids every profile that sends pages.

## Add a provisioned model

The image pins its models in `convert/models.json`: repository, 40-character commit and the SHA-256 and size of each file. Nothing is downloaded at run time; a preset whose model is missing is listed `available: false` and fails with `model_unavailable`. The converter can read more models from a **read-only directory** that holds a `models.json` of the same format; the security policy names the directory (`model_paths`) and the SHA-256 of that manifest (`extra_manifest_sha256`), and the service checks every file at start. It accepts safetensors, ONNX, JSON, tokenizer files, the form classifier's `.npz` (no pickle) and Tesseract language data (the pinned tessdata_best is read by the OCR of the evidence checks; recognition reads the image's Debian language data, whose hashes `kh_convert/profiles/ocr_data.py` pins and the recognition fingerprint names); a `.py`, `.bin`, `.pt`, a link, an extra file or a changed hash stops the start, and a model cannot replace a pinned one. The product does not render these two policy keys: `khctl` writes only `vlm_available`, `gate_route` and `gate_model`. Adding a model therefore means a converter image or security file of your own; it is a change of the image, and a model used by a profile is part of the recognition fingerprint.

## A new Docling version

An upgrade changes what profiles can say, so it shows the work: the tests fail until each new text option, list, map or switch has a class in `kh_convert/profiles/classes.py` (`unclassified_option`), the reference fixtures fail with the name of each default that changed, and the image self-test fails when a private chunker method that `legacy-v1` uses is gone. Read the catalogue of the new converter before you reprocess anything. A converter with another catalogue or another pipeline has other fingerprints: documents are offered for reprocessing and nothing starts by itself.

## Upgrade and backfill

1. Back up first (`khctl backup`): the migrations only add tables and change functions, but going back to the old release after new rows exist needs the pre-upgrade backup (`khctl rollback --yes` restores it).
2. Upgrade with `khctl upgrade`; the new converter starts with the new hub. Nothing is converted, assessed or activated by the upgrade. Documents published before keep their chunks; their first rollback target is rebuilt from the stored chunks.
3. **Every version 1 assessment counts as stale for automatic promotion until `kh processing reassess` is run.** Approvers still see the old assessment; reads show it until a version 2 row exists.
4. Optional: `kh processing backfill --dry-run`, then `--apply [--limit N]` (repeat until done), registers the stored native documents of old renditions as `legacy` recognitions so they can be derived again without OCR. It converts, activates and assesses nothing, prints numbers only and `--revert` removes the rows it wrote (rows already in use stay). The panel offers the same as Preview and Apply, with a confirmation and no digest. Once a policy selects a profile other than `legacy-v1`, `kh processing rederive` rechunks such a document from its `legacy` recognition when no recognition of that profile exists, without OCR and without a converter call to recognize; the new text is never `clear` (its assessment says `legacy_recognition`, because the old release kept no record of pages read by OCR), it is no baseline for an enhancement and stores no source facts. `rederive` and `reassess` still skip documents whose own profile is `legacy-v1` (they have no stages), so use `kh reprocess` there.
5. `kh processing reassess --all --dry-run`, then `--all --confirm DIGEST` (`--document`, `--group`, `--limit` narrow it). It also assesses open candidates and adds the version 2 row without recognition or derivation; documents on `legacy-v1` are skipped.

6. **Jobs queued before the upgrade never ask for an enhancement.** Only a job that carries the ingestion mark may ask: `kh.submit_revision` writes it when it queues a new processed revision (migration 0046), and no worker, command or script can. A `process_revision` job queued by 0.13.1 or an earlier build has no mark, so you do not need to drain or cancel the conversion queue before you enable `enhancement.mode: automatic`; the upgrade itself queues and requests nothing. A retry of an ingestion job, or a job claimed again after its worker died, keeps its mark and asks once. `kh processing rederive|reassess|reindex|backfill` and `kh reprocess` of a published text, or of a held text that already has a usable result, never ask. `kh reprocess` of a pending revision whose native run ended without a text asks the database to queue it as an ingestion again (`kh.queue_ingestion_retry`), which marks it only while that still holds. To enhance anything else, use `kh enhancement request`.

**Way back by the backup:** `khctl rollback --yes`. New rows made after the upgrade are gone with it.

## Return from an experimental replay converter

If a converter that repeated an experiment (a reference profile, or your own) is in use and you want supported results again:

1. Pause the sync: stop n8n workflows that feed the affected groups.
2. `khctl backup`.
3. `kh processing backfill --dry-run`, then `--apply` until it registers nothing more.
4. Select a supported profile: set `processing.defaults` or the policy's `processing` to `native-quality` (or `legacy-v1`) and check it with `kh processing validate`.
5. `kh reprocess --all --dry-run`, then `kh reprocess --all --limit 200` in batches (or `--profile` once); a passed native result activates as usual.
6. Check: `kh renditions list --state failed`, `kh processing reassess --all`, then read a sample of texts and their assessments.
7. Resume the sync.
