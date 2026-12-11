# Deviations: unified-ui

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-hub-api-contract

- worker: none reported; the worker named the ReviewDetail facts keys and DecisionAnswer.state itself (the plan fixes no names), p21 confirms them
- review: diff inside touches (plus the changelog line); no protected path; scope check ran after the merge and was skipped
- retry: the worker had no tld in its container, so the orchestrator ran the roles check (no role required at implement_phase)

## p2-admin-api-contract

- worker: OpRequest has dry_run and config_sha256 instead of the preview field the brief names, because panel/api_ops.py reads those keys; an OpAccepted model was added for the 202 answer; later phases (p10, p11) must use dry_run
- worker: out of scope, left open: the generated admin OpenAPI describes errors as the hub error shape (message) while the panel answers detail, and types the op job id as uuid although it is 32 hex characters
- review: diff inside touches, no panel file changed, scope check ok (5 in scope); the worker had no tld, so the orchestrator checked roles (none required)

## p3-web-tooling

- worker: none reported by the worker
- review: diff inside touches, no protected path, scope check ok (16 in scope); the worker had no tld, so the orchestrator checked roles (none required)
- gate: owner decision: merged although the verify_after_merge build step fails after this phase, because web/index.html names src/reader/main.tsx which p4 creates; lint, typecheck and the 6 tests pass; the build check is expected red until p4

## p4-web-shell

- worker: tests import src/shared/theme/jsdomPolyfills.ts (matchMedia, ResizeObserver) instead of editing vitest.setup.ts, which is outside the phase touches; the Reviews pending-count badge is left to p8; library sub-entries link to /library/<prefix>, /library/source, /library/group
- worker: out of scope, left open: web/.gitignore does not exist so web/node_modules and web/dist show as untracked (the plan adds the ignore rules in section 3.17, later phase); the live reader build emits a separate msw chunk loaded only behind isMock()
- review: diff inside touches (50 files, scope ok), no protected path; the worker had no tld, so the orchestrator checked roles (none required); npm run verify and the admin build pass after the merge

## p5-reading-components

- worker: pdfjs-dist 6.5.438 dropped isEvalSupported from its types and has no eval path; PdfPreview passes isEvalSupported false through a widened type; heading ids keep Unicode letters and digits; PdfPreview has no test yet, a render check is needed in p7 or the e2e phase
- retry: the worker first committed web/node_modules and web/dist by mistake (no ignore file exists); it declined a force-push of its phase branch, so the orchestrator merged a clean local commit with the identical tree (13 files) instead of the phase branch history; the phase branch stays on origin with the large blobs and must not be merged
- review: diff inside touches, no protected path, scope check ok (12 in scope); the worker had no tld, so the orchestrator checked roles (none required)

## p6-home-library

- worker: The worker added CHANGELOG.md entries outside the phase touches (scope check: out of scope, collides with p31-retirement; accepted, as in earlier phases). The worker had no tld plugin, so the orchestrator ran the tld steps.

## p7-document-page

- worker: The worker added a CHANGELOG.md entry outside touches (accepted); it conflicted with the p10 line and the orchestrator kept both. The worker had no tld plugin, so the orchestrator ran the tld steps.

## p8-reviews-pages

- worker: The worker added a CHANGELOG.md entry outside the phase touches (the scope check lists it as out of scope, colliding with p31-retirement; accepted, one line, same as earlier phases). The worker had no tld plugin, so the orchestrator ran the tld steps.

## p9-search-datasets

- worker: The worker added a CHANGELOG.md entry outside touches (accepted). The worker had no tld plugin, so the orchestrator ran the tld steps.

## p10-admin-operations

