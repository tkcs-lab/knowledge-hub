# user-dashboard Specification

## Purpose
Defines the pages the panel serves to every signed-in person, administrator or not: their own change proposals with Accept, Decline and Withdraw, a browser and Markdown viewer for the documents they may read, the labels and groups of the hub, the health of the service, and per group and tier the sources of the data. The git host stays out of sight: no page, link or answer of the dashboard names it.

## Requirements

### Requirement: Dashboard pages for every signed-in person
The system SHALL serve the dashboard pages and the routes under /api/user/ to every signed-in person who holds at least one active group, whether or not they are listed in admins, and SHALL show the administration tabs only to administrators.

#### Scenario: Person without a group
- **WHEN** a signed-in person who is in no group opens the dashboard
- **THEN** they see their email and the text that they hold no group and should ask an administrator, and every route under /api/user/ answers with empty lists

#### Scenario: Administration tabs
- **WHEN** a signed-in person who is not in admins opens the dashboard
- **THEN** the administration tabs are not shown and the administration routes answer 403 "forbidden"

### Requirement: Reads run as the person
The system SHALL read documents, records, datasets and syncs for a dashboard page inside a database transaction that carries the person's verified email and the groups they hold, so that row-level security decides what they see, and SHALL take the groups from the same effective membership (kh.yaml and the directory snapshot) that the hub uses for the same email.

#### Scenario: Other group
- **WHEN** a person who holds only group a requests the document browser
- **THEN** no document, record, dataset or sync of group b appears, and a document id of group b answers 404 "not found" exactly as an unknown id does

#### Scenario: Joiner
- **WHEN** the directory snapshot adds a person to a group
- **THEN** their next dashboard request after the membership cache refreshes shows that group's documents

### Requirement: Document browser
The system SHALL list, for a person, the current documents of the groups they hold, filterable by one label, by tier (T0, T0a or both, default T0) and by a title substring, in pages of at most 100 with a total, hide superseded documents from the list, and SHALL return one document with its title, group, tier, repo, path, labels, review date, stale flag, commit, text and source link, which the page renders as Markdown.

#### Scenario: Per label and all
- **WHEN** a person asks for the label ember and then for no label
- **THEN** the first list holds only documents with that label and the second holds every readable document of the chosen tiers

#### Scenario: Technical documents toggle
- **WHEN** the tier is T0
- **THEN** no T0a document is listed, and a T0a document opened by id is marked as indexed without review

#### Scenario: Markdown is inert
- **WHEN** a document text contains HTML, a script or a link with another scheme than http or https
- **THEN** the page shows it as text or as a plain link and runs nothing

#### Scenario: Unknown label
- **WHEN** the label filter names a label that is not defined
- **THEN** the response is 400 "bad_args"

### Requirement: Labels and groups
The system SHALL list to every signed-in person who holds a group the labels that are not archived with their description and the number of documents the person can read under each, and every active group with its repository name, its approvers (login and email) and whether the person holds it.

#### Scenario: Archived label
- **WHEN** a label is archived in kh.yaml
- **THEN** it is not listed

#### Scenario: Approvers
- **WHEN** a person who holds only group a lists the groups
- **THEN** every active group is listed with its approvers, with held true for a and false for the others

### Requirement: Status
The system SHALL show every signed-in person who holds a group the identifier and the status (ok, warn, fail or n/a) of the checks database, hub, indexed, embeddings and directory, from one check run that is reused for 30 seconds, and SHALL NOT show any check detail text.

#### Scenario: Cached run
- **WHEN** two people ask within 30 seconds
- **THEN** the checks ran once

#### Scenario: No detail
- **WHEN** a check fails with an error text
- **THEN** the response holds the check's status and no error text

### Requirement: Document sources per group
The system SHALL show, for each group the person holds, the T0 source (the group repository with its document count and last indexed time) and the T0a sources (technical repos whose audience is the group, with directories, labels, document count and last indexed time).

