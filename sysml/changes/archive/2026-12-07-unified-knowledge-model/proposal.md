# Architecture change: unified-knowledge-model (plan #109)

## Why
Forgejo stops being a mandatory part of the hub: documents, approval and publication move into Postgres and S3 under configurable authority categories and ingestion policies (issue #109).

## What Changes
- Removes `Adapters::ForgejoClient` and every dependency on it.
- Adds `HubRuntime::Governance` (authority categories, ingestion policies and their database copy, the revision store, publication, withdrawal and the audit trail).
- Adds `HubRuntime::ReviewPage` (the approver page served by `kh serve` through the review database role).
- The indexer works on published revisions and records only; `AdminSetup` gains the governance step and the authority, audit and reindex commands instead of forge provisioning; the knowledge reset is migration 0017.

## Impact
Deployments drop the Forgejo service, its tokens and the webhook secret, and add the review key file and the kh_review database password.
