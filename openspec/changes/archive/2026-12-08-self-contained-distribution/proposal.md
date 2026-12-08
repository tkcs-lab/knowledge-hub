## Why

Issue #112: Knowledge Hub must ship as one self-contained product (the hub, PostgreSQL with pgvector, Ollama with the
embedding model, Garage) that behaves as a single product for the administrator: one distribution, one version pinning
every component, one setup command, one configuration entry point, one start and stop, one upgrade, one backup and
restore and one status. Today the operator assembles PostgreSQL, the object store, the model pull and the timers.

## What Changes

- The hub image carries the product bundle; one export command writes it to the host, and one host command sets up,
  starts, stops, reports, backs up, restores, upgrades and rolls back the whole product.
- Host settings live in a deployment configuration next to the governance configuration; internal credentials are
  generated as files and kept; external credentials are named when missing.
- The object store is bootstrapped (layout, key, bucket) without manual steps; scheduled maintenance runs inside the
  product.
- Backups hold every document, revision, audit event, key, record, dataset and object, and restore without re-feeding.
- The example compose file and the partial backup script are removed.

## Capabilities

### New Capabilities
- `distribution`: the product bundle, its configuration, setup, status, backup, restore and upgrade.

### Modified Capabilities
- none

## Impact

New command group in the hub image, a host command, one more long-running service (scheduled maintenance), a CI job
that runs the real stack; the reverse proxy, the identity provider and n8n stay outside.
