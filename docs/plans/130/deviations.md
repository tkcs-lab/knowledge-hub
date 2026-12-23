# Deviations: picture-descriptions

Written by the implement orchestrator after each phase merge; workers never edit this file.
Every deviation from the plan is listed under its phase. "None." means the phase followed the plan.

## p1-describe

- worker: The Docling-specific parts (picture description metadata and the markdown export with the marker) are untested against real Docling, which is not installed here; they sit behind a lazy import and a hook that tests replace.
- review: Choices the plan left open: gate statuses other than 200 and 502 are recorded as upstream_status; a repeated image costs no request and does not count toward max_pictures; a truncated or empty answer counts toward the two consecutive failures.

## p1b-wiring

- review: While describing, the native answer already has picture image data stripped from the stored document, which keeps the fallback answer small.
- worker: The PNG self-test and the convert-image CI job have not run yet: the layout model and tokenizer cannot be downloaded here. The PowerPoint path was checked with real Docling and a stand-in chunker.

## p2-gate

- review: Choices the plan left open in the gate: KHG_TIMEOUT_SECONDS is bounded to 1 to 600 and KHG_MAX_OUTPUT_TOKENS to 1 to 65536; a malformed Content-Length answers 400; an upstream response without usage counts is bad_response.

## p3-distribution

- retry: Sent back once: the required test that an upgrade over existing volumes creates the gate token was missing; added.
- review: kh-vlm-gate was also added to the KH_SERVICES list in distribution status, and the converter joins the internal vlm network and mounts the gate token even when the feature is off.

## p4-hub-job

- None.

## p5-retry-rollback

- review: Plan gap, implemented as written: after a successful retry, turning the feature off and on again and reprocessing restores attempt 0 without descriptions (the pick rule skips superseded renditions), and --retry-incomplete does not select the document.
- worker: kh reprocess refuses --retry-failed together with --retry-incomplete with exit 2; the plan says nothing about combining them.

## p6-answers

- review: A section answer of get_doc carries ai_generated_content only for processed documents; a native document has no such field.

## p7-web

- worker: Two mock fixtures outside the edit list (web/src/shared/mocks/hub/search.ts and document.ts) got the new API fields; DocumentPanel.tsx was not edited.

## p8-docs-retire

- worker: The document-indexing spec got two more scenarios and the flag exclusion before archiving, to record the p5 deviations.
- worker: CHANGELOG entries 0.1.0 and 0.1.1 were merged into one section to stay within 400 lines.

## Final review

- final: Blocking: clean_answer removed the AI markers before normalising whitespace, control characters and HTML, so a variant could rebuild the end marker; sent to a fix worker.
- final: Blocking: the MCP client docs (ai-consumption.md, open-webui.md) lacked ai_generated, ai_generated_content and the new instruction sentence; sent to a fix worker.
- final: The fix for the second blocking finding changed docs/architecture/ai-consumption.md and docs/guides/open-webui.md, which no phase had listed.

## Finishing

- final: main moved during the final review (PR 132, plan 131); merged as fix-3. The converter now reaches the gate as kh-private-vlm-gate and both gate names are reserved hub.networks aliases, which the plan did not have.
- final: Scope: fix-2 changed docs/architecture/ai-consumption.md and docs/guides/open-webui.md, outside the retirement phase list; accepted.
- final: Fix round added behaviour the plan did not have: kh distribution render now refuses a picture description group that kh.yaml does not define.
- final: Fix round: once the describe step has stopped or run out of time no picture is rendered, so a repeat of an already described picture is no longer given that description.
- final: Fix round: square brackets in a model answer become round brackets, so no look-alike of a marker survives.
- final: fix round: 15 fixed, 7 declined
