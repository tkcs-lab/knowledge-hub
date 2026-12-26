## ADDED Requirements

### Requirement: No change subscriptions
The system SHALL NOT serve subscriptions to list or resource changes over MCP, because it publishes no such change, and SHALL answer a request for one with "Method not found".

#### Scenario: Subscription refused
- **WHEN** a client sends subscriptions/listen
- **THEN** the answer is the error "Method not found" and no stream stays open
