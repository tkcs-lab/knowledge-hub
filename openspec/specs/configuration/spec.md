# configuration Specification

## Purpose
Defines how the knowledge hub is configured: the KH_* environment settings read at start, the kh.yaml file that describes people, groups, labels and technical repos, the validation and exit codes that guard both, the watcher that restarts the server when the file changes, and the health and metrics endpoints an operator uses to observe a running hub.

## Requirements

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

### Requirement: Database connection strings
The system SHALL build the database connection for each of the migrator, app and indexer roles from the host, port and name settings, using the role's own login and reading its password from the configured password file.

#### Scenario: Unix socket host
- **WHEN** KH_DB_HOST is a directory path
- **THEN** the connection string carries that path as the host

#### Scenario: No password file
- **WHEN** a role has no password file configured
- **THEN** the connection string contains no password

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

### Requirement: Environment settings defaults
The system SHALL read its settings from environment variables with the prefix KH_, ignore unknown KH_ variables (removed Forgejo variables included), apply the documented defaults, and refuse values outside the documented bounds.

#### Scenario: Defaults without Forgejo
- **WHEN** no KH_ variable is set
- **THEN** the environment is prod, the database host is postgres, the config watch interval is 10 seconds, KH_DOCUMENT_PURGE_DAYS is 90 and no Forgejo setting exists

### Requirement: Blob store credential completeness
The system SHALL fail at startup when KH_S3_ENDPOINT is set without the bucket and both key files, and when KH_REVIEW_KEY_FILE is set without KH_DB_REVIEW_PASSWORD_FILE; the review page is on only when the OAuth settings, KH_REVIEW_KEY_FILE and KH_DB_REVIEW_PASSWORD_FILE are all set, and KH_DB_REVIEW_PASSWORD_FILE alone (which `kh setup` needs to create the review role) leaves it off.

#### Scenario: Review page partly configured
- **WHEN** KH_REVIEW_KEY_FILE is set and KH_DB_REVIEW_PASSWORD_FILE is not
- **THEN** startup fails with "KH_REVIEW_KEY_FILE and KH_DB_REVIEW_PASSWORD_FILE are set together"

### Requirement: Group, people and directory rules in kh.yaml
The system SHALL enforce in kh.yaml that logins and emails are unique, group members are listed people, approvers are members (unless directory-sourced), every group has an approver, the directory provider has domains, and that the removed keys org, bot_login, indexer_login, forgejo_web_url, tech_org, tech_repos, repo and slack_channel are refused as unknown.

#### Scenario: Removed key is refused
- **WHEN** a group in kh.yaml has a repo key
- **THEN** loading fails with a config error naming repo

### Requirement: Authority categories and policies in kh.yaml
The system SHALL validate the `authority:` section (unique names and ranks, positive weights, at most 10 categories) and the `policies:` section (the rules of knowledge-governance) when kh.yaml is loaded.

#### Scenario: Duplicate authority rank
- **WHEN** two categories in kh.yaml share a rank
- **THEN** loading fails with "config: authority rank <n> is used twice"

### Requirement: Converter settings
The system SHALL turn document processing on only when `KH_CONVERTER_URL` and `KH_CONVERTER_TOKEN_FILE` are both set, SHALL refuse to start when only one of them is set, and SHALL refuse a converter URL that is not http or https.

#### Scenario: Converter URL without token file stops start-up
- **WHEN** `KH_CONVERTER_URL` is set and `KH_CONVERTER_TOKEN_FILE` is not
- **THEN** the hub exits with a settings error naming both settings

### Requirement: Application branding and facets in kh.yaml
The system SHALL accept an optional `ui` section in kh.yaml with `branding` and `facets`, SHALL refuse an invalid colour, theme, branding file name or a facet prefix that no defined label starts with, and SHALL use the built-in defaults when the section is absent.

#### Scenario: Bad colour refused
- **WHEN** kh.yaml sets ui.branding.primary_color to "blue"
- **THEN** loading the config fails naming ui.branding.primary_color

#### Scenario: Unsafe branding file name
- **WHEN** kh.yaml sets ui.branding.logo to "../kh.yaml"
- **THEN** loading the config fails naming ui.branding.logo

#### Scenario: Defaults without a ui section
- **WHEN** kh.yaml has no ui section
- **THEN** the application is named "Knowledge Hub" and shows no facets