- worker: The worker added web/src/admin/components/QueryState.tsx (a small loading/error helper, outside touches; scope check lists it as colliding with p4-web-shell; accepted) and a CHANGELOG.md entry (outside touches, accepted). The worker had no tld plugin, so the orchestrator ran the tld steps.
- review: The merge had a CHANGELOG.md conflict with p6 (both added a line under Added); the orchestrator kept both lines. The issue comment 'Phase p10 merged' was posted a minute before the conflict was resolved (the merge commit followed).

## p11-admin-directory-pages

- worker: The worker added a CHANGELOG.md entry outside touches (accepted); it conflicted with an earlier line and the orchestrator kept both. The worker had no tld plugin, so the orchestrator ran the tld steps.

## p12-admin-read-pages

- worker: The worker added a CHANGELOG.md entry outside touches (accepted). The worker had no tld plugin and no .venv, so it did not run ruff or pytest; the orchestrator ran them after the merge (green).

## p13-prototype-e2e

- review: Trusted Types (plan 3.12 deviation, owner decision 'narrow'): the default policy's createHTML now accepts a string only when it contains no '<' (Mantine 9.9 writes its theme CSS variables as style text through dangerouslySetInnerHTML); markup, createScript and createScriptURL are still refused. Changed web/src/shared/security/trustedTypes.ts and its test.
- review: PDF.js worker (risk R3, owner decision 'fix'): a named pdfjs Trusted Types policy whose createScriptURL accepts only the exact same-origin URL of the PDF.js worker asset passed by PdfPreview.tsx; the worker is handed to PDF.js as workerPort. This goes beyond 3.12, where the pdfjs policy only covered createHTML. Orchestrator note: the policy compares the input to the URL its caller passes, so the restriction is one build constant (PdfPreview), not a fixed list.
- review: Mantine Drawer style nonce (risk R1, owner decision 'fix'): installStyleNonce sets __webpack_nonce__ from the kh-style-nonce meta so react-remove-scroll tags its inline style; the CSP is unchanged (no unsafe-inline).
- worker: Page defects found by the e2e suite and fixed outside p13's touches with owner approval: PdfPreview.tsx destroyed a document that had no destroy (now destroys the loading task and terminates the worker; new PdfPreview.test.tsx), NavList.tsx (a parent entry now navigates as well as toggling), theme.ts and BrandingProvider.tsx (WCAG AA contrast for dimmed text, dark anchors, light variants and filled badges through a cssVariablesResolver), mocks/admin/operations.ts (member.add applied announces restart_expected). Two more axe fixes, approved by the owner in a separate answer: FacetTree.tsx (aria-expanded removed from a paragraph) and DocumentPanel.tsx (Drawer close button named Close).
- gate: p13 needed two retries: the first attempt stopped on R1 (Mantine CSS variables vs Trusted Types), the second on R3 and R1 plus page bugs; the third (revision) went green: e2e 36 passed, 2 skipped (the @screenshot tests of the phone projects by design). The worker ran no ruff (no .venv); the orchestrator ran ruff, pytest -m unit, verify and e2e after the merge. Known remaining mock gaps: a download navigation is not answered by the mock service worker (request URL asserted instead), journey 3 uses #page=2 because the mock PDF has two pages.
- review: Out-of-scope paths of p13, accepted with the owner's decisions (fix, a11y): web/src/reader/components/PdfPreview.tsx, web/src/reader/components/PdfPreview.test.tsx, web/src/reader/components/NavList.tsx, web/src/reader/components/FacetTree.tsx, web/src/reader/components/DocumentPanel.tsx.
- review: More out-of-scope paths of p13 (risks R1 and R3 and the contrast fixes): web/src/shared/security/install.ts, web/src/shared/security/trustedTypes.test.ts, web/src/shared/theme/theme.ts, web/src/shared/theme/BrandingProvider.tsx, web/src/shared/mocks/admin/operations.ts.

## p14-ui-config-branding

- worker: CHANGELOG.md, docs/reference/configuration.md and src/knowledge_hub/distribution/bundle/kh.example.yaml were changed outside touches (configuration.md collides with p31, the bundle example with p30); accepted. The worker had no tld CLI; the orchestrator ran the roles, scope and diff checks.

