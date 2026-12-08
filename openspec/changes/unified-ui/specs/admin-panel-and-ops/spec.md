## ADDED Requirements

### Requirement: Shared session for the admin API
The system SHALL accept on every /api/ request of the panel the hub's `__Host-kh_session` cookie verified with KH_SESSION_KEY_FILE, SHALL treat the request as signed in only when the cookie is valid and its email is in admins of a kh.yaml read on that request, and SHALL serve the same API under the prefix /api/admin/.

#### Scenario: Administrator through the hub
- **WHEN** the hub forwards GET /api/admin/groups with a valid session cookie of an email listed in admins
- **THEN** the panel answers 200 with the groups

#### Scenario: Valid session of a non-administrator
- **WHEN** the panel receives a valid session cookie whose email is not in admins
- **THEN** it answers 403 with error "forbidden"

### Requirement: Admin operations are audited
The system SHALL store one event in kh.audit_events for every operation the panel runs, with action admin_op, the administrator as actor, the operation name as target and the argument names, dry-run flag and exit code as detail, never the argument values of a person or key.

#### Scenario: Label added
- **WHEN** an administrator applies label.add
- **THEN** an audit event admin_op with target label.add and the exit code is stored

### Requirement: Admin API settings and startup
The system SHALL start the panel with kh panel serve (default port 8081) only when KH_CONFIG_FILE, KH_PUBLIC_URL and KH_SESSION_KEY_FILE are set, and SHALL otherwise print one line to standard error and exit with code 2.

#### Scenario: Config file missing
- **WHEN** KH_CONFIG_FILE is not set
- **THEN** startup fails with "KH_CONFIG_FILE is required" and exit code 2

#### Scenario: Session key missing
- **WHEN** KH_SESSION_KEY_FILE is not set and no dev admin is set
- **THEN** startup fails with "KH_SESSION_KEY_FILE is required"

#### Scenario: Short session key
- **WHEN** the session key file holds fewer than 32 bytes after stripping
- **THEN** startup fails with "KH_SESSION_KEY_FILE must hold at least 32 bytes"

#### Scenario: Dev admin outside dev
- **WHEN** KH_PANEL_DEV_ADMIN is set and KH_ENV is not dev or test
- **THEN** startup fails with "KH_PANEL_DEV_ADMIN is only allowed when KH_ENV is dev or test"

### Requirement: Admin API access gate and headers
The system SHALL answer 401 with error "unauthorized" for /api/ requests without a valid session, serve no page and no static file, leave /healthz public, and add security headers to every response and Cache-Control no-store to /api/ responses.

#### Scenario: API without session
- **WHEN** GET /api/admin/groups is requested without a session
- **THEN** the response is 401 with error "unauthorized"

#### Scenario: No page
- **WHEN** GET / is requested
- **THEN** the response is 404

#### Scenario: Panel health
- **WHEN** GET /healthz is requested
- **THEN** the response is 200 with body ok and no sign-in is needed

#### Scenario: Headers
- **WHEN** any response is returned
- **THEN** it carries Content-Security-Policy default-src 'none', X-Content-Type-Options nosniff, Referrer-Policy no-referrer and X-Frame-Options DENY

#### Scenario: Unhandled error
- **WHEN** a request raises an unexpected error
- **THEN** the response is 500 with error "internal" and no detail

### Requirement: Processing, key, audit and usage reads
The system SHALL answer administrators the renditions with state, quality, diagnostics and versions but no content, the hub keys with id, name, group, tools, policy, expiry, last use and revocation but no secret hash, the audit events filtered by time, action and target, and the usage views, and SHALL offer the operations documents.reprocess and key.revoke through the allowlist.

#### Scenario: Failed renditions listed
- **WHEN** an administrator requests GET /api/admin/renditions?state=failed
- **THEN** each item carries the reasons and no extracted text

## MODIFIED Requirements

### Requirement: Origin check on writes
The system SHALL refuse with 403 and error "csrf" any POST, PUT, PATCH or DELETE request whose Origin header differs from the origin of KH_PUBLIC_URL, whose Sec-Fetch-Site is present and not same-origin, whose content type is not application/json, or whose X-KH-CSRF header does not equal the session's token, and SHALL write one audit log line (time, email, method, path, status) for each accepted write request.

#### Scenario: Foreign origin
- **WHEN** a POST to /api/admin/ops carries an Origin of another site
- **THEN** the response is 403 with error "csrf"

#### Scenario: Wrong content type
- **WHEN** a POST to /api/admin/ops has a content type other than application/json
- **THEN** the response is 403 with error "csrf"

#### Scenario: Missing token
- **WHEN** a POST to /api/admin/ops has no X-KH-CSRF header
- **THEN** the response is 403 with error "csrf"

## REMOVED Requirements

### Requirement: Administrator sign-in
**Reason**: Administrators sign in once in the unified application; the panel keeps no OIDC client of its own.
**Migration**: Register `<KH_PUBLIC_URL>/auth/callback` at the provider, remove the `KH_PANEL_OIDC_*` and `KH_PANEL_PUBLIC_URL` settings and the panel's OIDC client.

### Requirement: Session cookie
**Reason**: The panel verifies the hub's session cookie instead of issuing its own (see "Shared session for the admin API").
**Migration**: Give the panel the hub's KH_SESSION_KEY_FILE; delete the old panel session key secret.

### Requirement: Host header check
**Reason**: The panel is reached only through the hub's forwarder on the internal network; the hub checks the public host.
**Migration**: None; the panel's port is no longer published.

### Requirement: Panel settings and startup
**Reason**: The panel has no sign-in of its own; replaced by "Admin API settings and startup".
**Migration**: Set KH_PUBLIC_URL and KH_SESSION_KEY_FILE for the panel; drop the KH_PANEL_ sign-in settings.

### Requirement: Access gate and headers
**Reason**: The panel serves no page; replaced by "Admin API access gate and headers".
**Migration**: Open the administration pages of the unified application.
