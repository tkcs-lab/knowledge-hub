# Deviations: content-lifecycle

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-deletion-queue

- review: The phase commit message has its Plan-Phase line above a blank line, so git does not read it as a trailer; the merge commit carries it.

## p2-list-and-withdraw

- worker: kh document withdraw refuses more than 500 ids with its own message (exit 2), a text the plan does not give.
- worker: The withdrawn audit event carries the document policy name, which the plan does not name.
- worker: kh document list without --json prints only the item lines, not the next cursor.

## p3-purge

- worker: The lifecycle preview items also carry withdrawn_at, used for blocked_until; it is not part of the digest.
- worker: The no blob store refusal is decided from the S3 endpoint setting before the dependencies are built.
- worker: Two refusals the plan does not give: --resume with ids or a mode flag, and purge with neither ids nor --resume (both exit 2).
- worker: The kh document purge --resume command path itself has no end-to-end test; the queue drain behind it has one.
- final: kh document purge: when a conversion starts between the check and the delete, the refusal reads 'documents: a document is being converted; try again when the job ends' instead of naming the document as plan 3.3 says.

## p4-dataset-delete

- retry: Sent back once: the delete report was printed with sorted keys, against the plan key order; fixed with a test.

## p5-panel-api

- worker: The output cap test uses a 63 character group name, the longest a group name may be; the brief said 64.

## p6-web

- None.

## p7-scenario

- worker: The scenario uses one dataset per audience kind, because a dataset may not mix local-only and shared groups.
- worker: The group removal step checks no audit event, because kh group remove writes none and the plan changes none.

## p8-retirement

- None.

## Final review

- final: the unnamed-document refusal of kh document purge was missing from the p3-purge section; recorded there.

## Finishing

- final: kh document purge now deletes only the queued files of the documents it purges (plan 3.1 and 3.3 drain the whole queue); other entries wait for --resume or kh daily, and objects_pending still counts the whole queue.
- final: No scope drift: every phase stayed inside its touches.
- final: fix round: 9 fixed, 3 declined
