## ADDED Requirements

### Requirement: Stop grace of the hub services
The system SHALL give the public and the local hub service of the product a stop grace of 100 seconds, longer than the hub's own shutdown limit, so that a stop from outside lets a running job finish.

#### Scenario: Grace above the limit
- **WHEN** the compose bundle is read
- **THEN** the stop grace of both hub services is longer than the 90 seconds after which the hub leaves by itself
