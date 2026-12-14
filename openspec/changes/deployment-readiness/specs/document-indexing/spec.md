## ADDED Requirements

### Requirement: Embedding outages do not exhaust jobs
The system SHALL treat an unreachable embedding service, a timeout, a server error, a missing model and a rate limit as a temporary condition: the index job returns to the queue without using one of its attempts and runs again after a short delay, so the queue drains when the service returns. A wrong embedding size or an unreadable answer SHALL stay a permanent failure that uses attempts.

#### Scenario: Outage then recovery
- **WHEN** the embedding service is down while jobs run and comes back later
- **THEN** the jobs stay queued, none is marked failed, and they finish after the service answers again

#### Scenario: Wrong dimension is permanent
- **WHEN** the embedding service answers vectors of a size other than the configured one
- **THEN** the job fails and uses an attempt

### Requirement: Re-embedding after a model change
The system SHALL let an administrator queue embedding jobs for the records and the published documents whose chunks were embedded with a model other than the configured one, with `kh requeue-embeddings --stale-model`, and `kh reindex` SHALL re-embed all published documents with the configured model. Search SHALL compare vectors only with chunks of the configured model.

#### Scenario: Stale records and documents queued
- **WHEN** records and documents have chunks embedded with another model and `kh requeue-embeddings --stale-model` runs
- **THEN** one embed_record job is queued for each such record and one index_document job for each such document, and for no other

#### Scenario: Models never mixed
- **WHEN** chunks of two models exist
- **THEN** a search uses vector matching against the chunks of the configured model only
