## ADDED Requirements

### Requirement: Dashboard link for proposals
The system SHALL, when KH_DASHBOARD_URL is set, add `review_url` to the answers of `propose_doc` and `propose_doc_deletion`, holding the dashboard address followed by `/#/request/<repo>/<number>`, and SHALL keep `pr_url` as the git host returned it.

#### Scenario: Dashboard URL set
- **WHEN** KH_DASHBOARD_URL is https://kh.example.test and a proposal opens pull request 7 in repository kb-all
- **THEN** `review_url` is https://kh.example.test/#/request/kb-all/7, `pr_number` is 7 and `pr_url` is the host's address

#### Scenario: Dashboard URL not set
- **WHEN** KH_DASHBOARD_URL is not set
- **THEN** the answer has no `review_url` and `pr_url` is the address the git host returned, as before
