# self-contained-distribution

## Why

Issue #112: the hub ships as one self-contained product (hub, PostgreSQL with pgvector, Ollama, Garage) with one setup,
one configuration entry point, one start and stop, one upgrade, one backup and restore and one status, instead of an
example compose file that the infrastructure repository completes.

## What Changes

- New part def `Operations::Distribution`: the compose bundle and `khctl` shipped in the hub image, deployment
  configuration rendering, generated internal secrets, the Garage bootstrap, full backup and restore, upgrade and status.
- `Distribution` depends on `AdminSetup` (it runs the setup steps), `Adapters::Persistence` (dump, restore, migration
  head) and `Adapters::EmbedBlobs` (object copy and the bucket probe).

## Impact

The hub image gains package data (the bundle) and a `kh distribution` command group; the serving app and the panel do
not import it. PostgreSQL, Garage and Ollama run their pinned upstream images.
