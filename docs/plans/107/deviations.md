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

- review: The worker could not run tld steps; the orchestrator ran the roles check (none required), the scope check and the checks, and compared the membership view with plan section 3.2: it matches. The worker ran the full suite on Postgres: green.

## p6-gate-roles

- worker: ROUTE_BUILDERS keeps the raw builders and build_panel_app marks each builder result as admin, because wrapping them would break the tests that swap builders; the effect is the same as the plan.
- worker: The gate falls back to the first partial match (a method mismatch) before defaulting to admin, as the stop condition allowed; require_recent raises Reauth, which the error middleware turns into 401 reauth.
- review: The worker could not run tld steps; the orchestrator ran the roles check (none required), the scope check and the checks, and compared the gate with plan section 3.1: it matches.

## p7-user-overview

- worker: The integration test file is `tests/integration/test_panel_user_read_db.py` instead of `test_panel_user_read.py`, because the unit test has the same basename and pytest cannot collect both in one run.
- scope: tests/integration/test_panel_user_read_db.py is outside the touches list; it is the renamed file above, accepted.
- review: The worker could not run tld steps; the orchestrator ran the roles check (none required), the scope check and the checks, and compared the person view and the sources reads with plan sections 3.2 and 3.3: they match.

## p8-user-documents

- worker: The integration test file is `tests/integration/test_panel_user_docs_db.py` instead of `test_panel_user_docs.py` (same basename as the unit test; pytest cannot collect both).
- worker: `user_docs.py` carries its own small `_source_link` because `test_import_boundary` forbids the panel importing hub tools; it builds the same link as `tech_source_link`.
- scope: tests/integration/test_panel_user_docs_db.py is outside the touches list; it is the renamed file above, accepted.
- conflict: CHANGELOG.md had both sides adding entries under Unreleased; both were kept.
- review: The worker could not run tld steps; the orchestrator ran the roles check (none required), the scope check and the checks, and compared the queries with plan section 3.3: they match.

## p9-requests-read

- review: The worker could not run tld steps; the orchestrator ran the roles check (none required), the scope check and the checks, and compared the requester parser, the visibility rule and the detail order with plan section 3.4: they match.

## p10-requests-write

- worker: A body with a key other than head_sha (merge) or comment (close) is rejected as 400 bad_args with the key name as detail; any host error during close or the optional comment gives 502 unavailable and, when the comment fails, the request stays open.
- worker: Bad-body and reauth attempts also print an audit line (outcomes bad_args and reauth), beyond the refusals the brief required.
- review: The worker could not run tld steps; the orchestrator ran the roles check (none required), the scope check and the checks, and compared the order, permissions, outcomes and fixed texts with plan section 3.5: they match.

## p11-ui-shell-overview

- worker: Admin tab scripts are still imported for everyone; the Administration nav and the admin sections appear only when /api/me says is_admin. Not loading them would need dynamic imports, which conflicts with test_datasets_tab_is_registered. The admin routes answer 403 for a non-admin (p6), so the effect is a script download, not access.
- scope: tests/unit/test_panel_app.py is outside the touches list: one assertion changed from the old title `kh admin` to `Knowledge hub`; accepted.
- review: The worker reported status=blocked only because tld steps did not run; the orchestrator ran the roles check (none required), the scope check and the checks. The worker did not re-run the full suite after its last fix; the full suite runs at the dod.

## p12-ui-documents-requests

- worker: app.js shows the busy text for a 409 answer only when it has no `detail`, so the fixed 409 texts of the merge route reach the screen.
- worker: The `javascript:` case in md_cases.json is `[click](javascript:void)`; `javascript:alert(1)` contains a `)`, which ends the url under the plan's grammar. The case changed, not the grammar.
- review: The worker could not run tld steps and did not open the pages in a browser; the orchestrator ran the roles check (none required), the scope check and the checks (the renderer cases ran with node), and read the anchor handling in md.js, docs.js and prs.js: hrefs are set only for allowed schemes.

## p13-docs-guides

- worker: The old runbook said a person not in `admins` sees `not an administrator` and described an invalid kh.yaml in a way plan section 3.1 contradicts; the docs were changed, not the plan.
- worker: The accepted residuals of the dashboard sit in the dashboard section of the design doc, next to the old panel residuals, not in the Access model list.
- review: The worker could not run tld steps; the orchestrator ran the roles check (none required), the scope check, the docs-index check (its only error is the missing row of docs/guides/dashboard.md, added in p14), the docs-links test and the fast suite, and checked that the six residuals of plan section 5 are in design.md.

## p14-retire

- worker: The worker did steps 1 to 5 (README, configuration reference, changelog, deploy example, docs index) because worker containers have no tld toolkit.
- scope: The scope tool skipped the p14 check (my archive commit already carried the phase trailer); the changed files of the worker branch were read against the touches list by hand: all inside.
- review: The orchestrator did step 6 (spec and architecture archive) on the feature branch: the specs on main had not changed since the branch point, the openspec change and the sysml change needed no edits for the deviations (the administration tabs are not shown to ordinary people, as built), `spec archive`, `spec validate` (13 passed), `sysml archive`, `sysml check` and `sysml render --check` all passed. After the merge the docs-index check exits 0.

## fix-1

- review: Fixed the blocking finding of final review 1 (a separate audit line for the close comment); the orchestrator ran the lint, the fast checks and the verify commands after the merge.

## Final review

- final: Review 1 (verdict changes, 1 blocking): the merge and close routes printed one audit line per request, so a posted comment had no line of its own (prs_write.py, p10); fixed in fix-1. Non-blocking findings of the review and of the security-reviewer go to the fix round of Finishing.
- final: Review 2 approved the fix; its one non-blocking finding (a test for the refused path of the comment) joins the fix round.

## Finishing

- scope: The scope disposition printed no open entries; the p14 entry above stands.
- fix round: 11 fixed, 2 declined (fix-2, merged as `Merge kh-dashboard fix-2`). Declined: F5 (the documents total stays as built) and F8 (the sysml archive needed no change). Findings F14 to F24 (reflektor and security-reviewer risks to weigh) were not part of the round's commits and stay listed in the pull request as non-blocking.
- reflektor: HTML page not stored: the reflektor role built no checked page. The change report block is in the pull request body.
