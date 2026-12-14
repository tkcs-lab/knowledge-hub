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

### Requirement: Group names follow the group pattern
The system SHALL accept a group name only when it starts with a lowercase letter or digit, continues with lowercase letters, digits, underscore or hyphen and is at most 63 characters, and SHALL refuse a caller identity whose audience names do not match before any query runs.

#### Scenario: Invalid group name in the database
- **WHEN** a group row with an uppercase name is inserted
- **THEN** the database rejects it

### Requirement: Authority is inherited by chunks
The system SHALL store on every chunk the authority, audience, labels and stale flag of its owner and SHALL propagate later changes of a document's or record's authority, audience, labels or stale flag to its chunks.

#### Scenario: Chunk carries the owner's authority
- **WHEN** a chunk is inserted for a reference document
- **THEN** the chunk carries authority reference

#### Scenario: Authority change propagates
- **WHEN** a document's authority changes from unverified to authoritative
- **THEN** its chunks carry authoritative

### Requirement: Archived groups hide all their items
The system SHALL treat a group marked archived as held by nobody, so that its documents, revisions and records are hidden from every caller and every write into it is refused, without changing the database.

#### Scenario: Archived group's documents are hidden
- **WHEN** a group is archived
- **THEN** search and get_doc return none of its documents and sync_document into it is refused

### Requirement: A group can be limited to listed clients
The system SHALL let a group name in kh.yaml a list of client hosts, to keep the group out of frontends that are not approved; an OAuth token SHALL then hold that group only when the host of the redirect URI it was issued through is on the list, and SHALL never hold it when the token has no recorded host, the host is a loopback name or the host is missing from a non-empty list. A group with no list SHALL be held through every client; hub keys and the read page SHALL not be limited.

#### Scenario: Listed client reads the group
- **WHEN** a person whose token was issued through a listed host calls a tool
- **THEN** the group is among the caller's audiences

#### Scenario: Unlisted client does not
- **WHEN** the same person calls through a token issued for another host
- **THEN** the group is not held and its items are neither returned nor revealed

#### Scenario: Old token fails closed
- **WHEN** a token without a recorded host meets a group that has a list
- **THEN** the group is not held

#### Scenario: Limit guards against unapproved frontends, not a person redeeming their own code
- **WHEN** a signed-in person registers a client with an allowlisted redirect URI and redeems their own authorization code
- **THEN** the token holds the group; this residual is accepted, and admin-registered confidential clients are a follow-up plan

#### Scenario: Loopback entry refused
- **WHEN** kh.yaml lists localhost or 127.0.0.1 as a client host
- **THEN** the configuration is refused
