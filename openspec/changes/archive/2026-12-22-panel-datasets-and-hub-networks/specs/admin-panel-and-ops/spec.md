## ADDED Requirements

### Requirement: Preview only where it exists
The admin application SHALL offer a preview only for operations the panel reports as previewable, and SHALL ask for confirmation before it applies any other operation.

#### Scenario: Creating a dataset
- **WHEN** an administrator submits a valid new dataset and confirms
- **THEN** the dataset is created, and nothing is created when the confirmation is declined

#### Scenario: Stopping history
- **WHEN** an administrator stops the history of a dataset and confirms the loss
- **THEN** the history is dropped

### Requirement: Dataset forms state the rules
The dataset forms SHALL show the rules the panel reports, flag input that breaks them before it is sent, keep the entered values after a refusal and offer only active groups as audiences.

#### Scenario: Description too long
- **WHEN** a description has 201 characters
- **THEN** the form says so and does not submit, and 200 characters are accepted

#### Scenario: Invalid dataset name
- **WHEN** a name has a hyphen, two underscores in a row or a trailing underscore
- **THEN** the form says so and the panel refuses it with the rule
