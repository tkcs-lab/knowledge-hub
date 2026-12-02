## ADDED Requirements

### Requirement: Dashboard link for proposals
The system SHALL, when KH_DASHBOARD_URL is set, return in `pr_url` of `propose_doc` and `propose_doc_deletion` the address of the request in the dashboard (the dashboard address, then `/#request/<repo>/<number>`) instead of the address of the git host.

#### Scenario: Dashboard URL set
- **WHEN** KH_DASHBOARD_URL is https://kh.example.test and a proposal opens pull request 7 in repository kb-all
- **THEN** `pr_url` is https://kh.example.test/#request/kb-all/7 and `pr_number` is 7

#### Scenario: Dashboard URL not set
- **WHEN** KH_DASHBOARD_URL is not set
- **THEN** `pr_url` is the address the git host returned, as before
