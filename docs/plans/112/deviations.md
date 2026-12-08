# Deviations: self-contained-distribution

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-deployment-config

- worker: none reported; worker added a kh distribution render --image option so khctl can pass the image override (plan 3.6 left the route open)
- review: worker brief named the manifest entry in the plan instead of pasting it; worker could not run tld, so roles were run by the orchestrator (none required at implement_phase); verify_after_merge -k khctl selects no test until p4

## p2-bundle

- None.
- review: worker could not run tld, so roles were run by the orchestrator (none required); worker prompt named the manifest entry instead of pasting it
- gate: CI job distribution failed on the first run: the exported wrapper khctl exec current/khctl, which does not exist before the first setup. The wrapper now runs the unpacked release when current is missing (the plan 3.2 wrapper text changed; the export still never writes current); test_wrapper_runs_the_release_before_current_exists added

## p3-garage-status

- None.
- review: worker could not run tld, so roles were run by the orchestrator (none required); worker prompt named the manifest entry instead of pasting it

## p4-khctl-core

- None.
- conflict: CHANGELOG.md: both phases added a line to the same Unreleased list; kept both lines
- review: worker could not run tld, so roles were run by the orchestrator (none required); worker prompt named the manifest entry instead of pasting it; p6 must release the lock before its exec in upgrade (worker note)
- final: fix-1 (final review finding 2): khctl setup pulls with --policy missing when KHCTL_IMAGE is set

## p5-backup-restore

- retry: first merge was red: test_setup_order in test_khctl.py is flaky (pipeline logs two docker calls in either order); merge undone locally, fix sent back to the worker
- worker: object store handed to backup and restore_objects is a small wrapper with the bucket built in rather than a raw boto3 client (plan did not specify); runbook.md still describes old backup flow, left for p8
- review: worker could not run tld, so roles were run by the orchestrator (none required); first merge was red on a flaky test, fixed by the worker in the retry round; full pytest -q passes locally with Postgres
- scope: scope: docs/guides/runbook.md and tests/unit/test_khctl_upgrade.py changed by fix-1 (final review finding 1, before-restore copy moved to backups/); accepted
- final: before-restore copy moved from config/kh.yaml.before-restore to backups/kh.yaml.before-restore (symlink safety, final review round 1); the plan Design text still names the old path
- scope: scope: docs/reference/distribution.md changed by fix-2 (GNU coreutils note); accepted
- final: fix-2 (final review round 2 finding 1): safe_write stages in root-only backups/ with mktemp, then mv -T; before-restore copy skipped with a stderr note when config/kh.yaml is not a regular file

## p6-upgrade

- worker: worker removed test_unavailable_commands from tests/unit/test_khctl.py (it asserted the upgrade and rollback stubs); release_image honours UPGRADE_IMAGE; khctl is 504 lines (plan allows about 500)
- review: worker could not run tld, so roles were run by the orchestrator (none required); full pytest -q passes locally with Postgres
- scope: scope: tests/unit/test_khctl.py (stub test removal; file owned by p4 and p5; accepted)

## p7-ci-e2e

- worker: search check matches a hit by title, not source_ref, because search hits carry no source_ref; the distribution job was not run (no Docker in the worker session), acceptance proven statically only
- review: worker could not run tld, so roles were run by the orchestrator (none required); ci.yml gains a distribution job (no secrets, no permissions, no pull_request_target); risk: khctl setup pulls the local-only image knowledge-hub:ci, first CI run may fail there
- gate: CI job distribution failed at khctl config check: the ci-records record policy lacked publish: auto (record policies must be auto); fixed in tests/fixtures/distribution/kh.ci.yaml and test_distribution_fixtures.py added so the fixtures are validated in the unit suite
- gate: CI job distribution: kh key create --out writes the line key: <key>, so the script now takes the value after key: (the whole line was sent as the bearer token, 401 bearer_unknown); the stack install, second setup and status already passed in CI
- gate: CI job distribution: the mcp 2.x client names the result fields is_error and structured_content (script fixed), and the search check now polls up to 2 minutes because the worker embeds a new record asynchronously