#### Scenario: Group repo and technical repo
- **WHEN** a person in group all lists the sources and a technical repo has audience all
- **THEN** group all shows its repository as T0 and the technical repo as T0a with its directories

### Requirement: Raw data sources per group
The system SHALL show, for each group the person holds, the T3 sources: the datasets of the group with their last sync, and the raw records grouped by source name and writing key, with the key name, its workflow link when set, its status, the live and outdated record counts and the first and last time a record was stored.

#### Scenario: Records by key
- **WHEN** a hub key named drive-feed stores records with source gdrive in group a
- **THEN** a person in group a sees one T3 source gdrive written by drive-feed with the count and the last time, and a person who does not hold group a sees nothing of it

#### Scenario: Revoked key
- **WHEN** the key that wrote a source is revoked
- **THEN** the source is listed with the key status revoked

#### Scenario: Moved record
- **WHEN** a record written by a key of group a was moved into group b
- **THEN** a person in group b sees the source with the key shown as moved in, without the key's name or workflow link

#### Scenario: Removed records
- **WHEN** records were hidden by delete_records
- **THEN** they are not counted

#### Scenario: Dataset mirror records
- **WHEN** records exist only as mirrors of dataset rows
- **THEN** they are not counted as a source of raw records and the dataset itself is listed

### Requirement: Requests of the person
The system SHALL list to a person the open change proposals that the bot opened in the repositories of the groups they hold, in two lists: those requested by them, and, for a group they approve, those waiting in that group's repository.

#### Scenario: Requested by me
- **WHEN** a person proposed a document through Claude
- **THEN** the proposal is in their requested list with their email as requester

#### Scenario: Waiting for approval
- **WHEN** an approver of group a opens the dashboard
- **THEN** the open proposals of group a's repository are in their waiting list

#### Scenario: Proposals of other authors
- **WHEN** a pull request in the repository was not opened by the bot
- **THEN** it is not listed

#### Scenario: Other group
- **WHEN** a person is not a member of group b
- **THEN** no proposal of group b's repository is listed or can be opened by number

### Requirement: Requester is read from the trailer only
The system SHALL take the requester of a proposal from the last block of the pull request body that starts with a Requested-by line and has the bot as the Written-by line (a Deletes line may end the block), ignoring a Supersedes or Revives block after it, and SHALL list a proposal as requested by the person only when that block names their email and they currently hold the proposal's group.

#### Scenario: Forged line in the summary
- **WHEN** the summary of a proposal contains the line Requested-by: u:victim@example.test above the real trailer
- **THEN** the requester is the one in the real trailer

### Requirement: Request fields
The system SHALL give for each request its group, title, kind (change or deletion), summary, requester, times and head commit, and whether the person may merge and close it, and SHALL NOT include any address or user name of the git host.

#### Scenario: Fields without host data
- **WHEN** a request is listed
- **THEN** the answer holds those fields and no address, avatar or host user name

### Requirement: Request detail
The system SHALL show one request with the changed text as a diff and the new document, and SHALL answer 404 "not found" for a request the person may not list.

#### Scenario: Detail
- **WHEN** a person opens a request they may list
- **THEN** the page shows the title, summary, requester, the diff and the head commit

### Requirement: Review before merge
The system SHALL offer Accept only for a request whose changed files, read for exactly the head commit that is returned with them, are one Markdown file that is added, changed or deleted, with a diff of at most 200 KiB, and SHALL answer every other request with the text that it changes more than one Markdown document or is too large to review here and an administrator should be asked.

#### Scenario: Extra file
- **WHEN** a proposal branch also changes a file that is not Markdown
- **THEN** the request is shown without an Accept button and with that text

#### Scenario: Head moves while reading
- **WHEN** the head commit changes between reading the request and reading its diff
- **THEN** the answer is 409 with error "changed"

### Requirement: Accept
The system SHALL let an approver of the group accept (merge) an open request through one button that sends the head commit they saw, SHALL perform the merge as that person's own account in the git host so that the host's approver rule and branch protection decide, SHALL refuse with 409 "changed" when the head moved, and SHALL answer a refusal of the host with a fixed text that names neither the host nor its reply.

