## ADDED Requirements

### Requirement: Interfaces per instance
The deployment configuration SHALL switch the browser application, the read page and the MCP endpoint separately under `hub` and under `local_hub`, SHALL refuse an application or read page of the hub without its public URL and sign-in settings and an enabled `local_hub` with all three off, and SHALL configure an instance with the browser session key only when its application or read page is on and with the review login only when its application is on. Without a value the hub's read page SHALL follow the hub's application.

#### Scenario: Citation pages and MCP only
- **WHEN** hub.web_app is false and hub.read_page and hub.mcp are true
- **THEN** the public instance serves the read page and the MCP endpoint, and is configured with no review login

#### Scenario: Read page without sign-in settings
- **WHEN** hub.read_page is true and hub.oidc or hub.public_url is missing
- **THEN** the configuration check fails and names the keys

#### Scenario: Private portal keeps the administration link
- **WHEN** the local instance serves the application and the panel is enabled
- **THEN** an administrator finds the Administration entry on the local instance

### Requirement: The old name of the local block is refused
The system SHALL refuse a deployment configuration that holds the key `local`, also next to `local_hub`, with a message that names `local_hub` and the upgrade procedure, and SHALL NOT read any value from it.

#### Scenario: Old name
- **WHEN** the configuration holds `local`
- **THEN** the configuration check fails with that message and nothing is started

#### Scenario: Both names
- **WHEN** the configuration holds `local` and `local_hub`
- **THEN** the configuration check fails with the same message

## MODIFIED Requirements

### Requirement: Local instance in the product
The system SHALL start a second hub service in the local zone only when the deployment configuration enables it, on a loopback or private address with a host name different from the public one, without workers, dynamic registration, write scope or the migrator password, whichever interfaces it serves, and SHALL require embedding_is_local with external embeddings.

#### Scenario: Local instance follows the configuration
- **WHEN** local_hub.enabled is true
- **THEN** the service and its environment are rendered, and nothing changes when it is false

#### Scenario: Unsafe local settings refused
- **WHEN** the address is unspecified or public, the host equals the public one, or external embeddings are not declared local
- **THEN** the configuration check fails and names the key

#### Scenario: Local instance runs no workers
- **WHEN** a process starts with KH_WORKERS false
- **THEN** it runs no indexing or processing worker

#### Scenario: Local service starts only when enabled
- **WHEN** khctl setup or up runs
- **THEN** the local service runs only when enabled

### Requirement: Consolidated status
The system SHALL report one status for the whole product (containers, image versions, database, migrations, setup drift, object store, embedding service and model, chunks embedded with another model, hub and panel health, the interfaces of each instance, exposure) as one line per check or as JSON, and SHALL exit non-zero when any check fails.

#### Scenario: Failing component sets exit 1
- **WHEN** one service is not running or not healthy
- **THEN** its check fails and the status exits 1

#### Scenario: Machine-readable status
- **WHEN** the status is asked for as JSON
- **THEN** it answers the product version and a list of checks, each with an id, a status and a detail

#### Scenario: Chunks of another model
- **WHEN** some chunks carry an embedding made with a model other than the configured one
- **THEN** a check named embedding-models warns, names the count, and names the commands that re-embed them

#### Scenario: Interfaces listed
- **WHEN** the status runs
- **THEN** a check named capabilities lists the interfaces of each enabled instance, compares them with what each instance answers, and warns when the MCP endpoint of an enabled instance is off because workflows write through it

### Requirement: One upgrade procedure
The system SHALL upgrade to a named newer version by fetching its bundle, checking the configuration with it, taking a backup, switching releases atomically and running setup, and SHALL offer a rollback with that backup; the new release's host command SHALL upgrade 0.11.0 and every 0.12 release, and for 0.11.0 and 0.12.0, whose own backup refuses dataset rows, SHALL write the pre-upgrade backup itself and name the installed release in it; when the install directory holds deployment.yaml.next it SHALL check that file with the new release instead of deployment.yaml, take the backup with the unchanged deployment.yaml, and put the copy it checked in place only when it switches releases, keeping the old file; it SHALL refuse downgrades and a change of the database major version.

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
- **WHEN** the host command of a release that is not in use is asked to upgrade an installation other than a published 0.11.0 or 0.12 release
- **THEN** it stops before any change

#### Scenario: Configuration the installed release cannot read
- **WHEN** the host command of the new release upgrades a 0.12 installation whose deployment.yaml.next uses local_hub
- **THEN** the backup is taken with the old configuration and release, the new file becomes deployment.yaml at the switch, and the old one is kept beside it

#### Scenario: Refused next configuration changes nothing
- **WHEN** deployment.yaml.next does not pass the new release's check
- **THEN** the upgrade stops before the backup, and the release in use, deployment.yaml and the running services are unchanged

#### Scenario: Configuration edited in place
- **WHEN** deployment.yaml itself is edited so that the installed release cannot read it
- **THEN** the upgrade stops before the backup and names deployment.yaml.next

#### Scenario: Rollback restores the old configuration
- **WHEN** such an upgrade is rolled back
- **THEN** the configuration from the pre-upgrade archive is in place and the installed release starts with it
