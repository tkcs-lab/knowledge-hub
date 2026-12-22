## ADDED Requirements

### Requirement: External networks for the hub
The deployment configuration SHALL allow the hub service, and no other service, to join operator-owned internal Docker networks under stable aliases, and the product SHALL never create or delete those networks.

#### Scenario: Attachment survives recreation
- **WHEN** the hub container is recreated
- **THEN** it is reachable again under the alias with no manual step

#### Scenario: Unusable network
- **WHEN** a listed network is missing or not internal
- **THEN** the command fails with a message that names it, before any service stops

#### Scenario: No networks listed
- **WHEN** no external network is listed
- **THEN** the rendered configuration is as before

#### Scenario: Metrics stay protected
- **WHEN** a neighbour on the network reads the metrics without the token
- **THEN** the answer is 401

#### Scenario: Neighbour with the same service name
- **WHEN** a container on the external network carries the name of one of the hub's own services
- **THEN** the hub still uses its own service
