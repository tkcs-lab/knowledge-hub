## MODIFIED Requirements

### Requirement: Open one item with get_doc by revision
The system SHALL answer get_doc for a published document with id, authority, state, audience, visible labels, title, body of the published revision, revision number and id, review date, stale flag, source, source_ref, source_url, provenance (policy, submitter, approver, publication time), supersede links and, when KH_PUBLIC_URL is set and the browser application is enabled, the url of the document in the application, and for a record or dataset row as before; a draft, withdrawn, missing or hidden id answers not found.

#### Scenario: get_doc of a document returns authority and revision
- **WHEN** a caller opens a published document of a held group
- **THEN** the answer carries its authority, its revision number and the body of that revision

#### Scenario: get_doc carries the application link
- **WHEN** KH_PUBLIC_URL is https://kh.example.com, the browser application is enabled and a caller opens doc:<uuid>
- **THEN** the answer's url is https://kh.example.com/doc/<uuid>

### Requirement: Embedding guard
The system SHALL embed the query only when every group covered by the search permits embedding, SHALL otherwise search by full text alone, and SHALL search by full text alone, marking the answer mode keyword, when the embedder fails or times out.

#### Scenario: Multi-group caller without audience
- **WHEN** a caller who holds several groups, not all embeddable, searches without `audience`
- **THEN** only full-text matching is used

#### Scenario: Single embeddable group
- **WHEN** the covered groups all permit embedding
- **THEN** the query is embedded and vector matching is used

#### Scenario: Embedder down
- **WHEN** the embedding service answers an error during a search
- **THEN** the search returns full-text hits with mode keyword instead of failing
