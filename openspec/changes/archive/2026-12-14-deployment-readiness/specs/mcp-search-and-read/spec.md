## MODIFIED Requirements

### Requirement: Embedding guard
The system SHALL embed the query only when every group covered by the search permits embedding, SHALL otherwise search by full text alone, and SHALL search by full text alone, marking the answer mode keyword, when the embedder fails, cannot be reached or takes longer than 3 seconds.

#### Scenario: Multi-group caller without audience
- **WHEN** a caller who holds several groups, not all embeddable, searches without `audience`
- **THEN** only full-text matching is used

#### Scenario: Single embeddable group
- **WHEN** the covered groups all permit embedding
- **THEN** the query is embedded and vector matching is used

#### Scenario: Embedder down
- **WHEN** the embedding service answers an error during a search
- **THEN** the search returns full-text hits with mode keyword instead of failing

#### Scenario: Embedder unreachable
- **WHEN** the connection to the embedding service is refused or reset during a search
- **THEN** the search returns full-text hits with mode keyword instead of failing
