# Deviations: unified-knowledge-model

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-authority-schema

- worker: A document whose authority is unverified or a custom category keeps its tier: the plan maps only authoritative and reference to a tier
- gate: Owner decision (ask a-17f3c6f4bb4149d0): migration phases may update the four schema inventory tests to list what they add; test_chunk_owner_check gives the ownerless chunk an explicit authority instead of a column default
- retry: First attempt stopped blocked on 8 existing tests as its brief required; the same worker finished after the owner decision
- review: An UPDATE of kh.records.authority does not propagate to its chunks (no record-side propagate trigger exists, as before); later phases that change record authority must update chunks themselves
- scope: tests/integration/test_migrate_runner.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_migration_0002.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_rls_policies.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_schema_tables.py: inventory test updated under the owner decision; also touched by p21-drop-git

## p2-policy-config

- worker: evaluate never returns reason submitter: WriteRequest has no submitter field, so the caller decides membership; submitter is only listed in engine.REASONS
- worker: Error texts the plan leaves open were worded by the worker (record policies need publish auto, cannot set on_update, authority above max_authority, unknown category, publish_reduced and reduced_authority pairing)
- worker: evaluate maps withdraw to publish now (plan gives no mapping) and denies an unknown requested category as authority_above_max (fail closed)
- review: Worker container had neither tld nor Postgres; the orchestrator ran roles (none required), the scope check and the full unit and integration suites after the merge

## p3-governance-tables

- worker: The step list lives in setup/cli.py, not setup/steps.py: governance registered there after tech (so after labels) and before forgejo
- worker: kh.audit_events has a kh_migrator_all policy (required by the RLS inventory test); append-only is enforced by revoking UPDATE, DELETE and TRUNCATE from the owner and by refusing triggers
- worker: Until p17, governance apply replaces kh.approvers with the kh.yaml approvers only (no directory approvers are written yet)
- scope: src/knowledge_hub/setup/cli.py: step registration; also touched by p19-remove-forgejo-admin
- scope: tests/integration/test_migrate_runner.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_migration_0002.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_rls_policies.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_schema_tables.py: inventory test updated under the owner decision; also touched by p21-drop-git

## p4-revisions-schema

- worker: The successor lookup lives in kh.mark_record_outdated (0008); it was recreated with only the state = published clause added (checked by diff)
- review: documents.review_by stays NOT NULL from the baseline although plan 3.4 says NULL; a later phase that inserts draft documents must relax it
- review: Worker did not re-run the full suite after its last edits; the orchestrator ran lint, unit and integration suites after the merge, all green
- scope: tests/integration/test_migrate_runner.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_migration_0002.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_rls_policies.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_schema_tables.py: inventory test updated under the owner decision; also touched by p21-drop-git

## p5-review-role-submit

- pending

## p6-publish-definers

- pending

## p7-search-authority

- pending

## p8-catalog-usage

- pending

## p9-key-policies

- pending

## p10-revision-store-indexing

- pending

## p11-source-sync-tools

- pending

## p12-review-foundation

- pending

## p13-review-page-read

- pending

## p14-review-page-actions

- pending

## p15-remove-propose

- pending

## p16-admin-governance

- pending

## p17-approvers-sync-panel-api

- pending

## p18-remove-git-indexing

- pending

## p19-remove-forgejo-admin

- pending

## p20-remove-forgejo-config-panel

- pending

## p21-drop-git

- pending

## p22-docs

- pending

## p23-retirement

- pending

## Final review

- pending

## Finishing

- pending
