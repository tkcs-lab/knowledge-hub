# Deviations: table-structure

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-table-core

- worker: none
- review: worker ran ruff and the unit tests only; the full suite and the dod role reflektor were not run for this phase

## p2-hub

- None.

## p3-converter

- None.

## p4-acceptance

- None.

## p5-web

- None.

## p6-docs-retire

- retry: the first worker stopped before the spec archive because main had changed openspec/specs; main was merged into the feature branch early and a follow-up worker finished the phase
- worker: the spec requirement on chunk source locations was too long for the validator (limit 500), so its text in openspec/specs was shortened and the detail moved into four new scenarios; no behaviour changed

## Final review

- final: a very long search query made the new snippet code block the hub, because the query words were unbounded and row words were recounted per word; fixed in fix-1

## Finishing

- pending
