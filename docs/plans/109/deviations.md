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

- worker: 0012 drops NOT NULL on documents.review_by (plan 3.4 says NULL; a new draft has no review date)
- worker: Open points settled by the worker: doc_key is source:source_ref; an empty authority keeps the published one (else the policy default); a submission equal to the newest pending revision also answers unchanged; publish_reduced publishes at the requested authority when it ranks at or below reduced_authority; digest kind is the policy kind
- worker: SQLSTATE reuse: P0K10 also covers on_source_delete keep, P0K11 a document of another policy, and P0K12 means document withdrawn in submit_revision while p6 uses P0K12 for a stale proposal; Python layers must map per call
- worker: Extra checks inside the definers: policy operations and content types re-checked, policy labels merged, caller-chosen existing ids answer P0K10, supersede links re-checked at publication; internal helper kh.revision_make_published for p6 to reuse
- review: Security review of 0012 by the orchestrator found no blocking issue; open for later phases: blob_key is not tied to the document and revision (p10 or p11), kh_review may append any audit event through audit_put as plan 3.6 grants
- scope: tests/integration/test_migration_0011.py: upgrade test now stops after 0011 so it survives later migrations; also touched by p4-revisions-schema and p21-drop-git
- scope: tests/integration/test_migrate_runner.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_migration_0002.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_rls_policies.py: inventory test updated under the owner decision; also touched by p21-drop-git

## p6-publish-definers

- worker: A revision on a stale base is refused with P0K12 without being marked stale (a raise rolls back the update); revisions become stale when another revision on the same base is published
- worker: SQLSTATEs the plan leaves open: P0K12 for a wrong digest or a revision no longer pending, P0K10 for an authority above the policy maximum, 22023 for an invalid decision
- worker: Internal helper kh.revision_for_decision (no grant) shares the lock, approver, state and digest checks; two extra tests: test_authority_up_to_policy_maximum and test_pending_for_reviewer_lists_own_groups
- review: Checked by diff: the re-created kh.submit_revision differs from 0012 only by queuing index_document; index_document jobs fail in indexer/worker.py until p10 registers the handler
- scope: tests/integration/test_migrate_runner.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_migration_0002.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_rls_policies.py: inventory test updated under the owner decision; also touched by p21-drop-git
- scope: tests/integration/test_schema_tables.py: inventory test updated under the owner decision; also touched by p21-drop-git

## p7-search-authority

- gate: Owner decision a-f37b04c71ffcf4d6 (allow): the worker may edit four tests outside touches, only to the new names and without loosening an assertion
- worker: The hit field revision stays NULL until p10; search still writes the old usage_events values (min_tier T0/T0a/T3, t0_fts_hits/t3_fts_hits) until the p8 migration 0014 renames them
- worker: The overdue decay now applies to every document, not only T0; the tier_weights setting and its validator are removed from settings.py (weights come from kh.authority)
- worker: BELOW_MIN_AUTHORITY replaces the normative error; tests/support/seed.py add_doc keeps authority and the legacy tier in step until p21
- scope: tests/integration/test_dataset_mirror.py: renamed to the new search names under the owner decision; also named by p10-revision-store-indexing,p21-drop-git
- scope: tests/integration/test_usage_logging.py: renamed to the new search names under the owner decision; also named by p8-catalog-usage,p21-drop-git
- scope: tests/support/oauth_app.py: renamed to the new search names under the owner decision; also named by p21-drop-git
- scope: tests/unit/test_tool_schemas.py: renamed to the new search names under the owner decision; also named by p8,p9,p11,p15,p21

## p8-catalog-usage

- worker: list_repos removal also touched auth/bearer.py READ_TOOLS and auth/keys.py KEY_TOOLS (list_authority replaces list_repos); migration 0014 drops the min_tier CHECK as plan 3.8 says, so test_migration_0004 lost its invalid-value assertion and gained one that any authority name is accepted
- worker: search now writes the effective minimum authority name to usage events (tools/search.py, edited under orchestrator rule 11 to follow the 0014 rename); tests/support/seed.py and tests/unit/test_catalog.py follow the renames
- review: Checked by diff: 0014 maps T0/T0a/T3 to authoritative/reference/unverified and renames the counters and their constraints; the outranked queries read the top category from kh.authority
- scope: src/knowledge_hub/auth/bearer.py: changed for the 0014 and list_authority renames; also named by another phase
- scope: src/knowledge_hub/auth/keys.py: changed for the 0014 and list_authority renames; also named by another phase
- scope: src/knowledge_hub/tools/search.py: changed for the 0014 and list_authority renames; also named by another phase
- scope: tests/support/seed.py: changed for the 0014 and list_authority renames; also named by another phase
- scope: tests/unit/test_catalog.py: changed for the 0014 and list_authority renames; also named by another phase
- scope: tests/integration/test_migration_0004.py: changed for the 0014 and list_authority renames; also named by another phase
- scope: tests/integration/test_migrate_runner.py: inventory test updated under owner decision a-17f3c6f4bb4149d0; also touched by p21-drop-git
- scope: tests/integration/test_migration_0002.py: inventory test updated under owner decision a-17f3c6f4bb4149d0; also touched by p21-drop-git
- scope: tests/integration/test_schema_tables.py: inventory test updated under owner decision a-17f3c6f4bb4149d0; also touched by p21-drop-git

