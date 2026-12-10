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

- pending

## p14-ui-config-branding

- pending

## p15-search-keyword-fallback

- pending

## p16-web-session

- pending

## p17-reader-definers

- pending

## p18-rest-catalog

- pending

## p19-rest-document-reads

- pending

## p20-rest-content

- pending

## p21-review-service

- pending

## p22-rest-reviews

- pending

## p23-web-static

- pending

## p24-mcp-links

- pending

## p25-panel-admin-build

- pending

## p26-panel-reads-audit

- pending

## p27-build-image-ci

- pending

## p28-review-retirement

- pending

## p29-panel-static-removal

- pending

## p30-distribution

- pending

## p31-retirement

- pending

## Final review

- pending

## Finishing

- pending
