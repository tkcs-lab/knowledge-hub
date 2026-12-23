## Why

A person's group membership is enough today to read that group's knowledge through any connected frontend, including cloud models. Some knowledge must be readable only where inference and history stay local.

## What Changes

- A group can be marked local-only. A hub process has a trust zone, public or local, and serves local-only groups only in the local zone, enforced in the application and in the database.
- A second hub instance on a private address serves the local zone to administrator-registered confidential OAuth clients.
- Classification changes and moves out of a local-only group need an explicit flag.
- The product ships an isolated Open WebUI profile.

## Capabilities

### New Capabilities

- `trust-zones`: the classification, the zone and what they enforce.

### Modified Capabilities

- `oauth-server`: registered confidential clients and the local zone's metadata.
- `admin-cli`: client commands and the declassifying move.
- `distribution`: the local instance.

## Impact

Configuration, database (migrations 0026 and 0027), OAuth, review, panel, distribution bundle, documentation. Nothing changes until a group is marked.
