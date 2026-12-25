## Why

A backup refuses every installation that holds dataset rows: the search record of a row has no stored object by design, and the backup takes its empty reference for a missing one. Releases 0.11.0 and 0.12.0 therefore cannot be backed up or upgraded once a dataset has rows, because an upgrade starts with a backup by the installed release.

## What Changes

- The backup accepts the empty object reference of a dataset row's search record and nothing else. Any other empty reference and any missing object still fail it.
- An installation of 0.11.0 or 0.12.0 can be upgraded by the host command of the new release, which writes the pre-upgrade archive with the corrected check. The archive names the installed release, so the rollback works as before.

## Capabilities

### Modified Capabilities

- `distribution`: the backup's reference check and the upgrade from 0.11.0 and 0.12.0.

## Impact

The backup step, its archive manifest (one added field and, on such an upgrade, one added member; the format number stays), the host command, the distribution CI and the guides. No migration, no change to stored data.