### Requirement: Browser session settings
The system SHALL turn the browser application's sign-in on only when KH_WEB_APP is true and KH_PUBLIC_URL, the KH_OIDC_ settings and KH_SESSION_KEY_FILE are set, SHALL require the session key file to hold at least 32 bytes, and SHALL accept KH_SESSION_MINUTES from 15 to 720 with default 480.

#### Scenario: Short session key
- **WHEN** KH_SESSION_KEY_FILE holds 16 bytes
- **THEN** kh serve fails at start with "KH_SESSION_KEY_FILE must hold at least 32 bytes"

### Requirement: Settings for AI consumption
The system SHALL read KH_MCP_MAX_HITS (default 50, 1 to 200), KH_MCP_MAX_BODY_BYTES (default 1048576, 1024 to 4194304), KH_MCP_OPENS_PER_HOUR (default 300, 0 to 100000, 0 is off), and KH_MCP_AUDIT_LOG (default true), and SHALL accept in kh.yaml a `clients` list of host names under a group, each a valid lower-case host name that is not a loopback name.

#### Scenario: Defaults
- **WHEN** none of the settings is set
- **THEN** the limits are 50 hits, 1048576 bytes and 300 opens per hour, and the audit line is on

#### Scenario: Bad client host
- **WHEN** a group lists a client host with a scheme, a path or spaces
- **THEN** kh.yaml is refused with a message naming the group

### Requirement: Bounded restart
After the restart request of the config watcher the system SHALL stop listening, let open requests finish for at most 10 seconds and then cut them off, let running jobs finish for at most 60 seconds, and exit with code 75 at most 90 seconds after the request whatever its clients, jobs or threads do.

#### Scenario: Restart without clients
- **WHEN** a valid change is confirmed and no request is open
- **THEN** kh serve exits with code 75 without waiting for the request limit

#### Scenario: Running request finishes
- **WHEN** a request that is open at the restart request ends within 10 seconds
- **THEN** its client receives the whole answer and kh serve exits with code 75

#### Scenario: Client that never finishes
- **WHEN** a client holds a hung call or a half-sent request open, or stops reading its answer
- **THEN** the connection is cut off after 10 seconds and kh serve exits with code 75

#### Scenario: Blocked thread
- **WHEN** a thread or a task of the process does not end
- **THEN** the process exits with code 75 after 90 seconds and says so on standard error

### Requirement: Interfaces are switched separately
The system SHALL read KH_WEB_APP (default false), KH_READ_PAGE (default false) and KH_MCP (default true), SHALL serve each of the browser application with its REST API, the read page and the MCP endpoint only where its switch is on, and SHALL answer 404 on every path of an interface that is off, except the redirect of a document link to an enabled read page. Original uploads, health, readiness, metrics and the background workers SHALL NOT depend on a switch.

#### Scenario: Read page without the application
- **WHEN** KH_READ_PAGE is on and KH_WEB_APP is off
- **THEN** a person signs in and reads a cited document, and the application's pages, its sign-in and every /api/v1 path answer 404

#### Scenario: MCP endpoint off
- **WHEN** KH_MCP is off
- **THEN** /mcp and the authorization server's metadata, registration, authorization and token paths answer 404, and an enabled browser application still signs people in

#### Scenario: Background work with every interface off
- **WHEN** all three switches are off
- **THEN** the process starts, answers its health check and still processes indexing jobs

### Requirement: Invalid interface settings stop the start
The system SHALL refuse to start when KH_WEB_APP or KH_READ_PAGE is on without the OAuth settings or KH_SESSION_KEY_FILE, when KH_SESSION_KEY_FILE is set while KH_WEB_APP is not set at all or both switches are off, and when KH_PORTAL_URL is not an https URL without a path, equals KH_PUBLIC_URL or is set in the local zone.

#### Scenario: Session key without an interface
- **WHEN** KH_SESSION_KEY_FILE is set and neither KH_WEB_APP nor KH_READ_PAGE is on
- **THEN** kh serve fails at start and names the switches

#### Scenario: Session key without the application switch
- **WHEN** KH_SESSION_KEY_FILE is set and KH_WEB_APP is unset
- **THEN** kh serve fails at start, so an older environment does not lose its application silently

#### Scenario: Interface without its settings
- **WHEN** KH_READ_PAGE is on and the OAuth settings or KH_SESSION_KEY_FILE are missing
- **THEN** kh serve fails at start and names the missing setting

#### Scenario: Portal address in the local zone
- **WHEN** a local-zone process has KH_PORTAL_URL set
- **THEN** kh serve fails at start
