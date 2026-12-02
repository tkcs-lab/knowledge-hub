# document-indexing Specification

## Purpose
Document indexing turns the Markdown files of the configured Forgejo repositories into searchable documents and chunks in the hub. It covers the push webhook that triggers a sync, the frontmatter rules every canonical document must satisfy, supersede resolution, the technical-document tier (T0a) read from technical repositories, and the operator commands kh lint, kh rebuild and kh check.

## Requirements

### Requirement: Webhook accepts only signed pushes
The system SHALL accept POST /webhooks/forgejo only when the request body is within the configured size limit and carries a valid HMAC signature in the signature header, answering 413 for an oversized body, 401 for a missing or invalid signature (or an unconfigured secret) and 400 for a body that is not a JSON object.

#### Scenario: Bad signature
- **WHEN** a request is sent with a signature that does not match the body
- **THEN** the response status is 401 and no index job is queued

#### Scenario: Oversized body
- **WHEN** the declared or streamed body is larger than the configured maximum
- **THEN** the response status is 413

#### Scenario: Body is not an object
- **WHEN** a correctly signed body is invalid JSON or a JSON value that is not an object
- **THEN** the response status is 400

### Requirement: Webhook queues an index job for pushes to the main branch
The system SHALL answer 202 and insert one git_push index job for the repository when a signed push event targets refs/heads/main of a repository of the configured organisation that belongs to an active group, and SHALL answer 202 without queuing for any other event, branch, archived group or repository outside every group.

#### Scenario: Push to main of an active group repo
- **WHEN** a signed push event for refs/heads/main arrives for a repository mapped to an active group
- **THEN** the response status is 202 and one git_push job is queued for that repository

#### Scenario: Other branch or event
- **WHEN** a signed event is not a push, or the ref is not refs/heads/main
- **THEN** the response status is 202 and no job is queued

#### Scenario: Archived group
- **WHEN** a signed push arrives for a repository whose group is archived
- **THEN** the response status is 202 and no job is queued

### Requirement: Technical repository pushes use the default branch
The system SHALL, for a push to a repository listed as a technical repository of the technical organisation, queue an index job only when the pushed ref is the repository's reported default branch, and SHALL otherwise answer 202 without queuing.

#### Scenario: Push to the default branch of a tech repo
- **WHEN** a signed push for the default branch of a configured technical repository arrives
- **THEN** the response status is 202 and a job is queued

#### Scenario: Push to another branch of a tech repo
- **WHEN** the pushed ref is not the default branch
- **THEN** no job is queued

### Requirement: Frontmatter rules for canonical documents
The system SHALL accept a Markdown file as a document only when it starts with a closed frontmatter block that is a mapping with a valid id, title and review_by.

#### Scenario: Valid fields
- **WHEN** id has lowercase letters, digits, dot, underscore or hyphen (up to 100 characters, starting with a letter or digit), title is non-blank and review_by is a YYYY-MM-DD date
- **THEN** the file is accepted

#### Scenario: Rejection reasons
- **WHEN** the file fails a rule
- **THEN** it is rejected with one of "missing frontmatter", "invalid frontmatter", "missing id", "missing title", "missing review_by", "invalid id", "invalid title" or "invalid review_by"

#### Scenario: File without frontmatter
- **WHEN** a file has no leading frontmatter block
- **THEN** it is rejected with "missing frontmatter"

#### Scenario: Bad review date
- **WHEN** review_by is not a real calendar date in YYYY-MM-DD form
- **THEN** it is rejected with "invalid review_by"

### Requirement: Labels and supersedes lists are validated
The system SHALL treat labels and supersedes as optional, SHALL reject labels that are not a list of valid label names with "invalid labels", and SHALL reject supersedes (a single id or a list) with "invalid supersedes" when it holds more than 20 entries, a malformed id, a duplicate, or the document's own id.

#### Scenario: Duplicate supersedes entry
- **WHEN** a document lists the same superseded id twice
- **THEN** it is rejected with "invalid supersedes"

#### Scenario: Single supersedes string
- **WHEN** supersedes is one valid id written as a string
- **THEN** the document is accepted and supersedes that id

### Requirement: Sync selects, rejects and deletes documents
The system SHALL index, per active group repository, every Markdown file on main except README.md, files under a path segment starting with a dot, and files over 1 MiB; SHALL reject with an alert "file rejected: <reason>" any file with invalid frontmatter, a label unknown to the hub ("unknown label <name>") or an id shared with another file ("duplicate id <id>"); and SHALL delete stored documents whose file vanished, was rejected or now carries another id.

