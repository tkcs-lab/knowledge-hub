# configuration Specification

## Purpose
Defines how the knowledge hub is configured: the KH_* environment settings read at start, the kh.yaml file that describes people, groups, labels and technical repos, the validation and exit codes that guard both, the watcher that restarts the server when the file changes, and the health and metrics endpoints an operator uses to observe a running hub.

## Requirements

### Requirement: Environment settings defaults and bounds
The system SHALL read its settings from environment variables with the prefix KH_, ignore unknown KH_ variables, apply the documented defaults, and refuse values outside the documented bounds.

#### Scenario: Defaults apply
- **WHEN** no KH_ variable is set
- **THEN** the environment is prod, the database host is postgres, the config watch interval is 10 seconds and the technical-repo poll is 60 minutes

#### Scenario: Out-of-range value
- **WHEN** KH_QUERY_TIMEOUT_MS is set to 5001
- **THEN** loading the settings fails with a validation error

#### Scenario: Unknown variable
- **WHEN** a removed or unknown KH_ variable is present
- **THEN** the settings load normally and the variable is ignored

### Requirement: Production safety rules
The system SHALL refuse to start when KH_ENV is prod and KH_DEV_IDENTITY is set, and when the fake embedding provider is selected while KH_ENV is not dev or test.

#### Scenario: Dev identity in prod
- **WHEN** KH_ENV is prod and KH_DEV_IDENTITY holds a JSON identity
- **THEN** settings fail with "KH_DEV_IDENTITY is set while KH_ENV=prod; refusing to start"

#### Scenario: Fake embedder in prod
- **WHEN** KH_EMBED_PROVIDER is fake and KH_ENV is prod
- **THEN** settings fail with "KH_EMBED_PROVIDER=fake is only allowed when KH_ENV is dev or test"

#### Scenario: Malformed dev identity
- **WHEN** KH_DEV_IDENTITY is not valid JSON
- **THEN** settings fail with a message that starts "KH_DEV_IDENTITY is not valid JSON"

### Requirement: OAuth settings are all-or-nothing
The system SHALL treat OAuth sign-in as enabled only when KH_PUBLIC_URL, KH_OIDC_ISSUER, KH_OIDC_CLIENT_ID and KH_OIDC_CLIENT_SECRET_FILE are all set, and SHALL refuse a partial set, a missing allowed-domain list, a Google issuer without hosted domains, and a dev identity while OAuth is on.

#### Scenario: Partial OIDC settings
- **WHEN** KH_OIDC_ISSUER is set but KH_PUBLIC_URL is not
- **THEN** settings fail with "KH_OIDC_* and KH_PUBLIC_URL must be set together"

#### Scenario: Missing allowed domains
- **WHEN** all four OAuth settings are set and KH_OIDC_ALLOWED_DOMAINS is empty
- **THEN** settings fail with "KH_OIDC_ALLOWED_DOMAINS is required when OAuth is on"

#### Scenario: Google issuer
- **WHEN** the issuer host is the Google accounts host and KH_OIDC_HOSTED_DOMAINS is empty
- **THEN** settings fail with "KH_OIDC_HOSTED_DOMAINS is required for a Google issuer"

### Requirement: Public URL shape
The system SHALL accept KH_PUBLIC_URL only as an https URL without path, query, fragment, user information or trailing slash, and SHALL allow http only for localhost, 127.0.0.1 or ::1 when KH_ENV is dev or test.

#### Scenario: URL with a path
- **WHEN** KH_PUBLIC_URL is an https URL that ends in a path
- **THEN** settings fail with "KH_PUBLIC_URL must be an https URL without a path"

#### Scenario: Loopback http in dev
- **WHEN** KH_ENV is dev and KH_PUBLIC_URL is an http URL on localhost
- **THEN** the value is accepted

#### Scenario: Loopback http in prod
- **WHEN** KH_ENV is prod and KH_PUBLIC_URL is an http URL on localhost
- **THEN** settings fail

