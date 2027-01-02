# web-ui Specification

## Purpose
The one company-branded browser application served by the hub: its entry point, sign-in session, REST API, reading and review screens, branding and the admin application on its own origin.

## Requirements

### Requirement: One application entry point
The system SHALL serve one browser application at the root of the hub's public URL from `kh serve` where the application is switched on, answering every application route with the same page and every unknown `/api/` path with 404, and SHALL expose no other user interface on the public host than the application and the read page.

#### Scenario: Client route served by the hub
- **WHEN** a browser requests /library/product:ember on the public host
- **THEN** the hub answers 200 with the application page

#### Scenario: No converter interface reachable
- **WHEN** a browser requests any path under /v1/ or /ui on the public host
- **THEN** the hub answers 404

#### Scenario: Application switched off
- **WHEN** a browser requests the root, the sign-in, a library path or any /api/v1 path of an instance whose application is off
- **THEN** the hub answers 404

### Requirement: Browser sign-in and session
The system SHALL sign a person in through the hub's existing OIDC provider at /auth/login and /auth/callback, SHALL issue a signed `__Host-kh_session` cookie that is HttpOnly, Secure and SameSite strict and lives KH_SESSION_MINUTES, SHALL refuse a person who holds no group and is not an administrator, SHALL re-resolve the person's groups, approver groups and administrator flag on every request, and SHALL audit each sign-in.

#### Scenario: Sign-in of a member
- **WHEN** a person whose verified email is a member of group sales completes the sign-in
- **THEN** the session cookie is set and an audit event signed_in is stored

#### Scenario: Person without a group
- **WHEN** a person who holds no group and is not in admins completes the sign-in
- **THEN** the callback answers 403 "you have no access to the knowledge hub" and no cookie is set

#### Scenario: Removed member loses access
- **WHEN** a signed-in person is removed from every group
- **THEN** their next API request answers 401 with error "unauthorized"

#### Scenario: Logout
- **WHEN** a signed-in person sends POST /auth/logout from the hub origin
- **THEN** the session cookie is cleared and the answer is 204

### Requirement: Effective capabilities
The system SHALL answer GET /api/v1/me with the person's email, groups, approver groups, administrator flag, the instance's trust zone and a CSRF token, and the application SHALL show a navigation entry only when the matching capability is present; every API SHALL enforce the same rule on the server.

#### Scenario: Reader without review rights
- **WHEN** a person who approves no group requests GET /api/v1/reviews
- **THEN** the answer is 403 with error "forbidden"

#### Scenario: Administrator link only for administrators
- **WHEN** a person not in admins requests GET /api/v1/me
- **THEN** the answer has admin false and no admin_url

### Requirement: Writes need the origin and a token
The system SHALL refuse with 403 and error "csrf" any POST to /api/ or /auth/logout whose Origin differs from the hub origin, whose Sec-Fetch-Site is present and not same-origin, whose content type is not application/json (logout excepted), or whose X-KH-CSRF header does not equal the session's token.

#### Scenario: Missing token
- **WHEN** a signed-in person posts a review decision without the X-KH-CSRF header
- **THEN** the answer is 403 with error "csrf" and nothing changes

### Requirement: Catalogue reads under row-level security
The system SHALL answer the document list, document detail, revision history, content, facets and search endpoints of /api/v1 inside one transaction whose audiences are the person's groups, SHALL answer a missing and a hidden document alike with 404 "not found", and SHALL count facets only over documents the person may read.

#### Scenario: Hidden document
- **WHEN** a person who does not hold group finance requests a finance document by id
- **THEN** the answer is 404 with error "not_found"

#### Scenario: Facet counts leak nothing
- **WHEN** a person who holds only group sales lists the facet product
- **THEN** each count includes only published documents of group sales

### Requirement: Revision history for readers
The system SHALL list for a readable published document its published and retired revisions with number, title, authority, approver and publication time, SHALL return the content of any of them, and SHALL never list a pending, rejected, stale or changes-requested revision to a reader.

