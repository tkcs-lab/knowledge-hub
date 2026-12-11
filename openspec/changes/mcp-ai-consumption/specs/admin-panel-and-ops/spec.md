## MODIFIED Requirements

### Requirement: Health checks
The system SHALL serve GET /api/health with a generated_at time and ten independent checks (config, database, migrations, hub, mcp, queue, alerts, indexed, embeddings, directory), each with an id, a status of ok, warn, fail or n/a, and a detail, where one failing check does not stop the others.

#### Scenario: Pending migrations
- **WHEN** shipped migrations are not applied
- **THEN** the migrations check is fail with the count and names

#### Scenario: Hub on an older config
- **WHEN** the hub's /healthz digest differs from the digest of the kh.yaml on disk
- **THEN** the hub check is warn with "the hub runs an older kh.yaml than the one on disk"

#### Scenario: Dead jobs
- **WHEN** failed jobs have used up their attempts
- **THEN** the queue check is fail with "<n> dead jobs"

#### Scenario: No directory provider
- **WHEN** directory.provider is none
- **THEN** the directory check is n/a

#### Scenario: MCP service not ready
- **WHEN** the hub's /readyz answers 503
- **THEN** the mcp check is fail with the failing parts

## ADDED Requirements

### Requirement: Readiness endpoint
The system SHALL serve GET /readyz on the internal host only (never on the public host) with a JSON body of named checks and the answer 200 when the database answers and 503 otherwise, reporting without failing on it whether the blob store and the embedder are configured, whether OAuth is on and the age of the directory snapshot.

#### Scenario: Ready
- **WHEN** the database answers
- **THEN** the status is 200 and the body lists every check

#### Scenario: Database down
- **WHEN** the database does not answer within two seconds
- **THEN** the status is 503 and the database check is fail

#### Scenario: Stale snapshot does not fail readiness
- **WHEN** the directory snapshot is older than its limit
- **THEN** the status stays 200 and the check reports the age

#### Scenario: Not on the public host
- **WHEN** /readyz is requested with the public host name
- **THEN** the answer is 404
