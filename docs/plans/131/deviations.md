# Deviations: panel-datasets-and-hub-networks

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-preview-capability

- None.

## p2-dataset-guidance

- worker: OpField.maxLength is a length limit counted in code points, not an input attribute, so nothing is cut silently (design 3.2).

## p3-network-config

- review: Worker ran the checks by hand instead of the dod playbook; full pytest and the web verify were not run in the phase.

## p4-khctl-networks

- worker: The CI script additions were syntax-checked only, not run: there is no Docker stack in the worker. The distribution CI job is the first run.
- review: Rollback renders the restored pre-upgrade deployment.yaml a second time to preflight it and to detect lost networks; if that render fails it puts the current file back and exits 2. Design 3.3 does not spell this out.

## p5-docs-and-retirement

- None.

## Final review

- None.

## Finishing

- final: Scope: no out-of-scope paths in any phase.
- final: Fix round: the hub now requires SCRAM authentication for a PostgreSQL connection over the network with a password, which the design does not ask for; the changelog says so.
- final: fix round: 6 fixed, 2 declined
