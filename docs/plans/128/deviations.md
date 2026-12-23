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

- worker: The migration and code were written before the new test file, not tests first.
- retry: Blocked once: deploy/rollback-0006.sql had to drop the two new functions; sent back to add the two lines.
- scope: scope: deploy/rollback-0006.sql (the plan edit list omitted the rollback script a new database function requires).
- review: The local token and revoke routes use private helpers of the pinned mcp==2.3.0 SDK; an SDK upgrade must check them.

## p7-client-cli

- worker: kh client accepts --by on rotate and revoke as well as create, and revoke deletes the client row along with its tokens.

## p8-move-and-audit

- worker: A document move's audit row gets declassify from kh.move_document, which reads only kh.groups: a group marked local-only in kh.yaml but not yet applied by kh setup needs --declassify, yet its audit row lacks the flag.

## p9-panel-visibility

- worker: Implementation and tests were written together, not failing tests first.
- review: As briefed, dataset column choices are not masked on the public panel; a local-only dataset's choice values stay visible to admins. For the final review.

## p10-local-instance

- worker: The worker did not rerun the full suite on its final commit; the orchestrator ran it on the merged tree.

## p11-bundle

- retry: The worker stopped on the account usage limit and was resumed after the reset.
- review: The khctl line-count test limit was raised from 560 to 600 (the script stood at 559 lines; main has since raised the limit to 640).

## p12-canary-matrix

- worker: Tests were written with the fixtures, not as failing tests first: the product code already enforced the zone.
- retry: The worker stopped on the account usage limit and was resumed after the reset.

## p13-consumer-profile

- review: Plan 3.8 forwards the gateway to HUB_PRIVATE_HOST, which is also the gateway alias, so it forwarded to itself. It now forwards to a separate required HUB_UPSTREAM.
- review: check.sh also makes a verified HTTPS request to the hub (/.well-known/oauth-authorization-server); a TCP connect alone passed with the loop.

## p14-retirement

- worker: Two spec scenarios were added from earlier deviations before the archive; no failing tests were written first because the phase changes only docs, spec and model.

## Final review

- review: merge-main: main (PR 132) was merged before p14, not at the final review, so the retirement phase works on current main.
- worker: merge-main: without a loadable kh.yaml the public panel masks every dataset title, description and column label (fail closed; plan 128 does not cover the case).
- review: merge-main, open: a public-panel admin can still pick a local-only group as a dataset audience; group names are company-wide and the plan says no more.
- review: merge-main, open: an n8n stack on an external hub network cannot reach knowledge-hub-local, which joins no external network.
- final: A dataset audience change could move a local-only dataset to a public group with no declassify step (blocking; fix-1).
- final: The spec scenario "Proposal of an unserved group is not listed" had no test (blocking; fix-2).
- final: merge-main-2: main (PR 133, picture descriptions) was merged; a local-only group is never described, whatever endpoint is configured, with no opt-in (fail closed; plan 128 does not cover it).
- final: merge-main-2: the panel drops described_images of local-only renditions, beyond the plan list of masked fields.

## Finishing

- final: fix round: 20 fixed, 6 declined
- final: fix round: kh.move_document has a new five-argument form that takes the kh.yaml marks; the three-argument form stays as a wrapper, where the plan replaced the function in place.
- final: fix round: in the local zone the HTTP embedding provider embeds nothing, queries included, which is stricter than the plan (marked groups only).
- final: fix round: check.sh also needs LAN_PROBE_HOST in the env file and probes the Docker host, a LAN host and a DNS lookup, beyond plan 3.8.
- final: fix round: closes two earlier open items: public panel column choices are masked, and local-only groups are no longer offered as dataset audiences.
