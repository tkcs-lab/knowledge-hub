## ADDED Requirements

### Requirement: Converter settings
The system SHALL turn document processing on only when `KH_CONVERTER_URL` and `KH_CONVERTER_TOKEN_FILE` are both set, SHALL refuse to start when only one of them is set, and SHALL refuse a converter URL that is not http or https.

#### Scenario: Converter URL without token file stops start-up
- **WHEN** `KH_CONVERTER_URL` is set and `KH_CONVERTER_TOKEN_FILE` is not
- **THEN** the hub exits with a settings error naming both settings
