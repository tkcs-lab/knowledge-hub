# datasets-and-queries Specification

## Purpose
Datasets are typed tables that the hub owns and that workflows keep in step with a source system. This area covers how datasets and their columns are defined, how rows are written by upsert, delete and full-sync tools, how callers list datasets and run or save structured queries (including history reads), how an administrator imports a CSV file, and how read-only BI database logins are issued per group.

## Requirements

### Requirement: Dataset and column definitions are validated
The system SHALL accept a dataset name only when it starts with a lowercase letter, uses lowercase letters, digits and underscores, is at most 40 characters, contains no double underscore and does not end in an underscore, and SHALL accept a column only when its name is valid and not a reserved database column name, its type is one of text, number, date, bool, choice or ref, it has a label, and a dataset has at most 200 columns.

#### Scenario: Invalid dataset name
- **WHEN** a dataset is defined with a name containing a double underscore
- **THEN** it is refused with "dataset name <name> is not valid"

#### Scenario: Duplicate column
- **WHEN** a column is added whose name already exists in the dataset
- **THEN** it is refused with "column <name> exists"

### Requirement: Column options are consistent
The system SHALL require choice columns to carry between 1 and 100 choices and no other type to carry any, SHALL require ref columns to name a target dataset and no other type to do so, SHALL refuse a column that is both embed and sensitive ("embed and sensitive cannot both be set"), and SHALL refuse a source_name already used as a column name or source name.

#### Scenario: Embed and sensitive
- **WHEN** a column is added with both embed and sensitive set
- **THEN** it is refused with "embed and sensitive cannot both be set"

#### Scenario: Choice column without choices
- **WHEN** a choice column is added with no choices
- **THEN** it is refused with the message about choices being for choice columns only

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

### Requirement: Row-writing tools are for hub keys of a held group
The system SHALL allow upsert_rows, delete_rows and finish_sync only for workflow (hub key) callers, answering "this tool is available to workflows only" to any other caller, "audience is not held by this caller or not configured" when the audience is not held by the caller or is archived, and "unknown dataset" when the dataset does not exist or does not list the audience.

#### Scenario: Interactive user calls upsert_rows
- **WHEN** a non-workflow caller calls upsert_rows
- **THEN** the call is refused with "this tool is available to workflows only"

#### Scenario: Audience not in dataset
- **WHEN** a hub key calls upsert_rows for a dataset that does not list the key's group
- **THEN** the answer is "unknown dataset"

### Requirement: upsert_rows validates rows strictly and applies the newer value
The system SHALL accept in upsert_rows a JSON array of 1 to 500 row objects, validate every row before writing anything, and keep stored values when a row is older than the stored one.

#### Scenario: Row shape, limits and refusal texts
- **WHEN** a call has more than 500 rows, or a row has a key outside 1-200 characters, a source_updated_at without a time zone, an unknown field, an invalid value, a duplicate key, or a field set different from row 0
- **THEN** the call is refused with "at most 500 rows or keys per call" or "row <index>: <problem>" and nothing is written

#### Scenario: Fields resolve by name and the reply counts rows
- **WHEN** a row names a field by column name or by source_name and the call succeeds
- **THEN** the reply carries counts of rows, inserted and updated

#### Scenario: Bad value
- **WHEN** a row carries a non-numeric string for a number column
- **THEN** the call fails with "row <index>: <column> is not a valid number" and nothing is written

#### Scenario: Older row
- **WHEN** a row with an older source_updated_at than the stored one is upserted
- **THEN** the stored values remain unchanged

#### Scenario: Too many rows
- **WHEN** more than 500 rows are sent
- **THEN** the call fails with "at most 500 rows or keys per call"

### Requirement: delete_rows marks rows outdated
The system SHALL, on delete_rows with 1 to 500 keys, mark the live rows of the held group with those keys as outdated and return the count marked, leaving them out of search and query results, and a later upsert with a newer or equal source_updated_at SHALL bring a deleted row back.

#### Scenario: Delete by key
- **WHEN** delete_rows is called with the keys of two live rows
- **THEN** the answer reports 2 outdated and a default query no longer returns them

#### Scenario: Empty keys
- **WHEN** delete_rows is called with an empty key list
- **THEN** the call is refused with "argument keys is invalid"

### Requirement: finish_sync ends a full sync with a shrink guard
The system SHALL, on finish_sync with the sync_id used by upsert_rows, mark live rows not sent since the sync started as outdated, guarded by the dataset's shrink limit.

#### Scenario: Reply and invalid sync_id
- **WHEN** finish_sync succeeds
- **THEN** the reply carries the outdated count, the live count and the sync watermark
- **WHEN** the sync_id is empty, malformed, unknown or already finished
- **THEN** the call is refused with "argument sync_id is invalid"

#### Scenario: Truncated export
- **WHEN** finish_sync would outdate more than the allowed percent of live rows and force is false
- **THEN** the call is refused with the shrink message and no row is changed

#### Scenario: Finished sync reused
- **WHEN** finish_sync or upsert_rows is called with a sync_id that already finished
- **THEN** the call is refused with "argument sync_id is invalid"

