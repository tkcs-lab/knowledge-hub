## ADDED Requirements

### Requirement: Application branding and facets in kh.yaml
The system SHALL accept an optional `ui` section in kh.yaml with `branding` and `facets`, SHALL refuse an invalid colour, theme, branding file name or a facet prefix that no defined label starts with, and SHALL use the built-in defaults when the section is absent.

#### Scenario: Bad colour refused
- **WHEN** kh.yaml sets ui.branding.primary_color to "blue"
- **THEN** loading the config fails naming ui.branding.primary_color

#### Scenario: Unsafe branding file name
- **WHEN** kh.yaml sets ui.branding.logo to "../kh.yaml"
- **THEN** loading the config fails naming ui.branding.logo

#### Scenario: Defaults without a ui section
- **WHEN** kh.yaml has no ui section
- **THEN** the application is named "Knowledge Hub" and shows no facets

### Requirement: Browser session settings
The system SHALL turn the browser application's sign-in on only when KH_PUBLIC_URL, the KH_OIDC_ settings and KH_SESSION_KEY_FILE are set, SHALL require the session key file to hold at least 32 bytes, and SHALL accept KH_SESSION_MINUTES from 15 to 720 with default 480.

#### Scenario: Short session key
- **WHEN** KH_SESSION_KEY_FILE holds 16 bytes
- **THEN** kh serve fails at start with "KH_SESSION_KEY_FILE must hold at least 32 bytes"
