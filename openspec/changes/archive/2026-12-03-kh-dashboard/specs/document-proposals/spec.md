## ADDED Requirements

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
