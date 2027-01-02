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
- **WHEN** the panel is enabled, a directory provider is set, the converter is enabled or a converter image is named, or the embedding mode is managed
- **THEN** exactly the matching optional services are part of the product, and none of them otherwise

### Requirement: One setup command
The system SHALL provision every internal component with one setup command run as root: generate missing internal credentials as files and keep existing ones, pull the pinned images and, in managed embedding mode, the embedding model, initialise PostgreSQL with pgvector, bootstrap the object store, apply migrations and governance, start the services, and end with the consolidated status; running it again SHALL change nothing on a ready product.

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

### Requirement: Scheduled maintenance inside the product
The system SHALL run the daily maintenance on a fixed interval as a product service, so no host timer is needed for it.

#### Scenario: Daily runs on its interval
- **WHEN** the daily maintenance runs with an interval
- **THEN** it runs, sleeps for the interval and runs again until it is stopped

### Requirement: Full backup and restore
The system SHALL back up, with the writers stopped, the whole knowledge database, every stored object and the governance configuration into one archive that records the product version, the migration head and a checksum of every member and holds no secret; it SHALL accept an empty object reference only on a dataset row's search record; it SHALL restart the writers on every path; and it SHALL restore such an archive without re-feeding, refusing newer, foreign and corrupted ones.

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
The system SHALL upgrade to a named newer version by fetching its bundle, checking the configuration with it, taking a backup, switching releases atomically and running setup, and SHALL offer a rollback with that backup; the new release's host command SHALL upgrade 0.11.0 and every 0.12 release, SHALL use a deployment.yaml.next as the pending configuration, and SHALL refuse downgrades and a change of the database major version.

#### Scenario: Pending configuration file
- **WHEN** the install directory holds deployment.yaml.next
- **THEN** the new release checks that file instead of deployment.yaml, the backup is taken with the unchanged deployment.yaml, and the checked copy is put in place only when the releases switch, keeping the old file

#### Scenario: Old release writes the backup
- **WHEN** the installed release is 0.11.0 or 0.12.0
- **THEN** the new release's host command writes the pre-upgrade backup itself and names the installed release in it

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

### Requirement: Managed and external embedding
The system SHALL support two embedding deployment modes chosen in the deployment configuration. In managed mode the product runs its own pinned Ollama with the pinned model. In external mode it SHALL use the configured Ollama URL and model, SHALL NOT start, pull, stop, restart or remove anything on that service, SHALL NOT require a local Ollama image, container or model volume, and SHALL pull a model onto it only when the configuration allows it. The embedding size SHALL stay 1024 in both modes.

#### Scenario: External mode starts no Ollama
- **WHEN** the mode is external and setup runs
- **THEN** no Ollama container is created, no Ollama image is pulled, no model volume is created, and the hub does not wait for a local Ollama

#### Scenario: External endpoint checked during setup
- **WHEN** the mode is external and setup runs
- **THEN** setup checks that the endpoint answers, that the model is present and that one embedding has 1024 dimensions, and stops with a message that names which check failed before any service starts

#### Scenario: Missing model is not pulled without permission
- **WHEN** the mode is external, the model is missing on the endpoint and pulling is not allowed
- **THEN** setup stops and names the model and the pull command to run on the external service

#### Scenario: External availability reported on its own line
- **WHEN** the status runs in external mode
- **THEN** it reports the availability, model and dimensions of the external service as a check named embedding-external, and that check fails when the service is unreachable

#### Scenario: Managed model is the pinned one
- **WHEN** the mode is managed and the configured model differs from the pinned model
- **THEN** the configuration check fails and names the pinned model

#### Scenario: Switching from managed to external
- **WHEN** an install that ran the managed Ollama is set to external and setup runs
- **THEN** the product's own Ollama container is removed, its volume is left in place, and nothing on the external service changes

### Requirement: Published converter image
The system SHALL pin the converter image of a release by its registry digest in release metadata the product image carries, SHALL publish the converter with the models inside for linux/amd64 and linux/arm64, SHALL reuse an approved converter image whose build inputs are unchanged, SHALL start it when the deployment configuration enables the converter, SHALL report it unhealthy until it answers its info request, and SHALL derive its conversion memory limit from the container limit.

#### Scenario: Enabling needs only configuration
- **WHEN** the deployment configuration enables the converter and the release pins a converter digest
- **THEN** setup pulls that image by its digest and starts it on internal networks only, the convert network and the model gate network `vlm`, and mounts the gate token, which stays unused while picture descriptions are off

#### Scenario: Release without a published converter
- **WHEN** the converter is enabled and the product was built without release metadata, so it pins no converter digest
- **THEN** the configuration check fails and names the setting that takes a custom image

#### Scenario: Image and enabled switch exclude each other
- **WHEN** the configuration enables the converter and also names an image
- **THEN** the configuration check fails

#### Scenario: Unchanged converter inputs are reused
- **WHEN** a release runs and an approved converter image exists for the fingerprint of the converter's build inputs
- **THEN** the release checks that image's platforms, fingerprint and offline self-test on every declared platform and pins its digest without building a new image

#### Scenario: Converter change needs a version change
- **WHEN** a file the converter image is built from, or the converter's declared platforms or build epoch, changes
- **THEN** the converter's build identity, its fingerprint, changes, no approved image exists for it, and the next release builds the converter for every declared platform, self-tests each build offline and pushes it, and approves it for reuse only together with the product release

#### Scenario: Component listing names the release inputs
- **WHEN** the operator lists the component versions of a released product
- **THEN** the listing names the source commit, the converter digest and the converter fingerprint

