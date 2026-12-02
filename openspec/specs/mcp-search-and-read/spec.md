# mcp-search-and-read Specification

## Purpose
The read side of the MCP server: tools that let a signed-in caller search the knowledge base across its three tiers, open one item by id, list documents past their review date, and discover the labels, groups and repos that exist. All reads run under the caller's group-based row-level security and report failures with fixed texts.

## Requirements

### Requirement: Hybrid search across tiers
The system SHALL provide a `search` tool that fuses vector and full-text matching over T0 approved documents, T0a technical documents and T3 records, returning one hit per item with the best chunk's score, a snippet of at most 400 characters, and a `next_cursor`.

#### Scenario: Default search spans all tiers
- **WHEN** a caller runs `search` without `min_tier` and matching T0, T0a and T3 items exist in held groups
- **THEN** hits from all three tiers are returned, ordered T0 before T0a before T3 under the default tier weights

#### Scenario: One hit per owner
- **WHEN** several chunks of the same document match the query
- **THEN** the result contains a single hit for that document

#### Scenario: Limit is clamped
- **WHEN** a caller passes a `limit` above 50 or below 1
- **THEN** the page size is clamped into the range 1 to 50

### Requirement: Search filters
The system SHALL narrow `search` results by `labels` (a hit must carry all of them) and by `audience` (one group the caller holds), and SHALL return no hits when a requested label is archived.

#### Scenario: Labels are all-of
- **WHEN** a caller searches with two labels
- **THEN** only items carrying both labels are returned

#### Scenario: Audience filter
- **WHEN** a caller passes an `audience` argument naming one held group
- **THEN** only items of that group are returned

#### Scenario: Archived label
- **WHEN** a caller passes a label that is configured as archived
- **THEN** the answer is an empty hit list and an empty `next_cursor`

### Requirement: Search respects caller visibility
The system SHALL return only items in groups the caller holds, and naming a foreign audience SHALL reveal nothing.

#### Scenario: Foreign audience
- **WHEN** a caller passes an `audience` the caller does not hold
- **THEN** no hits are returned and the query is not sent to the embedding service

#### Scenario: Caller without groups
- **WHEN** a caller who holds no groups searches
- **THEN** no hits are returned

### Requirement: Minimum tier and the normative rule
The system SHALL support `min_tier` values T0, T0a and T3, where T0 searches approved documents only, T0a searches T0 and T0a, and T3 searches everything, and SHALL fail with a fixed text instead of returning an empty list when only lower tiers match.

#### Scenario: Only T3 matches with min_tier T0
- **WHEN** a caller searches with `min_tier` T0 and only T3 records match
- **THEN** the call fails with "only T3 records match; repeat with min_tier T3 to see them"

#### Scenario: Only T0a matches with min_tier T0
- **WHEN** a caller searches with `min_tier` T0 and only T0a documents (or T0a documents and T3 records) match
- **THEN** the call fails with "only T0a documents or T3 records match; repeat with min_tier T0a or T3 to see them"

#### Scenario: Only T3 matches with min_tier T0a
- **WHEN** a caller searches with `min_tier` T0a and only T3 records match
- **THEN** the call fails with the T3 text above

#### Scenario: Items of other groups do not trigger the rule
- **WHEN** the only lower-tier matches belong to a group the caller does not hold
- **THEN** no normative failure is raised

### Requirement: Hit fields
The system SHALL give each hit its id, tier, title, audience, visible labels, repo and path (documents), source URL, dataset row id (records mirroring a row), occurred-at time, blob sha, stale and outdated flags, replacement marker, score and vector similarity (rounded to three decimals, absent when the hit has no usable vector).

#### Scenario: T0a source link
- **WHEN** a T0a hit's repo has an original-repository address configured
- **THEN** its `source_url` links to the file at the indexed commit in that repository, and is empty when no address is configured

#### Scenario: T0 hit has no source URL
- **WHEN** a T0 document is returned
- **THEN** its `source_url` is empty

### Requirement: Ranking weights and staleness
The system SHALL weight hits by tier weight, demote stale items, outdated items (when included) and T0 documents past their review date by a decaying factor with a configured floor, and SHALL drop vector candidates below the configured minimum similarity while keeping full-text matches.

#### Scenario: Stale demotion
- **WHEN** a stale item matches slightly better than a fresh one
- **THEN** the fresh item can rank higher according to the stale weight setting

#### Scenario: Overdue decay
- **WHEN** a T0 document is overdue and the half-life setting is above zero
- **THEN** its score is multiplied by a factor that falls with days overdue but never below the floor

#### Scenario: Similarity floor
- **WHEN** a vector neighbour is less similar than the configured minimum
- **THEN** it is not returned unless it also matches by full text

