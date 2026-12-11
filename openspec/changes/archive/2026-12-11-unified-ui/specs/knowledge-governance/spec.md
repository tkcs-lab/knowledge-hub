## MODIFIED Requirements

### Requirement: Review page for approvers
The system SHALL let approvers review in the unified application at `/reviews` (pending revisions of the groups the signed-in person approves) and `/reviews/<revision uuid>` (escaped text and metadata diff, digest, extraction state and decision form), signed in with the application session, re-checking approver rights on every request and accepting a decision only from the hub origin with the session's CSRF token and the revision digest; the old `/review` and `/review/<revision uuid>` addresses SHALL redirect to the new ones.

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