## p9-key-policies

- worker: Caller gains a policy field (auth/claims.py); kh key set-policy and create check that the policy exists in kh.policies and belongs to the key's group; kh.api_keys.policy references kh.policies ON DELETE SET NULL, so governance apply reads the orphaned keys before deleting policies and then calls kh.retire_pending for each (key:<id>)
- review: Checked by diff: ingest_record refuses a key without a record policy, a policy of another group and anything the engine denies; the refusal is audited in its own transaction (the call's transaction rolls back); the idempotent re-send runs through the engine too
- scope: src/knowledge_hub/auth/claims.py: Caller.policy field
- scope: tests/integration/test_governance_rls.py: updated for the 0015 column and function; also named by p5,p6,p21
- scope: tests/integration/test_migration_0006.py: updated for the 0015 column and function; also named by p21
- scope: tests/integration/test_migrate_runner.py: inventory test updated under owner decision a-17f3c6f4bb4149d0; also touched by p21-drop-git
- scope: tests/integration/test_migration_0002.py: inventory test updated under owner decision a-17f3c6f4bb4149d0; also touched by p21-drop-git
- scope: tests/integration/test_schema_tables.py: inventory test updated under owner decision a-17f3c6f4bb4149d0; also touched by p21-drop-git

## p10-revision-store-indexing

- worker: blobs/__init__.py exports BlobExistsError; tests/integration/test_wiring.py now expects a worker without Forgejo; get_doc no longer answers outdated (plan 3.8 field list); submit takes the blob store from call.deps and drops the blob again when the definer refuses or reports unchanged
- review: Checked by diff: index_document does nothing unless the revision is still the published one, reads the blob verified, replaces the document's chunks in one transaction under an advisory lock; fields of get_doc match plan 3.8
- review: Open: the key's blob_key is built from document, revision and sha (blob_key in revisions/store.py), but kh.submit_revision does not check it; chunks are inserted with tier T0 until p21
- scope: src/knowledge_hub/blobs/__init__.py: exports BlobExistsError
- scope: tests/integration/test_wiring.py: expects a worker without Forgejo; also named by p18-remove-git-indexing and p21-drop-git
- review: CHANGELOG.md conflicted with p8 (both added entries); resolved by keeping both

## p11-source-sync-tools

- worker: review_url is built from KH_PUBLIC_URL and the review password file setting (/review/<revision id>) and is empty otherwise; sync_document passes authority, supersedes, derived_from and source_revision to kh.submit_revision; withdraw_documents answers withdrawn and not_found
- review: Checked by diff: the three tools refuse a key without a document policy (audited policy_denied); P0K12 is mapped to document_withdrawn in sync_document only; list_source_documents reads the key's own policy and sources and relies on row-level security for published documents
- scope: src/knowledge_hub/auth/bearer.py: the three tools join KEY_ONLY_TOOLS; also named by p15-remove-propose

## p12-review-foundation

- gate: Plan 3.9 'partly set fails start' conflicts with kh setup, which sets only KH_DB_REVIEW_PASSWORD_FILE; the worker stopped. Orchestrator decision: the rule is one-way (KH_REVIEW_KEY_FILE without KH_DB_REVIEW_PASSWORD_FILE fails with the plan's error text; the password file alone is allowed and leaves the page off). Flagged for the pull request
- worker: The kh_review pool is built by make_review_pool in db/pool.py (None while review_enabled is false); it is not wired into deps.py (outside touches): p13 must open and close it
- worker: review_enabled needs oauth_enabled, KH_REVIEW_KEY_FILE and KH_DB_REVIEW_PASSWORD_FILE; the Signer moved unchanged to websession.py and panel/session.py re-exports it
- review: Checked by diff: Signer is moved verbatim; the start-up validator is the one-way rule decided above

## p13-review-page-read

- worker: The review routes are mounted only when OAuth and the review page are on; PUBLIC_PATHS in app.py gains /review (exact) next to the /review/ prefix in hostguard.py; deps.py opens and closes the kh_review pool and builds the ReviewContext (second UpstreamClient with redirect /review/callback)
- review: Checked by diff: session cookie __Host-kh_review holds only email and iat and every request re-resolves approver groups from the effective membership; list and detail check the database groups again; a revision outside the groups answers 404; all text goes through esc() with control and format characters shown as U+XXXX; CSP has no inline script or style; the csrf token binds session iat, email, revision and digest
- review: Manual step ma1-review-redirect (register <KH_PUBLIC_URL>/review/callback at the identity provider) is required before sign-in works

## p14-review-page-actions

- gate: Orchestrator addition: pyproject.toml package-data lacks review/static/* (found in p13); p14 may add that one line
- worker: Plan 3.9 gives no status codes after the POST gate: P0K12 409, P0K13 or outside the approver groups 404, P0K10 400, unknown decision or note over 2000 characters 400, database or pool failure 503, success 200; malformed form, repeated or unknown field, missing csrf, body over 16 KiB: 403 empty; the logout csrf is the decision formula with 'logout' and an empty digest (actions.logout_token)
- worker: Orchestrator additions beyond touches (see gate entry): pyproject.toml package-data gains review/static/*; review/render.py renders a sign-out form on every signed-in page (optional logout_csrf argument), app.py and actions.py pass it
- review: Checked by diff: every POST needs Origin equal to the public origin, Sec-Fetch-Site same-origin when sent, form content type, a valid session and a constant-time csrf bound to session iat, email, revision and digest; a revision outside the person's approver groups answers 404; the decision goes through kh.publish_revision or kh.decide_revision as the person
- review: Open (earlier phases): kh.publish_revision raises P0K12 inside its transaction, so a stale proposal is refused but not marked stale until another revision is published
- scope: pyproject.toml: package-data gains review/static/* (orchestrator addition)
- scope: src/knowledge_hub/review/render.py: sign-out form (orchestrator addition); also named by p13-review-page-read, already merged

## p15-remove-propose

- worker: test_archive_tools.py and test_similar_items.py rewritten for the removed tools (the archived-group test now checks search, get_doc and sync_document); propose_render.py keeps its code and only loses a stale mention
- review: Checked by diff: WRITE_TOOLS is mark_record_outdated and save_query; propose_doc and propose_doc_deletion are gone from KEY_TOOLS and the registration; grep of src finds propose_doc only in compiled files
- scope: src/knowledge_hub/propose_render.py: docstring only; also named by p10-revision-store-indexing and p16-admin-governance

## p16-admin-governance

- gate: Owner-of-run decision: p16 may edit tests/unit/test_revision_text.py and tests/unit/test_cli_rebuild.py (outside touches), and delete propose_render.py and its unit test, because removing the module and the new purge step break them.
- scope: Edits outside touches accepted: test_migrate_runner.py, test_migration_0002.py (list migration 0016), test_cli_rebuild.py and test_revision_text.py (follow propose_render removal and document purge). test_cli_rebuild.py also collides with p18.
- scope: Out-of-scope paths accepted: tests/integration/test_migrate_runner.py tests/integration/test_migration_0002.py

## p17-approvers-sync-panel-api

- worker: effective_approvers and usable_snapshot live in policy/approvers.py; governance apply reads the stored snapshot only when fresh (max_stale_seconds) and of the configured provider, else static approvers only; tests/unit/test_directory_sync.py updated for the extra kh.approvers_put call
- review: Checked by diff: directory sync writes the effective approvers in the transaction that stores the snapshot; the panel API reads the database only (kh.authority, kh.policies, kh.governance_state) and in_sync compares the applied digest with governance_digest of the loaded kh.yaml. Closes the open item that governance apply replaced kh.approvers with static approvers only
- scope: tests/unit/test_directory_sync.py: extra kh.approvers_put expected; also named by p21-drop-git

## p18-remove-git-indexing

- gate: Orchestrator allowed p18 to edit tests outside touches that only exercised removed paths: test_metrics.py, test_oauth_http_security.py, test_setup_labels_tech.py, test_setup_postgres.py (and same-kind failures).
- scope: Edits outside touches accepted: test_metrics.py, test_oauth_http_security.py, test_setup_labels_tech.py, test_setup_postgres.py (tests of removed paths). Acceptance grep still matches settings.py webhook_hmac_file, setup/cli.py and setup/forgejo.py: those belong to p19/p20 (Forgejo setup and config), not p18; p19/p20 must clear them.
- scope: Out-of-scope paths accepted: tests/integration/test_metrics.py tests/integration/test_oauth_http_security.py tests/integration/test_setup_labels_tech.py tests/integration/test_setup_postgres.py

## p19-remove-forgejo-admin

- scope: Edits outside touches accepted: test_archive_tools.py, test_similar_items.py, test_wiring.py, test_admin_cli.py, test_panel_ops.py (they used the removed Forgejo client or fakes).
- scope: Out-of-scope paths accepted: tests/integration/test_archive_tools.py tests/integration/test_similar_items.py tests/integration/test_wiring.py tests/unit/test_admin_cli.py tests/unit/test_panel_ops.py

## p20-remove-forgejo-config-panel

- scope: Edits outside touches accepted: deploy/backup-kh.sh (comment), admin/groups_cmd.py (drops --repo and --slack-channel), tests/support/seed.py and ten test files that used the removed config keys, repo_for_group or the Repos tab.
- scope: Out-of-scope paths accepted: src/knowledge_hub/admin/groups_cmd.py tests/integration/test_archive_tools.py tests/integration/test_dataset_alter.py tests/integration/test_move_embed_race.py tests/integration/test_panel_pipeline_ops.py tests/integration/test_panel_stats.py tests/integration/test_setup_labels_tech.py tests/integration/test_tool_usage.py tests/unit/test_admin_groups_cmd.py tests/unit/test_catalog.py

## p21-drop-git

- gate: Orchestrator added src/knowledge_hub/indexer/index_document.py to p21 touches: its chunk insert wrote tier 'T0' (placeholder since p10), which 0017 drops.
- gate: Orchestrator added tools/docs.py (list_stale drops repo and path), search/similar.py (exclude_repo clause removed, unused) and panel/static/groups.js (stats by authority) to p21 touches; 0017 clears replaced_by to '' (column is NOT NULL), adds UNIQUE(audience, doc_key) and always writes the reset-0017 audit row.
- scope: Also outside touches (accepted): CHANGELOG.md, tests/support/legacy_seed.py (old-schema add_doc for migration tests), index_document.py, tools/docs.py, search/similar.py, panel/static/groups.js. 0017 also deletes documents with source IS NULL (Git rows written after 0011); test_migration_0002 upgrade test stops at 0016. get_doc now answers not found without a published revision.
- scope: Out-of-scope paths accepted: src/knowledge_hub/panel/static/groups.js src/knowledge_hub/search/similar.py src/knowledge_hub/tools/docs.py

## p22-docs

- worker: configuration.md names removed Forgejo settings only by pointer to runbook (acceptance grep allows forgejo only there); test_docs_links.py not edited. Stale lines left for later: CLAUDE.md:3 still says 'three tiers' (outside every phase's touches), docs/README.md for p23, deploy/kh.example.yaml has no authority/policies example.

## p23-retirement

- worker: The worker had no tld: it reconciled the spec and sysml deltas, docs/README.md and CHANGELOG.md; the orchestrator ran tld ops spec archive, validate, sysml archive, check, render and docs-index check (all exit 0). Spec archive needed retire_capabilities: true in the change's .openspec.yaml because the document-proposals capability loses its last requirement; its spec is retired.

## Final review

- final: Final review 1 (changes, 2 blocking): (1) src still carries tier/T0a/T3 strings (tools/docs.py:357-358, mcp/errors.py:51,75, admin/records_cmd.py, indexer/worker.py:58) so the final_checks grep fails, phase p21/p20; (2) revisions/store.py builds the blob key of an update with a random uuid instead of the document uuid (plan 3.5), phase p10. Both go to fix-1.
- final: fix-1 merged: tier wording removed from src (grep clean), blob keys of an update now use the existing document id when the caller can see the document (a draft is invisible to kh_app, so a later revision of a never-published draft still gets a fresh key id).

## Finishing

- final: Scope disposition: every recorded out-of-scope path is accepted (still in the final diff); collisions were mostly the four exact-inventory test files and tests that follow the removal of Forgejo, tiers and propose.
- final: fix round: 4 fixed, 4 declined
- final: dod: ruff and the full pytest pass (1960 passed, 1 skipped). Reflektor (non-blocking role) reported 14 high-severity safety findings (the append-only audit trigger of 0010 and the column and table drops of 0017, both intended) and built no checked HTML page; the cut-over deletion is the plan's decision, backup first.
