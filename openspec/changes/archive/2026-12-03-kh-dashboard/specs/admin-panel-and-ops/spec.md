## MODIFIED Requirements

### Requirement: Administrator sign-in
The system SHALL let any person sign in through GET /auth/login and GET /auth/callback using an OpenID Connect provider and SHALL grant a session to the verified email that passes the provider checks (allowed domains and hosted domain), whether or not the email is listed in admins of kh.yaml; being an administrator is decided separately and only by that list.

#### Scenario: Login redirect
- **WHEN** a visitor requests /auth/login
- **THEN** the response is a 302 to the provider with a short-lived flow cookie that is HttpOnly

#### Scenario: Not an administrator
- **WHEN** the provider returns an email that is not in admins
- **THEN** the callback grants a session as an ordinary person, who reaches the dashboard pages and none of the administration routes

#### Scenario: Bad state
- **WHEN** the callback state does not match the flow cookie
- **THEN** it answers 400 "invalid request"

#### Scenario: Provider error or missing code
- **WHEN** the provider returns an error or no code
- **THEN** the callback answers 403 "sign-in refused"

#### Scenario: Invalid kh.yaml
- **WHEN** kh.yaml cannot be loaded during the callback
- **THEN** the callback answers 403 "panel unavailable: kh.yaml is invalid"

#### Scenario: Dev admin
- **WHEN** KH_PANEL_DEV_ADMIN is set in a dev or test environment
- **THEN** every request is treated as that administrator without a sign-in

### Requirement: Session cookie
The system SHALL issue a signed session cookie that is HttpOnly, SameSite strict, valid for KH_PANEL_SESSION_HOURS (default 8), prefixed __Host- when the public URL is https, and SHALL re-check on every request whether the email is in admins, so that a person removed from admins keeps their session as an ordinary person and loses the administration routes at once.

#### Scenario: Tampered or expired cookie
- **WHEN** a request carries a cookie with a wrong signature, a wrong purpose or a past expiry
- **THEN** it is treated as not signed in

#### Scenario: Administrator removed
- **WHEN** an administrator's email is removed from admins in kh.yaml
- **THEN** the next request with their existing cookie is treated as an ordinary person and an administration route answers 403 with error "forbidden"

#### Scenario: Logout
- **WHEN** a signed-in client sends POST /api/logout
- **THEN** the response is 204 and the session cookie is cleared

### Requirement: Access gate and headers
The system SHALL answer 401 with error "unauthorized" for /api/ requests without a valid session, answer 403 with error "forbidden" to a signed-in person who is not an administrator for every /api/ path other than /api/me, /api/logout and /api/user/, serve the dashboard page at / even when not signed in, leave /healthz, /auth/login, /auth/callback and /static/ public, and add security headers to every response and Cache-Control no-store to /api/ responses.

#### Scenario: API without session
- **WHEN** GET /api/me is requested without a session
- **THEN** the response is 401 with error "unauthorized"

#### Scenario: Ordinary person on an administration route
- **WHEN** a signed-in person who is not in admins requests /api/groups or posts to /api/ops
- **THEN** the response is 403 with error "forbidden" and nothing is read or run

#### Scenario: Root without session
- **WHEN** GET / is requested without a session
- **THEN** the dashboard page is served and its first call to /api/me answers 401

#### Scenario: Panel health
- **WHEN** GET /healthz is requested
- **THEN** the response is 200 with body ok and no sign-in is needed

#### Scenario: Headers
- **WHEN** any response is returned
- **THEN** it carries a Content-Security-Policy that allows only same-origin scripts and styles and requires trusted types for scripts, X-Content-Type-Options nosniff, Referrer-Policy no-referrer and X-Frame-Options DENY

#### Scenario: Unhandled error
- **WHEN** a request raises an unexpected error
- **THEN** the response is 500 with error "internal" and no detail

### Requirement: Read API
The system SHALL serve to every signed-in person GET /api/me (their email, whether they are an administrator and, for administrators only, the SHA-256 of kh.yaml) and, only to signed-in administrators, GET /api/labels, /api/groups, /api/repos, /api/datasets and /api/pipeline, and SHALL answer 503 with error "config_invalid" when kh.yaml is invalid for the endpoints that read it.

#### Scenario: Me
- **WHEN** a signed-in person requests /api/me
- **THEN** the response holds their email and is_admin, and config_sha256 only when they are an administrator

#### Scenario: Groups and people
- **WHEN** /api/groups is requested
- **THEN** each group lists repo, archived state, slack channel, members, approvers, directory references and stats, and the response lists people by login and email

#### Scenario: Repos
- **WHEN** /api/repos is requested
- **THEN** group repos and technical repos are listed with document counts, last indexed head and indexed time

#### Scenario: Invalid config
- **WHEN** kh.yaml is invalid and /api/labels is requested
- **THEN** the response is 503 with error "config_invalid"