#### Scenario: Pending revision not shown
- **WHEN** a document has a published revision 2 and a pending revision 3
- **THEN** the history lists revision 2 and not revision 3

### Requirement: Original download
The system SHALL stream the original of a readable document's published or retired revision as an attachment with its stored content type, X-Content-Type-Options nosniff and a sandbox content security policy, SHALL verify its SHA-256 while streaming, and SHALL audit the download.

#### Scenario: Download of a PDF original
- **WHEN** a member of the document's group downloads the original of revision 1
- **THEN** the answer is the stored bytes with Content-Disposition attachment and an audit event original_downloaded is stored

### Requirement: Branding and facets from kh.yaml
The system SHALL take the application name, colours, default theme, welcome text, logo, icon, favicon, optional font and the navigation facets from the `ui` section of kh.yaml, SHALL serve only the branding files that section names from the branding directory, and SHALL serve an SVG file with a sandbox content security policy.

#### Scenario: Configured name in the page title
- **WHEN** kh.yaml sets ui.branding.name to "Company Knowledge"
- **THEN** the application page's title is "Company Knowledge" and GET /api/v1/ui/config returns that name

#### Scenario: Unlisted branding file
- **WHEN** a browser requests /branding/secret.txt that the ui section does not name
- **THEN** the answer is 404

### Requirement: Reviews in the application
The system SHALL list to an approver the pending revisions of the groups they approve, SHALL show one proposal with its facts, metadata diff, text diff and extraction state, and SHALL accept approve, accept_degraded, reject and changes decisions only through the review database role, only from a session signed in within KH_REVIEW_SESSION_MINUTES, bound to the revision digest and, for a processed original, the rendition shown.

#### Scenario: Decision needs a recent sign-in
- **WHEN** an approver whose sign-in is older than KH_REVIEW_SESSION_MINUTES posts a decision
- **THEN** the answer is 401 with error "reauth" and nothing changes

#### Scenario: Approval of a changed proposal
- **WHEN** an approver posts approve with a digest that no longer matches the revision
- **THEN** the answer is 409 with error "proposal_changed" and nothing is published

### Requirement: Administration stays on the panel's own address
The system SHALL show administrators a link to the administration application at KH_ADMIN_URL, SHALL hold in `kh serve` no administrator credential and no key that the panel trusts, and SHALL serve no administration API on the hub's public host.

#### Scenario: No admin API on the hub
- **WHEN** a browser requests /api/admin/groups on the hub's public host
- **THEN** the answer is 404

### Requirement: Stable document links
Where the application is on, the system SHALL give every published document the link <public URL>/doc/<uuid>, a revision the link /doc/<uuid>/v/<number>, and SHALL open a link only for a person who may read the document. Where the application is off and the read page is on, /doc/<uuid> SHALL redirect to the read page of that id without saying whether it exists.

#### Scenario: Link opened by a non-member
- **WHEN** a person outside the document's group opens /doc/<uuid>
- **THEN** the application shows "This document does not exist or you cannot open it."

#### Scenario: Old link on an instance without the application
- **WHEN** a person opens /doc/<uuid> on an instance with the read page and without the application
- **THEN** they are sent to the read page of that document, and an unknown id is redirected alike

### Requirement: Application security headers
The system SHALL serve the application page with a content security policy that allows scripts only from the hub origin, styles from the hub origin and a per-response nonce, frames from nowhere, and SHALL mark every /api/ answer Cache-Control no-store.

#### Scenario: Inline script refused
- **WHEN** the application page is requested
- **THEN** its Content-Security-Policy has script-src 'self' and no 'unsafe-inline' or 'unsafe-eval'

### Requirement: AI descriptions are visible in the application
The system SHALL show on search results, on the document page and on a review that text was generated by a model and is unverified.

#### Scenario: Review of an AI-only file
- **WHEN** an approver opens the review of a file held with the reason ai_only
- **THEN** the page says that the text was generated by a model and has no native text

