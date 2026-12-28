# Deviations: unified-portal

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-interfaces

- retry: Sent back once: several acceptance scenarios had no test; the worker added them.

## p2-local-hub

- None.

## p3-upgrade

- review: CI script not run against a real 0.12.3 here: no worker or this session ran containers; the pull request CI is its first run.

## p4-classification-api

- None.

## p5-library-marks

- None.

## p6-detail-marks

- None.

## p7-portal-zone-tests

- None.

## p8-docs

- worker: docs/reference/configuration.md was written more compactly than planned (running paragraphs, flow-style policy example) to stay under the 400-line docs test; content unchanged.

## p9-retirement

- worker: Four requirement texts in the merged specs ran over 500 characters after the archive; detail moved into new scenarios in distribution, knowledge-governance and web-ui without changing meaning.

## Final review

- final: Blocking (security): khctl upgrade staged config/kh.yaml with cp as root, which follows a link the panel could plant; fixed in fix-1.

## Finishing

- final: Scope: no phase changed a path outside its list. The fix for finding F11 is in CHANGELOG.md, where the finding asked for it, not in the file it named.
- final: fix round: 13 fixed, 1 declined