### Requirement: Tier weight validation
The system SHALL accept KH_TIER_WEIGHTS only when it names T0 and T3, optionally T0a, with no other tier, and when the weights are in descending order T0, T0a, T3.

#### Scenario: T0a omitted
- **WHEN** KH_TIER_WEIGHTS lists only T0 and T3
- **THEN** the settings load

#### Scenario: Unknown tier or wrong order
- **WHEN** KH_TIER_WEIGHTS names an unknown tier or puts T0a above T0
- **THEN** settings fail validation

### Requirement: Database connection strings
The system SHALL build the database connection for each of the migrator, app and indexer roles from the host, port and name settings, using the role's own login and reading its password from the configured password file.

#### Scenario: Unix socket host
- **WHEN** KH_DB_HOST is a directory path
- **THEN** the connection string carries that path as the host

#### Scenario: No password file
- **WHEN** a role has no password file configured
- **THEN** the connection string contains no password

### Requirement: Blob store and Forgejo credential completeness
The system SHALL fail at startup when KH_S3_ENDPOINT is set without the bucket and both key files, and when KH_FORGEJO_URL is set without KH_FORGEJO_INDEXER_TOKEN_FILE.

#### Scenario: Partial S3 settings
- **WHEN** KH_S3_ENDPOINT is set and KH_S3_BUCKET is not
- **THEN** startup fails with "KH_S3_BUCKET, KH_S3_ACCESS_KEY_FILE and KH_S3_SECRET_KEY_FILE are required when KH_S3_ENDPOINT is set"

#### Scenario: Forgejo without indexer token
- **WHEN** KH_FORGEJO_URL is set and KH_FORGEJO_INDEXER_TOKEN_FILE is not
- **THEN** startup fails with "KH_FORGEJO_INDEXER_TOKEN_FILE is required when KH_FORGEJO_URL is set"

### Requirement: kh.yaml schema and validation
The system SHALL load kh.yaml from the path in KH_CONFIG_FILE, use built-in defaults when no file is named, refuse unknown keys, and start every config error message with "config:".

#### Scenario: No file
- **WHEN** KH_CONFIG_FILE is not set
- **THEN** the hub runs with no people, no groups and no labels

#### Scenario: Unknown key
- **WHEN** kh.yaml contains a key that is not part of the schema
- **THEN** loading fails with an error that starts with "config:"

#### Scenario: Unreadable or malformed file
- **WHEN** the file cannot be read, is not valid YAML, or its top level is not a mapping
- **THEN** loading fails with "config: cannot read ...", "config: invalid YAML in ..." or "config: top level must be a mapping"

### Requirement: Group, people and label rules in kh.yaml
The system SHALL enforce in kh.yaml that logins and emails are unique, group members are listed people, approvers are members (unless directory members apply) and at least one approver exists, group names are valid and not owners, a group repo defaults to kb- followed by the group name, and archived labels exist in labels.

#### Scenario: Member not in people
- **WHEN** a group lists a member login that is absent from people
- **THEN** loading fails with "config: group <g> member <login> is not in people"

#### Scenario: No approver
- **WHEN** a group has no approvers and no directory approvers
- **THEN** loading fails with "config: group <g> needs at least one approver"

#### Scenario: Duplicate email
- **WHEN** two people share the same email ignoring case
- **THEN** loading fails with "config: email <e> belongs to two people"

#### Scenario: Default repo name
- **WHEN** a group has no repo key
- **THEN** its repo is kb- followed by the group name

### Requirement: Technical repos and directory settings in kh.yaml
The system SHALL require tech_org whenever tech_repos is non-empty, require each tech repo audience to be an active group and each label to exist, validate directory entries, and require directory domains when a directory provider is set.

#### Scenario: Tech repos without tech org
- **WHEN** tech_repos has an entry and tech_org is unset
- **THEN** loading fails with "config: tech_repos needs tech_org"

