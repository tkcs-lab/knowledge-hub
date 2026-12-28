## ADDED Requirements

### Requirement: Review links lead to a portal that is on
The system SHALL return with a pending revision a link to its review on the same instance when that instance serves the browser application, else on the portal named by KH_PORTAL_URL, else no link. The portal address SHALL appear in no other answer of the public instance, because only workflow keys submit revisions.

#### Scenario: Public instance without the application
- **WHEN** a workflow submits a revision that waits for approval to an instance without the application and KH_PORTAL_URL is set
- **THEN** the review link leads to that revision's review page on the portal

#### Scenario: No portal
- **WHEN** neither the application nor KH_PORTAL_URL is set
- **THEN** the review link is empty

## MODIFIED Requirements

### Requirement: Review page for approvers
Where the application is on, the system SHALL let approvers review in the unified application at `/reviews` (pending revisions of the groups the signed-in person approves) and `/reviews/<revision uuid>` (escaped text and metadata diff, digest, extraction state and decision form), signed in with the application session, re-checking approver rights on every request. The old `/review` and `/review/<revision uuid>` addresses SHALL redirect to the new ones there; where the application is off, all of these addresses answer 404.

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
