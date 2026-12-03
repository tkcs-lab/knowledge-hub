# document-proposals Specification

## Purpose
How callers propose changes to approved T0 documents without writing to the document repository directly: the `propose_doc` tool opens a pull request that adds or edits one Markdown document, and `propose_doc_deletion` opens one that deletes it. Approvers review and merge; the bot account only touches its own branches.

## Requirements

### Requirement: Propose a new document
The system SHALL provide a `propose_doc` tool that, for a group the caller holds, creates a branch with a prefix for bot branches, writes one Markdown file with front matter (id, title, review date, labels, optional supersedes) and opens a pull request to the main branch of that group's repository, returning the pull request URL and number, the branch and a `similar` list.

#### Scenario: Create
- **WHEN** a caller holding the group calls `propose_doc` with group, path, id, title and body for a path that does not yet exist
- **THEN** a pull request is opened titled "Propose: <title>" and the reply carries `pr_url`, `pr_number`, `branch` and `similar`

#### Scenario: Pull request body
- **WHEN** the pull request is opened
- **THEN** its body holds the optional summary followed by lines naming the requesting caller, the principal type and the bot account that wrote it

#### Scenario: Long title
- **WHEN** the title makes the pull request title longer than 120 characters
- **THEN** the pull request title is cut to 120 characters

#### Scenario: Group not held
- **WHEN** the caller does not hold the group, or the group is not active
- **THEN** the call fails with "audience is not held by this caller or not configured"

#### Scenario: Writes not configured
- **WHEN** the server has no bot account configured
- **THEN** the call fails with "writes are not configured"

### Requirement: Edit an existing document
The system SHALL edit an existing file only when `base_blob` equals the current blob sha of the path on the main branch, and SHALL refuse a create over an existing path.

#### Scenario: Edit with base_blob
- **WHEN** `base_blob` matches the file on the main branch
- **THEN** the pull request replaces the file

#### Scenario: Path exists
- **WHEN** `base_blob` is empty and the path already exists
- **THEN** the call fails with "path already exists; pass base_blob to edit it"

#### Scenario: Stale or missing base
- **WHEN** `base_blob` differs from the current file, or the path does not exist
- **THEN** the call fails with "the file changed since base_blob"

### Requirement: Argument rules for proposals
The system SHALL accept only a lower-case Markdown path (not the root README, no dot segment, no double slash), a valid document id, a single-line non-empty title, a `review_by` date in YYYY-MM-DD form, and text (title, body, summary) free of control characters, bidirectional controls, comments and tags.

#### Scenario: Bad path, id, title or date
- **WHEN** the path, id, title or `review_by` is invalid
- **THEN** the call fails with "argument path is invalid", "argument id is invalid", "argument title is invalid" or "argument review_by is invalid"

#### Scenario: Forbidden text
- **WHEN** the body, title or summary contains a control character, a comment or an HTML tag, or does not survive rendering and parsing unchanged
- **THEN** the call fails with "text contains forbidden characters"

#### Scenario: Too large
- **WHEN** the rendered file plus summary exceeds the configured proposal size limit
- **THEN** the call fails with "body is too large"

### Requirement: Default review date
The system SHALL set `review_by` to the proposal date plus the configured review period (365 days by default) when it is empty, including when an existing document is edited, and SHALL keep an explicit date even when it is in the past or far ahead.

#### Scenario: Omitted date
- **WHEN** `review_by` is empty
- **THEN** the proposed file carries the date one review period after today (UTC)

#### Scenario: Explicit date
- **WHEN** `review_by` is a valid date, past or distant
- **THEN** it is written unchanged

### Requirement: Labels on proposals
The system SHALL accept only labels that exist and are not archived.

#### Scenario: Unknown or malformed label
- **WHEN** a label is malformed, unknown or archived
- **THEN** the call fails with "unknown label"

### Requirement: Supersedes on proposals
The system SHALL accept a `supersedes` list of up to 20 distinct document ids of the same repository, not including the document's own id, write it to the file, and name it in the pull request body.

#### Scenario: Supersedes written
- **WHEN** `supersedes` names existing documents of the repository
- **THEN** the file's front matter and the pull request body list them

#### Scenario: Invalid supersedes
- **WHEN** an id is unknown, duplicated, equal to the document's own id, or there are more than 20
- **THEN** the call fails with "argument supersedes is invalid"

### Requirement: Id and open-proposal limits
The system SHALL refuse an id already used by another file of the repository, and SHALL refuse a proposal when the bot already has the configured maximum number of open pull requests (20 by default) in that repository, counting only its own.