## p15-search-keyword-fallback

- worker: The worker added a CHANGELOG.md entry outside touches (accepted). The worker had no tld plugin, so the orchestrator ran the tld steps. Note: mode is also keyword when the caller's groups are not embeddable (no embedding attempted), as 3.10 specifies.

## p16-web-session

- worker: CHANGELOG.md and tests/unit/_web_fakes.py (shared test fakes) were outside touches; accepted. check_write gained an optional key argument. The worker had no tld CLI; the orchestrator ran roles (none required), scope check and diff review.

## p17-reader-definers

- worker: CHANGELOG.md changed outside touches (collides with p31); accepted. The worker had no tld CLI; the orchestrator ran roles (none required), scope check and diff review.
- review: Final security review (blocking): plan 3.9 said revisions retired and decided are shown in History, but kh.retire_pending retires never-approved pending proposals with decided_at set, so a key revoke exposed them to the group. fix-2 edits migration 0024 in place (not on main yet): both definers also require published_authority IS NOT NULL; History approved_by is the e-mail for u: subjects only. Tests fail without the fix (checked). The plan text of 3.9 stays as written.

## p18-rest-catalog

- worker: CHANGELOG.md and src/knowledge_hub/mcp/server.py were outside touches; the latter only adds the optional Deps.web field (type-checking import), needed by deps.py; accepted. The worker had no tld CLI; the orchestrator ran roles (none required), scope check and diff review.
- worker: Reported by the worker and not fixed in p18 (open items for the final review): (1) list_documents needs KH_CURSOR_KEY_FILE and answers 500 without it, but web_enabled does not require that key; (2) GET /api/v1/ui/config sets font_family to the empty string because branding.ui_config_answer returns None and the p1 model wants a string (p14/p1 mismatch, worked around in web/routes.py); (3) DocumentRow.url is built inline in read/documents.py and p24 links.py should replace it if p24 can; (4) the slow pytest marker is registered in tests/integration/conftest.py because pyproject.toml is outside touches; (5) kh_web_requests_total route labels must match ^/api/v1/[a-z0-9_/{}]*$ or they count as other.
- review: Final review finding 1 (blocking): the per-request REST log line of plan 3.19 was missing; fix-1 added it in web/guard.py (one info line: route template, status, duration) with tests/unit/test_web_guard.py. A handler that raises is answered 500 and logged; only an exception from the session lookup, the rate limiter or the usage write escapes the guard unlogged. The worker had no tld CLI; the orchestrator ran the checks.

## p19-rest-document-reads

- worker: CHANGELOG.md was outside touches (collides with p31); accepted. The worker had no tld CLI; the orchestrator ran roles (none required), scope check and diff review.

## p20-rest-content

- worker: CHANGELOG.md was outside touches (collides with p31); accepted. The worker had no tld CLI; the orchestrator ran roles (none required), scope check and diff review.

## p21-review-service

- worker: none beyond the missing tld CLI in the worker; the orchestrator ran roles (none required), scope check (all files inside touches) and diff review. No existing test file changed.

## p22-rest-reviews

- worker: CHANGELOG.md was outside touches (collides with p31); accepted. The worker had no tld CLI; the orchestrator ran roles (none required), scope check and diff review. Orchestrator note: the fresh sign-in rule compares the session iat with KH_REVIEW_SESSION_MINUTES, as in the HTML page.

## p23-web-static

- worker: CHANGELOG.md was outside touches (collides with p31); accepted. The worker had no tld CLI; the orchestrator ran roles (none required), scope check and diff review. Orchestrator note: hostguard prefixes are plain startswith matches (for example /library also matches /libraryx, which the app answers 404).

## p24-mcp-links

