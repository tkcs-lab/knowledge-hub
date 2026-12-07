## Why
Forgejo is a mandatory service today only to store canonical documents and to approve them by pull request, and the three hardcoded tiers tie trust to where and how a text entered the hub. The owner wants one knowledge model in Postgres and S3, configurable authority, and one central policy that every ingestion path must pass (plan docs/plans/109/plan.md, issue #109).

## What Changes
- **BREAKING** Forgejo, the webhook, technical-repo polling, kh repo, kh rebuild, kh check and kh lint are removed.
- **BREAKING** Tiers T0/T0a/T3 become authority categories (authoritative, reference, unverified by default) configured in kh.yaml; search takes min_authority and authority instead of min_tier.
- Documents become immutable revisions stored in S3 with a lifecycle (draft, published, withdrawn); approval publishes exactly the reviewed revision on a new review page.
- Ingestion policies in kh.yaml (mirrored to the database) control every write; hub keys are bound to one policy; deny by default.
- New key tools sync_document, withdraw_documents and list_source_documents; propose_doc and propose_doc_deletion are removed, so documents enter only from n8n through hub keys.
- Audit events for every security-relevant operation; kh audit list, kh authority set, kh reindex.
- **BREAKING** The last migration (0017) deletes the pilot documents and every record outside datasets; nothing is migrated. Datasets are kept.

## Capabilities
- New: knowledge-governance.
- Modified: access-control, admin-cli, admin-panel-and-ops, caller-authentication, configuration, document-indexing, document-proposals, mcp-search-and-read, record-ingest-and-lifecycle.

## Impact
MCP clients, skills and n8n workflows that use min_tier, tier, repo, path, pr_url, propose_doc or propose_doc_deletion must change in the same rollout. The compose file loses Forgejo secrets and gains the review key and the kh_review password. Hub keys are refused until `kh key set-policy` binds them to a policy; the cut-over steps are in docs/guides/runbook.md ("Cut-over to the unified model").
