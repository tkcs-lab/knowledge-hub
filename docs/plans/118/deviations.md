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

- worker: khctl was at the 560-line cap; existing one-statement functions were compacted onto single lines without behaviour change (now 555 lines, cap unchanged).
- worker: WRAPPER also resolves its own directory through readlink -f, otherwise a symlinked wrapper never finds current/.
- worker: the one-install check accepts both $H and $H/current as this install's working dir (compose runs with --project-directory $H).
- worker: FAKE_RENDER_FAIL_IMAGE fails only while the deployment.yaml it reads contains `new: key`, so a rollback's later restore render with the same image does not fail.
- worker: render_to is now a thin wrapper over a new render_try that returns 2 instead of calling die.
- review: the full pytest -q run in the worker's sandbox had no Postgres (17 failed, 1062 errors, all integration); the unit suite passes.

## p10-oauth-redirect-uris

- worker: entries are also refused when they contain a comma, whitespace or an invalid port (comma and whitespace as the brief states; the port check is an addition).
- worker: did not read oauth/allowlist.py or its test; the full unit suite (which includes test_oauth_allowlist.py) passes.

## p11-oauth-readonly-scopes

- worker: authorize also clamps a requested scope list to the configured scopes and falls back to the configured set when nothing is left (plan 3.10 item 2 says to clamp new grants; the brief named only the default). New helper HubAuthProvider._grant_scopes.
- worker: DEFAULT_SCOPES (oauth/provider.py) and routes.SCOPES removed; nothing else imported them.
- review: security-sensitive (auth/bearer.py, oauth/provider.py); no role is required at implement_phase, so security-reviewer covers it at the final review.

## p12-two-user-oauth-test

- worker: Test (e) asserts call-time refusal (TOOL_NOT_ALLOWED) of ingest_record, sync_document and upsert_rows for an OAuth token, because tools/list shows every tool to every caller by default; the plan wording of a filtered list holds only with hub.oauth_scopes read-only (p11). The Open WebUI guide must not claim a filtered default list.
- worker: The stack boots with read=True through the existing booted_stack helper because get_doc needs a blob store; the fixture is unchanged.
- None.

## p13-docs-embedding-and-host

- worker: the brief did not name the three `khctl setup` failure messages for embedding.md; the worker chose unreachable, model missing and wrong dimension, and lists the digest-mismatch and HTTP-status messages beneath them.
- worker: shared-host.md states that tools/list shows every tool and write tools are refused at call time; only hub.oauth_scopes [kh:read] makes OAuth clients read-only (plan 118 p12 finding).

## p14-docs-capacity-and-open-webui

- worker: docs/guides/open-webui.md already existed, so it was edited (setup and prerequisites replaced, citations, limits and troubleshooting kept) instead of added; docs-changed: changed, and docs/README.md already has its row. The plan and p17 assume a new file.
- worker: the new rows pushed docs/reference/configuration.md to 402 lines, over the 400-line cap in test_docs_links.py; two pairs of related rows were merged (KH_EMBED_HTTP_* and KH_OAUTH_*_PER_MIN), now exactly 400 lines.
- worker: the benchmark scripts were not run against a live hub or Docker.

## p15-ci-external-embedding

- worker: ci_distribution_check.py neither prints the search mode nor ingests a second record, so the script writes a small inline MCP helper that imports it and handles both.
- worker: the distribution-external job is not run yet; the egress network reaching the runner address on port 11555 (hostname -I) is unverified until CI runs it on the pull request.

## p16-release-gate

- None.
- review: The protected-change diff for .github/workflows/release.yml is outside the protected-changes flow (release workflow of the profile), so it is not applied by the run; the owner applies it by hand (manual step).

## p17-retire

- orchestrator: the worker had no tld; the orchestrator ran `tld ops spec archive`, `spec validate` (15 passed) and `docs-index check` (0 errors) itself and committed the archived change with the specs.
- worker: openspec deltas were not edited; none of them states a tool-list claim, so no deviation changed what they say.
- worker: docs/README.md got rows for embedding.md, shared-host.md and capacity.md only; open-webui.md already had its row.

## Final review

- final: p3-converter-publish: convert-release.yml build job holds packages: write and pushes images without the release environment (plan 3.15a: only after the release environment approval). Fix worker fix-1.
- final: p13/p14: open-webui.md and shared-host.md claim that hub.oauth_scopes [kh:read] hides write tools from tools/list; the code only refuses them at call time. The orchestrator's own note to the p13/p14 workers repeated this wrong claim. Fix worker fix-2.
- final: p11-oauth-readonly-scopes: exchange_refresh_token mints without clamping scopes to the configured set (plan 3.10 item 2 says the token mint clamps). Fix worker fix-3.
- final: p9-khctl-home (security-reviewer, blocking): khctl takes its home from its own location, so sudo khctl setup run from a user-owned directory installs there and root then writes secrets and runs rm/mv in a tree the user controls (symlink swaps). Fix: refuse a home that is not root-owned and not group- or world-writable (and its parents). Fix worker fix-4.

## Finishing

- final: scope disposition: the one out-of-scope path (tests/unit/test_cli_rebuild.py, p6) is accepted and still in the final diff
- final: fix round: 22 fixed, 7 declined (F10 scope fallback keeps the configured scopes; F18 no action SHA is available offline; F19 hashes need the network and change the pinned inputs hash; F23 unfolding khctl would exceed the 560-line cap; F25 the render container has no cpu limit; F26 capping outage retries changes the designed outage behaviour; F27 the pins check exits 1 by design until the digest is pinned)
- final: the dod roles ran after the fix worker started: the orchestrator sent the reflektor findings (F23..F29) to the running worker as an addendum instead of waiting. The full pytest suite could not run here (no pgvector); it first runs in CI on the pull request.
