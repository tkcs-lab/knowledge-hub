# record-ingest-and-lifecycle Specification

## Purpose
How raw T3 records enter the knowledge base and leave it again: workflow-only ingestion, marking a record outdated or current, hiding records a source no longer has, restoring them, the daily purge that deletes them for good, and the list of similar items returned with a new record.

## Requirements

### Requirement: Ingest a record
The system SHALL provide an `ingest_record` tool, available only to workflow principals, that stores one T3 record readable by the named audience, keeps the body in the blob store and an excerpt of its first 2000 characters, and returns the new id with `existed` false.

#### Scenario: New record
- **WHEN** a workflow whose key holds an active group calls `ingest_record` with source, source_ref, title, body, audience and a timezone-aware `occurred_at`
- **THEN** a record id starting with `rec:` is returned with `existed` false, the record is searchable by that group and an embedding job is queued

#### Scenario: Non-workflow caller
- **WHEN** a caller that is not a workflow, such as a Claude client, calls `ingest_record`
- **THEN** the call fails with "this tool is available to workflows only"

#### Scenario: Audience not held
- **WHEN** the audience is not held by the caller or is not an active configured group
- **THEN** the call fails with "audience is not held by this caller or not configured"

### Requirement: Ingest is idempotent per source and source_ref
The system SHALL return the existing id with `existed` true when a record with the same audience, source and source_ref already exists, including when two identical calls race.

#### Scenario: Duplicate send
- **WHEN** the same source and source_ref are sent twice to the same audience
- **THEN** the second call returns the first id with `existed` true and no second record is created

### Requirement: Ingest argument validation
The system SHALL refuse a record whose body exceeds the configured maximum size, whose `occurred_at` is not ISO 8601 with a timezone, whose labels are unknown or archived, whose text arguments or labels contain a NUL character, or whose source starts with "dataset:", and SHALL store nothing in those cases.

#### Scenario: Too large
- **WHEN** the body is larger than the configured limit
- **THEN** the call fails with "body is too large"

#### Scenario: Naive time
- **WHEN** `occurred_at` has no time zone or does not parse
- **THEN** the call fails with "argument occurred_at is invalid"

#### Scenario: Unknown label
- **WHEN** a label is not in the label list or is archived
- **THEN** the call fails with "unknown label"

#### Scenario: NUL or dataset source
- **WHEN** a text argument contains a NUL character, or the source begins with "dataset:"
- **THEN** the call fails with "argument <name> is invalid" naming the argument

#### Scenario: Blob store failure
- **WHEN** storing the body in the blob store fails
- **THEN** no record row remains

### Requirement: Ingest after removal or move
The system SHALL restore a record that a source removal hid when the same source and source_ref are sent again, SHALL refuse one already being purged, and SHALL refuse a source_ref that was moved out of the audience.

#### Scenario: Restore by re-sending
- **WHEN** a record hidden by `delete_records` is sent again
- **THEN** it is restored and the reply has `existed` true and `restored` true

#### Scenario: Purging record
- **WHEN** a record already claimed for purge is sent again
- **THEN** the call fails with "this record is being deleted; send it again after the next kh daily"

#### Scenario: Moved out
- **WHEN** the source and source_ref were moved to another audience
- **THEN** the call fails with "a record with this source and source_ref was moved out of this audience"

#### Scenario: Manual mark kept
- **WHEN** a record the caller marked outdated by hand is sent again
- **THEN** its existing id is returned and the mark is unchanged

### Requirement: Similar items on new records
The system SHALL list up to three items of the same group (configurable) whose similarity reaches a configured minimum score in `similar` of the reply of a new record, one row per item, and SHALL return an empty list instead of failing when embedding is off, slow or erroring.

#### Scenario: Identical text
- **WHEN** an existing item of the group has identical text
- **THEN** it is returned with similarity 1

#### Scenario: Scope limits
- **WHEN** other groups hold similar items, or the similar items are outdated or superseded
- **THEN** those are not returned

#### Scenario: Switched off or failing
- **WHEN** the limit setting is 0, the embedder may not embed the group, or the embedding times out or the lookup fails
- **THEN** `similar` is empty and the record is still stored

#### Scenario: Existing record
- **WHEN** the call returned an already existing record
- **THEN** the reply has no `similar` key

### Requirement: Mark a record outdated or current
The system SHALL provide a `mark_record_outdated` tool that hides a `rec:` record of a group the caller holds from search (outdated true, with an optional replacement `doc:` or `rec:` id and a note of at most 500 characters), or makes it current again with outdated false.

