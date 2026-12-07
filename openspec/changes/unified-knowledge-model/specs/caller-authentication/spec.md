## REMOVED Requirements

### Requirement: Scope-based tool allowlists
**Reason**: The write tools change (propose_withdrawal replaces propose_doc_deletion) and hub keys are bound to ingestion policies.
**Migration**: Issue new OAuth tokens as usual; give every hub key a policy with kh key set-policy.

### Requirement: kh key command
**Reason**: The write tools change (propose_withdrawal replaces propose_doc_deletion) and hub keys are bound to ingestion policies.
**Migration**: Issue new OAuth tokens as usual; give every hub key a policy with kh key set-policy.

## ADDED Requirements

### Requirement: Scope-based tool allowlists for governed tools
The system SHALL give an OAuth caller the read tools for kh:read and the write tools mark_record_outdated, propose_doc, propose_withdrawal and save_query for kh:write, and SHALL keep ingest_record, delete_records, sync_document, withdraw_documents, list_source_documents and the dataset write tools for hub keys only.

#### Scenario: Read-only token cannot propose
- **WHEN** a token with only kh:read calls propose_doc
- **THEN** the call is refused with "this credential may not call this tool"

### Requirement: kh key command with policies
The system SHALL provide kh key create (an active group, a name, a tool list, an optional expiry and a policy of that group whose submitters are keys), kh key set-policy KEY POLICY, kh key list (showing the policy) and kh key revoke; revoking a key or removing its policy retires the key's pending revisions.

#### Scenario: Key created with a policy
- **WHEN** kh key create names a key policy of its group
- **THEN** the key is stored with that policy and kh key list shows it