#### Scenario: Approver merges
- **WHEN** an approver sends merge with the head commit shown
- **THEN** the request is merged, the host records the approver as the merger and the document is indexed after the push webhook

#### Scenario: Head moved
- **WHEN** the proposal received a new commit after the page was loaded
- **THEN** the response is 409 with error "changed" and nothing is merged

#### Scenario: Not an approver
- **WHEN** a person who is not an approver of the group sends merge
- **THEN** the response is 403 "forbidden" and the git host is not called to merge

#### Scenario: Host refuses
- **WHEN** the host refuses the merge for a missing approver team entry or a conflict
- **THEN** the response carries the fixed text for that case and no host detail

#### Scenario: No account
- **WHEN** the person has no account in the git host for their login
- **THEN** the response is 409 "no_account" and nothing is merged

### Requirement: Decline and withdraw
The system SHALL let the requester close their own open request (Withdraw) and an approver of the group decline (close) any open request of the group (Close), each with an optional comment of at most 1000 characters, performed as that person's own account in the git host.

#### Scenario: Withdraw
- **WHEN** the requester closes their request with a comment
- **THEN** the comment is added and the request is closed

#### Scenario: Not allowed
- **WHEN** a person who is neither the requester nor an approver of the group closes a request
- **THEN** the response is 403 "forbidden"

### Requirement: Impersonation is bounded
The system SHALL name the git host account for a merge or close only from the effective membership (kh.yaml and the directory) as the one login whose email equals the signed-in email, never from the request, and SHALL refuse when there is no such login or more than one.

#### Scenario: Two logins
- **WHEN** two logins of the effective membership have the signed-in email
- **THEN** the merge or close is refused with 403 "forbidden"

### Requirement: Impersonated account is checked
The system SHALL refuse a merge or close when the git host account has another email, is inactive, is the bot or the indexer, or is a site administrator, or when the host does not answer as that login for the impersonated request, and SHALL send a fixed merge body.

#### Scenario: Reserved login
- **WHEN** the login derived for a person is the bot or the indexer login
- **THEN** the merge or close is refused with 403 "forbidden"

#### Scenario: Site administrator
- **WHEN** the git host reports the account as a site administrator
- **THEN** the merge or close is refused with 403 "forbidden"

#### Scenario: Header not honoured
- **WHEN** the host answers the impersonated request as another account
- **THEN** nothing is merged or closed and the response is 403 "forbidden"

#### Scenario: Other email
- **WHEN** the host account of the login has an email that differs from the signed-in email
- **THEN** the merge or close is refused with 403 "forbidden"

### Requirement: Writes are audited
The system SHALL write one log line to standard output for each merge, close or comment attempt with the time, email, login, session issue time, repository, number, head commit, action and outcome.

#### Scenario: Audit line
- **WHEN** a merge is attempted
- **THEN** one JSON line with the fields above is printed

### Requirement: Recent sign-in for writes
The system SHALL require for Accept, Decline and Withdraw that the session was issued at most 60 minutes ago and otherwise answer 401 with error "reauth", so that the browser goes through the sign-in again.

#### Scenario: Old session
- **WHEN** a person whose session is 2 hours old sends merge
- **THEN** the response is 401 "reauth" and nothing is merged

### Requirement: Write limits
The system SHALL answer 413 with error "too_large" to a request under /api/user/ with a body above 16 KiB and 429 with error "rate_limited" to a person who sends more than 10 write requests per minute.

#### Scenario: Large body
- **WHEN** a close request has a body of 20 KiB
- **THEN** the response is 413 "too_large"

### Requirement: Deep links survive sign-in
The system SHALL serve the dashboard page at / without a session, so that the page keeps the address fragment of a request link through the sign-in.

#### Scenario: Request link while signed out
- **WHEN** a signed-out person opens /#/request/kb-all/7
- **THEN** the page is served, its first call answers 401, it goes to the sign-in and shows request 7 after the sign-in