- worker: CHANGELOG.md was outside touches (collides with p31); accepted. The worker had no tld CLI; the orchestrator ran roles (none required), scope check and diff review. Duplication left for the final review: links.doc_url and the inline doc_url in web/reads.py (and the inline DocumentRow.url in read/documents.py) build the same URL shape but are separate functions, because web/ is outside p24's touches.

## p25-panel-admin-build

- review: CHANGELOG.md was outside touches (collides with p31) and conflicted at merge; resolved by keeping both lines. The worker had no tld CLI; the orchestrator ran roles (none required), scope check and diff review.

## p26-panel-reads-audit

- worker: CHANGELOG.md was outside touches (collides with p31); accepted. The worker had no tld CLI; the orchestrator ran roles (none required), scope check and diff review.

## p27-build-image-ci

- worker: none beyond the missing tld CLI in the worker; the orchestrator ran roles (none required although the profile posture is critical for CI and Dockerfile changes), scope check (all inside touches) and diff review against plan 3.17, and ran the web build, size check (281.0 KiB of 350 KiB) and licences script locally. The pull request must name .github/workflows/ci.yml and Dockerfile under Security. The Docker image itself was not built here.

## p28-review-retirement

- worker: CHANGELOG.md, tests/integration/test_rest_reviews.py (shared helpers moved in after test_review_page.py was deleted), tests/integration/test_sync_document.py and tests/unit/test_review_service.py (removed the render-based assertions) were outside touches; accepted. test_review_actions.py was rewritten against the REST endpoint and the service; the cross-site and logout cases are covered by test_rest_reviews.py and p16 tests. The worker had no tld CLI; the orchestrator ran roles (none required), scope check and diff review.

## p29-panel-static-removal

- worker: Worker had no tld CLI; orchestrator ran roles, scope and diff checks. CHANGELOG.md touched outside touches (accepted; collides with p31).

## p30-distribution

- worker: Worker had no tld CLI; orchestrator ran roles, scope and diff checks. CHANGELOG.md edited outside touches (accepted; collides with p31).

## p31-retirement

- gate: Worker had no tld CLI; orchestrator ran the spec and sysml archive, validate, render and docs-index steps. Spec validation failed after the archive (web-ui Purpose placeholder; two requirements over 500 characters in knowledge-governance and mcp-search-and-read); the orchestrator set the Purpose and moved the extra sentences into scenarios. Open: stale comment in api/models.py names review/render.py.

## Final review

- final: final: (blocking, p18) the per-request REST log line of plan 3.19 was missing; fixed by fix-1 and confirmed by round 2.
- final: final: (blocking, deviations file) four records were cut at 510 characters by the add command; restored by the orchestrator, confirmed by round 2.
- final: final: (blocking, p17, from the security reviewer) the history definers of migration 0024 exposed never-approved revisions that kh.retire_pending retires; fixed by fix-2 in place and confirmed by round 2 and a second security pass.

## Finishing

- final: Scope disposition: every out-of-scope path recorded during the run (CHANGELOG.md, the shared test helpers and the docs touched by several phases) is accepted; the results file shows no reverted phase.
- final: fix round: 18 fixed, 5 declined
- final: Fix round declined F14, F19 and F22 (Dockerfile digest pin, action and Playwright pins, image smoke test: protected paths or a Docker build), F21 (a real-hub end-to-end CI job is a feature) and F23 (the report tool's title warning, not repository content).
- final: Fix round behaviour changes: F2 makes kh serve refuse to start when KH_SESSION_KEY_FILE is set and KH_CURSOR_KEY_FILE is not; F9 makes sync_document refuse a source_url whose scheme is not http or https; F13 answers 413 for a decision body over 16 KiB; F17 only wraps migration 0024 (its checksum changed, harmless while unreleased).
- final: The orchestrator corrected three doc lines made stale by F2 (docs/guides/runbook.md, docs/reference/configuration.md, CHANGELOG.md) after the fix round.
