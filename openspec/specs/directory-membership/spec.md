# directory-membership Specification

## Purpose
Group membership can be taken from an external directory (Google Workspace or Keycloak) on top of the static configuration. A separate sync process stores a snapshot in the database; the serving process builds a membership view from it, falls back to static membership when the snapshot is missing or stale, and guards against sudden large changes.

## Requirements

### Requirement: Provider selection
The system SHALL support the directory providers google and keycloak, and treat a provider of none as having nothing to sync, with `kh directory sync` printing "directory: provider none; nothing to sync" and exiting 0.

#### Scenario: Provider none
- **WHEN** `kh directory sync` runs with provider none
- **THEN** it prints the nothing-to-sync message and exits 0

#### Scenario: Missing provider settings
- **WHEN** the selected provider lacks its required settings (credentials file and subject for Google; URL, realm, client id and secret file for Keycloak)
- **THEN** it refuses to start with a provider error

### Requirement: Google group fetch
The system SHALL read group members from the Google directory API with derived membership included, paged, treat a non-active member as disabled and a user absent from the customer user list as disabled, and fail the whole fetch when a group contains the whole domain or a response is malformed.

#### Scenario: Whole-domain group
- **WHEN** a configured group has a member of type customer
- **THEN** the fetch fails with "group <ref> contains the whole domain"

#### Scenario: Nested group entries
- **WHEN** a group lists another group as a member
- **THEN** that entry is skipped and its derived members are used

### Requirement: Keycloak group fetch
The system SHALL read Keycloak group members in pages of 100 by name or by path, optionally including subgroups up to a fixed nesting depth, refuse an invalid group reference before any request, and refuse an http server URL outside dev or test unless the host has no dots.

#### Scenario: Missing group
- **WHEN** a configured group is not found
- **THEN** the fetch fails with a provider error naming the endpoint

#### Scenario: Too deep
- **WHEN** subgroup nesting exceeds the limit
- **THEN** the fetch fails with "keycloak children: nesting too deep"

### Requirement: Provider errors carry no secrets
The system SHALL report provider failures only with the endpoint name and status code, never a response body or credential.

#### Scenario: Upstream error status
- **WHEN** a directory endpoint answers an error status
- **THEN** the error text is of the form "<provider> <endpoint>: status <code>"

### Requirement: User classification
The system SHALL skip a directory user with a recorded reason when the user is disabled, has an unverified e-mail, has no valid e-mail, has a domain outside the configured directory domains, has an e-mail local part that is not a valid login, or has a bot or reserved login.

#### Scenario: Disabled user
- **WHEN** a fetched user is disabled
- **THEN** the user is not a member and the plan lists "disabled" as the reason

### Requirement: Merge with static configuration
The system SHALL merge directory members over the static people and groups, keep static entries, refuse a directory e-mail whose login clashes with a static login or is shared by several e-mails ("login shared by several emails"), and keep an approver only if the person is a member of the group ("approver is not a member").

#### Scenario: Shared login
- **WHEN** two directory e-mails yield the same login
- **THEN** both are skipped with the shared-login reason

#### Scenario: Approver not member
- **WHEN** a wanted approver is not in the group's final members
- **THEN** the approver is skipped with "approver is not a member"

### Requirement: Snapshot sync
The system SHALL fetch every group configured for the provider, fail if any is missing from the result, store the result as a snapshot in the database, and log the user and group counts, each skip, and newly added approvers.

#### Scenario: Successful sync
- **WHEN** `kh directory sync --once` succeeds
- **THEN** a new snapshot is stored and the exit code is 0

#### Scenario: Provider failure
- **WHEN** the provider fails
- **THEN** no snapshot is written, the previous one stays, and the command prints "directory: <provider>: <error>" and exits 1

### Requirement: Change guard
The system SHALL refuse to store a new snapshot when its user count falls by more than the shrink guard percent (default 50) against the stored one, or more than doubles when the stored count is at least 10, unless --accept-change is given.

#### Scenario: Large shrink
- **WHEN** the new snapshot has far fewer users than the stored one
- **THEN** `kh directory sync` exits with 3 and prints "directory: refusing snapshot: <old> users changed to <new>; rerun with --accept-change"

#### Scenario: Accepted
- **WHEN** the same sync is run with --accept-change
- **THEN** the snapshot is stored

### Requirement: Continuous sync
The system SHALL, with `kh directory sync --every N` (N from 60 to 3600 seconds), repeat the sync every N seconds, log refused or failed runs while keeping the previous snapshot, and exit with the restart code when the configuration file changes on disk.

#### Scenario: Interval range
- **WHEN** --every is below 60 or above 3600
- **THEN** the command rejects the argument

### Requirement: Staleness fails closed
The system SHALL use only static membership when the directory provider is set but the snapshot is missing, unusable (wrong version or provider) or older than max_stale_seconds, and use the directory-based membership again once a fresh snapshot is loaded.

#### Scenario: Stale snapshot
- **WHEN** the snapshot age exceeds the configured maximum
- **THEN** directory-only members have no groups and a warning is logged

#### Scenario: Read failure
- **WHEN** the snapshot cannot be read during a refresh
- **THEN** the previous membership is kept

### Requirement: Membership view lookup
The system SHALL give an e-mail (compared case-insensitively) the active groups in which its login is a member, and none for an empty or unknown e-mail.

#### Scenario: Unknown e-mail
- **WHEN** an e-mail is not in the membership
- **THEN** it has no groups

### Requirement: kh directory reports
The system SHALL provide `kh directory show` (provider and snapshot age, users and groups), `kh directory plan` (counts and each skip, exit 1 with a message on stderr when the snapshot is missing or stale) and `kh directory people` (login, e-mail, source static or directory, groups; --json available).

#### Scenario: Stale plan
- **WHEN** `kh directory plan` runs with a stale snapshot
- **THEN** it prints "directory: snapshot is <n>s old" to stderr and exits 1
