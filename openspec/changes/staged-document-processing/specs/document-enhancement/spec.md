## Purpose
Document enhancement is an optional second recognition of an original by a local model. This capability covers when it runs, the queue, the candidate it produces, its evaluation, promotion and rollback.

## ADDED Requirements

### Requirement: Enhancement is off by default
The system SHALL enhance a document only when the deployment enables a runtime and the policy of the document asks for it. An upgrade SHALL NOT turn it on. The policy SHALL say whether the native text may be searched before the enhancement and whether an assessment is required before publication.

#### Scenario: Upgrade changes nothing
- **WHEN** an installation is upgraded without a change of its configuration
- **THEN** no enhancement is queued and documents publish as before

#### Scenario: Provisional text is allowed
- **WHEN** a policy enhances automatically and allows provisional text
- **THEN** the passed native text is published and its answers are marked provisional

#### Scenario: Provisional text is not allowed
- **WHEN** a policy holds the native text until the enhancement
- **THEN** the new revision stays pending and the earlier published revision stays searchable

#### Scenario: Verification is required
- **WHEN** a policy requires verification and the assessment is not clear
- **THEN** the revision waits for an approver

### Requirement: The second recognition is independent
The system SHALL read the same verified original bytes for the second recognition, SHALL keep both native documents, and SHALL NOT change the first.

#### Scenario: Both results are kept
- **WHEN** an enhancement succeeds
- **THEN** both recognitions exist with their own identity and the first one is byte for byte unchanged

### Requirement: The queue survives an absent runtime
The system SHALL keep enhancement requests in a durable queue without duplicates, with leases, bounded attempts and growing waits. While the runtime is not ready it SHALL wait, use no attempt, mark nothing as failed and use no other route.

#### Scenario: Runtime is offline
- **WHEN** requests exist and the runtime is offline for longer than all attempts would take
- **THEN** the requests wait, the number of readiness checks stays bounded, and they run when the runtime is back

#### Scenario: Worker dies
- **WHEN** a worker stops during an enhancement
- **THEN** the request is taken again after its lease and gives one result

#### Scenario: Same request twice
- **WHEN** the same enhancement of the same original is requested twice
- **THEN** one request exists

### Requirement: Administrators control the queue
The system SHALL let administrators allow or stop admission, pause, drain, cancel, retry and see the state of the queue, with an audit event for each action. It SHALL NOT start or stop the model runtime.

#### Scenario: Drain
- **WHEN** an administrator drains the queue during an enhancement
- **THEN** the running one finishes and no other starts

#### Scenario: Cancel
- **WHEN** an administrator cancels a waiting or running request
- **THEN** it ends as cancelled and stores no result

### Requirement: A candidate is invisible to normal callers
The system SHALL keep the text and the index of a candidate out of every search, read and count of a normal caller. An administrator MAY let a named person evaluate named candidates for a limited time, under that person's own access rights and zone.

#### Scenario: Normal search
- **WHEN** a candidate holds a word that no published text holds and a caller searches for it
- **THEN** nothing is found and no field says that a candidate exists

#### Scenario: Evaluation keeps access rights
- **WHEN** a person with a grant is not a member of the document's group, or the instance does not serve it
- **THEN** the evaluation shows nothing of it

#### Scenario: Grant ends
- **WHEN** a grant expires, or the document is moved or withdrawn
- **THEN** the person sees the candidate no longer

### Requirement: Promotion needs evidence
The system SHALL hold a candidate for an approver unless its policy promotes automatically and every named requirement is proven by stored evidence of the current checks. Missing, unknown, partial or uncertain evidence SHALL hold it. Agreement of two recognitions and a model's own confidence SHALL NOT count as proof.

#### Scenario: Approver promotes
- **WHEN** an approver promotes the candidate they reviewed
- **THEN** its text and index replace the published ones in one step and the history names the person

#### Scenario: Candidate changed since the review
- **WHEN** the candidate, its index or its assessment is not the one the approver saw
- **THEN** nothing is promoted

#### Scenario: Automatic promotion
- **WHEN** a policy promotes automatically and every requirement is proven
- **THEN** the candidate is promoted and the history names the rule and the evidence

#### Scenario: Incomplete evidence
- **WHEN** one requirement is unknown or a page of the enhancement failed
- **THEN** the candidate waits for an approver with the reason

#### Scenario: Outdated candidate
- **WHEN** a newer original was published before the enhancement finished
- **THEN** the candidate cannot be promoted

### Requirement: A promoted text stays until a person or a new original replaces it
The system SHALL keep a promoted text active when the same original is converted, derived, assessed or indexed again, or when only its title or labels change.

#### Scenario: New native result after a promotion
- **WHEN** a promoted document is derived or converted again and the native result passes
- **THEN** the promoted text stays active and the new result waits for an approver

#### Scenario: New index of a promoted text
- **WHEN** a promoted document is moved to another group or the embedding model changes
- **THEN** the promoted text stays active and gets a new index

### Requirement: A promotion can be rolled back
The system SHALL let an approver return to an earlier text of the same original together with its index in one step, and SHALL refuse a text that was rejected or never checked.

#### Scenario: Rollback
- **WHEN** an approver rolls back a promotion
- **THEN** search and reads return the earlier text and no answer mixes both

#### Scenario: Rejected text
- **WHEN** the target of a rollback was rejected
- **THEN** nothing changes
