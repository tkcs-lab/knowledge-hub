# Deviations: unreadable-pdf-text

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-text-check

- review: A lone unreadable sign counts as a bullet or icon only when it is within the first 200 characters of its line (a performance bound the design does not name).
- review: An answer with only AI text that the check holds also gets the reason some_unreadable_text.

## p2-old-extractions

- None.

## p3-page-recovery

- conflict: Merged after p4: the converter sends pages.ocr_replaced, which the hub contract refuses until p4 adds it (4 server tests failed with p3 alone).
- worker: The worker could not run the full test suite or the converter pipeline in its container; the full suite ran green after the merge, the pipeline self-test runs first in CI.

## p4-recovery-record

- review: An answer with only AI text does not get the reason recovery_incomplete; it is held as degraded anyway.

## p5-docs-and-retirement

- worker: Shortened the wording of two modified requirements of the archived document-indexing spec (over 500 characters failed spec validate); meaning unchanged.
- retry: Sent back once: the upgrade steps contradicted the hub-first order, and the text_recovered condition was stated too broadly.

## Final review

- final: changes: the unreadable-text check scanned to the start of the line for every unreadable character, quadratic on long lines (integrity.py); fixed by fix-1.

## Finishing

- final: fix round: 0 fixed, 13 declined
- final: Owner decision during the run: the pull request releases 0.12.3 (version and changelog heading), against the plan final check of no new version heading and the separate release pull request.
- final: The fix round was not merged: its AI-description pattern was quadratic on unclosed markers (752 kB took 99 s), so all 13 non-blocking findings stay open. Scope: no file outside a phase.
