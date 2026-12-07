## REMOVED Requirements

### Requirement: Environment settings defaults and bounds
**Reason**: Forgejo, technical repositories and tier weights are removed.
**Migration**: Remove the KH_FORGEJO_*, KH_WEBHOOK_HMAC_FILE, KH_TECH_POLL_MINUTES and KH_TIER_WEIGHTS variables and the org, bot_login, indexer_login, forgejo_web_url, tech_org, tech_repos, repo and slack_channel keys; authority weights live in kh.yaml.

### Requirement: Tier weight validation
**Reason**: Forgejo, technical repositories and tier weights are removed.
**Migration**: Remove the KH_FORGEJO_*, KH_WEBHOOK_HMAC_FILE, KH_TECH_POLL_MINUTES and KH_TIER_WEIGHTS variables and the org, bot_login, indexer_login, forgejo_web_url, tech_org, tech_repos, repo and slack_channel keys; authority weights live in kh.yaml.

### Requirement: Blob store and Forgejo credential completeness
**Reason**: Forgejo, technical repositories and tier weights are removed.
**Migration**: Remove the KH_FORGEJO_*, KH_WEBHOOK_HMAC_FILE, KH_TECH_POLL_MINUTES and KH_TIER_WEIGHTS variables and the org, bot_login, indexer_login, forgejo_web_url, tech_org, tech_repos, repo and slack_channel keys; authority weights live in kh.yaml.

### Requirement: Group, people and label rules in kh.yaml
**Reason**: Forgejo, technical repositories and tier weights are removed.
**Migration**: Remove the KH_FORGEJO_*, KH_WEBHOOK_HMAC_FILE, KH_TECH_POLL_MINUTES and KH_TIER_WEIGHTS variables and the org, bot_login, indexer_login, forgejo_web_url, tech_org, tech_repos, repo and slack_channel keys; authority weights live in kh.yaml.

### Requirement: Technical repos and directory settings in kh.yaml
**Reason**: Forgejo, technical repositories and tier weights are removed.
**Migration**: Remove the KH_FORGEJO_*, KH_WEBHOOK_HMAC_FILE, KH_TECH_POLL_MINUTES and KH_TIER_WEIGHTS variables and the org, bot_login, indexer_login, forgejo_web_url, tech_org, tech_repos, repo and slack_channel keys; authority weights live in kh.yaml.

## ADDED Requirements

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
