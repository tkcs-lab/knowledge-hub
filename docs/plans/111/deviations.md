# Deviations: docling-processing

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-job-lanes

- worker: The claim keeps failed jobs retryable (state IN queued, failed) because the retry backoff depends on it; the brief said queued only.
- worker: processing_worker was added to the Deps dataclass in mcp/server.py, where Deps is defined, not deps.py.
- scope: scope: src/knowledge_hub/mcp/server.py (Deps lives there)
- scope: scope: tests/integration/test_migrate_runner.py, test_migration_0017.py (migration count and order tests; owner allowed widening on the board)
- scope: scope: tests/integration/test_schema_tables.py (also in p2 touches, collision)
- review: Diff reviewed against the brief: no protected paths, no weakened tests; heartbeat stop is called redundantly but harmless. tld was unavailable to the worker; no roles are required at this point.
- scope: tests/integration/test_migration_0017.py (the migration-list assertion changed for the new migration (accepted by the owner for migration tests))

## p2-renditions-schema

- retry: Blocked first on six tests outside touches; sent back after the owner allowed three test files on the board, and merged feature (with p1) into the branch.
- worker: kh_indexer gets SELECT, INSERT, UPDATE, DELETE on kh.renditions instead of ALL, which would also grant TRUNCATE; this follows the grants of every other table.
- scope: scope: tests/integration/test_migrate_runner.py, test_migration_0017.py, test_rls_policies.py (owner allowed widening on the board)
- review: Diff reviewed against the brief and plan 3.3: tables, policies and columns match; no protected paths; no tests weakened. tld was unavailable to the worker; no roles are required at this point.
- scope: tests/integration/test_migration_0017.py (the migration-list assertion changed for the new migration (accepted by the owner for migration tests))
- scope: tests/integration/test_rls_policies.py (policy list assertion changed for the new tables)

## p3-submit-gate

- worker: kh.revision_make_published was not recreated: it never called kh.revision_digest; only the two calls inside kh.submit_revision needed the new argument.
- worker: The stop-condition comparison with pg_get_functiondef was done by checking that 0017 holds the latest definition and no later migration redefines it.
- scope: scope: tests/integration/test_migrate_runner.py, test_migration_0017.py (expected migration lists; allowed by the brief following the owner decision on the board)
- review: SQL reviewed: the function body differs from 0017 only in the upload step, the stored publish rule, the processing branch and the digest argument; upload is locked and consumed only on insert; no other function calls the dropped digest. tld was unavailable to the worker; no roles are required at this point.
- scope: tests/integration/test_migration_0017.py (the migration-list assertion changed for the new migration (accepted by the owner for migration tests))

## p4-rendition-definers

- worker: The three migration-count tests (test_migrate_runner.py, test_migration_0017.py, test_rls_policies.py) were edited for migration 0021, under the owner's earlier widening for migration phases.
- review: Open seams for later phases: the policy re-check treats the group as active when kh.groups has a row named like the document audience (kh.groups has no active column); revision_view reads reasons from quality->reasons, so the process job (p6) must store quality as {"reasons":[...],"metrics":{...}}; publishing a different revision does not supersede the old rendition, only a reprocess activation does (as plan 3.4 says); test_publish_definers.py repeats some helpers of test_rendition_definers.py. 
- scope: tests/integration/test_migrate_runner.py (the migration-list assertion changed for the new migration (accepted by the owner for migration tests))
- scope: tests/integration/test_migration_0017.py (the migration-list assertion changed for the new migration (accepted by the owner for migration tests))
- scope: tests/integration/test_rls_policies.py (policy list assertion changed for the new definers)

## p5a-processing-rules

- worker: The 32-byte minimum and existence of the converter token file are not checked at start-up; the brief lists only the two start-up rules. A later phase (p5b or p6) should check the file when it reads it.
- review: Diff reviewed against plan 3.5, 3.6, 3.18: rules, refusal texts and settings bounds match; no protected paths touched; no tests weakened. tld was unavailable to the worker; no roles are required at this point.

## p5b-converter-client

- retry: First attempt stopped on the stop condition because the checkout had no .venv; sent back with an instruction to create it, which the stack guide asks for.
- worker: Where the plan was silent: a 3xx or a 4xx other than 429 gives ConverterRejected; a connect timeout gives ConverterUnavailable and any other timeout gives ConverterTimeout.
- review: Diff reviewed against plan 3.7: redirects are not followed, the response size is capped, the contract is strict. Seam noted for the final review: the contract error category is timeout while the quality rules read timeout_total; p6 should map ConverterTimeout to timeout_total. tld was unavailable to the worker; no roles are required at this point.

