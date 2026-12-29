## ADDED Requirements

### Requirement: Answers say when a form is not confirmed
A search hit, a section read and a whole read of a processed document SHALL carry `form_uncertain`: true when the state of an option or the pairing of a label and a value in the answer is not confirmed, false when form content was assessed and no uncertainty was detected (which SHALL NOT be presented as verified correctness), and null when there is no form content or it was not assessed.

#### Scenario: Unclear option in an answer
- **WHEN** a search hit or a read holds an option whose state is unclear
- **THEN** the answer says `form_uncertain: true` and the text carries the sign or the note

#### Scenario: Extraction from before the form check
- **WHEN** the active extraction was made without the form check
- **THEN** `form_uncertain` is null

### Requirement: Doubt survives retrieval
A sign that qualifies a value SHALL stand before it, and every search snippet, section read, cut body and piece of a split table that holds the value SHALL keep the sign or the note, or carry the flag as true.

#### Scenario: Long cell and small pieces
- **WHEN** a marked value stands in a long cell of a table split into pieces
- **THEN** each snippet and piece that shows the value shows its sign
