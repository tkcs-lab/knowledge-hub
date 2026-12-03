# Deviations: kh-dashboard

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-migration-keys

- retry: The first run stopped because tests/integration/test_schema_tables.py lists the api_keys columns; the orchestrator sent the worker back to add the workflow_url column to that test.
- worker: The worker also renamed test_eight_migrations_are_shipped to test_nine_migrations_are_shipped.
- conflict: CHANGELOG.md conflicted with the p4 entry; both entries kept.
- review: The worker could not run tld steps; the orchestrator ran the roles check (none required), the scope check and the checks. The migration SQL equals plan section 3.6 character for character.
- scope: scope: tests/integration/test_schema_tables.py is outside touches, added on the orchestrator instruction; accepted.

## p2-catalog-view

- review: The worker could not run tld steps; the orchestrator ran the roles, scope check and checks. The catalog integration test could not run on the worker (no pgvector), so it is unverified there.

## p3-forgejo-pulls-sudo

- worker: The pull and Sudo endpoints are built from the plan and are unverified against a real Forgejo (mb1 and ma1 cover that). merge returns unavailable on a transport error, and invalid inputs raise SudoRefused with code invalid; the plan named neither.
- review: The worker could not run tld steps; the orchestrator ran the roles check (none required), the scope check and the fast checks. The diff was compared with plan section 3.5 and matches.

## p4-hub-review-url

- review: The worker could not run tld steps or the Postgres integration tests (no pgvector there). The orchestrator ran the roles check (none required), the scope check, the fast checks and the propose, deletion, move and tool-schema tests after the merge: all pass.

## p5-membership-context

- pending

## p6-gate-roles

- pending

## p7-user-overview

- pending

## p8-user-documents

- pending

## p9-requests-read

- pending

## p10-requests-write

- pending

## p11-ui-shell-overview

- pending

## p12-ui-documents-requests

- pending

## p13-docs-guides

- pending

## p14-retire

- pending

## Final review

- pending

## Finishing

- pending