## p6-process-job

- worker: The job resets a rendition to queued on any unexpected exception, not only ConverterUnavailable, so a retry can take it over. The Worker keeps the current job id on itself (self._job_id) instead of passing it through _run, so the p1 heartbeat test stub still works.
- review: Seams settled here: ConverterTimeout ends the rendition failed with reason timeout_total; the quality column is {"reasons": [...], "metrics": {...}}; deps.py refuses a converter token file that is missing or shorter than 32 bytes (the check p5a left open). tld was unavailable to the worker; no roles are required at this point.

## p7-upload-ingress

- worker: Two files outside touches were edited: src/knowledge_hub/cli.py (kh daily prints the upload purge counts there) and tests/unit/test_cli_rebuild.py (a stub for purge_uploads). The plan was silent on these points, so the worker decided: a missing, malformed or unlisted X-KH-Source is a policy refusal (403, audited policy_denied with reason upload); a 429 for no free upload slot within 5 s reads "too many uploads at once; retry later" with Retry-After 5; a body shorter than its Content-Length answe
- review: For the security review: the route is declared methods=["POST"], so Starlette answers 405 to another method before the endpoint checks the Host, which tells a caller on a non-public host that the route exists (no auth or data is reached); the body is read into memory up to KH_MAX_ORIGINAL_BYTES, bounded by the upload slots; the metric kh_uploads_total is left to p11b; the endpoint and the upload key tool are not documented yet (p13). The worker reviewed the endpoint itself, which is not an indep

## p8-review-page

- worker: The rendition is not added to the csrf_token signature in review/auth.py (outside touches); actions.py builds the token as csrf_token(.., "<digest>|<rendition>"), so a processed revision binds csrf|iat|email|rev|digest|rendition and native revisions keep the old token. For a degraded rendition the form offers accept_degraded, reject and request changes, without plain approve, because the database refuses it with P0K15.

## p9-read-citations

- worker: tests/support/processed.py (outside touches) gained the shared helper add_processed_doc so the three new test files do not each carry a copy. A native hit has heading_path "" when empty, not null; extraction is null unless the rendition state is passed or degraded.

## p10a-converter-service

