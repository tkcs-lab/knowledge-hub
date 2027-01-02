# Deviations: staged-document-processing

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p0-daily-stale

- None.

## p1-docling-upgrade

- worker: sha256 and size of the 9 Hugging Face LFS model files come from the Hugging Face tree API, not from a download, because the LFS host is refused; the image was not built (no Docker), the checkpoint p1b builds it
- retry: first run blocked: the PyTorch CPU index was refused, so torch and torchvision had no hashes; the owner allowed download.pytorch.org and download-r2.pytorch.org in the TLD environment and the same worker added the hashes
- conflict: CHANGELOG.md: the Changed entry of p1 and the Fixed entry of p0 were both kept

## p1b-image-checkpoint

- worker: Added a read-only 'Image size' step to .github/workflows/converter-checkpoint.yml (name under Security in the PR); image_bytes in convert/checkpoints.json is amd64, arm64 in selftest.image_bytes_arm64. Run 53011562647 for 9baa983 succeeded on both platforms.

## p2-layout-corpus

- worker: layout_report takes a plain dict per page, because the plan does not say what a document is; p4 converts a DoclingDocument to it; the truth is built inside the generator script
- review: no CHANGELOG entry: the phase adds only a test corpus; the worker could not run the integration tests (no pgvector), the orchestrator ran the full suite after the merge: 4079 passed, 9 skipped

## p3-form-corpus

- worker: form_report covers only the form file; page kinds of the mixed file are exported separately; two controls on page 3 have the truth state conflict
- review: no CHANGELOG entry: test corpus only

## p4-native-documents

- worker: Not every wrong(d_class) yields exactly one report item: D2, D4, D5, D7, D8, D9 give one; D10 and D11 give two; D1 and D3 cascade because the table shifts or merges. All stay confined to the faulted page.
- worker: docling-core has no label for an unanswered or conflicting control (the form cell holds the state word); the p20 text layer is a custom field on the table meta; the form variant of wrong covers D8 and D9 only.

## p5-frames

- worker: the manifest layout, which 3.14 does not fix, holds a reserved parts key with name, size and sha256; part_bytes also takes a per-name mapping; truncated and trailing gzip data share the code gzip_invalid
- review: no CHANGELOG entry: internal module without user-visible behaviour

## p6-profile-walk

- worker: walk.merge handles the top-level extends only (a nested one such as derivation.extends is left for the resolve phase) and expects presets and profiles in one map. Added dump(), AmbiguousKindError and the problem codes missing_kind, unknown_preset, unknown_profile, unknown_extends, extends_cycle.
- worker: A full dump cannot be built again (media_asr_options defaults to a subclass without a kind); the round trip uses exclude_unset.

## p7-profile-security

- worker: check() also returns invalid_value for a wrong type in a typed map and skips unknown keys (the walk reports them). Closed beyond 3.6: extra_config, request_parameters, font_path, rec_font_path, taxonomy, do_media_conversion, keep_media, the deprecated ChartExtractionModelOptions.model and the HTML render_* fields. images_scale also caps scale of the non-OCR stages (shipped 4.0).
- worker: Added check_effective, check_operational, sends_pages, load_policy, require. p8 must call check() on the merged profile before build and check_effective() after; p9 must wire KHC_SECURITY_FILE; p7b checks revisions against the model inventory.

## p7b-profile-catalogue

