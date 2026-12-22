## ADDED Requirements

### Requirement: AI descriptions are marked in answers
The system SHALL mark a search hit that comes from a picture description with `ai_generated`, SHALL mark a `get_doc` answer whose text contains a description with `ai_generated_content`, also for one section, and SHALL say in its server instructions that such text is an unverified model observation.

#### Scenario: Hit of a description
- **WHEN** a search finds a fact that only a picture holds
- **THEN** the hit has `ai_generated` true and the page of the picture

#### Scenario: Native hit
- **WHEN** a search finds native text of the same document
- **THEN** the hit has `ai_generated` false

#### Scenario: Whole document and one section
- **WHEN** `get_doc` reads a described document whole, or one section that holds a description
- **THEN** the answer has `ai_generated_content` true, and false for a section without one
