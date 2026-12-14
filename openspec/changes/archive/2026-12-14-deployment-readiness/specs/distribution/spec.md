## MODIFIED Requirements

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

### Requirement: Consolidated status
The system SHALL report one status for the whole product (containers, image versions, database, migrations, setup drift, object store, embedding service and model, chunks embedded with another model, hub and panel health, exposure) as one line per check or as JSON, and SHALL exit non-zero when any check fails.

#### Scenario: Failing component sets exit 1
- **WHEN** one service is not running or not healthy
- **THEN** its check fails and the status exits 1

#### Scenario: Machine-readable status
- **WHEN** the status is asked for as JSON
- **THEN** it answers the product version and a list of checks, each with an id, a status and a detail

#### Scenario: Chunks of another model
- **WHEN** some chunks carry an embedding made with a model other than the configured one
- **THEN** a check named embedding-models warns, names the count, and names the commands that re-embed them

## ADDED Requirements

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
The system SHALL pin the converter image of a release by version and digest in the product, SHALL publish it with the models inside for linux/amd64 and linux/arm64, SHALL start it when the deployment configuration enables the converter, SHALL report it unhealthy until it answers its authenticated info request, and SHALL derive the memory limit the converter applies to one conversion from the container memory limit.

#### Scenario: Enabling needs only configuration
- **WHEN** the deployment configuration enables the converter and the release pins a converter digest
- **THEN** setup pulls that image and starts it on the internal convert network only

#### Scenario: Release without a published converter
- **WHEN** the converter is enabled and the release pins no digest
- **THEN** the configuration check fails and names the setting that takes a custom image

#### Scenario: Image and enabled switch exclude each other
- **WHEN** the configuration enables the converter and also names an image
- **THEN** the configuration check fails

#### Scenario: Converter change needs a version change
- **WHEN** a file the converter image is built from changes without a new converter version
- **THEN** the repository tests fail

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