### Requirement: Stored text on its own tab
The application SHALL show on the document page, on a tab separate from the preview of the original, the text the hub stores for the shown revision: the extracted Markdown of a processed original, or the authored text. It SHALL show the text as its source by default and offer a formatted view of Markdown, SHALL show the extraction state and, when the published revision holds model-generated text, the mark for it, and SHALL render the source as text, never as markup.

#### Scenario: Extracted Markdown of a PDF
- **WHEN** a reader opens the tab "Stored text" of a PDF with a usable extraction
- **THEN** the page shows the extracted Markdown source and its extraction state, and "Show formatted" shows it formatted

#### Scenario: Authored text of an older revision
- **WHEN** a reader opens the tab "Stored text" on the link of a retired revision of an authored document
- **THEN** the page shows the text stored for that revision

#### Scenario: No usable extraction
- **WHEN** a reader opens the tab "Stored text" of a revision whose original has no usable extraction
- **THEN** the page shows "No stored text is available for this revision."

### Requirement: Confidentiality is visible in the local zone
The application on the local instance SHALL mark every item in the home lists, library, search results, document and record pages, datasets and reviews as "Shared" or "Confidential – local only", taken from the item's group as the server classifies it, SHALL offer a library filter for the two, and SHALL show the mark apart from authority, lifecycle and group. The mark SHALL NOT decide access: what a person sees is decided as before.

#### Scenario: Server classifies the group
- **WHEN** kh.yaml or the database marks a group local-only
- **THEN** the server treats the group as confidential

#### Scenario: Both kinds in one library
- **WHEN** a member of a shared and of a local-only group opens the library on the local instance
- **THEN** documents of both groups are listed, each with its mark

#### Scenario: Filter by confidentiality
- **WHEN** they filter the library for confidential documents
- **THEN** only documents of local-only groups they hold are listed, on every page of the list

#### Scenario: Mark waits for setup
- **WHEN** a group is marked in kh.yaml and setup has not applied the mark yet
- **THEN** its items are already marked confidential

#### Scenario: Public instance shows no marks
- **WHEN** the application runs on the public instance
- **THEN** it shows neither the mark nor the filter, and a request for confidential documents returns an empty list

### Requirement: Library facets in the navigation
The application SHALL list the configured facets, the sources and the groups as headings under Library in the left navigation, each value with the number of documents the person may read, SHALL leave out a heading without values, SHALL open and close a heading in place without leaving the page, and SHALL show no separate facet panel on the Library page.

#### Scenario: Open a heading
- **WHEN** a person on the Library page chooses "Groups" in the left navigation
- **THEN** the groups with their document counts appear below it in the navigation and the listed documents stay the same

#### Scenario: Choose a value
- **WHEN** a person chooses the group sales in the navigation
- **THEN** the library lists the documents of sales and the navigation marks that value

#### Scenario: Open a library link
- **WHEN** a person opens a link to the documents of one source
- **THEN** Library and Sources are open in the navigation and that source is marked

### Requirement: Badges show their whole text
The reader application SHALL show the text of every authority, lifecycle, confidentiality and extraction badge in a table in full, and SHALL let such a table that is wider than its page scroll sideways in its own frame instead of cutting the text or widening the page.

#### Scenario: Narrow window
- **WHEN** a person opens the library of the local instance in a window that is too narrow for all columns
- **THEN** every badge shows its whole text and only the table scrolls sideways

### Requirement: Assessment and candidates in the application
The system SHALL show the assessment, its reasons and places and the provisional mark in the reader, search and review pages in words and not by colour alone, and SHALL let an approver compare the published text with a candidate, promote it, reject it, verify it against the original or roll back, and SHALL offer an override only to a person who may use it.

#### Scenario: Reader sees a doubt
- **WHEN** a reader opens a document with an uncertain assessment
- **THEN** the page says so, lists the pages and links to the original

#### Scenario: Approver compares
- **WHEN** an approver opens a candidate
- **THEN** the page shows both texts as a difference, the findings of both and the allowed decisions

#### Scenario: Index is being prepared
- **WHEN** the index of a proposal is not ready
- **THEN** the page says that the index is being prepared and offers no approval