### Requirement: list_datasets shows visible datasets
The system SHALL return from list_datasets the datasets whose audiences include a group the caller holds, with their columns, watermark (the newest source_updated_at) and the last finished sync per group, plus the saved queries of the caller's groups, SHALL add the live row count when one dataset is named, and SHALL answer "unknown dataset" for a named dataset the caller cannot see.

#### Scenario: Named dataset
- **WHEN** list_datasets is called with a dataset the caller may see
- **THEN** the answer includes its row count, watermark and last syncs

#### Scenario: Hidden dataset
- **WHEN** a caller names a dataset of a group it does not hold
- **THEN** the answer is "unknown dataset"

### Requirement: query reads rows with a validated structured spec
The system SHALL let query read a dataset with a validated structured spec and return columns, rows and a truncated flag.

#### Scenario: Supported spec parts
- **WHEN** a caller passes select, a where list of up to 20 conditions (eq, ne, lt, le, gt, ge, in, is_null, not_null on filterable columns), group_by, metrics (count, sum, avg, min, max, count_distinct), a date bucket (day, week, month, quarter or year), order with a leading minus for descending, and a limit up to the configured maximum
- **THEN** the query runs and outdated rows are excluded unless include_outdated is true

#### Scenario: Invalid argument and timeout
- **WHEN** an argument is invalid
- **THEN** the call is refused with "argument <name> is invalid" naming it
- **WHEN** the query runs past the time limit
- **THEN** the call is refused with "query took too long; narrow it with where or limit"

#### Scenario: Non-filterable column
- **WHEN** where or group_by names a column that is not filterable
- **THEN** the call fails with "argument where is invalid" or "argument group_by is invalid"

#### Scenario: Grouped metric
- **WHEN** query is called with group_by on a filterable column and metrics sum of a number column
- **THEN** one row per group is returned with the sum

#### Scenario: Over the limit
- **WHEN** more rows match than limit
- **THEN** only limit rows are returned and truncated is true

### Requirement: query as_of reads history
The system SHALL, when as_of (an ISO date or a datetime with a time zone) is given, read the dataset's versions valid at that moment, and SHALL refuse as_of with "argument as_of is invalid" when the dataset does not keep history.

#### Scenario: Dataset without history
- **WHEN** query is called with as_of on a dataset whose history is off
- **THEN** the call fails with "argument as_of is invalid"

#### Scenario: Old version
- **WHEN** a row was updated after the as_of moment
- **THEN** the query returns the value it had at that moment

### Requirement: save_query stores a query for one group
The system SHALL let a caller save a query under a name (lowercase letters, digits, underscore and hyphen, starting with a letter or digit, up to 63 characters) for a group it holds, replacing a query of the same name, validating it against the dataset first, and SHALL let query run it with saved plus audience, reading only that group's rows, answering "not found" for an unknown name and "argument saved is invalid" when other query arguments are also given.

#### Scenario: Save then run
- **WHEN** a query is saved and later run with saved and audience
- **THEN** it returns that group's rows for the stored spec

#### Scenario: Group not held
- **WHEN** save_query names an audience the caller does not hold
- **THEN** it is refused with "audience is not held by this caller or not configured"

### Requirement: kh dataset import loads a CSV file
The system SHALL provide kh dataset import DATASET FILE --audience GROUP, which loads a UTF-8 CSV into the dataset in batches of 500 and prints a JSON summary of rows, inserted, updated and outdated.

#### Scenario: Column mapping
- **WHEN** the file has a key column (default key), an optional updated column (default source_updated_at, the file's modification time when absent) and other headers
- **THEN** other headers map to columns by name or source name

#### Scenario: Refusals
- **WHEN** a row is bad, the key column is missing, a header is unknown, or --finish is given without --sync-id
- **THEN** the command refuses with "line <n>: <problem>", "the file has no <key> column", "unknown header <name>" or "--finish needs --sync-id"
- **WHEN** --sync-id and --finish are given and the file has no rows
- **THEN** the command refuses with "the file has no rows"

#### Scenario: Unknown header
- **WHEN** the CSV has a header that matches no column
- **THEN** the import is refused with "unknown header <name>"

#### Scenario: Bad row
- **WHEN** a CSV line holds an invalid value
- **THEN** the import stops with "line <n>: <problem>"

### Requirement: BI database logins are read-only per group
The system SHALL, when BI roles are enabled, let an administrator manage read-only database logins limited to one active group's rows with kh dataset bi-role.

#### Scenario: Subcommands
- **WHEN** an administrator runs bi-role create GROUP
- **THEN** a generated read-only login with a statement timeout and at most five connections is made and its role name and password are printed once
- **WHEN** the administrator runs rotate, drop (which needs --yes) or list (optionally --json)
- **THEN** the password is replaced and sessions ended, the login is removed, or roles are shown with group, creation time and creator

#### Scenario: BI disabled
- **WHEN** BI roles are not enabled
- **THEN** the command refuses with "bi roles are disabled; set KH_BI_ENABLED=true"

#### Scenario: Create for archived group
- **WHEN** bi-role create names a group that is not active
- **THEN** it is refused with "<group> is not an active group"

#### Scenario: Drop without confirmation
- **WHEN** bi-role drop is run without --yes
- **THEN** it is refused with "add --yes to drop <role>" and exit code 2

#### Scenario: Group-limited reads
- **WHEN** a BI login created for one group queries the dataset tables
- **THEN** it sees only that group's rows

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
