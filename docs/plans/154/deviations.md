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
- final: fix-1: only the first 32 distinct words of the first 1000 characters of a query choose the snippet rows; no maximum query length was added, because that would change which requests the API accepts

## Finishing

- final: fix round: 0 fixed, 14 declined
- final: the fix round was not merged: its commit for F2 drops table text past the chunk limit without recording it, which the plan forbids; the commits stay on claude/sweet-galileo-ju5zvl--fix-2
- worker: the reflektor change report page was refused by its secret scanner (high-entropy-assignment), so no HTML page was stored
