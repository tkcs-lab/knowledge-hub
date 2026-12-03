## ADDED Requirements

### Requirement: Workflow link on a hub key
The system SHALL let `kh key create` take an optional --workflow-url, an https address of at most 300 characters without spaces that names the workflow the key belongs to, store it with the key, show it in `kh key list` and in its --json output, and refuse any other value.

#### Scenario: Link stored and listed
- **WHEN** `kh key create --group a --name drive-feed --workflow-url https://n8n.example.test/workflow/12` succeeds
- **THEN** `kh key list --json` shows that address for the key

#### Scenario: Bad link
- **WHEN** --workflow-url is http://x, contains a space or is longer than 300 characters
- **THEN** the command prints "key: workflow-url is not valid" and exits 1
