# knowledge-governance Specification

## Purpose
Knowledge governance decides how information enters the hub, which authority it carries and when it becomes visible: configurable authority categories, ingestion policies that deny by default, immutable revisions in the blob store, approval bound to the exact reviewed revision, the review page for human approvers, the document lifecycle and the audit trail.

## Requirements

### Requirement: Authority categories are configured centrally
The system SHALL keep authority categories (name, rank, retrieval weight, description) in the `authority:` section of kh.yaml, SHALL default to authoritative (rank 3, weight 1.0), reference (rank 2, weight 0.7) and unverified (rank 1, weight 0.4) when the section is absent, SHALL copy them into the database only through `kh setup apply`, and SHALL store the authority of every document, record and chunk as one of these categories.

#### Scenario: Default categories
- **WHEN** kh.yaml has no authority section and `kh setup apply` runs
- **THEN** the database holds authoritative, reference and unverified with ranks 3, 2, 1 and weights 1.0, 0.7, 0.4

#### Scenario: Category in use cannot be removed
- **WHEN** an administrator removes from kh.yaml a category that a document or record still carries and runs `kh setup apply`
- **THEN** the apply fails with "authority <name> is in use" and the database is unchanged

### Requirement: Ingestion policies deny by default
The system SHALL accept a write of knowledge (ingest_record, sync_document, withdraw_documents) only from a hub key bound to an ingestion policy of the target group that permits the source, source_ref prefix, content type and authority, SHALL refuse every other write with one fixed error, and SHALL read the running policies only from the database copy written by `kh setup apply`.

#### Scenario: Key without a policy is refused
- **WHEN** a hub key that names no policy calls ingest_record
- **THEN** the call fails with "no ingestion policy permits this write" and an audit event with action policy_denied is stored

#### Scenario: Source outside the policy scope is refused
- **WHEN** a key whose policy permits source_ref prefix "drive:specs/" calls sync_document with source_ref "drive:hr/x"
- **THEN** the call fails with "no ingestion policy permits this write"

#### Scenario: Removed policy is denied after apply
- **WHEN** a policy is removed from kh.yaml and `kh setup apply` runs
- **THEN** the next write under that policy is refused

#### Scenario: Policy copy out of date is reported
- **WHEN** the policies in kh.yaml differ from the database copy
- **THEN** `kh setup plan` reports the difference and exits 1

### Requirement: Policy limits on authority and publication
The system SHALL refuse a policy whose default authority ranks above its maximum, a record policy that does not publish automatically or whose maximum is the top category, a document policy that publishes automatically up to the top category, and two policies sharing a group and source; and SHALL refuse, never clamp, a requested authority above the policy maximum.

#### Scenario: Automatic publication cannot reach the top authority
- **WHEN** kh.yaml holds a key document policy with publish auto and max_authority authoritative
- **THEN** loading the configuration fails with "config: policy <name> publishes automatically at the top authority"

#### Scenario: Authority above the policy maximum is refused
- **WHEN** a key whose policy maximum is unverified sends ingest_record with authority reference
- **THEN** the call fails with "authority above the policy maximum"

### Requirement: Revisions are immutable and verified
The system SHALL store each revision's content as an S3 object written only if absent under `docs/<document uuid>/<revision uuid>/<sha256>` for a published document; a revision of a never-published draft may carry a different uuid in its key, SHALL keep its SHA-256 and every metadata field in an immutable database row, and SHALL verify the SHA-256 of every content read (review page, indexing, get_doc) and fail closed on a mismatch.

#### Scenario: Revision content cannot change
- **WHEN** any role updates the title, labels, sha256 or blob key of a stored revision
- **THEN** the database refuses the update

#### Scenario: Tampered blob fails closed
- **WHEN** the S3 object of a published revision no longer matches its SHA-256
- **THEN** get_doc fails with an internal error and the indexing job fails without writing chunks

### Requirement: Approval publishes exactly the reviewed revision
The system SHALL publish a pending revision only through the review database role, only with the revision's approval digest (SHA-256 over content hash, content type, metadata, base revision, policy and kind), only while the document's published revision equals the revision's base, and only up to the policy maximum; SHALL mark other pending revisions on that base stale. Documents enter the hub only from hub keys, so a submitter is never an approver.

