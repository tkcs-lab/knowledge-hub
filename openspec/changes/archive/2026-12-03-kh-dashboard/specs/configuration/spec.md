## ADDED Requirements

### Requirement: Dashboard address setting
The system SHALL accept an optional KH_DASHBOARD_URL for the hub, which must be https://host without a path (http only when KH_ENV is dev or test), and SHALL exit with code 2 and one line on a bad value.

#### Scenario: Valid address
- **WHEN** KH_DASHBOARD_URL is https://kh.example.test
- **THEN** the hub starts and uses it for the review links of proposals

#### Scenario: Address with a path
- **WHEN** KH_DASHBOARD_URL is https://kh.example.test/app
- **THEN** startup fails with "KH_DASHBOARD_URL must be an https URL without a path" and exit code 2