#### Scenario: Archived audience
- **WHEN** a tech repo audience names an archived group
- **THEN** loading fails with "config: tech repo <r> audience <g> is archived"

#### Scenario: Provider without domains
- **WHEN** directory.provider is not none and directory.domains is empty
- **THEN** loading fails with "config: directory.domains is required when directory.provider is set"

### Requirement: Admins list
The system SHALL accept an optional admins list of unique, lower-cased, valid emails with at most 50 entries.

#### Scenario: Case folded
- **WHEN** admins contains an email with upper-case letters
- **THEN** the loaded config holds it in lower case

#### Scenario: Too many entries
- **WHEN** admins has 51 entries
- **THEN** loading fails with "config: admins has more than 50 entries"

### Requirement: Exit code on settings or config error
The system SHALL print the error to standard error and exit with code 2 when settings or kh.yaml are invalid for any kh command that needs them.

#### Scenario: Bad settings on serve
- **WHEN** kh serve runs with an invalid KH_ setting
- **THEN** the process exits with code 2 and prints the error

### Requirement: Config watch and restart
The system SHALL, when KH_CONFIG_FILE is set and KH_CONFIG_WATCH_SECONDS is above 0, poll kh.yaml and make kh serve finish and exit with code 75 after a valid, different config is seen on two consecutive polls, ignoring changes to admins, comments, formatting and key order, and never reacting to an invalid or unreadable file.

#### Scenario: Valid change confirmed
- **WHEN** a valid edit of groups is on disk at two consecutive polls
- **THEN** kh serve exits with code 75

#### Scenario: Single poll or reverted change
- **WHEN** a change is seen once and then reverted
- **THEN** no restart is requested

#### Scenario: Admins-only edit
- **WHEN** only admins or comments change
- **THEN** no restart is requested

#### Scenario: Invalid file
- **WHEN** the file on disk is invalid
- **THEN** the loaded config is kept and the same error is logged once

#### Scenario: Watch off
- **WHEN** KH_CONFIG_WATCH_SECONDS is 0
- **THEN** no watcher starts and kh serve exits with code 0 on a normal stop

### Requirement: Health endpoint
The system SHALL answer GET /healthz with the body ok and an X-KH-Config-Digest header holding a SHA-256 digest of the loaded config that ignores admins and key order.

#### Scenario: Health check
- **WHEN** a client requests /healthz
- **THEN** the response is 200 with body ok and the digest header

### Requirement: Metrics endpoint
The system SHALL serve GET /metrics only when KH_METRICS_TOKEN_FILE is set, require a matching bearer token read from that file on every request, answer 401 with a Bearer challenge otherwise (including an empty token file or a non-bearer scheme), and expose job counts for the queued, running, done and failed states without personal data in labels.

#### Scenario: Route absent
- **WHEN** KH_METRICS_TOKEN_FILE is not set
- **THEN** GET /metrics answers 404

#### Scenario: Wrong or missing token
- **WHEN** a request has no bearer token, a wrong token, or a non-bearer authorization scheme
- **THEN** the response is 401

#### Scenario: Valid scrape
- **WHEN** the request carries the correct bearer token
- **THEN** the response is 200 text and lists every job state, with zero for empty states

### Requirement: Dashboard address setting
The system SHALL accept an optional KH_DASHBOARD_URL for the hub, which must be https://host without a path (http only when KH_ENV is dev or test), and SHALL exit with code 2 and one line on a bad value.

#### Scenario: Valid address
- **WHEN** KH_DASHBOARD_URL is https://kh.example.test
- **THEN** the hub starts and uses it for the review links of proposals

#### Scenario: Address with a path
- **WHEN** KH_DASHBOARD_URL is https://kh.example.test/app
- **THEN** startup fails with "KH_DASHBOARD_URL must be an https URL without a path" and exit code 2
