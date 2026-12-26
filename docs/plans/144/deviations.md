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

## Finishing

- pending
