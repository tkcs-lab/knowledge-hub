# access-control Specification

## Purpose
Access control decides which documents, records and dataset rows a caller can read or write. It is built on groups (audiences), the three content tiers T0, T0a and T3, archived groups and labels, and row-level security enforced inside Postgres for every request, so that content of a group the caller does not hold is neither returned nor revealed to exist.

## Requirements

### Requirement: Callers hold groups
The system SHALL resolve, for every request, the set of groups the caller holds: a person signed in through Claude holds the active groups whose effective membership lists their verified e-mail address (compared in lower case, through the people mapping), a person whose sign-in e-mail does not match a people entry holds none, and a hub key holds only the single group it was issued for, if that group is active.

#### Scenario: Person with matching e-mail
- **WHEN** a signed-in person's e-mail is mapped to a login that is a member of an active group
- **THEN** that group is among the audiences the caller holds

#### Scenario: Unmapped e-mail
- **WHEN** a person signs in with an e-mail that is not in the people mapping
- **THEN** the caller holds no group and reads nothing

### Requirement: Group names are restricted
The system SHALL accept a group name only when it starts with a lowercase letter or digit, continues with lowercase letters, digits, underscore or hyphen and is at most 63 characters, SHALL allow each group exactly one repository, and SHALL refuse a caller identity whose audience names do not match that pattern before any query runs.

#### Scenario: Invalid group name in the database
- **WHEN** a group row with an uppercase name is inserted
- **THEN** the database rejects it

#### Scenario: Repo shared by two groups
- **WHEN** two groups are given the same repository
- **THEN** the database rejects the second

### Requirement: Row-level security filters by held audience
The system SHALL enforce, in the database and for every table, forced row-level security under which a caller reads a document, record or chunk only when the row's audience is one of the caller's held groups, so that a caller holding no group, or a group name that does not exist, sees nothing, and a row without an audience is never readable.

#### Scenario: Held groups decide visibility
- **WHEN** a caller holds the groups "all" and "mgmt"
- **THEN** documents, records and chunks of exactly those two groups are readable and no others

#### Scenario: No audience set
- **WHEN** a request carries no audience setting
- **THEN** no document, record or chunk is readable

### Requirement: Caller identity is carried per transaction
The system SHALL apply the caller's audiences, principal type and subject to the database as transaction-local settings together with a five second statement timeout, so that a pooled connection carries nothing over to the next request, and SHALL commit on success and roll back on error.

#### Scenario: Next request on the same connection
- **WHEN** one request ends and another starts on the same pooled connection with different groups
- **THEN** the second request sees only its own groups' rows

### Requirement: Writes are limited to held groups and to the right roles
The system SHALL let an application caller insert a record only for an audience it holds and only with its own subject as creator, SHALL give it no direct update or delete on documents, chunks or the internal tables (job queue, repository state, alerts), SHALL let it change a record's outdated state, move or removal only through dedicated database functions, and SHALL let the indexer role write documents and chunks but not records or groups.

#### Scenario: Insert for foreign group
- **WHEN** a caller inserts a record for an audience it does not hold
- **THEN** the database refuses the insert

#### Scenario: Direct delete of a document
- **WHEN** an application caller attempts to delete or update a document
- **THEN** the database refuses with a privilege error

### Requirement: Hidden content is indistinguishable from missing content
The system SHALL answer "not found" for an identifier whose document, record or dataset row is missing and for one that exists in a group the caller does not hold, SHALL return no hit from search for content of a group the caller does not hold even when that group is named in the request, SHALL not let a foreign record trigger the normative-only search answer, and SHALL answer "unknown dataset" alike for a dataset that does not exist and one the caller cannot see.

#### Scenario: Guessed identifier
- **WHEN** a caller opens the id of a document in a group it does not hold
- **THEN** the answer is "not found", the same as for an id that does not exist

#### Scenario: Naming a foreign audience
- **WHEN** a search names an audience the caller does not hold
- **THEN** the audience is refused or yields no hits and reveals nothing about that group

