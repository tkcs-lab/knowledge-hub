## ADDED Requirements

### Requirement: Administrators delete a dataset
The system SHALL provide kh dataset delete for one named dataset, which previews counts, references and a digest, and with a matching digest removes in one transaction the rows, history, columns, sync records, mirrored records with their chunks and queued jobs, and records an audit event. It SHALL refuse while a column of another dataset references it, while saved queries use it unless their deletion is asked for, or while a refresh of it runs, and SHALL change no other dataset, group or login.

#### Scenario: Delete an unreferenced dataset
- **WHEN** an administrator confirms the deletion of a dataset nothing references
- **THEN** it and its mirrored records are gone, other datasets are unchanged and a group used only by it can be removed

#### Scenario: Referenced dataset is refused
- **WHEN** a column of another dataset references the dataset
- **THEN** nothing is deleted and the column is named

#### Scenario: Saved queries need an explicit choice
- **WHEN** saved queries use the dataset and --delete-saved-queries is not given
- **THEN** nothing is deleted and the queries are listed

#### Scenario: Dataset changed since the preview
- **WHEN** rows changed after the preview
- **THEN** the command with the old digest changes nothing

## MODIFIED Requirements

### Requirement: kh dataset administers datasets
The system SHALL provide kh dataset with create, add-column, rename, drop-column, alter, set, import, list, show, delete and bi-role commands, SHALL require every changing command to carry --by naming an administrator listed in the configuration, SHALL print "dataset: <email> is not an administrator" with exit code 1 otherwise, and SHALL print "dataset: --config or KH_CONFIG_FILE is required" with exit code 2 when no configuration file is given.

#### Scenario: Non-admin
- **WHEN** a changing kh dataset command is run with --by naming an e-mail that is not an administrator
- **THEN** the message "dataset: <email> is not an administrator" is printed and the exit code is 1

#### Scenario: List as JSON
- **WHEN** kh dataset list --json is run
- **THEN** the datasets are printed as a JSON array

#### Scenario: Delete a dataset is a kh dataset command
- **WHEN** kh dataset delete is run without --dry-run or --confirm
- **THEN** it changes nothing and exits 2
