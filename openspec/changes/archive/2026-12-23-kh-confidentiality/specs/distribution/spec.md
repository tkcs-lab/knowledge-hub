## ADDED Requirements

### Requirement: Local instance in the product
The system SHALL start a second hub service in the local zone only when the deployment configuration enables it, on a loopback or private address with a host name different from the public one, without workers, dynamic registration, write scope or the migrator password, and SHALL require embedding_is_local with external embeddings.

#### Scenario: Local instance follows the configuration
- **WHEN** local.enabled is true
- **THEN** the service and its environment are rendered, and nothing changes when it is false

#### Scenario: Unsafe local settings refused
- **WHEN** the address is unspecified or public, the host equals the public one, or external embeddings are not declared local
- **THEN** the configuration check fails and names the key

#### Scenario: Local instance runs no workers
- **WHEN** a process starts with KH_WORKERS false
- **THEN** it runs no indexing or processing worker

#### Scenario: Local service starts only when enabled
- **WHEN** khctl setup or up runs
- **THEN** the local service runs only when enabled
