# Deviations: single-release-operation

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-release-metadata

- review: worker had no tld in its container: no guard or roles run there; orchestrator ran roles required (none required), fast checks and release/khctl tests, all green

## p2-release-pipeline

- review: worker had no tld in its container; orchestrator ran roles required (none required), scope check (11 in scope, 0 out) and the release/khctl tests, all green
- worker: fix-1: the missing-tag grep of scripts/release_tag.sh now matches only registry missing-tag forms instead of the text of plan 3.6 (F2)
- retry: fix round fix-1 for the security-reviewer findings F1 to F4 (released-version checks, tag grep, repository validation, index digest), all fixed; worker had no tld, orchestrator ran roles (none required) and the checks

## p3-docs-and-spec

- review: worker had no tld: orchestrator ran the spec archive, spec validate and docs-index check on the feature branch
- review: shortened the Published converter image requirement text in openspec/specs/distribution/spec.md (over 500 characters made spec validate fail); the archived change copy keeps the longer text
- retry: fix round fix-2 for the docs findings (trust limit of fp-* reuse accepted by the owner and documented, release environment settings in the runbook, stale wording, retry note), all fixed; worker had no tld, orchestrator ran roles (none required) and the checks

## Final review

- final: security-reviewer: reuse of fp-* trusts a mutable registry tag; the owner decided to accept the residual risk and document it, with the narrowing settings in the runbook, instead of adding attestations
- final: second final review (after fix-1 and fix-2) approved with no blocking finding; the security-reviewer re-run reported 0 blocking

## Finishing

- worker: fix-3: the missing-tag grep of scripts/release_tag.sh now matches `"$repo:$tag: not found"` plus the registry codes `manifest unknown|name unknown` instead of the text of plan 3.6 (security re-run finding)
- fix round: 7 fixed, 5 declined (the findings round fix-3; one is the CLI error text for a malformed release.json, which needs a change in src/knowledge_hub/distribution/cli.py, outside the round's touches; the others are informational)
- review: worker had no tld; orchestrator ran roles required (none required), the diff-path check (8 files, all in the round's list), the full test suite (3021 passed), ruff and the docs-index check
- scope: p1 scope check was skipped (merged before the run resumed); every other phase and fix round is in scope