#### Scenario: Approval with a stale base is refused
- **WHEN** a revision is approved after another revision of the same document was published
- **THEN** the approval fails with "the document changed since this proposal; ask for a new proposal" and nothing is published (the revision is marked stale when the other revision is published, not by the refused approval)

#### Scenario: Approval digest mismatch is refused
- **WHEN** an approval carries a digest that differs from the revision's digest
- **THEN** nothing is published

#### Scenario: Approval records submitter and approver
- **WHEN** an approver of the group approves a revision that a hub key submitted
- **THEN** the revision is published and the audit event names the key as submitter and the person as approver

### Requirement: Only the review role approves
The system SHALL grant the publish, reject and request-changes functions only to the review database role, SHALL decide in the database whether the signed-in person approves the policy's approver group from the stored approver list, and SHALL never let an MCP caller, hub key or workflow approve.

#### Scenario: Application role cannot publish
- **WHEN** the application role calls the publish function
- **THEN** the database refuses with a permission error

#### Scenario: Non-approver cannot publish
- **WHEN** a signed-in member who is not an approver of the policy's approver group approves a revision
- **THEN** the approval fails with "not found" and nothing changes

### Requirement: Lifecycle hides unpublished and withdrawn content
The system SHALL give documents the states draft, published and withdrawn and revisions the states pending, changes_requested, rejected, stale, published and retired; SHALL show to MCP readers only published documents and the text of their published revision; SHALL keep the previous published revision readable while a new one is pending; and SHALL delete a withdrawn document's chunks in the withdrawal transaction.

#### Scenario: Pending revision is not searchable
- **WHEN** a revision of a new document is pending
- **THEN** search and get_doc do not return the document

#### Scenario: Previous revision stays published during review
- **WHEN** a published document has a pending revision
- **THEN** get_doc returns the text of the published revision

#### Scenario: Withdrawn document disappears
- **WHEN** a document is withdrawn
- **THEN** search and get_doc answer as for a missing document from the same transaction on

