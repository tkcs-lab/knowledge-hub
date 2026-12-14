# Deviations: mcp-ai-consumption

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-audit-metrics

- worker: tool_guard reads deps.settings through getattr and skips the audit line when missing, because stub deps in two unit tests carry no settings; audit calls go through a local audit() helper.
- review: Diff reviewed against the brief: inside touches, no protected path, no test weakened; no required roles at implement_phase for this diff.

## p2-weblogin

- gate: Owner decision (ask a-8e1938dc088ea824, answered adapt): the plan was stale because main had retired the review page; the shared sign-in was extracted from web/session.py instead of review/auth.py.
- retry: First worker stopped as blocked on the stale brief; a second worker ran with a brief rewritten by the orchestrator (WebLogin gets an admit callback returning a Refusal, and an on_result callback).
- worker: WebLogin has one extra optional field log (a Logger) so refusal records keep the logger name knowledge_hub.web.session.
- review: Diff reviewed: refusal texts, cookies, headers, metrics and audit write unchanged; full unit and integration suites pass after the merge.
- scope: scope: src/knowledge_hub/web/session.py (the adapted brief names it instead of review/auth.py; accepted)

## p3-limits-readiness

- review: Plan step 1 named the settings key review_key_file, which main removed with the review page; the orchestrator corrected the worker brief so read_enabled is web_enabled and read_page.
- worker: none beyond the correction above; diff reviewed, full unit and integration suites pass after the merge.
- final: Final review: the browser application's detail views (rest_guard) were charged to the MCP opens budget because ToolCall.budget defaulted to true. fix-1 makes budget default to false and only tool_guard turns it on; a REST integration test shows detail views stay uncharged (tests/integration/test_rest_documents.py, outside the plan's touches).

## p4-client-ceiling

- review: Plan named migration 0024, which main already holds (0024_reader_views.sql); the orchestrator renumbered it to 0025_oauth_client_host.sql in the worker brief.
- retry: The worker stopped twice as blocked because the plan said test_migration_0006 and test_rls_policies stay unchanged, which the designed migration (new function, second overload, new column) makes impossible; the orchestrator allowed the minimal edits.
- scope: scope: tests/integration/test_migration_0006.py, tests/integration/test_rls_policies.py, tests/integration/test_schema_tables.py and deploy/rollback-0006.sql (two DROP FUNCTION lines for the new functions); accepted, mechanical follow-ons of the migration.
- worker: The unit test fake of the access token in test_bearer_middleware.py now carries client_id and client_host because the resolver reads them.
- scope: The migration file src/knowledge_hub/migrations/0025_oauth_client_host.sql was outside the declared touches; the plan names its number as 0025 only in prose.

## p5-citations

- review: Plan step 5 named review_key_file, which main removed; the orchestrator corrected the worker brief to session_key_file and read_page.
- scope: tests/unit/test_search_fallback.py was edited outside touches because the new hit fields changed its expectations.
- retry: Owner chose 'add' for the REST contract: the new citation fields were added to the REST response models in src/knowledge_hub/api/models.py and mirrored in web/openapi.json, web/src/shared/api/schema.d.ts and the web mocks (document.ts, search.ts), all outside touches, because the extra=forbid models rejected them (4 failing tests in test_rest_documents.py).
- scope: The web mocks web/src/shared/mocks/hub/document.ts and web/src/shared/mocks/hub/search.ts changed with the new citation fields, as part of the owner-approved REST model addition.

## p6-section

- None.

## p7-panel-check

- review: none: diff reviewed against the brief, inside touches; the docstring now says eight checks.

## p8-reader-page

- review: The plan was written before main retired the review page; the orchestrator adapted the worker brief: no review/app.py, review/auth.py helpers or review_key_file. The read page keeps its own Lax-cookie sign-in built from weblogin.build_login_routes with the web application's session key; ReadContext is carried on Deps inside the web_enabled block.
- scope: src/knowledge_hub/mcp/server.py (the Deps field read) is outside the plan's touches; added by the orchestrator to the adapted brief.

## p9-consumer-tests

- review: Diff reviewed against the brief: tests only, inside touches, no protected path, no production code changed; no required roles at implement_phase.

## p10-docs-new

- review: The plan was written before the review page was retired and the migration renumbered; the orchestrator added a note to the worker brief (browser application owns review, read page active only when web_enabled and read_page, migration 0025).

## p11-docs-reference

- review: The orchestrator corrected the worker brief: migration 0025 instead of 0024, design.md 340 lines today with the cap raised from 450 to 460 lines, and a note that the review page is retired and the read page is active only when web_enabled and read_page.

## p12-retire

- gate: tld is not installed in worker containers: the worker did the content edits (index rows, changelog, reconciling the openspec and sysml change files) and the orchestrator ran the mechanical tld ops commands (spec archive and validate, sysml archive, check and render --check, docs-index check) on the feature branch.
- worker: The first archive run failed: the MODIFIED get_doc requirement of the change omitted two scenarios that main's current spec has; the worker restored them. After the archive, spec validate warned that the requirement text exceeded 500 characters; the orchestrator shortened it in openspec/specs/mcp-search-and-read/spec.md without changing what it requires.

## Final review

- final: REST detail views were charged to the MCP opens budget (p3 seam with the browser application); fixed by fix-1, merged.
- final: Security review found that the per-group client limit can be bypassed by a signed-in person who registers a client with the allowlisted redirect and redeems their own code. The owner accepted this residual; the spec requirement, the architecture, governance, Open WebUI and configuration docs now say the limit guards against unapproved frontends and not against that person. Admin-registered confidential clients are left to a follow-up plan.
- final: fix-1 also changed the test tests/integration/test_rest_documents.py, outside the declared touches, to cover the REST budget fix.

## Finishing

- scope: Scope disposition: every out-of-scope path stayed in the final diff and is accepted; none was reverted.
- final: The fix round changed behaviour in four places beyond text: dataset row opens (row: ids) now take the hourly opens budget (F9); the sign-in routes are limited to 20 requests per minute per client address, taken from the connection address, which behind a reverse proxy is the proxy's unless forwarded headers are trusted (F11); a section read of a document with no extracted rendition now answers no_section instead of not_found (F15). The read page now writes one audit line per request with the to
- final: fix round: 14 fixed, 5 declined