#### Scenario: Id in use
- **WHEN** another path in the repository already has the id
- **THEN** the call fails with "id is used by another file in this repo", while the same path with the same id is treated as an edit

#### Scenario: Cap reached
- **WHEN** the bot's open pull requests reach the limit
- **THEN** the call fails with "too many open proposals in this repo", and pull requests of other authors do not count

### Requirement: Failures of the repository host are hidden
The system SHALL answer any failure of the git host while proposing or proposing a deletion with "could not open the pull request" and no detail of the host's reply.

#### Scenario: Host error
- **WHEN** the git host fails on any step, including opening the pull request
- **THEN** the call fails with "could not open the pull request"

### Requirement: Bot writes are confined
The system SHALL let the bot account write only to branches whose names start with the bot prefix and open pull requests only against the main branch.

#### Scenario: Branch outside the prefix
- **WHEN** the bot is asked to create a branch, write a file, delete a file or open a pull request from a branch that does not start with the prefix
- **THEN** the write is refused before any request is sent

#### Scenario: Other base
- **WHEN** a pull request is requested against a base other than main
- **THEN** it is refused

### Requirement: Propose deleting a document
The system SHALL provide a `propose_doc_deletion` tool that, for a `doc:` id of a T0 document in a group the caller holds, creates a branch, deletes the file there and opens a pull request titled "Delete: <title>" whose body carries the optional summary, the requester lines and a `Deletes: doc:<uuid>` marker, returning `pr_url`, `pr_number`, `branch` and `revived`.

#### Scenario: Deletion pull request
- **WHEN** a caller holding the group calls `propose_doc_deletion` with a visible T0 document id
- **THEN** a pull request is opened and nothing changes until an approver merges it

#### Scenario: Revived documents
- **WHEN** other documents were superseded by the one to delete
- **THEN** their ids are listed in `revived` and in the pull request body

#### Scenario: Id errors
- **WHEN** the id is not a `doc:` id, or names no document
- **THEN** the call fails with "argument id is invalid" or "not found"

#### Scenario: Not T0
- **WHEN** the document is a T0a document
- **THEN** the call fails with "only T0 documents can be deleted this way"

#### Scenario: Group not held
- **WHEN** the document belongs to a group the caller does not hold or an inactive group
- **THEN** the call fails with "audience is not held by this caller or not configured"; a caller without the group does not learn more

### Requirement: Deletion guards
The system SHALL refuse a deletion proposal when the document is itself superseded or when a record or document names it as replacement or successor, when its file changed since indexing, when a deletion pull request for it is already open, or when the open-proposal limit is reached.

#### Scenario: Linked
- **WHEN** the document is superseded, or a record is marked as replaced by it
- **THEN** the call fails with "another item names this document as its replacement or successor; clear that first"

#### Scenario: Stale blob
- **WHEN** the file on the main branch differs from the indexed version or is gone
- **THEN** the call fails with "the file changed since base_blob"

#### Scenario: Already pending
- **WHEN** an open pull request already carries the document's deletion marker
- **THEN** the call fails with "a deletion pull request for this document is already open"

#### Scenario: Summary and cap
- **WHEN** the summary has forbidden text or is too large, or the open-proposal limit is reached
- **THEN** the call fails with "text contains forbidden characters", "body is too large" or "too many open proposals in this repo"

### Requirement: Dashboard link for proposals
The system SHALL, when KH_DASHBOARD_URL is set, return as `pr_url` in the answers of `propose_doc` and `propose_doc_deletion` the dashboard address followed by `/#/request/<repo>/<number>`, and SHALL NOT return the git host's address.

#### Scenario: Dashboard URL set
- **WHEN** KH_DASHBOARD_URL is https://kh.example.test and a proposal opens request 7 in repository kb-all
- **THEN** `pr_url` is https://kh.example.test/#/request/kb-all/7, `pr_number` is 7 and the answer holds no git host address

#### Scenario: Dashboard URL not set
- **WHEN** KH_DASHBOARD_URL is not set
- **THEN** `pr_url` is the address the git host returned, as before

### Requirement: Dashboard links in kh move
The system SHALL, when KH_DASHBOARD_URL is set, give the dashboard address of each request in `add_pr_url` and `remove_pr_url` of `kh move` and in the text of the remove request.

#### Scenario: Move links
- **WHEN** KH_DASHBOARD_URL is set and a document is moved between groups
- **THEN** `add_pr_url` and `remove_pr_url` are dashboard addresses and the remove request text names the add request by number
