# processing-profiles Specification

## Purpose
Processing profiles describe how originals are converted, with the option names of the installed Docling. This capability covers discovery, validation, the effective configuration, the identity of each stage and the security policy that no profile can change.

## Requirements

### Requirement: Declarative processing profiles
The system SHALL accept named profiles in kh.yaml that extend a built-in preset or another profile and override options of recognition, serialization, chunking and tokenization by their upstream names, and SHALL choose a profile per content type or per policy without a code change.

#### Scenario: Engine and models change by configuration
- **WHEN** a profile selects another provisioned OCR engine or language, layout model, table model, form option, image scale, serializer or token budget
- **THEN** the next conversion uses it and no code changed

#### Scenario: Option without a field of its own
- **WHEN** a profile sets an upstream option for which the product has no setting
- **THEN** the option is validated, appears in the effective configuration and reaches the conversion

#### Scenario: Name of a built-in profile
- **WHEN** an administrator profile has the name of a built-in preset or of a reference profile
- **THEN** validation fails with the path of the name

### Requirement: Profiles are validated against the installed version
The system SHALL check every key and value of a profile against the option models of the installed Docling and SHALL name the path of each problem. It SHALL refuse unknown keys, unknown kinds, values above a ceiling, engines or models that are not available and pipelines that the content type does not support.

#### Scenario: Misspelled option
- **WHEN** a profile holds a key that the installed version does not know
- **THEN** validation fails with the path of the key, and no conversion runs with that profile

#### Scenario: Unsupported combination
- **WHEN** a profile selects the page image pipeline for an Office document
- **THEN** validation fails and names the content type and the pipeline

#### Scenario: Model that is not provisioned
- **WHEN** a profile names a model or revision that is not in the inventory
- **THEN** validation fails and nothing is downloaded

### Requirement: Options can be discovered
The system SHALL list, for the installed version, the options, kinds, presets, defaults and value schemas per content type and stage, and each closed option with its reason.

#### Scenario: Catalogue
- **WHEN** an administrator asks for the catalogue
- **THEN** it lists every option of the accepted formats, and every closed one says why

### Requirement: Reference configurations are kept
The system SHALL keep the configurations of the earlier experiments as read-only reference profiles with their complete effective options and the source of each value, SHALL mark them as a reference, and SHALL NOT use them as a default.

#### Scenario: Reference profile
- **WHEN** an administrator shows a reference profile, or an upgraded Docling changes a default that it relies on
- **THEN** every effective option is listed with its source, a resolved default is not called captured, and the test suite names each option that changed

#### Scenario: Historical derivation
- **WHEN** a profile extends a reference profile and chooses the table form that the experiment used at first
- **THEN** only the derivation differs and no recognition runs again

### Requirement: The effective configuration is visible
The system SHALL show the configuration that a profile leads to after presets, defaults and pinned revisions, without secrets and addresses, and SHALL store it with each recognition.

#### Scenario: Secrets are not shown
- **WHEN** an administrator shows the effective configuration of a profile that uses the approved route
- **THEN** it names the model and no address, header or key

### Requirement: A profile cannot weaken the security policy
The system SHALL keep addresses, credentials, commands, file paths, plugins, code loading, downloads, remote access and the ceilings in a security policy that only the operator's deployment files set. A profile, a document or an API call SHALL NOT change it.

#### Scenario: Forbidden option
- **WHEN** a profile sets an address, a header, a path, a command, a plugin switch or a code switch at any depth
- **THEN** validation fails with the path and nothing is contacted or loaded

#### Scenario: New upstream option that needs review
- **WHEN** an upgraded Docling brings a text or map option that has no recorded class
- **THEN** a profile that sets it is refused and the test suite names the option

### Requirement: Each stage has its own identity
The system SHALL identify the configuration of recognition, derivation, assessment and index by separate fingerprints that contain what can change the result of that stage and no secret or address. A fingerprint SHALL NOT stand for a result.

#### Scenario: Serializer change
- **WHEN** only the serializer or the token budget of a profile changes
- **THEN** the recognition fingerprint stays the same and the derivation fingerprint changes

#### Scenario: Change of what derivation writes
- **WHEN** the code that writes the Markdown or the chunks changes its output
- **THEN** `DERIVE_VERSION` rises in the same commit, the derivation fingerprint changes and no stored rendition is reused for the new output

#### Scenario: Model behind the enhancement route changes
- **WHEN** the model name, the declared revision or the declared runtime of the approved route changes
- **THEN** the recognition fingerprint of every profile that sends pages changes, no earlier enhanced result is reused for it, and no native fingerprint changes

#### Scenario: Route credential or address changes
- **WHEN** only the key, the token or the address of the approved route changes
- **THEN** no fingerprint changes

#### Scenario: Route model changes during a recognition request
- **WHEN** the approved identity differs from the one in the recognition input the hub resolved
- **THEN** the converter sends no page and refuses with `configuration_changed`, and the job resolves again: a native job at its retry, an enhancement request at its next run (it uses an attempt), which runs under the new identity while attempts are left

#### Scenario: Route model changes after the hub stored the fingerprint
- **WHEN** the identity changes while `kh.profile_state` still holds the old fingerprint and a request carries it
- **THEN** the enhancement run resolves the profile again, runs under the new identity and stores its fingerprint, and a repeated request finds that request instead of a cancelled one

#### Scenario: Unused model changes
- **WHEN** a provisioned model that a profile does not use changes
- **THEN** no fingerprint of that profile changes
