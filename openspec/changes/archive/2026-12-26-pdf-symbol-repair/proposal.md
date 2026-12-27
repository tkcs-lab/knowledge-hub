## Why

Issue #144: a sound Hungarian PDF was held as degraded because a symbol font left private-use codes between the numbers of a table and two hyphens came out as replacement characters. The stored figures did not say which text held them.

## What Changes

- A private-use code of a known symbol font gets the character that font draws.
- A lost or soft hyphen after a letter comes back when the page draws a hyphen at its place.
- A repaired extraction is marked, and the figures of the check say which text, which pages and which scopes are affected.

## Capabilities

### Modified Capabilities
- `document-indexing`: the two repairs and the figures.

## Impact

No migration and no new setting. The converter version changes, so every configuration hash changes and the corpus is converted again. The hub is upgraded before the converter.
