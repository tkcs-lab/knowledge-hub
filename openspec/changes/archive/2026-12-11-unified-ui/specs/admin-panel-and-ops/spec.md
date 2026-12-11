## ADDED Requirements

### Requirement: Admin application served by the panel
The system SHALL serve the administration build of the unified application from the panel at its own public URL, with the same branding as the hub, SHALL serve its hashed files under /assets/ without a session and every other page path only to a signed-in administrator, and SHALL serve no page of the old panel.

#### Scenario: Administrator opens the admin application
- **WHEN** a signed-in administrator requests /groups on the panel
- **THEN** the panel answers 200 with the admin application page

#### Scenario: Asset without session
- **WHEN** a browser without a session requests a file under /assets/
- **THEN** the panel answers it without redirecting to the sign-in

### Requirement: Admin operations are audited
The system SHALL store one event in kh.audit_events for every operation the panel runs, with action admin_op, the administrator as actor, the operation name as target and the argument names, dry-run flag and exit code as detail, never argument values.

#### Scenario: Label added
- **WHEN** an administrator applies label.add
- **THEN** an audit event admin_op with target label.add and the exit code is stored

### Requirement: Processing, key, audit and usage reads
The system SHALL answer administrators the renditions with state, quality, diagnostics and versions but no content, the hub keys with id, name, group, tools, policy, expiry, last use and revocation but no secret hash, the audit events filtered by time, action and target, and usage as counts per day and kind with no query text and no searcher hash, and SHALL offer the operations documents.reprocess and key.revoke through the allowlist.

#### Scenario: Failed renditions listed
- **WHEN** an administrator requests GET /api/renditions?state=failed
- **THEN** each item carries the reasons and no extracted text

#### Scenario: Usage without query text
- **WHEN** an administrator requests GET /api/usage
- **THEN** no item carries a query text or a searcher hash
