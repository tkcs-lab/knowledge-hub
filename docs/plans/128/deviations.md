# Deviations: kh-confidentiality

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-zone-config

- None.

## p2-zone-database

- review: kh group remove does not yet clear kh.document_moves rows of the removed group, as it does record_moves; handed to p3-zone-setup.

## p3-zone-setup

- None.

## p4-zone-callers

- None.

## p5-zone-transactions

- worker: A pending proposal whose document group is archived or missing from the config no longer appears in the review queue: the approver checks now use is_served on the document's own group.

## p6-local-clients

- pending

## p7-client-cli

- pending

## p8-move-and-audit

- worker: A document move's audit row gets declassify from kh.move_document, which reads only kh.groups: a group marked local-only in kh.yaml but not yet applied by kh setup needs --declassify, yet its audit row lacks the flag.

## p9-panel-visibility

- worker: Implementation and tests were written together, not failing tests first.
- review: As briefed, dataset column choices are not masked on the public panel; a local-only dataset's choice values stay visible to admins. For the final review.

## p10-local-instance

- pending

## p11-bundle

- pending

## p12-canary-matrix

- pending

## p13-consumer-profile

- pending

## p14-retirement

- pending

## Final review

- pending

## Finishing

- pending
