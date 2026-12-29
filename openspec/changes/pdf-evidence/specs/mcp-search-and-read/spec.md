## ADDED Requirements

### Requirement: Answers say when a form is not confirmed
A search hit, a section read and a whole read of a processed document SHALL carry `form_uncertain`: true when the state of an option or the pairing of a label and a value in the answer is not confirmed, false when form content was assessed and no uncertainty was detected (which SHALL NOT be presented as verified correctness), and null when there is no form content or it was not assessed.

#### Scenario: Unclear option in an answer
- **WHEN** a search hit or a read holds an option whose state is unclear
- **THEN** the answer says `form_uncertain: true` and the text carries the sign or the note

#### Scenario: Extraction from before the form check
- **WHEN** the active extraction was made without the form check
- **THEN** `form_uncertain` is null
