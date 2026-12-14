## Why

A release of the product cannot pin its converter today: the converter is published by a separate operation, and its registry digest has to be committed back to the repository and merged before the product release can carry it. The source tree holds a null digest, so a release made from it cannot enable the converter. Knowledge Hub is one product and is released with one operation.

## What Changes

- The repository keeps only the declarative definition of the converter (its build inputs, platforms and Docling version); the registry digest, the fingerprint of the build inputs and the source commit become release metadata that the release operation generates and the product image carries, never committed.
- One release operation resolves the converter by the fingerprint of its build inputs, reuses an approved image when the inputs are unchanged and builds, self-tests and pushes a new one otherwise, then builds and tests the product with the resolved metadata and publishes the release as its last step after one approval.
- A dry run builds and tests and publishes nothing; a failed or interrupted release never appears as published and can be retried; a published version is never replaced.
- The component listing names the source commit, the converter digest and the converter fingerprint.
- The requirement that a converter change needs a new converter version is dropped: identity comes from the fingerprint and the digest.

## Capabilities

### Modified Capabilities

- `distribution`: the converter pin comes from generated release metadata, reuse by fingerprint, and the one release operation.

## Impact

The distribution metadata (`versions`, the component definition, the generated release metadata), the release workflow (applied by the owner), the converter publishing workflow (removed), the CI converter job, the upgrade hint of `khctl`, the CI distribution script and the release and deployment guides.
