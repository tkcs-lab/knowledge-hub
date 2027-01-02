## ADDED Requirements

### Requirement: Answers carry the assessment
A search hit, a section read and a whole read of a converted document SHALL carry the assessment (not assessed, clear, uncertain or failed), at most five reason codes, the kind of recognition and whether the text is provisional. A finding that concerns the passage SHALL be visible on that passage. The fields SHALL be null for items that are not converted, and an unknown SHALL never be reported as clear or as false.

#### Scenario: Uncertain passage
- **WHEN** a hit lies where a check found a doubt, also when the snippet is cut
- **THEN** the hit says uncertain with the reason, and the page of its citation leads to the original

#### Scenario: Finding of another check
- **WHEN** a finding of a check other than the heading check lies where no chunk box covers it
- **THEN** the assessment of the document is uncertain, and the passage may carry no reason of its own; only heading findings are carried to passages at read time

#### Scenario: Finding without a page
- **WHEN** a finding concerns a format without pages (Word, PowerPoint, Excel, HTML)
- **THEN** it has no page and no box and is shown on every passage of the document

#### Scenario: Candidate passage
- **WHEN** a hit comes from the staged text of a candidate that a person evaluates
- **THEN** the hit reports the assessment as not assessed, and the findings of the candidate are read through the review answer

#### Scenario: Old extraction
- **WHEN** the active text was made before assessments existed
- **THEN** the assessment is "not_assessed"

#### Scenario: Table without headings in an answer
- **WHEN** a hit lies in a table whose headings were not recognized
- **THEN** the hit says so, also when the snippet does not hold the notice, and no value is presented as a heading

#### Scenario: Uncertain control
- **WHEN** a passage holds a checkbox or option field whose state is not confirmed
- **THEN** the answer says so in `form_uncertain`

#### Scenario: Clear is explained
- **WHEN** a client reads the server instructions
- **THEN** they say that clear means that the stated checks found nothing, not that the text is correct
