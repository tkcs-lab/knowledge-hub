## ADDED Requirements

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

## MODIFIED Requirements

### Requirement: Published converter image
The system SHALL pin the converter image of a release by its registry digest in release metadata the product image carries, SHALL publish the converter with the models inside for linux/amd64 and linux/arm64, SHALL reuse an approved converter image whose build inputs are unchanged, SHALL start it when the deployment configuration enables the converter, SHALL report it unhealthy until it answers its info request, and SHALL derive its conversion memory limit from the container limit.

#### Scenario: Enabling needs only configuration
- **WHEN** the deployment configuration enables the converter and the release pins a converter digest
- **THEN** setup pulls that image by its digest and starts it on internal networks only, the convert network and, with picture descriptions enabled, the model gate network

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