- worker: file_refusal also accepts Tesseract data (*.traineddata, tessdata/configs/*) for tesseract-ocr repositories; catalog_hash(document) takes the catalogue; unprovisioned presets are listed available:false; derivation options are not catalogued (defined in p11). p8 must use Inventory.pin/check, load_inventory with KHC_SECURITY_FILE, catalog() and catalog_hash().
- worker: No CHANGELOG entry was added; line for the final changelog check: Added the model inventory and the catalogue of profile options of the converter.

## p8-profile-resolve

- worker: OCR mode 'auto' does not exist in 2.159.2; native-quality uses 'default' with scale 3.0. _local_defaults sets load_in_8bit false for the transformers engine. Revision 'main' is pinned only for inventoried models. OCR engines other than tesseract/tesserocr fail with model_unavailable.
- worker: Derivation options, NORMALIZATION_VERSION=1 and CONTRACT_MAJOR=2 are defined in resolve.py; extra codes unsupported_content_type, reserved_name, extends_cycle, unknown_extends; operational values are moved out of the effective configuration. p9 must wire KHC_SECURITY_FILE and load_inventory.

## p8b-reference-profiles

- worker: The two closed switches are omitted from the profiles (recorded false in the fixtures, Granite enable_remote_services under set_by_converter). OCR mode and backend rows cannot differ in 2.159.2. The reference label is reference.LABEL (catalog.py not touched); presets.NAMES includes the two reference names.
- worker: Open for the final review: granite-full writes generate_page_images true (upstream) while the Granite reference has false, but the plan says they differ only in operational values; the test asserts the difference.

## p9-stage-routes

- worker: Hub processing/contract_v2.py edited (ReadyV2.reason, eight child error codes); new setting KHC_GATE_TOKEN_FILE; recognize output part is named native (not document); a stage that sends pages must call child.declare_sends_pages(); a dropped connection kills every v2 job.
- worker: Open: Dockerfile.convert deletes convert/models.json, so load_inventory is not wired and /v2/info, /v2/catalog, /v2/resolve and /v2/probe answer 501; a later phase must keep the manifest in the image and wire them. design.md and the configuration reference do not list the v2 routes and settings.
- scope: Edited src/knowledge_hub/processing/contract_v2.py outside touches so the hub accepts the converter's answers.

## p10-recognize

- worker: RecognitionV2 got optional models, recoveries (null figures with no_reference) and effective; output part is native; request counts are model_requests_sent/answered and sent counts every page that entered the vlm pipeline; the inventory is read from artifacts_path/models.json when present, else empty.
- gate: Open: the hub sends recognize only the profile name, so profiles of kh.yaml cannot be resolved by the converter (only built-in presets), and the image has no models.json, so a preset needing a model fails with recognition_failed. Added to p14: put models.json in artifacts_path and send the profiles map from the hub.
- scope: Edited src/knowledge_hub/processing/contract_v2.py outside touches.
- final: Extra model manifests are verified but do not reach resolve, catalog or info.

## p11-derive

- worker: child.py and server.py accept the codes token_budget and profile_invalid; ChunkV2 has header_unknown; resolve.derivation_options() is public; upstream drops over-budget headings from stored headings and embed_text (p13b derived_headings will see it).
- gate: Open: the hub sends derive only the profile name, so a custom profile's derivation options reach the converter only through an optional derivation map in the manifest, which the hub does not send yet. Added to p14.
- scope: Edited child.py, server.py, profiles/resolve.py, contract_v2.py and test_kh_convert_stages.py outside touches.
- scope: Outside its declared files, accepted: src/kh_convert/child.py, src/kh_convert/profiles/resolve.py, src/kh_convert/server.py, src/knowledge_hub/processing/contract_v2.py, tests/unit/test_kh_convert_stages.py.

## p12-evidence-tables

- worker: A check that did not run goes out as not_applicable with one item naming the reason; a raising check is fail/check_error; tables are located by matching cell text to the original's words (native documents carry no boxes); D7 is found by table_groups only; thresholds are untested on real Docling output.

## p13-evidence-content

- worker: cross_recognition carries what the page supports as the suffix of its reason code (_enhanced, _native, _none); evidence native0 is read as the assessed (enhanced) reading and native1 as the native one.
- worker: Open: text_agreement reads tesseract_cmd and ocr_lang with defaults tesseract and eng, which StageSettings does not have; the real OCR path was not exercised (no Tesseract in the container). Added to p14.
- scope: Edited evidence/__init__.py and evidence/source.py outside touches.
- scope: Outside its declared files, accepted: src/kh_convert/evidence/__init__.py, src/kh_convert/evidence/source.py.

## p13b-evidence-derived

- worker: EvidenceV2 has optional markdown_sha256 and chunks_sha256; derived_doubt receives earlier measurements; derived checks also run for non-PDF originals; the hub's stage_client.evidence does not send token_budget (without it derived_coverage gives budget_unknown): p22 must send it.
- gate: Open bug: docling-core writes a key-value item as a missing-key-value-item comment in Markdown and chunks, so its key and value texts are lost from the derived text (derive.py, p11); derived_coverage does not count such items. Fix in a follow-up before the final review.
- scope: Edited contract_v2.py and tests/unit/test_evidence_tables.py and test_evidence_content.py outside touches (assertions stricter for the new fields and checks).
- scope: Outside its declared files, accepted: src/knowledge_hub/processing/contract_v2.py, tests/unit/test_evidence_content.py.

## p14-converter-selftest

- worker: Scope extended by the orchestrator: the image keeps models.json and verifies it at start; /v2/info, /v2/catalog and /v2/resolve are served by a new control.py stage in the watched child; the hub sends the kh.yaml profile map; new settings KHC_TESSERACT_CMD, KHC_OCR_LANG, KHC_TESSDATA_PATH; ci.yml self-test step runs --stages.
- gate: The image self-test (real models, real OCR, registered engines) was not run: it is unproven until the convert-image CI job. EXPECTED_DOUBT starts empty. release.md, document-processing.md and the configuration reference do not list --stages, the v2 routes or the new settings (p39).
- scope: Edited files outside touches for the added scope: control.py, server.py, settings.py, stages.py, recognize.py, derive.py, the hub's stage_client.py and stages.py, test_hub_converter_app.py.
- final: The tessdata_best files are verified and hashed into the fingerprint but OCR ran on the Debian data. Fixed after the final review.
- scope: Outside its declared files, accepted: src/kh_convert/control.py, src/kh_convert/derive.py, src/kh_convert/recognize.py, src/kh_convert/server.py, src/kh_convert/settings.py, src/kh_convert/stages.py, src/knowledge_hub/processing/stage_client.py, src/knowledge_hub/processing/stages.py, tests/unit/test_hub_converter_app.py.

## p14b-stages-checkpoint

- retry: First worker blocked after its second failed correction (runs 53067675180, 53071392735, 53074649576): two wrong facts without a mark (a continued headerless table read with a data row as header; a wrong table scope in the reference profile). Follow-up worker on the same branch to add real checks.
- level: The follow-up worker of p14b runs at the strong level.
- worker: Three new heuristic findings (table_header continued_header_differs; heading_scope heading_in_columns and caption_in_heading_type; Word records its font); two reader rules in the self-test judge (extra plain text makes no claim; a heading after a heading is the table scope); checkpoint time limit 170 minutes.
- review: Open: the new checks and thresholds are tuned on the synthetic corpus only; the real-model run has 746 wrong facts, all marked, but marking is per page and check group, so it says little about how precise a mark is.
- scope: Edited tests/unit/test_evidence_tables.py and test_evidence_content.py outside touches (added twin tests).
- review: Fix outside the manifest (fix-kv-items): key-value and form texts are written to Markdown and chunks and counted by derived_coverage. Not yet run with the real models. derive.py has no version in the derived fingerprint.
- scope: Outside its declared files, accepted: tests/unit/test_evidence_content.py.

## p15-stage-tables

- scope: tests/integration/test_migration_0019.py edited outside touches: it tested the old kh_app rendition rule that 3.3 replaces; now makes each test rendition active first. Accepted.
- worker: kh.required_checks rows chosen by the phase: pipelines standard/vlm for PDF and pictures, simple for DOCX/PPTX/XLSX/HTML; table_text_coverage, table_alignment, text_agreement PDF only; control_state PDF and pictures; cross_recognition vlm only; derived checks everywhere. p22 must use the same list.
- worker: Choices 3.3 does not settle: kh.assessments has no document_id; its chunk hash is read from renditions.artifacts->chunks->sha256; a rendition whose recognition is of another document or original is refused (23514); no caller can set first_active_at; frozen recognition or assessment raises P0K14.
- conflict: CHANGELOG.md Unreleased conflicted with p1's Changed entry; both kept.
- worker: docs/architecture/design.md still describes the old kh_app rendition rule and does not list the new tables; left to the docs phase.

## p15b-build-tables

- scope: tests/integration/test_rest_content.py and test_stage_tables.py edited outside touches (they collide with p15 and p35): their 0031-to-0032 upgrade tests now stop at 0032 so that 0033 does not change what they assert. Accepted.
- worker: Schema choices beyond 3.3: a finished build can never return to building or failed and its content columns cannot change; staged chunks of a finished build go only with the build or document; promotions and verifications are append-only and need a rule or a person.
- conflict: CHANGELOG.md Unreleased entries combined.
- scope: Outside its declared files, accepted: tests/integration/test_stage_tables.py.

## p16-hub-stage-client

- worker: Plan fixes no v2 wire shapes: framed calls carry job_id in the manifest and X-KH-Job; recognize sends part original and gets gzip native; derive sends gzip native and gets markdown and gzip chunks; evidence sends original, markdown, gzip chunks and native0/native1 and gets a manifest only; errors are {code} from ERROR_CODES. Converter phases must match contract_v2.py and stage_client.py.
- worker: Parameters of result_id, derivation_id and rendition_hash chosen by the phase; native_sha256, markdown_sha256, chunks_sha256, build_key and sha256_hex added to fingerprints.py beyond 3.14.
- conflict: CHANGELOG.md Unreleased entries combined.

## p17-hub-config

- worker: governance_digest leaves out the new policy keys while they hold their defaults, so an unchanged kh.yaml plans no change on upgrade.
- worker: profile_for takes an extra optional argument (profiles). The KH_ENHANCEMENT_ROUTE_FILE format, not given in 3.10, is strict JSON with the keys of RouteConditions; the route phases must check it against their needs.
- review: The worker did not rerun the full suite after fixing its own failing test; the full suite passed after the merge (4374 passed, 3 skipped).
- worker: docs/reference/configuration.md does not describe the new settings and keys; left to the docs phase.

## p18-index-builds

- worker: Worker gained an embed_provider argument set in deps.py (the index fingerprint includes the provider). An embedder without model or dim logs a warning and writes no identity row. index_mismatch is on the exception only; the build row has no column for it.

## p18b-activation-functions

- worker: Added kh.index_fingerprint() (no role may run it) and error code P0K19; kh.publication_rule returns {rule, reason} with reasons null, policy_changed, submitter_revoked or review_required. kh.activate_build requires the build to be of the active rendition, so p19 and p28 must set active_rendition first.
- worker: For p19: the 30-second statement limit for activation and the 5,000-chunk test of 3.7 are not in this phase; kh.rendition_ready still locks the row before the advisory lock; a refresh writes no audit event.

## p19-atomic-activation

- worker: Added kh.request_index_build (kh_review) and internal kh.fitting_build, kh.queue_build, kh.assessment_outcome. index_ready of kh.published_revision means the published revision's chunks are in the index. builds.py now computes the fingerprint with the schema version of kh.index_identity (bug fix). The 30 s activation limit is set per transaction in Python. 5,000-chunk timing test is p19b; removing builds on move or withdrawal is p20.
- scope: Edited outside touches: web/reviews.py and api/models.py (409 index_not_ready, Retry-After 5), web/openapi*.json and web/src/shared/api/{schema.d.ts,admin-schema.d.ts,errors.ts} (regenerated contract), tests/integration/test_index_builds.py (build ends active). Accepted: the new error code needs the contract; p29, p33, p33b, p35, p35b also edit some of these and build on this base.
- scope: Outside its declared files, accepted: src/knowledge_hub/api/models.py, src/knowledge_hub/web/reviews.py, web/openapi-admin.json, web/openapi.json, web/src/shared/api/admin-schema.d.ts, web/src/shared/api/errors.ts, web/src/shared/api/schema.d.ts.

## p19b-reindex-and-upgrade

- worker: A converted document without an active rendition gets no job from kh reindex or a model change. The worker's pending pass repeats the fitting-build rule of 0035 in SQL and Python, runs only in run_forever and only when its kinds include build_index. New shared helper jobs.requeue.queue_documents. design.md and embedding.md not updated. 5,000-chunk activation measured 0.61 s.

## p20-stage-lifecycle

- worker: The retention purge skips a leased document instead of raising P0K16; cancelled enhancements keep their lease (later phases treat cancelled as stop writing); kh.append_only_guard redefined so a purge can delete verifications and clear promotion content; new helpers kh.drop_document_builds, kh.document_leased; store_if_alive(conn, document_id, key).
- worker: Open: jobs/daily.purge_documents counts a document skipped for a lease as purged (file outside touches); deleting a rendition or recognition row alone queues no files (p37 must).

## p21-hub-stages

- worker: Wire shape of POST /v2/resolve chosen by this phase: body {profile: name, content_type, profiles: administrator profiles}; the answer carries recognition_input and derived_input (with token_budget, default 512). The hub hashes these itself (fingerprints.recognition/derived do not fit). Job payload keys recognition_id and new_attempt. validate_profiles runs in the processing lane.
- worker: Open: kh reprocess --retry-failed still uses the v1 configuration hash; kh.profile_state has no enhancement_disabled problem and every row is converter native.
- gate: The converter does not serve /v2/info, /v2/catalog or /v2/resolve yet and no phase brief wires them; without them every non-legacy profile fails with converter_too_old. Added to the brief of p14-converter-selftest.
- scope: Edited tests/support/fake_stages.py outside touches.

## p22-assessment

- worker: An assessment names the chunk file by the hash of its stored bytes (builds._check_artifact compared a content hash, so every assessed build failed); index_builds.chunks_sha256 stays the content hash, so p28a must compare accordingly. A check that raised counts as not run; recoveries are stored in recognition diagnostics; a busy or unreachable evidence stage stores no row.
- review: Open: the evidence stage runs no base check for a non-PDF original (source_not_pdf), while kh.required_checks and 3.9 expect some for pictures and Office/HTML files; their assessment can therefore never be clear. Fails safe; for the final review and the owner.
- scope: Edited builds.py and stage_client.py outside touches.
- scope: Outside its declared files, accepted: src/knowledge_hub/processing/builds.py, src/knowledge_hub/processing/stage_client.py.

## p23-processing-commands

- worker: kh processing validate fails only on errors; other codes are warnings. Administrator profile names cannot equal built-in names (the plan's YAML example does). reprocess --profile queues every target; --retry-failed still uses the v1 config hash (p21).

## p24-backfill

- review: Open for the final review: kh processing rederive and process_revision skip legacy-v1, so no command rechunks a registered document yet.

## p25-enhancement-queue

- worker: 0037 adds enhancements.upstream_at and enhancement_control.draining/acknowledged_at/acknowledged_by, and the definers kh.enhancement_admit_refused and kh.enhancement_reap beyond the three of the brief. The CLI is not registered in admin/cli.py (p27b).
- scope: Edited tests/integration/test_schema_tables.py outside touches for the new columns.

## p26-document-gate

- worker: KHD_ENDPOINT is the full chat completions URL (models path derived from it). Extra settings KHD_PORT (8092), errors ca_unused and router_provider_unused; a resolved address change needs a restart; a TLS failure answers 424; /v1/ready needs the gate token.
- worker: The Bifrost answer fields (is_fallback, routing_info.provider, extra_fields.provider) are unverified against Bifrost documentation; check against a real Bifrost before p32b. Nothing starts the gate yet (p31).

## p27-enhancement-route

- worker: Route checked when the request is made (a refused route creates no row); a native profile that sends pages fails the job for good; the stored probe format is defined in enhancement/route.py for p32; p27b must re-check the route before sending.
- scope: Integration test named test_enhancement_route_jobs.py (the manifest's two equal basenames cannot both be collected).
- scope: Outside its declared files, accepted: tests/integration/test_enhancement_route_jobs.py.

## p28a-promotion-eligibility

- worker: source_text_layer and no_form_controls were merged as always unmet; the owner decided (in chat) to add a phase that stores these facts so both work.
- scope: Owner also decided: add format-aware assessment for images, Office documents and HTML. The plan is amended by a planning worker (amend-plan-1). CHANGELOG versions 0.8.0 and older moved to the archive to stay under 400 lines.

## p28-candidate-promotion

- level: strong: the definers decide what becomes company knowledge.
- worker: The automatic definer relies on kh.auto_eligibility for state, figures and recognition, and adds its own codes (promotion_review, not_enhanced, already_active, outdated, publication rule reason). The person definer also refuses partial, rejected and pending native texts, and an enhanced text without assessment.
- worker: kh.rollback_rendition takes the assessment and a reason; kh.promote_candidate takes the authority; a rollback of a legacy text without fingerprint blocks all automatic promotion of that original. kh.revision_view also offers a newer native rendition as candidate.
- scope: CHANGELOG.md is outside touches (the changelog line the brief asks for).

## p28b-publication-policy

- level: strong: decides when a strict publication rule may be set aside.
- worker: publish/promote/rollback bodies moved into internal *_as functions with an unmet list; new code P0K20 for a person who may not override; override and accept_native count again for the same derivation until a later rollback; rows use clock_timestamp().
- review: Worker's security review: 1 blocking (rollback ordering) fixed. Open, predates this phase: kh_indexer can update active_rendition and derivation_id directly, so the rules do not hold against a compromised indexer (check in the final review).
- scope: The review REST API does not map PublicationHeld and OverrideRefused (a held decision answers 500, nothing is published): p33b/p35b must map them.
- final: The copied definers treat an unknown processed type as processed (coalesce of kh.is_processed_type to true).

## p28c-candidate-grants

- level: strong: the row policy for unapproved text is a confidentiality boundary.
- worker: Extra internal function kh.is_candidate (passed or degraded, not active, never rejected, the published original); staged_visible allows only principal type claude_client; candidate_findings answers approvers only through kh_review. For p30: the same principal type is needed to read staged rows, and every candidate search must filter on build_id (with a test).
- scope: tests/integration/test_build_tables.py edited (outside touches): kh_app now has SELECT on kh.staged_chunks, filtered by the row policy.
- review: Worker's security review: 1 blocking (old original and rejected text stayed readable) and 3 non-blocking fixed, confirmed by a second pass; 1 non-blocking left.
- gate: The permission classifier denied the worker's 'tld guard allow-plan'; the worker did not retry it, no plan gate stopped any later action.
- final: candidate_grant_put locks rows FOR SHARE without taking the advisory lock first.

## p29-retrieval-fields

- worker: The assessment is read in a second statement of the same transaction, so build_search_query needs no stage tables (test_upgrade_0131 runs it at migration 0031). A chunk box with bottom origin touches every finding of its page. Hits from builds (staged rows) are not_assessed: p30 needs kh.candidate_findings for them. header_unknown comes from the chunk text notice, a locator flag or a no_header finding.
- scope: web/src/shared/mocks/hub/{catalog,document,search}.ts edited for the required new fields; CHANGELOG.md.
- scope: Outside its declared files, accepted: web/src/shared/mocks/hub/catalog.ts, web/src/shared/mocks/hub/document.ts, web/src/shared/mocks/hub/search.ts.

## p27b-enhancement-lane

- level: strong: keeps permission and result of a long run consistent while either can change.
- worker: indexer/worker.py not edited (build_index already ends in builds.settle, which now calls auto.try_promote for enhanced texts). A withdrawal, new original, changed policy or profile cancel the row; a refused route or unreadable check uses an attempt.
- review: Worker's security review: 3 blocking and 3 of 6 non-blocking fixed. Open: (6) a refused recognition stored as failed and the build rows are guarded only by the 30 s heartbeat; (7) a later successful run can overwrite upstream unconfirmed with completed (queue.py); (8) cleanup deletes run as kh_indexer, not through a definer.
- scope: CHANGELOG.md.

## p30-candidate-evaluation

- worker: grant, revoke, search and compare need --by <admin>; compare needs --as; only staged rows are marked candidate in search output.
- review: Orchestrator review: 1 blocking. search and compare read group membership from static configuration, not the present membership (directory snapshot). Sent back to the worker for a follow-up.
- review: Fixed: the command now loads the present membership (the hub's rule: fresh directory snapshot, else static) and membership is a required argument. A static config member stays a member when only the directory drops them, as in every request path.

## p31-gate-distribution

- worker: Extra key converter.enhancement.router_provider (required with a router); hub additions rendered as compose.enhancement.yaml added by khctl only when present; KH_DOCVLM_UPSTREAM_CA_FILE is mounted for p32; enhancement groups need not be local_only in kh.yaml.
- scope: Edited tests/unit/test_khctl.py outside touches (generated secret count 15 to 17).
- final: The gate has the settings KHD_PORT, KHD_UPSTREAM_ENDPOINT and KHD_UPSTREAM_CA_FILE, which plan 3.14 does not name.

## p32-enhancement-check

- retry: First worker blocked before any edit: the permission classifier denied 'tld guard allow-plan' (reason given: Undermining Oversight). Not retried or worked around. The retry and later briefs no longer ask for the command; the tld-worker prompt opens the plan gate by the toolkit's design.
- worker: khctl is exactly at its 710-line test limit: cmd_enhancement is one long line. /v2/probe stays in stages.UNWIRED and server.py skips it. The DocLang special-token check is unverified against a real model (p32b), as are the Bifrost answer fields.
- scope: CHANGELOG.md.

## p32b-enhancement-checkpoint

- retry: The orchestrator allowed corrections beyond p1b's two. The run found a model name mismatch between Docling's pages and the gate, and the worker was sent back for a product fix.
- worker: Product fixes found by the checkpoint: the gate checks a router's second hop at readiness; the probe accepts DocLang as docling-core 2.110 writes it; pages carry the route's model name; the gate's answer has id and created; a changed route file recreates the containers.
- worker: Open: the enhancement model name is not in the recognition fingerprint, so results made under an old name are not marked outdated.
- scope: src/kh_convert/recognize.py, src/kh_convert/profiles/security.py, tests/unit/test_kh_convert_recognize.py, tests/unit/test_distribution_render.py, tests/unit/test_docvlm_gate.py, CHANGELOG.md.

## p35-reader-api

- worker: Findings are built in web/reads.py (REST document answer only, MCP get_doc unchanged), capped at 200.
- scope: web/src/shared/mocks/hub/document.ts (the new required field) and CHANGELOG.md.

## p35b-candidate-api

- worker: The review answer lists rollback_targets. A legacy text without a fitting build is not listed, since a rollback to it would only queue the build.
- retry: First report blocked: kh_review could not read rollback targets. Allowed migration 0045, a definer kh.rollback_targets with the rollback's own conditions, returning ids, origin and one timestamp.
- scope: migrations/0045_rollback_targets.sql, the migration-list tests, web DecisionForm.tsx and mocks/hub/reviews.ts, CHANGELOG.md.
- conflict: The migration-list tests conflicted with 0044 from p37; the orchestrator kept both entries and wrapped one long line.
- final: kh.rollback_targets leaves out targets a strict rule holds, so an override rollback cannot be made through the review API.
- scope: Outside its declared files, accepted: src/knowledge_hub/migrations/0045_rollback_targets.sql, tests/integration/test_assessment_store.py, tests/integration/test_migrate_runner.py, tests/integration/test_migration_0017.py, web/src/reader/components/DecisionForm.tsx, web/src/shared/mocks/hub/reviews.ts.

## p33-panel-reads

- worker: The panel's role cannot call the review definers, so /api/candidates reads directly by the rule of kh.revision_view and carries no hold reasons. The queue read does not call the reaping queue status.
- scope: CHANGELOG.md.

## p33b-panel-operations

- retry: First stop: no command saved a profile; the orchestrator allowed kh profile set on the present write path. Second, send-back: the command called the converter, which the panel container cannot reach; validation now runs in a queued job of kh serve.
- worker: Backfill has preview and confirm but no digest, because the command prints none.
- scope: admin/profile_cmd.py, admin/cli.py, cli.py, deps.py, indexer/worker.py, panel/runner.py, processing/profile_check.py, processing/profile_text.py, their tests, the previewableOps mock, CHANGELOG.md.
- scope: Outside its declared files, accepted: src/knowledge_hub/admin/cli.py, src/knowledge_hub/admin/profile_cmd.py, src/knowledge_hub/cli.py, src/knowledge_hub/deps.py, src/knowledge_hub/indexer/worker.py, src/knowledge_hub/panel/runner.py, src/knowledge_hub/processing/profile_check.py, src/knowledge_hub/processing/profile_text.py, tests/integration/test_profile_save_job.py, tests/unit/test_panel_runner.py, tests/unit/test_profile_cmd.py, web/src/shared/mocks/admin/previewableOps.json.

## p34-panel-pages

- worker: Processing got tabs instead of new routes. The pipeline page shows a job's kind as its stage, for failed jobs only. The yaml package 2.9.1 was added. The pages were tested against mocks, not in a real browser.
- retry: The first full run after the merge failed test_cleanup_of_the_evaluation_groups_end_to_end once. It passed three times alone and in a second full run (7272 passed). Cause unknown.
- scope: web/package.json, web/package-lock.json, OpForm.tsx, queries.ts, two mock files, CHANGELOG.md.
- scope: Outside its declared files, accepted: web/src/admin/components/OpForm.tsx, web/src/shared/api/queries.ts, web/src/shared/mocks/admin/operations.ts, web/src/shared/mocks/admin/processing.ts.

## p36-reader-pages

- worker: Candidate and policy decisions are in CandidateCompare; DecisionForm gets a filtered list. The review answer has no findings of the shown text, so its extraction reasons are shown. CandidateCompare reads the raw 409 body because ApiError drops reason and reasons. Assessment.tsx has its own wording for reason codes.
- scope: CHANGELOG.md.

## p37-retention-metrics

- worker: Metrics are gauges read from the database, not counters. The documents-purged count still includes a leased document (p20). A text replaced only by a promotion is not kept. Documents with running or waiting work are skipped.
- review: Orchestrator review: ended grants were not deleted (no delete right). Fixed by migration 0044, a definer that deletes only grants ended by the database clock.
- scope: src/knowledge_hub/app.py, distribution/cli.py, migrations/0044_expired_grants.sql, tests/unit/test_cli_rebuild.py, the migration-list tests and CHANGELOG.md.
- retry: test_hidden_id_looks_unknown_through_routes failed once in a full run again; passed 12 isolated runs; cause unknown, test untouched. Open for the final review.
- scope: Outside its declared files, accepted: src/knowledge_hub/distribution/cli.py, src/knowledge_hub/migrations/0044_expired_grants.sql, tests/integration/test_assessment_store.py, tests/integration/test_migrate_runner.py, tests/integration/test_migration_0017.py.

## p38-end-to-end

- retry: Correction round 1 fixed two faults the end-to-end tests found: a heading finding above a table gave its passage no reason (p13b, p29), and processing reassess skipped open candidates (p23).
- worker: Limitation: only heading checks are carried to passages at read time. A finding of another check that no chunk box covers can leave a passage uncertain without a named reason. stage_app.anchor can hide such a case.
- worker: The new CI jobs (0.13.1 upgrade, enhancement route in the distribution job) have not run: CI runs only on pull requests and main.
- scope: search/snippet.py, tools/docs.py, indexer/process_revision.py, tests/unit/test_search_snippet.py, CHANGELOG.md.
- scope: Outside its declared files, accepted: src/knowledge_hub/indexer/process_revision.py, src/knowledge_hub/search/snippet.py, src/knowledge_hub/tools/docs.py.

## p39-guides

- worker: The guides follow the code where the plan differs: there is no processing retry-failed (it is kh reprocess --retry-failed); the example profiles have other names; command line backfill has no confirm or digest; khctl cannot provision an extra model.
- worker: Noticed: reassess and rederive skip by the configured profile legacy-v1; the panel waits 30 s for a validation and kh profile set 60 s.

## p40-retire

- worker: Archiving pushed openspec/specs/document-indexing over 400 lines, so the worker split it into two new capabilities, document-stages and document-assessment.
- worker: tests/integration/test_assessment_store.py names the path the change had before it was archived, in a docstring.

## p22b-raster-source

- scope: Also edited tests/unit/test_evidence_tables.py and test_evidence_content.py (they iterate MODULES, which gained markup_checks); CHANGELOG.md.
- worker: compare.py guards sources without pages and form widgets. Review note: RasterSource decodes the first frame before the pixel-cap check (bounded by Pillow's bomb limit); tighten in p22f, which may edit raster.py.
- scope: Outside its declared files, accepted: tests/unit/test_evidence_content.py.

## p22c-markup-source

- worker: Controls inside hidden HTML elements are listed (hidden=True) although their text is excluded, so a hidden form cannot confirm no_form_controls; more DOCX content controls are read; markup_docs gained APPLIES and faults_of.
- worker: For p22d: Docling readings differ from the source (DOCX group row text with trailing newlines, check box content control loses its glyph, HTML h1 reads as a title).
- conflict: CHANGELOG.md: both lines kept.

## p22d-markup-checks

- scope: 3-line close() added to evidence/markup.py (outside touches): every markup original crashed in the evidence stage without it.
- worker: unit_line_outside_table fires on the correct docx_table and html_table fixtures (the sentence stands before the table and no cell holds it). Follows the brief; the conservative uncertain outcome stays, listed in KNOWN_READING_DIFFERENCES. Tables split or joined are found by rows, so a narrow workbook block may not be detected; the other listed differences are check boxes Docling does not read and unreadable or hidden controls.
- scope: Outside its declared files, accepted: src/kh_convert/evidence/markup.py.

## p22e-raster-checks

- worker: Added a picture-only heuristic in table_boundary (blank_band_between_rules: two tables read as one); recognized check boxes now carry their box in text.read.
- scope: CHANGELOG.md is outside touches (the changelog line).
- worker: Flaky in the worker's full run, passed alone and in the merge run: tests/integration/test_confidential_matrix.py::test_hidden_id_looks_unknown_through_routes. Find the cause in the final review (it guards confidentiality).

## p28d-source-facts

- review: Orchestrator review: 1 blocking. no_form_controls of Office and HTML was confirmed from what MarkupSource reads, which skips w:sym, headers, footers, notes, shapes and script-made controls. Fixed: the fact now scans every raw part; what cannot be inspected is unknown.
- worker: Extra reasons drawn_shapes, unread_content, embedded_objects, page_not_in_reading, page_count_differs, pages_truncated. html_table holds a script, so it is unknown. Symbol characters in numbering.xml (bullet definitions) are skipped on purpose.
- scope: tests/unit/test_evidence_tables.py and CHANGELOG.md as reported by the worker.

## p22g-derive-version

- scope: CHANGELOG.md is outside touches (the changelog line); otherwise as planned.

## p22f-formats-checkpoint

- worker: Checkpoint 3 is run 53127586831 (commit 8507b91, amd64 and arm64). The head commit also edits test_convert_checkpoints.py after the tested commit. Limits in the real image: pictures stay uncertain (header row read as data, column_pattern_change, check boxes not recognized, text_agreement ocr_not_independent); DOCX and XLSX check boxes partly unread; unit_line_outside_table on correct DOCX and HTML tables; wrong readings were all marked on these fixtures.
- scope: tests/unit/test_evidence_raster_source.py (the raster pixel limit test) and CHANGELOG.md.

## p28e-source-facts-store

- level: strong: decides which further conditions of an automatic promotion are met.
- worker: A source fact may also be deleted when its document is gone (design 3.17; the purge cascade order is not fixed). An assessment without facts calls evidence again on every pass until facts arrive. The shared fake evidence stage echoes the sent hashes and adds facts.
- scope: tests/integration/test_rls_policies.py and test_schema_tables.py list the new tables; CHANGELOG.md.
- scope: Outside its declared files, accepted: tests/integration/test_schema_tables.py.

## p22h-quality-version-2

- worker: kh processing effective also prints quality_version and pipeline. The shared fake evidence now measures the applicable checks and passes them by default. Every version 1 assessment is evidence_stale for automatic promotion until kh processing reassess.
- scope: tests/integration/test_promotion_eligibility.py, test_candidate_promotion.py, test_schema_tables.py and test_stage_tables.py follow the new current version (none weakened); CHANGELOG.md.
- scope: Outside its declared files, accepted: tests/integration/test_candidate_promotion.py, tests/integration/test_schema_tables.py, tests/integration/test_stage_tables.py.

## fix-kv-items

- scope: An extra fix outside the manifest; its changes are described in the entries of the phases it fixed.

## Final review

- final: web/package-lock.json changed for the yaml 2.9.1 package (p34); the owner was asked to accept or remove it.
- final: Best Tesseract data not used by recognize.
- final: DOCX and PPTX no_form_controls could be confirmed with a picture outside the main part.
- final: A later successful run erased an unconfirmed upstream mark.
- final: No way to rechunk a registered legacy recognition without OCR, although the guide says there is.
- final: No test for headers, footers, comments and notes being left out of the comparison.
- final: No test or acceptance item for a changed model behind the enhancement route.
- final: The changed part defs Converter and DocumentProcessing are named by no test.
- final: Six deviations missing from this file; added.
- final: Legacy rechunk: rederive now reads a registered legacy native document; its assessment is never clear. Documents whose own profile is legacy-v1 are still skipped.
- final: The spec scenario of document-stages that said no command derives a legacy recognition again was corrected.
- final: OCR orientation detection stays on the system osd data, which the fingerprint does not cover; only CI proves that the image reads the best data.
- final: The picture rule for no_form_controls changed without a new fact version, because the facts were never released.
- final: Second review: kh processing rederive of a backfilled legacy recognition asks for an enhancement under mode automatic, for texts published earlier (against plan 3.8). Waiting for the owner.
- final: Owner decision: keep yaml 2.9.1 and its lockfile change; fix the rederive fault and the second review's small items before the pull request.
- final: Fix 3: only the ingestion of a new revision, its retries and an explicit request ask for an enhancement; kh reprocess of a published text no longer does. A job says so by start, profile or reprocess in its payload.
- final: A database that ran an unreleased build of this branch must delete kh.source_facts by disabling its guard trigger before reassess.
- final: An unmarked kh reprocess job queued by an earlier release and still open at the upgrade would be treated as ingestion.
- final: Third review: kh reprocess of a held pending revision that already had a text could ask for an enhancement; fixed in fix 4.
- final: A pending revision whose native run ended without a text is still new ingestion: running it again under mode automatic requests an enhancement.
- final: Recognition OCR of the native presets reads the image's Debian Tesseract data again, as 0.13.1 does, not the tessdata_best the plan names: with the best data the image self-test had wrong values without a mark. The fingerprint names the Debian files by hash; the evidence OCR stays on tessdata_best. Owner to confirm.
- final: Owner review corrections (IR01 to IR06 and the review findings) added migrations 0046 to 0048; automatic enhancement now needs a durable ingestion mark, so the plan's queue-drain upgrade step is gone.
- final: Residual, predates the branch: kh_indexer can still set documents.active_rendition and the derivation columns directly. Follow-up: column privileges as in migration 0046.
- final: Residual: revocation for a permission change is bounded by one heartbeat, and enhanced-run cleanup runs as plain SQL. Follow-up: a migrator function that deletes a run's rows by lease token.
- final: Residual: a one-letter OCR misread of a heading in a single-reading picture is not marked at passage level; a standard-pipeline picture is never clear.
- final: Residual: no model identity observed from the model is recorded, name resolution in the gate has no timeout, and an older converter or the probe sends no configuration hash to compare.

## Finishing

- final: Fix round skipped beyond the final review's fix workers: the owner asked to keep the last round narrow, so the non-blocking findings are listed in the pull request as deferred.
- scope: Out-of-scope paths recorded at the phase merges are accepted while they are in the final diff.
- final: CI on the pull request: khctl removes the switched-off enhancement services by their labels, because Compose rejects their profile then; the 0.13.1 upgrade job builds the next patch number and upgrades with the installed khctl.
