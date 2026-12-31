## MODIFIED Requirements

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
