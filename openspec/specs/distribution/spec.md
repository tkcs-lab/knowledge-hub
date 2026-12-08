# distribution Specification

## Purpose
The distribution makes Knowledge Hub one self-contained product: the hub, PostgreSQL with pgvector, Ollama with the embedding model and the Garage object store, pinned to one product version, installed, configured, started, stopped, observed, backed up, restored and upgraded through one host command, with the identity provider, the ingestion platform and the reverse proxy outside it.

## Requirements

### Requirement: One distribution in the product image
The system SHALL ship its bundle (the service definitions and the host command) inside the product image, SHALL write it to a host directory with one export command, and SHALL take every component version from the product release, so one product version defines all component versions.

#### Scenario: Export writes the install layout
- **WHEN** the administrator runs the export command of a product image and unpacks its output
- **THEN** the install directory holds the host command and a release directory for that product version with the service definitions and the example configurations

#### Scenario: Component versions come from the product
- **WHEN** the configuration is rendered
- **THEN** every component image reference and the embedding model are the ones the product release pins, and the service definitions name no version of their own

### Requirement: One configuration entry point
The system SHALL read host settings from one deployment configuration and governance from the existing governance configuration in the same install directory, SHALL refuse unknown keys and unsafe values, SHALL publish ports only on loopback addresses unless public binding is enabled explicitly, and SHALL enable the optional services from the configuration.

#### Scenario: Unknown key refused
- **WHEN** the deployment configuration holds a key the product does not know
- **THEN** the configuration check fails, names the key, and nothing is started

#### Scenario: Non-loopback address needs public_bind
- **WHEN** the bind address is not a loopback address and public binding is not enabled
- **THEN** the configuration check fails with a message that names the address and the switch

#### Scenario: Profiles follow the configuration
- **WHEN** the panel is enabled, a directory provider is set or a converter image is named
- **THEN** exactly the matching optional services are part of the product, and none of them otherwise

### Requirement: One setup command
The system SHALL provision every internal component with one setup command run as root: generate missing internal credentials as files and keep existing ones, pull the pinned images and the embedding model, initialise PostgreSQL with pgvector, bootstrap the object store, apply migrations and governance, start the services, and end with the consolidated status; running it again SHALL change nothing on a ready product.

#### Scenario: First run writes examples and stops
- **WHEN** setup runs in an install directory without configuration
- **THEN** it writes both configurations from the examples, asks the administrator to edit them, and exits 3 without starting anything

#### Scenario: Generated secrets are kept
- **WHEN** setup runs again and a generated credential file already exists
- **THEN** the file is not replaced

#### Scenario: Lost secrets with existing data refused
- **WHEN** a generated credential file is missing while the database or object store volume holds data
- **THEN** setup stops and names the credential and the volume, and generates nothing

#### Scenario: Missing external secret named
- **WHEN** the configuration enables a feature whose external credential file is missing or empty
- **THEN** setup stops and names the file and the setting that needs it

#### Scenario: Setup ends ready
- **WHEN** setup has started every service
- **THEN** it runs the consolidated status and fails unless every check is ok

#### Scenario: Concurrent run refused
- **WHEN** a second host command starts while one holds the lock
- **THEN** it stops with a message naming the lock and the holding process

### Requirement: Internal credentials stay with the init tool
The system SHALL give the database superuser credential and the object store admin token only to the one-off initialisation tool and to the component they belong to, never to the hub, the panel or the directory sync.

#### Scenario: Superuser credential only in the init tool
- **WHEN** the service definitions are read
- **THEN** no long-running hub service mounts the database superuser credential or the object store admin token

### Requirement: Object store bootstrap
The system SHALL create the object store layout, import the generated access key, create the bucket and grant the key read and write without manual steps, idempotently, and SHALL fail closed on an answer that lacks a field it needs.

#### Scenario: Bootstrap twice changes nothing
- **WHEN** the bootstrap runs on a store it already set up
- **THEN** it reports no change

#### Scenario: Unexpected admin answer fails closed
- **WHEN** the store's admin interface answers without a field the bootstrap uses
- **THEN** the bootstrap stops with a message naming the endpoint and the missing field

### Requirement: Consolidated status
The system SHALL report one status for the whole product (containers, image versions, database, migrations, setup drift, object store, embedding model, hub and panel health, exposure) as one line per check or as JSON, and SHALL exit non-zero when any check fails.

#### Scenario: Failing component sets exit 1
- **WHEN** one service is not running or not healthy
- **THEN** its check fails and the status exits 1

#### Scenario: Machine-readable status
- **WHEN** the status is asked for as JSON
- **THEN** it answers the product version and a list of checks, each with an id, a status and a detail

### Requirement: Scheduled maintenance inside the product
The system SHALL run the daily maintenance on a fixed interval as a product service, so no host timer is needed for it.

#### Scenario: Daily runs on its interval
- **WHEN** the daily maintenance runs with an interval
- **THEN** it runs, sleeps for the interval and runs again until it is stopped

### Requirement: Full backup and restore
The system SHALL back up, with the writers stopped, the whole knowledge database, every stored object and the governance configuration into one archive that records the product version, the migration head and a checksum of every member and holds no secret; it SHALL restart the writers on every path; and it SHALL restore such an archive into the product without re-feeding, refusing archives of a newer release, foreign archives and corrupted members.

#### Scenario: Backup archive contents
- **WHEN** a backup completes
- **THEN** the archive's manifest lists every member with its checksum, the product version and the migration head

#### Scenario: Missing object fails the backup
- **WHEN** a record, revision, open upload or rendition artifact references an object the store does not hold
- **THEN** the backup fails and names the object and the table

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
The system SHALL upgrade to a named newer product version by fetching its bundle, checking the configuration with the new release, taking a backup, switching releases atomically and running setup, and SHALL offer a rollback to the previous release with that backup; it SHALL refuse downgrades and a change of the database major version.

#### Scenario: Downgrade refused
- **WHEN** the requested version is older than the installed one
- **THEN** the upgrade stops and points to the rollback

#### Scenario: Invalid configuration aborts before any change
- **WHEN** the configuration does not pass the new release's check
- **THEN** the upgrade stops, the installed release stays in use and no backup is taken

#### Scenario: Backup before the switch
- **WHEN** an upgrade proceeds
- **THEN** a pre-upgrade backup is complete before the release in use changes