## p8-docs

- worker: owner decision (ask a-01ec42f5c78be0c2): distribution reference sections live in a new docs/reference/distribution.md because configuration.md was at the 400-line limit; p8 also fixed one line of docs/guides/runbook-identity.md at the owner's request
- scope: scope: docs/reference/distribution.md and docs/guides/runbook-identity.md (owner approved, accepted)
- retry: first report was blocked on the doc placement decision; revised after the owner answered
- review: worker could not run tld, so roles were run by the orchestrator (none required); docs index rows for the two new docs are left to p9; full pytest -q passes locally with Postgres

## p9-retirement

- None.
- review: worker could not run tld, so the orchestrator ran spec archive and validate, sysml archive, render and check, and the docs index check on the feature branch; docs README gets a row for the new distribution reference per the owner decision, the configuration row is unchanged
- final: fix-1 (final review finding 3): six per-phase CHANGELOG bullets removed, one #112 Added bullet kept

## Final review

- final: 1 blocking (p5-backup-restore): khctl restore and write_example write through symlinks in the panel-writable config/ as root; fix-1 keeps the before-restore copy under backups/ and refuses symlinks
- final: 2 blocking (p4-khctl-core): khctl setup pulls the local-only image knowledge-hub:ci in the distribution CI job; fix-1 pulls with --policy missing when KHCTL_IMAGE is set
- final: 3 blocking (p1 to p9): p1 to p6 edited CHANGELOG.md outside touches, leaving seven overlapping #112 bullets; fix-1 reduces them to the single p9 bullet
- final: the reviewer security AGENT-REPORT lacked at=implement_final, so tld roles verify exited 1; the second review must use the exact report format
- final: round 2, 1 blocking (p5-backup-restore): safe_write stages its temp file in panel-writable config/, so a planted symlink can still redirect or chmod a root write; owner decision needed
- None.
- scope: scope: docs/guides/runbook.md changed by a fix round (fix-1, fix-2 or fix-3) for a final review or non-blocking finding; accepted
- scope: scope: tests/unit/test_khctl_upgrade.py changed by a fix round (fix-1, fix-2 or fix-3) for a final review or non-blocking finding; accepted
- scope: scope: docs/reference/distribution.md changed by a fix round (fix-1, fix-2 or fix-3) for a final review or non-blocking finding; accepted
- scope: scope: src/knowledge_hub/cli.py changed by a fix round (fix-1, fix-2 or fix-3) for a final review or non-blocking finding; accepted
- scope: scope: src/knowledge_hub/distribution/bundle/compose.yaml changed by a fix round (fix-1, fix-2 or fix-3) for a final review or non-blocking finding; accepted
- scope: scope: src/knowledge_hub/distribution/render.py changed by a fix round (fix-1, fix-2 or fix-3) for a final review or non-blocking finding; accepted
- scope: scope: tests/unit/test_cli_daily_every.py changed by a fix round (fix-1, fix-2 or fix-3) for a final review or non-blocking finding; accepted
- scope: scope: tests/unit/test_distribution_bundle.py changed by a fix round (fix-1, fix-2 or fix-3) for a final review or non-blocking finding; accepted
- scope: scope: tests/unit/test_distribution_render.py changed by a fix round (fix-1, fix-2 or fix-3) for a final review or non-blocking finding; accepted

## Finishing

- scope: scope disposition: every recorded out-of-scope path is still in the final diff and accepted; fix-3 also changed src/knowledge_hub/cli.py, compose.yaml, render.py and their tests for the non-blocking findings
- final: tests/unit/test_khctl_upgrade.py size cap for khctl raised from 520 to 560 lines by fix-3 (khctl is 542 lines; the plan said about 500); accepted
- final: F10: the Design text of plan.md still names config/kh.yaml.before-restore; the move to backups/ is recorded under p5-backup-restore and plan.md is not edited
- final: fix round: 14 fixed, 8 declined
