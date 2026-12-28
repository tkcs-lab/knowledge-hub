## MODIFIED Requirements

### Requirement: Read page and its sign-in
The system SHALL serve GET /read/<id> for `doc:<uuid>` and `rec:<uuid>` at the instance's public URL only when KH_READ_PAGE is on, whether or not the browser application is on, and SHALL send a person without a session to the sign-in and back to the document they asked for.

#### Scenario: Sign-in then document
- **WHEN** a person without a session opens a document link and signs in
- **THEN** they land on that document

#### Scenario: Page off
- **WHEN** KH_READ_PAGE is off
- **THEN** /read answers 404 and every hub link is empty

#### Scenario: Page without the application
- **WHEN** the browser application is off and KH_READ_PAGE is on
- **THEN** a citation link opens its document after the read page's own sign-in

### Requirement: The read page has its own session
The system SHALL sign people in through the hub's own OIDC client with the shared browser sign-in, the callback `<public url>/read/callback` and a session cookie of its own (HttpOnly, Secure, SameSite Lax, signed with the browser session key, living KH_REVIEW_SESSION_MINUTES and so at most 60 minutes) that grants no approver right and is not the application's session, and SHALL refuse at the callback a person who holds no group.

#### Scenario: Person without a group
- **WHEN** a person who holds no group signs in
- **THEN** the callback refuses them and sets no session

#### Scenario: Link from another site
- **WHEN** a person follows a link from another site to the page with a valid session
- **THEN** the session cookie is sent and the document opens