#### Scenario: Unknown label
- **WHEN** a file names a label that is not defined in the hub
- **THEN** the file is not indexed and an alert "file rejected: unknown label <name>" is recorded for its path

#### Scenario: Duplicate id
- **WHEN** two files in one repository declare the same id
- **THEN** both are rejected with "duplicate id" alerts

#### Scenario: File removed from the repository
- **WHEN** a previously indexed file is no longer on main
- **THEN** its document is deleted after the next sync

### Requirement: Supersede resolver links successors
The system SHALL set superseded_by on each document named in another document's supersedes list, choosing the successor with the lowest id when several name it and recording an alert "superseded by N documents; using <id>", SHALL record "supersedes unknown id <id>" for a target that does not exist, and SHALL leave documents on a supersedes cycle unlinked with an alert "supersedes cycle: <ids>".

#### Scenario: Two successors
- **WHEN** two documents both supersede the same target
- **THEN** the target points to the successor with the lowest id and an alert names the count

#### Scenario: Cycle
- **WHEN** documents A and B each supersede the other
- **THEN** neither gets a superseded_by link and a cycle alert is recorded

### Requirement: Technical repositories become T0a documents
The system SHALL index CLAUDE.md and Markdown files under the configured directories of each technical repository's default branch as T0a documents without requiring frontmatter.

#### Scenario: Title, labels and review date
- **WHEN** a technical repository file is indexed
- **THEN** the title is the first top-level heading outside code fences, or "<repo>: CLAUDE.md" for CLAUDE.md, or the file name
- **THEN** the repository's configured labels apply and the review date is about a hundred years ahead

#### Scenario: Directories and non-UTF-8 files
- **WHEN** no directories are configured
- **THEN** the docs directory is used
- **WHEN** a file is not UTF-8
- **THEN** it is skipped with the alert "file skipped: not UTF-8"

#### Scenario: Doc without frontmatter
- **WHEN** a Markdown file under a configured directory has no frontmatter
- **THEN** it is indexed as a T0a document titled by its first heading

#### Scenario: Unknown configured label
- **WHEN** a technical repository is configured with a label that is not defined in the hub
- **THEN** the label is not applied and an alert tells the operator to run kh setup apply

### Requirement: kh lint checks frontmatter offline
The system SHALL provide kh lint FILE... which applies the frontmatter rules to each file without settings or configuration, prints one "<file>: <reason>" line per problem, reports an unreadable file as "<file>: cannot read file (<error type>)", checks every file given, and exits 1 when any file has a problem and 0 otherwise.

#### Scenario: Mixed files
- **WHEN** kh lint is run on one valid and one invalid file
- **THEN** the invalid file's reason is printed and the exit code is 1

#### Scenario: Missing file
- **WHEN** a named file does not exist
- **THEN** a "cannot read file" line is printed and the exit code is 1

### Requirement: kh rebuild resyncs repositories
The system SHALL provide kh rebuild, which forgets the indexed head of every configured active group and technical repository (or only the one given with --repo), syncs again and prints "rebuilt <repo> at <sha>", SHALL fail with "repo <name> is archived" or "repo <name> is in no group" for an unusable repository, and with --queue (which needs --repo) SHALL instead queue a rebuild job and print "queued rebuild of <repo>" or "rebuild of <repo> is already queued".

#### Scenario: Unknown repo
- **WHEN** kh rebuild --repo names a repository in no group
- **THEN** the error "repo <name> is in no group" is printed and the exit code is 2

#### Scenario: Queue without repo
- **WHEN** kh rebuild --queue is run without --repo
- **THEN** "kh rebuild --queue needs --repo" is printed and the exit code is 2

### Requirement: kh check reports drift
The system SHALL provide kh check, which prints one line per drift between Forgejo, the index and the configuration (a repository head that differs from the indexed head, an unreadable technical repository, a non-blank document or a record older than five minutes with no chunks, a document whose audience or tier differs from the configuration) and exits 1 when any line was printed and 0 when everything agrees.

#### Scenario: Head not indexed
- **WHEN** the head of a configured repository differs from its indexed head
- **THEN** a line "head of <repo> is <sha>, indexed <sha or nothing>" is printed and the exit code is 1

#### Scenario: No drift
- **WHEN** everything agrees
- **THEN** nothing is printed and the exit code is 0
