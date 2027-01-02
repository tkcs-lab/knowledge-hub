# trust-zones Specification

## Purpose
Serve confidential knowledge only inside a local trust zone: a group marked local-only is readable only through a hub process started in the local zone, enforced in the application and in the database, with explicit classification changes and moves.

## Requirements

### Requirement: Local-only groups are served only in the local zone
The system SHALL let kh.yaml mark a group local_only (default false), SHALL give every process a trust zone, public or local, fixed at start from KH_TRUST_ZONE and never taken from a request, and SHALL give a caller a local-only group only in the local zone and only when the person or key holds it.

#### Scenario: Public instance serves no local-only group
- **WHEN** a member of a local-only group searches, fetches by id or lists on the public instance
- **THEN** nothing of that group is returned or revealed

#### Scenario: Local instance serves members
- **WHEN** the same person does so through a registered client on the local instance
- **THEN** the group's items are returned

#### Scenario: Non-member gets nothing
- **WHEN** a person outside the group uses the local instance
- **THEN** nothing of that group is returned or revealed

#### Scenario: Key of a local-only group is refused publicly
- **WHEN** a hub key of a local-only group is presented to the public instance
- **THEN** the response is the same 401 as for an unknown key

#### Scenario: Citations point at the private address
- **WHEN** the local instance returns a citation
- **THEN** its link uses the local public URL

### Requirement: The database enforces the zone
The system SHALL remove local-only groups from a transaction's audiences unless its zone is local, SHALL treat a missing or unknown zone as public, and SHALL apply the zone to the review queue, proposal view and decision.

#### Scenario: Missing zone counts as public
- **WHEN** a transaction sets no zone or another value than local
- **THEN** no local-only row is visible

#### Scenario: Review queue hides local-only proposals
- **WHEN** an approver who is in a public approver group opens the review queue on the public instance
- **THEN** no proposal of a local-only group is listed, shown or decidable

#### Scenario: No leak through any tool
- **WHEN** every MCP tool and REST route is called on the public instance
- **THEN** no content, id, title or count of a local-only group appears

#### Scenario: Proposal of an unserved group is not listed
- **WHEN** a pending proposal's document group is archived or absent from the configuration
- **THEN** it is not listed, shown or decidable by any approver

#### Scenario: Hidden id looks unknown
- **WHEN** a hidden id is requested
- **THEN** the answer equals the answer for an unknown id

### Requirement: Classification changes are explicit
The system SHALL apply a local_only mark during setup, SHALL keep the mark in the database until setup is run with --declassify for the group, and SHALL refuse a dataset that mixes local-only and other groups or a reference column from another dataset into a local-only one.

#### Scenario: Marking is applied by setup
- **WHEN** setup runs after a group is marked
- **THEN** the database holds the mark

#### Scenario: Unmarking needs declassify
- **WHEN** the mark is removed from kh.yaml and setup runs without --declassify
- **THEN** the group stays local-only and setup says so

#### Scenario: Mixed dataset refused
- **WHEN** a dataset would hold a local-only and another group
- **THEN** the change is refused and names the dataset

### Requirement: Moves keep confidentiality
The system SHALL stop the old source policy from recreating a document moved into a local-only group and SHALL retire its pending revisions.

#### Scenario: Old feed cannot republish a moved document
- **WHEN** the old policy syncs the same source reference after the move
- **THEN** the write is refused

### Requirement: Local-only text stays off remote services
The system SHALL never send text of a local-only group to the HTTP embedding provider, and SHALL never send a picture of a local-only group to the picture description model. It SHALL send full pages of a local-only group for enhancement only to an approved private endpoint, and only while the deployment, the group and the policy allow it, the connection is protected and the endpoint passed its check in its present configuration; otherwise it SHALL send nothing.

#### Scenario: Remote embedding never receives local-only text
- **WHEN** a local-only item is indexed or searched with the HTTP provider
- **THEN** no request carries its text or a query over only such groups

#### Scenario: Pictures of a local-only group are never described
- **WHEN** a document's group is local-only in kh.yaml or in the database and picture descriptions are on
- **THEN** the hub converts it without asking for descriptions, and rendering refuses the group in `converter.picture_description.groups`

#### Scenario: Pages of a local-only group without an approved route
- **WHEN** one of the conditions for full pages is missing
- **THEN** the request is refused with a reason and no byte of the document leaves the converter

#### Scenario: Group becomes local-only during an enhancement
- **WHEN** a group is marked local-only while a document of it is being enhanced on a route that is not approved for it
- **THEN** the enhancement stops and stores nothing

#### Scenario: Two machines
- **WHEN** the model server runs on another machine behind the documented encrypted and authenticated proxy, directly or through a router
- **THEN** the check passes and a page can be enhanced

#### Scenario: Plain text to another machine
- **WHEN** the endpoint or the second hop behind a router is another machine without encryption or without a key
- **THEN** the route is refused with a reason and no page is sent

#### Scenario: Endpoint misbehaves
- **WHEN** the endpoint redirects, answers for another model, reports a fallback, or its address changes
- **THEN** the request fails, no other address is contacted and no content appears in a log or a stored error

### Requirement: Zone decisions are auditable
The system SHALL name in each tool audit line the zone and the groups the zone withheld, without query text or content.

#### Scenario: Audit names the zone
- **WHEN** a member of a local-only group calls a tool on the public instance
- **THEN** the line has zone public and the withheld group

### Requirement: Panel shows the classification and masks content
The system SHALL show each group's mark in kh.yaml and in the database on the admin panel, and SHALL mask titles, dataset texts, column labels, converter diagnostics, picture fingerprints and job errors of local-only groups.

#### Scenario: Panel shows the classification
- **WHEN** an administrator opens the groups page
- **THEN** a local-only group is marked, and a mark not yet applied is shown

#### Scenario: Panel masks local-only content
- **WHEN** an administrator reads any admin list
- **THEN** no title or description of a local-only item appears

#### Scenario: Panel masks fail closed
- **WHEN** the panel cannot load kh.yaml
- **THEN** every dataset title, description and column label is masked

### Requirement: Local consumer profile
The product SHALL ship a deployment profile for Open WebUI whose only network destinations are the model host and the private hub, with cloud features off.

#### Scenario: Consumer profile has no other way out
- **WHEN** the profile is rendered
- **THEN** the application container is only on an internal network and the gateway forwards to those two destinations