### Requirement: Outdated and superseded items are hidden
The system SHALL hide superseded documents and outdated records from `search` unless `include_outdated` is true, in which case they are returned with their marks.

#### Scenario: Default hides
- **WHEN** a caller searches without `include_outdated`
- **THEN** superseded documents and outdated records are absent

#### Scenario: Included with marks
- **WHEN** a caller searches with `include_outdated` true
- **THEN** those items appear with outdated true and a replacement id where one exists

### Requirement: Search paging with bound cursors
The system SHALL page `search` results with an opaque `next_cursor` bound to the caller, the caller's groups, the query text and the filters, and SHALL refuse a foreign, tampered or over-deep cursor with the text "cursor does not belong to this query".

#### Scenario: Cursor pages
- **WHEN** a caller repeats `search` with the `next_cursor` of a previous page
- **THEN** the next page of the same list is returned

#### Scenario: Cursor of another caller or query
- **WHEN** a cursor is used by another caller, with another query, other filters or after tampering
- **THEN** the call fails with "cursor does not belong to this query"

#### Scenario: Offset ceiling
- **WHEN** the next offset would exceed the configured maximum offset
- **THEN** no `next_cursor` is returned, and a cursor carrying a larger offset is refused

#### Scenario: Stable paging across a day change
- **WHEN** a cursor is used on a later day than the first page
- **THEN** the overdue weighting uses the date of the first page

### Requirement: Embedding guard
The system SHALL embed the query only when every group covered by the search permits embedding, and SHALL otherwise search by full text alone.

#### Scenario: Multi-group caller without audience
- **WHEN** a caller who holds several groups, not all embeddable, searches without `audience`
- **THEN** only full-text matching is used

#### Scenario: Single embeddable group
- **WHEN** the covered groups all permit embedding
- **THEN** the query is embedded and vector matching is used

### Requirement: Open one item with get_doc
The system SHALL provide a `get_doc` tool that returns one document, record or dataset row by id (`doc:<uuid>`, `rec:<uuid>` or `row:<dataset>:<uuid>` with a lower-case canonical uuid), with full body or fields, and SHALL answer a missing item and an item the caller may not see with the same text "not found".

#### Scenario: Document
- **WHEN** a caller opens a visible `doc:` id
- **THEN** the answer carries tier, repo, path, audience, visible labels, title, body, review date, stale flag, commit and blob sha, supersedes and superseded-by links, an outdated flag and a source link

#### Scenario: Record body
- **WHEN** a caller opens a `rec:` id
- **THEN** the body comes from the blob store, or is the stored excerpt when no blob store or blob exists

#### Scenario: Dataset row
- **WHEN** a caller opens a `row:` id
- **THEN** the answer carries dataset, audience, key, title, ordered field values, resolved references within the same audience and the id of the mirroring record if any

#### Scenario: Malformed id
- **WHEN** the id has another shape, a non-canonical uuid or an invalid dataset name
- **THEN** the call fails with "id must be doc:<uuid>, rec:<uuid> or row:<dataset>:<uuid>"

#### Scenario: Hidden equals missing
- **WHEN** the id names an item in a group the caller does not hold
- **THEN** the call fails with "not found"

### Requirement: List stale documents
The system SHALL provide a `list_stale` tool that lists documents visible to the caller that are flagged stale and not superseded, oldest review date first then by id, optionally narrowed by `audience`, with a limit clamped to 1 to 50 and a bound `next_cursor`.

#### Scenario: Ordering and paging
- **WHEN** a caller pages through `list_stale`
- **THEN** each stale document appears once, ordered by review date then id

#### Scenario: Superseded excluded
- **WHEN** a stale document has been superseded
- **THEN** it is not listed

#### Scenario: Cursor bound to caller and filter
- **WHEN** the cursor is used by another caller or with another audience
- **THEN** the call fails with "cursor does not belong to this query"

### Requirement: Catalogue listings
The system SHALL provide `list_labels` (name and description of every label that is not archived, ordered by name), `list_groups` (active groups sorted by name with repo, chat channel, approvers with login and e-mail, and approver directory groups) and `list_repos` (group repos then technical repos with kind, audience, and for technical repos directories and visible labels), each usable by any signed-in caller.

#### Scenario: Labels
- **WHEN** a caller runs `list_labels`
- **THEN** labels are returned ordered by name and archived labels are omitted

#### Scenario: Groups
- **WHEN** a caller runs `list_groups`
- **THEN** active groups are returned sorted by name, archived groups omitted

#### Scenario: Repos with index state
- **WHEN** the index state is readable
- **THEN** each repo carries its document count, last indexed commit and time

#### Scenario: Repos without index state
- **WHEN** the index state cannot be read
- **THEN** those three fields are null and the call still succeeds
