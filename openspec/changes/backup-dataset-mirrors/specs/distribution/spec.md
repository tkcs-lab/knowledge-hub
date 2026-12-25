## MODIFIED Requirements

### Requirement: Full backup and restore
The system SHALL back up, with the writers stopped, the whole knowledge database, every stored object and the governance configuration into one archive that records the product version, the migration head and a checksum of every member and holds no secret; it SHALL accept an empty object reference only on the search record of a dataset row, which has no stored object; it SHALL restart the writers on every path; and it SHALL restore such an archive into the product without re-feeding, refusing archives of a newer release, foreign archives and corrupted members.

#### Scenario: Backup archive contents
- **WHEN** a backup completes
- **THEN** the archive's manifest lists every member with its checksum, the product version and the migration head

#### Scenario: Missing object fails the backup
- **WHEN** a record, revision, open upload or rendition artifact references an object the store does not hold
- **THEN** the backup fails and names the object and the table

#### Scenario: Dataset rows do not fail the backup
- **WHEN** a backup runs while datasets hold rows and every referenced object is stored
- **THEN** it completes, and restoring the archive brings back the same row values and the same search records

#### Scenario: Unexpected empty reference fails the backup
- **WHEN** a record that does not belong to a dataset row, a revision or an open upload has an empty object reference
- **THEN** the backup fails, names the table and writes no manifest

#### Scenario: Writers restarted after a failure
- **WHEN** a backup fails after it stopped the writers
- **THEN** the writers are started again

#### Scenario: Restore of a newer backup refused
- **WHEN** the archive's migration head is newer than the installed release's newest migration
- **THEN** the restore stops before changing anything and names the release to install

#### Scenario: Restore brings back documents and keys
- **WHEN** an archive is restored into a reset product
- **THEN** documents with their revisions and approvals, audit events, records, datasets and hub keys are back and search finds the restored content

#### Scenario: BI roles recreated without login
- **WHEN** the archive names reporting roles the database server does not have
- **THEN** they are recreated without login and the administrator is told to recreate the logins

### Requirement: One upgrade procedure
The system SHALL upgrade to a named newer product version by fetching its bundle, checking the configuration with the new release, taking a backup, switching releases atomically and running setup, and SHALL offer a rollback to the previous release with that backup; it SHALL let the host command of the new release upgrade an installation of 0.11.0 or 0.12.0, whose own backup refuses dataset rows, with a pre-upgrade backup that the new release writes and that names the installed release; it SHALL refuse downgrades and a change of the database major version.

#### Scenario: Downgrade refused
- **WHEN** the requested version is older than the installed one
- **THEN** the upgrade stops and points to the rollback

#### Scenario: Invalid configuration aborts before any change
- **WHEN** the configuration does not pass the new release's check
- **THEN** the upgrade stops, the installed release stays in use and no backup is taken

#### Scenario: Backup before the switch
- **WHEN** an upgrade proceeds
- **THEN** a pre-upgrade backup is complete before the release in use changes

#### Scenario: Upgrade of a release whose backup refuses dataset rows
- **WHEN** the host command of the new release upgrades an installation of 0.11.0 or 0.12.0 that holds dataset rows
- **THEN** the pre-upgrade archive is complete and names the installed release before the release in use changes, and a rollback restores it with that release

#### Scenario: The new release's host command refuses other installations
- **WHEN** the host command of a release that is not in use is asked to upgrade an installation other than a published 0.11.0 or 0.12.0
- **THEN** it stops before any change
