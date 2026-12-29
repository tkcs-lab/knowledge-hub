## ADDED Requirements

### Requirement: Answers say when a form is not confirmed
A search hit, a section read and a whole read of a processed document SHALL carry `form_uncertain`: true when the state of an option or the pairing of a label and a value in the answer is not confirmed, false when form content was assessed and no uncertainty was detected (which SHALL NOT be presented as verified correctness), and null when there is no form content or it was not assessed.

#### Scenario: Unclear option in an answer
- **WHEN** a search hit or a read holds an option whose state is unclear
- **THEN** the answer says `form_uncertain: true` and the text carries the sign or the note

#### Scenario: Extraction from before the form check
- **WHEN** the active extraction was made without the form check
- **THEN** `form_uncertain` is null

### Requirement: Doubt stays with its value through retrieval
Every search snippet, section read, whole read, cut body and piece of a split text or table SHALL show a doubtful numerical value or selection state only together with its own qualifier, or not at all. A generic flag or note of the document or table alone SHALL NOT satisfy this.

#### Scenario: Long cell and small pieces
- **WHEN** a doubtful value stands in a long cell of a table split into pieces
- **THEN** each snippet and piece shows the value inside its whole qualifier or leaves both out

#### Scenario: Cut at any place
- **WHEN** a snippet or body limit falls inside the qualified value
- **THEN** neither a part of the value nor the value without its qualifier is returned
