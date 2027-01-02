# document-enhancement Specification

## Purpose
Document enhancement is an optional second recognition of an original by a local model. This capability covers when it runs, the queue, the candidate it produces, its evaluation, promotion and rollback.

## Requirements

### Requirement: Enhancement is off by default
The system SHALL enhance a document only when the deployment enables a runtime and the policy of the document asks for it. An upgrade SHALL NOT turn it on. The policy SHALL say whether the native text may be published before the enhancement; when it does not say so, the text SHALL be held. The policy SHALL say whether a person must verify a text before publication.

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
- **WHEN** a policy requires verification and no person verified this exact text
- **THEN** the revision is held, also when its assessment is clear

#### Scenario: Permission for provisional text is not written
- **WHEN** a policy asks for enhancement and does not mention provisional text
- **THEN** the native text is held and not published

#### Scenario: Repeating a stage requests nothing
- **WHEN** a policy enhances automatically and rederive, reassess, reindex, backfill, `kh reprocess` of a published text or a policy switched on later repeats or follows the processing of a published text
- **THEN** no enhancement is requested and no recognition is started, while the ingestion of a new revision, including the retry of its job, and an explicit request still create exactly one

#### Scenario: Required enhancement fails
- **WHEN** a policy holds the native text and the enhancement fails
- **THEN** the revision stays held with that reason and the earlier published revision stays searchable

### Requirement: The state of the queue opens no publication rule
The system SHALL decide a publication from the policy and from recorded promotions and decisions, never from the state of an enhancement request. A full queue, stopped admission, an absent runtime, a cancellation, a failure or a rejection SHALL NOT release a held text or end the provisional mark. The mark SHALL end only when an enhanced text is promoted or a permitted person accepts the native text with a reason, which is audited.

#### Scenario: Queue is full
- **WHEN** the queue is full or admission is stopped and a new native text is ready
- **THEN** it is held when the policy does not allow provisional text, published as provisional when it does, and an earlier accepted text of a held document stays published

#### Scenario: Room in the queue again
- **WHEN** an automatic request was refused and the queue has room again
- **THEN** the request is queued once without a person

#### Scenario: Ended job leaves the text provisional
- **WHEN** the enhancement of a provisional text succeeded without a promotion, failed or was cancelled, or its candidate was rejected
- **THEN** the text stays marked as provisional

#### Scenario: Native text is accepted
- **WHEN** a person with the right to override accepts the native text without the enhancement and gives a reason
- **THEN** the mark ends for exactly this text and the audit log names the person and the reason

### Requirement: Strict publication rules are set aside only by an override
The system SHALL publish against a required enhancement or verification only through an override that the policy allows for a named group, by an approver who is a member of it and gives a reason, and SHALL record the rule, the person, the reason and the text. An ordinary approval SHALL NOT set such a rule aside. A decision SHALL count only for the text and the rules it names.

#### Scenario: Native text after a promotion
- **WHEN** an enhanced text was promoted, the policy requires the enhancement, and an approver without the right to override takes a new native result or rolls back to a native text
- **THEN** the promoted text stays published and the answer names the rule

#### Scenario: Ordinary approval does not override
- **WHEN** an approver without the right to override approves a held revision, or accepts its degraded text
- **THEN** nothing is published and the answer names the rule

#### Scenario: Override
- **WHEN** a person with the right overrides a rule and gives a reason
- **THEN** the text is published with its unchanged assessment and the audit log names the rule, the person and the reason

### Requirement: The second recognition is independent
The system SHALL read the same verified original bytes for the second recognition, SHALL keep both native documents, and SHALL NOT change the first. A profile that sends page images SHALL be usable only for this second recognition.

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

### Requirement: The end of work is reported without a guess
The system SHALL report separately that admission is stopped, that the queue is drained, that the converter process ended and that the model server answered every request. It SHALL NOT report that the model server is free or finished when an answer is missing.

#### Scenario: Drained is not finished upstream
- **WHEN** a running enhancement is cancelled while the model server still computes
- **THEN** the queue can be drained and the converter process ended, and the request to the model server is reported as unconfirmed

### Requirement: A candidate is invisible to normal callers
The system SHALL keep the text and the index of a candidate out of every search, read, history, download, citation and count of a normal caller. A held native result that would replace a published text is a candidate too. An administrator MAY let a named person evaluate named candidates for a limited time, under that person's own access rights and zone.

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
The system SHALL hold a candidate for an approver unless its policy promotes automatically and all fixed conditions and every further condition of the policy are met. A policy SHALL only add conditions. Agreement of two recognitions, a passed conversion, the absence of findings and a model's own confidence SHALL NOT count as proof that a text is correct.

#### Scenario: Fixed conditions
- **WHEN** the recognition is incomplete, the text did not pass, an applicable check did not run in its current version on exactly this text, a finding is open, two recognitions differ without a decision of the page, a verification is required or a person refused the text before
- **THEN** nothing is promoted automatically and each unmet condition is named

#### Scenario: Conditions cannot be configured away
- **WHEN** a policy promotes automatically with an empty list of further conditions and the candidate is uncertain
- **THEN** the candidate waits for an approver with the reason

#### Scenario: Outdated evidence
- **WHEN** the assessment belongs to an earlier derivation, to an older version of the checks, or was compared with an earlier native result
- **THEN** the candidate is not promoted automatically

#### Scenario: Unresolved difference
- **WHEN** both recognitions give another number at one place and the page does not decide it
- **THEN** the candidate waits for an approver and the place is named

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

### Requirement: Verification is a person's statement
The system SHALL treat a verification requirement as met only when an approver stated for exactly this derived text that they compared it with the original, and accepted each open finding.

#### Scenario: What counts as verification
- **WHEN** a text has a clear assessment, an ordinary approval or the verification of another derivation or document
- **THEN** the requirement is not met

### Requirement: Further conditions read measured source facts
The system SHALL meet the further conditions "readable text layer on every page" and "no form controls" only by a confirmed fact of the current version, measured from the original and bound to the document, the recognition result and the original. Disproven, unknown, not applicable, missing and older facts SHALL leave the condition unmet. Recognized text SHALL NOT count as a text layer, nor a reading without controls as their absence.

#### Scenario: Text layer of every page
- **WHEN** a policy requires a readable text layer and one page of the original has no text layer, unreadable characters, or a text layer that the independent OCR doubts or did not read
- **THEN** the candidate is not promoted automatically and the condition is named, although the page has a recognized text

#### Scenario: No form controls
- **WHEN** a policy requires a document without form controls and the original has a form field, a drawn check box or a check box glyph, or a page without a text layer
- **THEN** the candidate is not promoted automatically and the condition is named, although the reader found no control

#### Scenario: Facts bound to one result
- **WHEN** the facts were measured on another recognition result, another original or another document with the same original
- **THEN** they do not meet the condition

#### Scenario: Results without facts
- **WHEN** a result was assessed before the facts were measured, or the fact version changed since
- **THEN** the condition stays unmet until the evidence is collected again, and nothing else of the result changes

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
- **WHEN** an approver rolls back a promotion to a text that the policy lets them publish
- **THEN** search and reads return the earlier text and no answer mixes both

#### Scenario: Rejected text
- **WHEN** the target of a rollback was rejected
- **THEN** nothing changes
