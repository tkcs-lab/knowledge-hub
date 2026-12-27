# Deviations: pdf-symbol-repair

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-hub-figures

- None.

## p2-symbol-map

- worker: The full pytest run could not complete in the worker container (no pgvector extension); ruff and the unit tests passed.
- review: Full pytest run by the orchestrator on the merged branch with pgvector installed: 3705 passed, 9 skipped.

## p3-symbol-backend

- None.

## p4-hyphen-repair

- None.

## p5-benchmark

- None.

## p6-figures-ui

- worker: Added figures: null to a web test mock outside the phase file list, because the new field made the type check fail.
- scope: scope: web/src/shared/mocks/hub/reviews.ts

## p7-docs-retire

- None.

## Final review

- None.
- final: blocking: symbol and hyphen repairs made only in a word cell were applied but not counted, so changed text could publish without a repair mark (security-reviewer, src/kh_convert/pdf_backend.py); the earlier none entry and the first approve verdict are superseded; fix-1
- final: fix-1: the page repair in pdf_backend.py is now decided per line and applied to its words, so it no longer matches the code blocks of plan sections 3.2 and 3.3; text_repair.py gained three pure functions; no image self-test case was added for one code in two fonts, only unit tests
- final: blocking (second review): the image self-test check_repair_failure replaces a function the repair no longer calls since fix-1, so the injected failure never fires and the self-test would fail (src/kh_convert/selftest.py); not fixed, waiting for the owner
- final: fix-2, on the owner's answer to fix the second review's finding and review once more: check_repair_failure now breaks resolve_symbols instead of map_symbols, and a word takes only glyphs that are also inside its line, both differing from the code blocks of plan sections 3.2 and 3.5
- final: third review after fix-2: approve, no blocking finding

## Finishing

- final: scope: the one out-of-scope path, web/src/shared/mocks/hub/reviews.ts from p6, is accepted and still in the diff
- final: fix round: 8 fixed, 17 declined
- final: the fix round added a cap the plan does not have (a page with more than 1000 damaged cells is left unrepaired and counted as skipped), raised the convert-image job timeout from 45 to 90 minutes, and refuses font names over 128 characters; origin/main moved during the run and was merged with one CHANGELOG.md conflict, both entries kept
- final: CI: the first image self-test run failed because the layout model split the two lines of the soft-hyphen word into two paragraphs; page 4 of the fixture now puts them inside an evenly spaced paragraph (differs from the plan section 3.5 block), and the failing check prints the synthetic Markdown
