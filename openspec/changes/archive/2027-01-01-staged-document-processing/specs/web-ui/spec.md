## ADDED Requirements

### Requirement: Assessment and candidates in the application
The system SHALL show the assessment, its reasons and places and the provisional mark in the reader, search and review pages in words and not by colour alone, and SHALL let an approver compare the published text with a candidate, promote it, reject it, verify it against the original or roll back, and SHALL offer an override only to a person who may use it.

#### Scenario: Reader sees a doubt
- **WHEN** a reader opens a document with an uncertain assessment
- **THEN** the page says so, lists the pages and links to the original

#### Scenario: Approver compares
- **WHEN** an approver opens a candidate
- **THEN** the page shows both texts as a difference, the findings of both and the allowed decisions

#### Scenario: Index is being prepared
- **WHEN** the index of a proposal is not ready
- **THEN** the page says that the index is being prepared and offers no approval