### Requirement: Tiers set trust and visibility of results
The system SHALL keep three tiers, T0 (approved documents from group repositories), T0a (technical documents indexed without review, carrying the audience of their repository, default "all") and T3 (records), SHALL store the tier on documents and chunks with chunks inheriting the owner's tier, audience, labels and stale flag, and SHALL propagate later changes of a document's audience, labels, stale flag or tier to its chunks.

#### Scenario: Tier of a technical document
- **WHEN** a document of tier T0a gets a chunk
- **THEN** the chunk carries tier T0a

#### Scenario: Audience change propagates
- **WHEN** a document's audience changes
- **THEN** its chunks carry the new audience

### Requirement: Search tier filter respects tiers
The system SHALL search T0, T0a and T3 by default, SHALL restrict to T0 and T0a with min_tier T0a and to T0 only with min_tier T0, SHALL rank T0 above T0a above T3, and SHALL, when min_tier excludes the tier that matched, fail with a message naming the tiers to repeat with ("only T3 records match; repeat with min_tier T3 to see them" or "only T0a documents or T3 records match; repeat with min_tier T0a or T3 to see them").

#### Scenario: Default ranking
- **WHEN** a T0 document, a T0a document and a T3 record match equally
- **THEN** they are returned in the order T0, T0a, T3

#### Scenario: Only T3 matches with min_tier T0a
- **WHEN** only records match a search with min_tier T0a
- **THEN** it fails with "only T3 records match; repeat with min_tier T3 to see them"

### Requirement: Archived groups act as removed
The system SHALL treat a group marked archived in the configuration as held by nobody, so that its documents and records are hidden from every caller, no repository of it is indexed, webhook pushes for it are ignored, and writing into it (ingest_record, propose_doc, row writes) is refused, while the stored data stays unchanged in the database.

#### Scenario: Ingest into archived group
- **WHEN** a record is ingested into an archived group
- **THEN** the call is refused

#### Scenario: Reads of an archived group
- **WHEN** a member of an archived group searches
- **THEN** content of the archived group is not returned

#### Scenario: Tech repo with archived audience
- **WHEN** a technical repository is configured with an archived group as its audience
- **THEN** the configuration is refused with "tech repo <repo> audience <group> is archived"

### Requirement: Archived labels vanish
The system SHALL hide a label listed as archived from list_labels, from the labels shown in search, get_doc, list_stale and usage results and from search filters (a filter on it finds nothing), and SHALL refuse writes that use it with "unknown label", while the label and the documents that name it stay in the database.

#### Scenario: List labels
- **WHEN** list_labels is called and a label is archived
- **THEN** the archived label is not listed

#### Scenario: Ingest with archived label
- **WHEN** ingest_record uses an archived label
- **THEN** the call fails with "unknown label"

#### Scenario: Archived label that is not defined
- **WHEN** the configuration lists an archived label that is not among the labels, or lists one twice
- **THEN** the configuration is refused with a message naming the label

### Requirement: Labels are checked in the database
The system SHALL reject, in the database, a document or record that names a label not defined in the label table (error "unknown label <name>"), and SHALL refuse to delete a label that a document or record uses (error "label <name> is in use").

#### Scenario: Unknown label on insert
- **WHEN** a row is written with an undefined label
- **THEN** the write fails with "unknown label <name>"

#### Scenario: Delete label in use
- **WHEN** a label used by a document is deleted
- **THEN** the delete fails with "label <name> is in use"

### Requirement: Dataset visibility follows audiences
The system SHALL let a caller see a dataset and its columns only when the dataset's audiences include a group the caller holds, SHALL let it read and write dataset rows only for a held group that the dataset lists, SHALL freeze a row's identifier, key and audience against later updates, and SHALL allow no delete and no schema change for application callers.

#### Scenario: Dataset of another group
- **WHEN** a caller holds no group listed by a dataset
- **THEN** list_datasets omits it and naming it answers "unknown dataset"

#### Scenario: Changing a row's audience
- **WHEN** an update tries to change a dataset row's audience or key
- **THEN** the database refuses it
