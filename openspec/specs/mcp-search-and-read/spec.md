# mcp-search-and-read Specification

## Purpose
The read side of the MCP server: tools that let a signed-in caller search the knowledge base across its three tiers, open one item by id, list documents past their review date, and discover the labels, groups and repos that exist. All reads run under the caller's group-based row-level security and report failures with fixed texts.

## Requirements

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

### Requirement: Hybrid search across authority categories
The system SHALL provide a `search` tool that fuses vector and full-text matching over published documents and records, ranks each hit by its fused score times the weight of its authority category, and by default searches every category.

#### Scenario: Default search ranks by authority weight
- **WHEN** an authoritative document, a reference document and an unverified record match equally
- **THEN** they are returned in that order

### Requirement: Minimum authority filter
The system SHALL accept `min_authority` (a category name, default the lowest-ranked) and `authority` (a list of category names, default all) to restrict the searched items, and SHALL, when nothing at or above min_authority matches but lower-ranked items of held groups do, fail with "only items below <min_authority> match; repeat with a lower min_authority to see them".

#### Scenario: Only lower-authority items match
- **WHEN** a search with min_authority authoritative matches only reference items of held groups
- **THEN** it fails with "only items below authoritative match; repeat with a lower min_authority to see them"

### Requirement: Hit fields carry authority
The system SHALL give each hit its id, authority, title, audience, visible labels, source and source_url, revision number (documents), occurred_at and dataset row id (records), score, similarity, stale and outdated flags, and replaced_by.

#### Scenario: Hit carries authority
- **WHEN** a search returns a document
- **THEN** the hit carries its authority and revision number and no tier, repo, path or blob sha

### Requirement: Ranking weights and staleness for every authority
The system SHALL demote stale items, superseded documents and outdated records (when included) by KH_STALE_WEIGHT and documents past their review date by the overdue half-life rule, whatever their authority.

#### Scenario: Overdue document demoted
- **WHEN** a reference document is past its review date and KH_REVIEW_OVERDUE_HALF_LIFE_DAYS is above zero
- **THEN** its score is multiplied by the overdue weight

### Requirement: Open one item with get_doc by revision
The system SHALL answer get_doc for a published document with id, authority, state, audience, visible labels, title, body of the published revision, revision number and id, review date, stale flag, source, source_ref, source_url, provenance (policy, submitter, approver, publication time) and supersede links; a draft, withdrawn, missing or hidden id answers not found.

#### Scenario: get_doc of a document returns authority and revision
- **WHEN** a caller opens a published document of a held group
- **THEN** the answer carries its authority, its revision number and the body of that revision

#### Scenario: get_doc carries the application link
- **WHEN** KH_PUBLIC_URL is https://kh.example.com, the browser application is enabled and a caller opens doc:<uuid>
- **THEN** the answer's url is https://kh.example.com/doc/<uuid>

#### Scenario: Application url in the answer
- **WHEN** KH_PUBLIC_URL is set, the browser application is enabled and get_doc opens a published document
- **THEN** the answer carries the url of the document in the application, and a record or dataset row is answered as before

### Requirement: Catalogue listings without repositories
The system SHALL provide list_labels, list_groups (active groups with approvers and the directory groups they come from, without repositories) and list_authority (the categories with rank and weight) to any signed-in caller, and SHALL no longer provide list_repos.

#### Scenario: list_groups without repositories
- **WHEN** a caller runs list_groups
- **THEN** no group carries a repo or slack_channel field

### Requirement: Citations of processed documents
The system SHALL add to every search hit and to get_doc of a document whose content is processed the original's content type, the rendition id, the extraction quality, and for a hit the first and last page and the heading path of the hit's chunk; get_doc SHALL return the extracted Markdown of the active rendition as body and SHALL never return the original's bytes; a caller that cannot read the document SHALL learn none of these fields.

#### Scenario: Hit of a processed document carries its page
- **WHEN** a search matches text on page 7 of a published PDF the caller may read
- **THEN** the hit carries page_from 7, the heading path and the rendition's quality

#### Scenario: get_doc of a processed document returns extracted text
- **WHEN** a caller opens a published document whose original is a PDF
- **THEN** the body is the active rendition's extracted Markdown and the answer names the content type application/pdf