#### Scenario: Mark and unmark
- **WHEN** a caller marks a record outdated and later calls again with outdated false
- **THEN** the record leaves and re-enters default search, and the reply echoes the id, state and replacement

#### Scenario: Replacement
- **WHEN** `replaced_by` names a visible document or record of the same group
- **THEN** it is stored; a malformed, missing or foreign-group target answers "argument replaced_by is invalid"

#### Scenario: Invalid arguments
- **WHEN** the id is not a `rec:` id, the note is longer than 500 characters, or a note or replacement is given together with outdated false
- **THEN** the call fails with "argument id is invalid", "argument note is invalid" or "argument replaced_by is invalid"

#### Scenario: Not visible
- **WHEN** the record is missing or belongs to a group the caller does not hold
- **THEN** the call fails with "not found" in both cases

#### Scenario: Dataset or purging record
- **WHEN** the record mirrors a dataset row, or is being purged
- **THEN** the call fails with "this record mirrors a dataset row; change the row instead" or "this record is being deleted; send it again after the next kh daily"

### Requirement: Hide records a source no longer has
The system SHALL provide a `delete_records` tool, available only to workflow principals, that hides records of one source in a held group, by exact source_ref list or, with `prefix` true, by the start of source_ref taken literally, returning the number of records newly hidden.

#### Scenario: Exact refs
- **WHEN** a workflow calls `delete_records` with exact source_refs
- **THEN** those records leave search, stay readable with `get_doc`, and the reply gives the count of records that changed

#### Scenario: Prefix
- **WHEN** `prefix` is true
- **THEN** records whose source_ref starts with the given text are hidden and prefix characters match literally, and each prefix must be at least 8 characters

#### Scenario: Invalid arguments
- **WHEN** the source is empty, too long, or starts with "dataset:", or the refs are empty or out of length range
- **THEN** the call fails with "argument source is invalid" or "argument source_refs is invalid"

#### Scenario: Foreign audience or non-workflow
- **WHEN** the audience is not held, or the caller is not a workflow
- **THEN** the call fails with "audience is not held by this caller or not configured" or "this tool is available to workflows only"

### Requirement: Removal limits
The system SHALL refuse a `delete_records` call that names more than 500 refs or would hide more than 500 records, and SHALL refuse one that would hide more than a fifth of a source within 24 hours unless `force` is true.

#### Scenario: Too many refs
- **WHEN** more than 500 source_refs are sent
- **THEN** the call fails with "at most 500 rows or keys per call"

#### Scenario: Cap
- **WHEN** a prefix would hide more than 500 records
- **THEN** the call fails with "this call would hide more than 500 records; split it"

#### Scenario: Shrink guard
- **WHEN** the call would hide too large a share of the source within 24 hours and `force` is false
- **THEN** the call fails with a text stating the count and the limit and "repeat with force=true if that is right", and succeeds when `force` is true

### Requirement: Restore removed records by command
The system SHALL provide `kh records restore --audience <group> --source <source> --by <admin e-mail>` with optional `--prefix` and `--since`, which makes records a feed removed current again before they are purged and prints a JSON object with the count restored.

#### Scenario: Restore by prefix and time
- **WHEN** an administrator runs the command with `--prefix` and `--since` (ISO 8601 with a time zone)
- **THEN** only removed records matching both are restored and the count is printed

#### Scenario: Not an administrator
- **WHEN** the `--by` address is not a configured administrator
- **THEN** the command prints that the address is not an administrator and exits with 1

#### Scenario: Bad arguments
- **WHEN** `--since` does not parse or lacks a time zone, or the group name is invalid
- **THEN** the command prints an error and exits with 2

### Requirement: Purge of removed records by kh daily
The system SHALL, in each `kh daily` run with a blob store, delete records hidden by a source removal for longer than the configured purge period (default 30 days), together with their chunks and blob, and report the count as "records purged"; records hidden by a manual mark, dataset-mirror records and recently removed records SHALL be kept.

#### Scenario: Purge
- **WHEN** `kh daily` runs and a removed record is older than the purge period
- **THEN** its row, chunks and blob are deleted and the output line states the number purged

#### Scenario: Blob failure
- **WHEN** deleting a record's blob fails
- **THEN** the row is kept, it is counted once, and the output line reports "record blobs failed"

#### Scenario: No blob store
- **WHEN** no blob store is configured
- **THEN** the output line says "records purged: skipped (no blob store)"

#### Scenario: Stale flags
- **WHEN** `kh daily` runs
- **THEN** documents whose review date has passed are flagged stale, others are cleared, and the number changed is reported
