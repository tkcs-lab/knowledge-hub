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

## p2-renditions-schema

- retry: Blocked first on six tests outside touches; sent back after the owner allowed three test files on the board, and merged feature (with p1) into the branch.
- worker: kh_indexer gets SELECT, INSERT, UPDATE, DELETE on kh.renditions instead of ALL, which would also grant TRUNCATE; this follows the grants of every other table.
- scope: scope: tests/integration/test_migrate_runner.py, test_migration_0017.py, test_rls_policies.py (owner allowed widening on the board)
- review: Diff reviewed against the brief and plan 3.3: tables, policies and columns match; no protected paths; no tests weakened. tld was unavailable to the worker; no roles are required at this point.

## p3-submit-gate

- pending

## p4-rendition-definers

- pending

## p5a-processing-rules

- worker: The 32-byte minimum and existence of the converter token file are not checked at start-up; the brief lists only the two start-up rules. A later phase (p5b or p6) should check the file when it reads it.
- review: Diff reviewed against plan 3.5, 3.6, 3.18: rules, refusal texts and settings bounds match; no protected paths touched; no tests weakened. tld was unavailable to the worker; no roles are required at this point.

## p5b-converter-client

- retry: First attempt stopped on the stop condition because the checkout had no .venv; sent back with an instruction to create it, which the stack guide asks for.
- worker: Where the plan was silent: a 3xx or a 4xx other than 429 gives ConverterRejected; a connect timeout gives ConverterUnavailable and any other timeout gives ConverterTimeout.
- review: Diff reviewed against plan 3.7: redirects are not followed, the response size is capped, the contract is strict. Seam noted for the final review: the contract error category is timeout while the quality rules read timeout_total; p6 should map ConverterTimeout to timeout_total. tld was unavailable to the worker; no roles are required at this point.

## p6-process-job

- pending

## p7-upload-ingress

- pending

## p8-review-page

- pending

## p9-read-citations

- pending

## p10a-converter-service

- pending

## p10b-converter-image

- pending

## p11a-admin-commands

- pending

## p11b-processing-metrics

- pending

## p12-benchmark-tools

- pending

## p13-docs

- pending

## p14-retire

- pending

## Final review

- pending

## Finishing

- pending