### Requirement: Source updates follow the policy
The system SHALL treat a sync of changed content for an existing document by its policy's on_update rule: publish (the new revision is published at the document's authority), publish_reduced (the new revision is published at the policy's reduced authority and a pending approval restores the earlier authority) or approval (the revision waits while the previous one stays published); and SHALL create no revision when the content and metadata are unchanged.

#### Scenario: Update published automatically
- **WHEN** a policy with on_update publish receives changed content
- **THEN** the new revision is published and the previous one is retired

#### Scenario: Update published with reduced authority
- **WHEN** a policy with on_update publish_reduced and reduced_authority unverified receives changed content for a reference document
- **THEN** the new revision is published with authority unverified and a pending approval to restore reference is listed on the review page

#### Scenario: Update waits for approval
- **WHEN** a policy with on_update approval receives changed content
- **THEN** the new revision is pending and get_doc still returns the previous text

### Requirement: Source deletion follows the policy
The system SHALL, when a key withdraws source documents, withdraw them when the policy's on_source_delete is withdraw and refuse with "this policy keeps documents whose source was deleted" when it is keep, and SHALL limit the call to documents of the key's own policy.

#### Scenario: Source deletion withdraws the document
- **WHEN** a key whose policy has on_source_delete withdraw calls withdraw_documents for one of its source_refs
- **THEN** the document is withdrawn and its chunks are gone

### Requirement: Linked and derived items stay in one audience
The system SHALL accept supersedes and derived_from ids on a revision only when the submitter can read each target and each target is in the document's group (supersedes also under the same policy), SHALL answer every failure with the same error, and SHALL apply supersede links only when the revision is published.

#### Scenario: Derived from another group is refused
- **WHEN** a sync_document call names in derived_from a record of a group other than the document's group
- **THEN** the call fails with "derived_from or supersedes is invalid"

### Requirement: Security-relevant operations are audited
The system SHALL append an audit event (time, actor, actor type, action, target, policy, detail without content) for every policy refusal, submitted revision, approval, rejection, request for changes, publication, withdrawal, authority change and purge, written by the database function that performs the operation, and SHALL let no role update or delete an audit event.

#### Scenario: Policy refusal is audited
- **WHEN** a write is refused by policy
- **THEN** one audit event with action policy_denied and the caller's subject is stored

#### Scenario: Audit rows cannot be changed
- **WHEN** the application, indexer or review role updates an audit event
- **THEN** the database refuses

### Requirement: Withdrawn documents are purged after retention
The system SHALL, in each `kh daily` run, delete withdrawn documents older than KH_DOCUMENT_PURGE_DAYS with their revisions, chunks and S3 objects, clear record replaced_by pointers to them, and record a purge audit event.

#### Scenario: Withdrawn document purged by kh daily
- **WHEN** a document was withdrawn longer ago than KH_DOCUMENT_PURGE_DAYS and kh daily runs
- **THEN** its rows and S3 objects are gone and a record that named it as replacement has an empty replaced_by

### Requirement: Review page for approvers
Where the application is on, the system SHALL let approvers review in the unified application at `/reviews` and `/reviews/<revision uuid>`, signed in with the application session, re-checking approver rights on every request. The old `/review` and `/review/<revision uuid>` addresses SHALL redirect to the new ones there; where the application is off, all of these addresses answer 404.

#### Scenario: Review detail content
- **WHEN** an approver opens /reviews/<revision uuid>
- **THEN** the page shows the escaped text and metadata diff, the digest, the extraction state and the decision form

#### Scenario: Review page requires sign-in
- **WHEN** a request without the session cookie opens /reviews
- **THEN** the application sends the browser to the sign-in and no proposal is shown

#### Scenario: Approver sees only own groups' revisions
- **WHEN** an approver of group sales opens /reviews
- **THEN** only pending revisions whose policy approver group is sales are listed

#### Scenario: Cross-site approval is refused
- **WHEN** a decision is posted with an Origin other than the hub origin or without a valid CSRF token
- **THEN** it is answered 403 and nothing changes

#### Scenario: Review body shown as text
- **WHEN** a submitted body contains HTML tags, bidirectional controls or zero-width characters
- **THEN** the application shows them escaped and marked, never rendered

#### Scenario: Old address redirects
- **WHEN** a browser opens /review/<revision uuid> from an older review_url
- **THEN** the hub answers a redirect to /reviews/<revision uuid>

#### Scenario: Decision guarded by origin, CSRF token and digest
- **WHEN** a decision arrives from another origin, without the session's CSRF token, or with a digest other than the revision's
- **THEN** the hub refuses it and records no decision

#### Scenario: No review page without the application
- **WHEN** a browser opens /reviews or /review/<revision uuid> on an instance whose application is off
- **THEN** the hub answers 404

### Requirement: Processed revisions publish with a usable rendition
The system SHALL publish a revision whose content is processed only together with a rendition of its content that passed the quality check or that the approver accepted as degraded, and SHALL record that rendition in the audit event.

#### Scenario: Approval of a processed revision without a usable rendition is refused
- **WHEN** an approver approves a processed revision whose only rendition failed
- **THEN** nothing is published

#### Scenario: Approver accepts a degraded rendition
- **WHEN** an approver chooses accept degraded for a processed revision whose rendition is degraded
- **THEN** the revision is published with that rendition and the audit event records the rendition and the accepted quality

### Requirement: Review links lead to a portal that is on
The system SHALL return with a pending revision a link to its review on the same instance when that instance serves the browser application, else on the portal named by KH_PORTAL_URL, else no link. The portal address SHALL appear in no other answer of the public instance, because only workflow keys submit revisions.

#### Scenario: Public instance without the application
- **WHEN** a workflow submits a revision that waits for approval to an instance without the application and KH_PORTAL_URL is set
- **THEN** the review link leads to that revision's review page on the portal

#### Scenario: No portal
- **WHEN** neither the application nor KH_PORTAL_URL is set
- **THEN** the review link is empty
