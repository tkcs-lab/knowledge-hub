## MODIFIED Requirements

### Requirement: Published converter image
The system SHALL pin the converter image of a release by its registry digest in release metadata that the release operation generates and the product image carries, SHALL publish the converter with the models inside for linux/amd64 and linux/arm64, SHALL reuse an approved converter image whose build inputs are unchanged instead of building it again, SHALL start it when the deployment configuration enables the converter, SHALL report it unhealthy until it answers its authenticated info request, and SHALL derive the memory limit the converter applies to one conversion from the container memory limit.

#### Scenario: Enabling needs only configuration
- **WHEN** the deployment configuration enables the converter and the release pins a converter digest
- **THEN** setup pulls that image by its digest and starts it on the internal convert network only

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

## ADDED Requirements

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