- worker: The tokenizer folder is KHC_ARTIFACTS_PATH plus the docling-core tokenizer folder name for BAAI/bge-m3; the image phase p10b must bake the tokenizer there.
- worker: The converter accepts a timeout of 1 to 7200 seconds (the hub still enforces 30 to 7200) so tests can kill a child quickly; bad query parameters answer 400 and an unsupported content type answers a 200 failure with category unsupported, which the plan left open.
- worker: Beyond the brief: the child runs in its own process group and the parent kills the whole group; pages.ocr comes from assembled cells marked from_ocr; stats.chars counts non-whitespace characters of the Markdown; a child error reports only the exception type.
- review: Code reviewed: auth is checked before the body is read, size limits hold while streaming, one conversion at a time, the child is killed on memory or time overrun. Open for the security review: the child inherits the token file path and runs as the same user; the memory watch reads only the child process, not its OCR subprocesses; the Docling calls were checked against source, not run, so the p10b self-test is the first real conversion. pyproject.toml changed (packages.find include and pytest pyt

## p10b-converter-image

- worker: convert/requirements.txt has exact pins but no hashes: the torch CPU index answered 403 through the session proxy, which is the brief's stop condition. Dockerfile.convert therefore installs with pip --no-deps -r and not --require-hashes. Resolved with uv pip compile --universal (Python 3.13); the CUDA packages are left out. The torch version 2.15.0 comes from PyPI and is not checked against the CPU index.
- review: Neither the image build nor kh_convert.selftest has been run: Docker and Docling were not available to the worker. The first convert-image CI run on the pull request is the first real check of the Docling model download, the tokenizer path and the Hungarian text. The pull request names ci.yml, Dockerfile.convert and convert/requirements.txt under Security, and the missing hashes belong there too; the hash-pinned file is a follow-up that needs network access to the torch index.

## p11a-admin-commands

- worker: tests/unit/test_blobs.py (outside touches) gained test_s3_list_keys_follows_pagination. purge_documents keeps its (purged, failures) return shape because tests/unit/test_cli_rebuild.py mocks it, so failures deleting derived artifacts are added to the "document blobs failed" figure and kh daily prints no separate derived-artifact count (the brief asked for one). --retry-failed deletes only failed renditions with the current configuration hash. --cancel-queued cancels every queued process_revision

## p11b-processing-metrics

- worker: none. A 411 answer of the upload endpoint counts as refused, which the orchestrator brief did not list; a client disconnect sends no answer and is not counted; an unavailable converter that is requeued is not timed.

## p12-benchmark-tools

- worker: src/knowledge_hub/admin/cli.py (outside touches) lists the two new command modules in COMMAND_MODULES, as p11a did. The benchmark output names a file by 12 hex characters of the sha256 of its relative path and holds numbers, states and reason codes only; kh eval-search and kh bench-processing are covered by the integration tests, and the first run against real documents is the manual step ma2.

## p13-docs

- worker: Phase p13-docs: none reported by the worker. Orchestrator notes: the worker ran ruff and the unit suite only (the full suite passed after the merge, 2176 passed); the compose example pins the converter image as kh-convert:0.6.0 built locally, no registry image exists yet; the converter secret kh_convert_token is a file secret read by both services.

## p14-retire

- worker: Phase p14-retire: the worker container had no tld, so the orchestrator ran the tld ops archive, validate, render and check steps itself after the owner allowed it on the board; the spec delta needed one fix round (the MODIFIED approval requirement exceeded 500 characters, so the rendition clause became its own ADDED requirement).

## fix-1

- worker: The policy decision is duplicated narrowly in migration 0022 instead of a shared helper, because sharing it would have rewritten kh.submit_revision.
- worker: The submitter key check applies when submitted_by_sub starts with key: (the only form the hub writes, auth/keys.py), not by submitted_by_type, because tests/integration/test_process_revision.py submits as n8n_workflow with another sub and expects an auto-publish; a fail-closed check on the type needs that test changed (owner decision, left open).
- worker: The migration-list assertions in test_migrate_runner.py and test_migration_0017.py were updated for migration 0022, as the owner allowed for earlier phases.

## fix-2

- worker: convert/requirements.txt lost the torch pin and the extra index line; convert/requirements-torch.txt (CPU index only) holds torch. Hashes are still missing: the torch index answers 403 from the cloud sessions. The image build was not run.

## fix-4

- worker: the convert-image self-test failed with ModuleNotFoundError: requirements.in asked docling-slim only for the format and chunking extras, so with --no-deps the PDF and image pipeline lacked torchvision (the first import hit, TableFormer v2 module), docling-ibm-models, cv2 (docling-ibm-models declares OpenCV only as an extra), scipy (OCR), rtree (PDF backend, reading order), accelerate and psutil. Added the convert-core and models-local extras and docling-ibm-models[opencv-python-headless]; torchvision 0.29.2 joins torch in requirements-torch.txt (CPU index). The torch index and Hugging Face answer 403 from the cloud session, so the image and the real self-test were not run; the conversion path was run in a venv installed with --no-deps from these pins (torch and torchvision from PyPI) with the layout model, the TableFormer weights and the tokenizer stubbed.

## Final review

- final: p4: kh.rendition_ready published on the stored rule and re-checked too little (policy tightened, submitter key revoked or expired); fixed by fix-1 (migration 0022).
- final: p10b: the converter requirements had no hashes and one extra index served every pin; the index split was fixed by fix-2; the missing hashes remain and need an owner decision (board ask a-635d9a88d6148fd5).

## Finishing

- final: scope disposition: every out-of-scope touch of a phase was accepted and recorded with its phase; the scope check found nothing left to disposition for the feature branch (exit 0). The fix branches fix-1, fix-2 and fix-3 have no scope-check entries (the check is unavailable for fix branches).
- final: owner decision on the converter requirements hashes (board ask a-635d9a88d6148fd5, answered accept-residual): the converter requirements stay without hashes and without --require-hashes; the residual is named under Security in the pull request.
- final: fix round: 24 fixed, 3 declined. F10 asks for no code change (a green convert-image CI run and manual step ma1 stay merge preconditions for the owner); F15 (image digest) and F16 (model revisions and models.sha256) need network access to the registry and the model sources that the worker container lacks; F17 is the protected workflow .github/workflows/ci.yml. The fix round added migration 0023_rendition_hardening.sql (supersede the previous active rendition, key still bound to the policy, workflow subject not a hub key, kh_app upload insert policy) and updated the migration-list assertions in test_migrate_runner.py and test_migration_0017.py; test_rendition_definers and test_process_revision moved to live key:<id> subjects.
- final: the Final review security finding on the submitter key stays keyed on the key: prefix (fix-1); fix-3 additionally holds a workflow revision whose subject is not a hub key.
