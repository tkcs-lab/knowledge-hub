# document-reader-page Specification

## Purpose
The read page is where a citation link lands. A signed-in person opens one document or record and sees it under their own groups, with its authority, revision, lifecycle and source, so a person who follows an AI answer to its source reads only what they may read.

## Requirements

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

### Requirement: The page shows only what the person may read
The system SHALL show a document or record only to a person whose current groups hold its audience, re-resolving the groups from the membership at every request, SHALL answer a missing, withdrawn, draft or foreign id with the same 404 page, SHALL show the extracted text of a processed original and never its bytes, and SHALL NOT be limited by the client limit of a group.

#### Scenario: Own group
- **WHEN** a person opens a published document of a group they hold
- **THEN** the page shows its title, authority, revision, lifecycle, source and text

#### Scenario: Foreign group
- **WHEN** a person opens an id of a group they do not hold
- **THEN** the answer is the same 404 page as for an unknown id

#### Scenario: Membership change
- **WHEN** a person loses the group after signing in
- **THEN** the next request answers 404

### Requirement: The page is read-only and safe to render
The system SHALL accept only GET, render all text escaped with a content security policy that allows no script, link a source URL only when it uses https, send no-store and no-referrer headers, write no usage event and write one audit line with the tool name `read_page`, the outcome and the id read.

#### Scenario: Escaped text
- **WHEN** a document body contains markup
- **THEN** it is shown as text

#### Scenario: Post refused
- **WHEN** a POST is sent to /read/<id>
- **THEN** the answer is 405
