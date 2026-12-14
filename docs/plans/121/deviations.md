# Deviations: single-release-operation

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-release-metadata

- review: worker had no tld in its container: no guard or roles run there; orchestrator ran roles required (none required), fast checks and release/khctl tests, all green

## p2-release-pipeline

- review: worker had no tld in its container; orchestrator ran roles required (none required), scope check (11 in scope, 0 out) and the release/khctl tests, all green

## p3-docs-and-spec

- pending

## Final review

- pending

## Finishing

- pending