### Requirement: Resource limits in the deployment configuration
The system SHALL let the deployment configuration set the memory limit of the hub, PostgreSQL, Garage, Ollama (managed) and the converter, the processor count of the converter, and PostgreSQL shared buffers, each with a conservative default, and SHALL refuse a converter memory limit that leaves no room for a conversion.

#### Scenario: Limits reach the services
- **WHEN** a memory limit or the converter processor count is set
- **THEN** the rendered service definition applies it to that service only

#### Scenario: Converter memory too small
- **WHEN** the converter memory limit is below 3 GiB
- **THEN** the configuration check fails and names the setting

### Requirement: Install directory from the host command's location
The system SHALL use the directory that holds the host command wrapper as the install directory, SHALL accept an explicit override, and SHALL use /opt/knowledge-hub only when neither applies.

#### Scenario: Install under another directory
- **WHEN** the export is unpacked under /srv/tkcs/knowledge-hub and the wrapper there runs without an override
- **THEN** every path the command uses is below that directory

### Requirement: One release operation
The system SHALL release the product with one operation that resolves or publishes every component image, writes the resolved references into the product image, tests the installed product with those references, and publishes the release only as its last step after one approval; it SHALL never replace a published release and SHALL need no change to the repository after the operation starts.

#### Scenario: Dry run publishes nothing
- **WHEN** the release operation runs as a dry run
- **THEN** it builds and tests the product and pushes no image, creates no tag and publishes no release

#### Scenario: Failed release is not published
- **WHEN** any step of the release operation fails or the operation is interrupted
- **THEN** no release of that version is published, and running the operation again on the same commit reuses the component images that were already approved

#### Scenario: Published version is not replaced
- **WHEN** the release operation runs for a version that is already published
- **THEN** it stops before building anything

### Requirement: Picture descriptions reach only a local model through a gate
The system SHALL send picture descriptions requests from the converter only to a gate on an internal network. The gate SHALL hold the model credential, build the whole request from the configured model and prompt, accept only an image from the converter, allow one request at a time, follow no redirect, and refuse a destination that resolves to an address outside private address ranges. The deployment configuration SHALL refuse the feature without an address, a model and at least one group.

#### Scenario: Public destination refused
- **WHEN** the configured endpoint resolves to a public address
- **THEN** no picture is sent and the outcome is recorded as a forbidden destination

#### Scenario: Converter has no way out
- **WHEN** picture descriptions are enabled
- **THEN** the converter is attached only to internal networks and holds no model credential

#### Scenario: Missing group list
- **WHEN** the configuration enables picture descriptions without a group
- **THEN** the configuration check fails

### Requirement: External networks for the hub
The deployment configuration SHALL allow the hub service, and no other service, to join operator-owned internal Docker networks under stable aliases, and the product SHALL never create or delete those networks.

#### Scenario: Attachment survives recreation
- **WHEN** the hub container is recreated
- **THEN** it is reachable again under the alias with no manual step

#### Scenario: Unusable network
- **WHEN** a listed network is missing or not internal
- **THEN** the command fails with a message that names it, before any service stops

#### Scenario: No networks listed
- **WHEN** no external network is listed
- **THEN** the rendered configuration is as before

#### Scenario: Metrics stay protected
- **WHEN** a neighbour on the network reads the metrics without the token
- **THEN** the answer is 401

#### Scenario: Neighbour with the same service name
- **WHEN** a container on the external network carries the name of one of the hub's own services
- **THEN** the hub still uses its own service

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

### Requirement: Stop grace of the hub services
The system SHALL give the public and the local hub service of the product a stop grace of 100 seconds, longer than the hub's own shutdown limit, so that a stop from outside lets a running job finish.

#### Scenario: Grace above the limit
- **WHEN** the compose bundle is read
- **THEN** the stop grace of both hub services is longer than the 90 seconds after which the hub leaves by itself

### Requirement: Interfaces per instance
The deployment configuration SHALL switch the browser application, the read page and the MCP endpoint separately under `hub` and under `local_hub`, SHALL refuse an application or read page of the hub without its public URL and sign-in settings and an enabled `local_hub` with all three off, and SHALL configure the browser session key and the review login only where the instance needs them. Without a value the hub's read page SHALL follow the hub's application.

#### Scenario: Session key and review login follow the switches
- **WHEN** an instance has its application or read page on
- **THEN** it is configured with the browser session key, and with the review login only when its application is on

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

### Requirement: Enhancement services are optional and separated
The system SHALL offer the enhancement converter and its gate as optional services that are off by default. They SHALL share no network and no credential with the native converter and the picture gate, and only the gate SHALL reach the approved endpoint. Rendering SHALL refuse an incomplete or public route.

#### Scenario: Disabled
- **WHEN** enhancement is not enabled in the deployment configuration
- **THEN** no enhancement service is started and no setting of the hub changes

#### Scenario: Separation
- **WHEN** enhancement is enabled
- **THEN** the two converters share no network, and the token of each service is refused by the other

#### Scenario: Endpoint check
- **WHEN** an operator runs the enhancement check
- **THEN** a synthetic page is sent, the model and the document markup are checked, and only the result is stored

### Requirement: Backup covers all processing results
A backup and its restore SHALL keep recognitions, assessments, indexes, candidates, promotions and the queue consistent with the published documents.

#### Scenario: Restore
- **WHEN** a backup with candidates and a rolled back promotion is restored
- **THEN** search, history and rollback work as before the backup
