## ADDED Requirements

### Requirement: A group can be limited to listed clients
The system SHALL let a group name in kh.yaml a list of client hosts; an OAuth token SHALL then hold that group only when the host of the redirect URI the token was issued through is on the list, and SHALL hold it never when the token has no recorded host, when the host is a loopback name or when the list is non-empty and the host is missing from it. A group with no list SHALL be held through every client, and hub keys and the read page SHALL not be limited by the list.

#### Scenario: Listed client reads the group
- **WHEN** a person whose token was issued through a listed host calls a tool
- **THEN** the group is among the caller's audiences

#### Scenario: Unlisted client does not
- **WHEN** the same person calls through a token issued for another host
- **THEN** the group is not held and its items are neither returned nor revealed

#### Scenario: Old token fails closed
- **WHEN** a token without a recorded host meets a group that has a list
- **THEN** the group is not held

#### Scenario: Loopback entry refused
- **WHEN** kh.yaml lists localhost or 127.0.0.1 as a client host
- **THEN** the configuration is refused
