# Deviations: deployment-readiness

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-embedding-config

- worker: The example block also carries model_digest and groups as commented lines, as plan section 3.2 shows.
- None.

## p2-embedding-outage-resilience

- None.
- None.
- conflict: CHANGELOG.md conflicted with p1 (both added an entry under Added); both entries kept.

## p3-converter-publish

- None.
- review: The worker added no changelog entry because the phase does not touch it; a later phase writes the entry.

## p4-embedding-compose-khctl

- worker: khctl was compacted to stay within the 560-line cap of test_khctl_stays_short; that test is unchanged.
- None.

## p5-external-embedding-check

- None.
- None.

## p6-stale-model-safety

- worker: also edited tests/unit/test_cli_rebuild.py (a CLI test for --stale-model) outside the touches list; scope disposition: accepted. CHANGELOG.md entry added.
- None.

## p7-converter-enable-health

- worker: khctl is at the 560-line cap; the worker compacted three of its own lines rather than raise the cap.
- None.

## p8-resource-limits

- worker: CHANGELOG.md was not in touches; one line added under Unreleased (rule 2).
- conflict: CHANGELOG.md conflicted with p6's entry under Added (both added lines); both kept.

## p9-khctl-home

- pending

## p10-oauth-redirect-uris

- worker: entries are also refused when they contain a comma, whitespace or an invalid port (comma and whitespace as the brief states; the port check is an addition).
- worker: did not read oauth/allowlist.py or its test; the full unit suite (which includes test_oauth_allowlist.py) passes.

## p11-oauth-readonly-scopes

- pending

## p12-two-user-oauth-test

- worker: Test (e) asserts call-time refusal (TOOL_NOT_ALLOWED) of ingest_record, sync_document and upsert_rows for an OAuth token, because tools/list shows every tool to every caller by default; the plan wording of a filtered list holds only with hub.oauth_scopes read-only (p11). The Open WebUI guide must not claim a filtered default list.
- worker: The stack boots with read=True through the existing booted_stack helper because get_doc needs a blob store; the fixture is unchanged.
- None.

## p13-docs-embedding-and-host

- pending

## p14-docs-capacity-and-open-webui

- pending

## p15-ci-external-embedding

- worker: ci_distribution_check.py neither prints the search mode nor ingests a second record, so the script writes a small inline MCP helper that imports it and handles both.
- worker: the distribution-external job is not run yet; the egress network reaching the runner address on port 11555 (hostname -I) is unverified until CI runs it on the pull request.

## p16-release-gate

- None.
- review: The protected-change diff for .github/workflows/release.yml is outside the protected-changes flow (release workflow of the profile), so it is not applied by the run; the owner applies it by hand (manual step).

## p17-retire

- pending

## Final review

- pending

## Finishing

- pending
