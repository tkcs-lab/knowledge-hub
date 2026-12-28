## ADDED Requirements

### Requirement: Confidentiality is visible in the local zone
The application on the local instance SHALL mark every item in the home lists, library, search results, document and record pages, datasets and reviews as "Shared" or "Confidential – local only", taken from the item's group as the server classifies it, SHALL offer a library filter for the two, and SHALL show the mark apart from authority, lifecycle and group. The server SHALL treat a group as confidential when kh.yaml or the database marks it local-only. The mark SHALL NOT decide access: what a person sees is decided as before.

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

## MODIFIED Requirements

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

### Requirement: Effective capabilities
The system SHALL answer GET /api/v1/me with the person's email, groups, approver groups, administrator flag, the instance's trust zone and a CSRF token, and the application SHALL show a navigation entry only when the matching capability is present; every API SHALL enforce the same rule on the server.

#### Scenario: Reader without review rights
- **WHEN** a person who approves no group requests GET /api/v1/reviews
- **THEN** the answer is 403 with error "forbidden"

#### Scenario: Administrator link only for administrators
- **WHEN** a person not in admins requests GET /api/v1/me
- **THEN** the answer has admin false and no admin_url

### Requirement: Stable document links
Where the application is on, the system SHALL give every published document the link <public URL>/doc/<uuid>, a revision the link /doc/<uuid>/v/<number>, and SHALL open a link only for a person who may read the document. Where the application is off and the read page is on, /doc/<uuid> SHALL redirect to the read page of that id without saying whether it exists.

#### Scenario: Link opened by a non-member
- **WHEN** a person outside the document's group opens /doc/<uuid>
- **THEN** the application shows "This document does not exist or you cannot open it."

#### Scenario: Old link on an instance without the application
- **WHEN** a person opens /doc/<uuid> on an instance with the read page and without the application
- **THEN** they are sent to the read page of that document, and an unknown id is redirected alike
