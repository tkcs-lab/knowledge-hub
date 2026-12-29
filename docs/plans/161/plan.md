# Plan #161: a filled PDF form is judged by what its OCR lost, with its field values and boxes in the text

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** Upgrade the hub, then the converter, then run `kh reprocess` as for any converter update. The stored text of a PDF form then holds its field values, `[x]` or `[ ]` beside each checkbox label (`[unclear mark]` when the file contradicts itself), and `□`, `☒` or `☑` where a box was typed in a Wingdings font. `kh renditions show` lists for each page read by OCR what was lost and why it is held.

**Scope:** It merges before plan 162 and is not released on its own (section 3.7). PDF pages with a broken text layer, form checkboxes and symbol-font boxes on every PDF page, the completeness check of the hub, its figures and one new reason, `signs_unplaced`. The gate for unreadable text (#142) and the table rules (#154) stay as they are. No migration, setting, dependency, model or cloud call is added, and no component changes, so there is no architecture-model change. Every document is converted again.

**Security:** The second renderer now draws form fields of an untrusted PDF. The pinned build has no JavaScript and no XFA. Signs and fields are capped per page, and a cap or a failure holds the document. Figures hold counts, page numbers and reason codes, never text.

**Performance:** Time and memory of the synthetic form are unchanged within run variation. A page with hundreds of boxes takes some seconds more.

**Review focus:**
- A page read by OCR that may have lost one character of a number is held (section 3.2).
- A page passes with few characters when nothing was lost by place, and is held for one lost word (section 3.2).
- Pages that pass today can be held after the reprocess, because their loss was hidden (section 3.2).
- A PDF with form fields and a page that cannot be checked for hidden ones now fails to convert; hidden fields are removed from the copy that is converted (section 3.3).
- Button states are written into the text of sound pages too (section 3.3).
- The private form was not seen: the cause is shown on a synthetic twin and stays likely, not proven (section 2).

## Goal

A person who feeds a filled PDF form gets its values and choices in the text, or a rendition that is held with a reason per page. A complete form is no longer held because of the lines people write on, and a page that lost a sentence no longer passes because of its high count. Issue: https://github.com/tkcs-lab/knowledge-hub/issues/161 (follow-up of #142, #144 and #154).

The issue's acceptance criteria and where this plan answers them:

| Criterion | Answer |
|---|---|
| Cause explained with evidence and uncertainty | 2.1 to 2.3 |
| Fixtures show values and symbols kept or held | 3.5 |
| Loss not hidden by counts, harmless differences not held | 3.2 |
| Coherent text and chunks, no regressions | 3.1 and 3.5; page numbers of chunks rest on the existing self-test checks |
| Per-page counts and reasons, bounded and measured | 3.2 and 3.6 |
| Field value with its label | **not met by this plan** for values the converter stores apart from their labels; owned by plan 162 (section 3.7) |
| Private acceptance by the owner | open until ma1, on the combined release |
| Limitations documented | Risks and open questions |

## Current state

Measured on 2026-12-29 with the released converter image of 0.13.1 on synthetic PDFs. The confidential original was not seen and nothing of it is in this repository.

### 2.1 How the two page lists of the issue fit together

- `unreadable_pages` is judged by the hub on the final text (`processing/integrity.py`). `text_recovery.pages` lists the pages whose layer Docling dropped (`worker._page_numbers`). Both count from 1; there is no shift.
- Docling drops a layer from 3% unreadable characters on. Five U+FFFD in thousands of characters stay far below, so page 1 keeps its layer and its five characters are found. Page 2 is dropped as a whole, so none is left there to find, and only the count of characters can speak.
- A page also counts as an OCR page when text clusters lie over its pictures.
- A synthetic twin gave the same pattern: page 1 with 5 U+FFFD, page 2 with 1,682 characters before and 657 after (0.39), `recovery_incomplete`. In the twin only page 2 is in the list of OCR pages.

### 2.2 What is wrong

| Finding | Evidence (released converter) |
|---|---|
| **Lines to write on are counted as text.** `quality._text_recovery` holds a page below 0.7 of the old characters | Underscores: 495 of 1,395 (0.35), every word read, held. The issue's figures show two thirds of page 2 as neither letters nor digits |
| **Dotted lines make the OCR invent text** | `cecee cece eeeeceeceeceeeeseesee` in the stored Markdown |
| **Form fields are not drawn.** `pdf_backend.pdfium_page` opens the file without `init_forms()` | Nine filled fields missing, 309 of 434 characters (0.71): **passes** |
| **A lost sentence passes** | 229 of 274 characters (0.84), eleven words gone |
| **Button states are nowhere in the text**, on sound pages either | `Smoker Yes No`, and a stray `✔` at the end of the page |
| **Boxes of Wingdings 2 without a character map** become letters; `text_repair` knows private-use codes only | `£ Letter by post`, `T Letter by email`, `R Copy to the agent` |

So the ratio is wrong in both directions. Lowering it would hide the losses; raising it would hold more complete forms.

### 2.3 What stays uncertain

That lines, missing field values or both hold the private page is likely from its counts and its list of fonts, not proven. Only the owner's run (ma1) can tell, and its new figures say which it is. The document may stay held; then it names a reason per page.

## Design

The code is [`code.patch`](code.patch) beside this file: one patch against `main` at 7111239 with the converter, the hub, the tests, the generator of the synthetic form and the docs. Workers apply their own paths from it (manifest). They write no code of their own.

### 3.1 What was run

- The whole repository suite on 7111239 with the patch, in parts side by side: unit 2,807 passed, 8 skipped; integration 1,355 passed, 1 skipped, 1 failed. The failure, `test_lifecycle_scenario.py::test_cleanup_of_the_evaluation_groups_end_to_end`, comes and goes with the machine's load, on unchanged `main` too.
- `npm --prefix web run verify`: passes, 222 tests.
- Every check of the converter self-test, in the released converter image with only `kh_convert` replaced: all eight pass.
- Not run: the image build from this tree, arm64, the CI workflows, real documents.

### 3.2 Completeness by place (`kh_convert/recovery.py`, `processing/quality.py`)

A broken layer has wrong characters in the right places. Before the OCR, `PageBackend.study` notes every visible glyph with its box. After it, `recovery.coverage` counts the glyphs whose middle lies in no OCR box. A box is grown by 2 points up and down, and by 2 points to the sides, but only 0.5 for a flat glyph, so a lost minus or decimal point beside read digits counts. A box that covers more than twice as many glyphs as it returned characters, plus 2, covers none: a frame read as one stroke says nothing about the words under it. A box that holds more characters of a form field than it returned lost the rest: on a ruled line the box takes in the rule and so covers a minus it did not read.

- **Fill.** Four or more equal, adjacent glyphs whose ink is at most a fifth of the glyph box are a line to write on. They are not text, and they are painted white in the OCR's picture, so nothing is invented. Characters of a form field are never fill. What a value's ink leaves of such a run, fewer than four flat glyphs, is no text either.
- **Words** are cut by the gaps between glyphs, because the text cannot say where a word ends.
- **Answer.** `pages.ocr_replaced[]` gets an optional `figures`: `text`, `lost`, `words`, `lost_words`, `lost_single`, `fill`, `field`, `field_lost`, `field_hidden`, `pictured`, `signs`, `signs_unknown`, `lost_numbers`. All are counts.
- **Decision (hub).** A page is incomplete for one of these reasons; the thresholds are in the hub, not in the converter:

| Reason | Rule |
|---|---|
| `words_lost` | any word lost two or more characters, or lost one-character words are over 1% of the words, or lost characters over 1% of the text |
| `field_lost` | any character of a form field was not read, or a filled field without glyphs holds no OCR box |
| `numbers_lost` | `lost_numbers` above 0, whatever the share of the page |
| `signs_unknown` | a glyph of a symbol font that no evidence names |
| `text_in_picture` | over 1% of the text lies in what the layout model calls a picture; it is not in the output and also counts as lost |
| `few_characters` | OCR characters below 0.7 of `min(chars_before, text)` |
| `nothing_read`, `layer_unknown` | as today: nothing after, or no count before |

- **Numbers have no tolerance.** A box that returned a digit, or covers a glyph the layer reads as a digit or one of `% ‰ + - − – ±`, must return as many characters as it covers glyphs. A glyph no box covers counts when it stands beside a box with a digit, is such a character, or is a single unreadable character that does not start a line as a bullet does. What was read inside a picture counts whole. A box covers a glyph here only closely (0.15 of its height), because at 6 pt the word count's margin takes in the next digit. A digit or sign **read as another character** (`7%` as `79`) is not found.
- **Leaders.** Only flat marks with the same ink as the leader are leaders: a minus or a comma after a row of dots stays text, and so does a flat mark between two other glyphs.
- **Checked for false holds:** synthetic pages of amounts with a damaged map at 8 and 11 pt, with and without dotted leaders, report 0 lost numbers. The same page at 6 pt reports 3 where the OCR read `0.5 %` as `05%` and `+3.1 %` as `43.199`.
- **Limits.** A page with more than 20,000 glyphs to compare (all native glyphs of a page read by OCR, the field glyphs of a sound page), or one that takes the document past 200,000, is not compared and counts in `unplaced`, so it is held. A page's glyphs are dropped once its figures exist. The comparisons of glyphs with boxes and cells are indexed by place.
- Without `figures` (an old converter, or a page that could not be studied) only the last three rules apply, against `chars_before`, as today.
- `quality.metrics.text_recovery.by_page` holds the figures and reasons of up to 20 pages, incomplete ones first. `kh bench-processing` writes `text_recovery` too, so a baseline and a candidate can be compared without text.
- The state logic is unchanged: `recovery_incomplete` holds the rendition, and a held or failed one never replaces the active one.

**Rejected:** a lower ratio (hides losses); removing suspicious characters before counting (same); comparing the texts (the old one is damaged); Poppler as a third renderer (pypdfium2 draws the fields and is already pinned); Docling's `extract_form_fields` (a separate list, not the text at its place).

### 3.3 Fields and buttons

- `PdfBackend.pdfium_page` calls `init_forms()` once after opening the file. PDFium then draws the fields; the pinned build runs no JavaScript and no XFA. Only the OCR gets the picture with fields. The layout model gets the page without them, as today (`_without_fields`): with many boxes drawn it takes a form for one picture and its text is lost.
- **One module decides what a widget is:** `kh_convert/form_evidence.py`. PDFium takes a button's state from its appearance (`/AS`) alone and never reads the field value (`/V`): a box with `/V /Off` and `/AS /Yes` counts as checked there (probed in the released image). The parser gives `/V`. A state is definite only when value, appearance and PDFium agree; for a radio group an unselected button also needs the value to name another button of the group. Anything else is `unclear`, also a `/V` that cannot be read, an appearance that is one drawing for every state, and buttons without a name that would have to vouch for each other. It is written `[unclear mark]`, counts as `unplaced` and holds the document.

| `/V` | `/AS` | PDFium checked | Written |
|---|---|---|---|
| on | the same on state | yes | `[x]` |
| `Off` or none | `Off` | no | `[ ]` |
| `Off` or none | on | yes | `[unclear mark]` |
| on | `Off` (no other button of the group has it) | no | `[unclear mark]` |
| any | no appearance state, or a state the file has no appearance for | no | `[unclear mark]` |

- **The file's evidence is final.** No later step that looks at the picture changes it: a square drawn under a button is not read as a box of a table (`table_marks`), a cell that holds a sign keeps it, and a checkbox the layout model guessed around `[unclear mark]` becomes plain text. A button with no appearance at all, whose value and state agree, stays definite: PDFium draws one on load and the file says the state twice.

- **Incomplete evidence fails closed** (owner's condition of the approval). Neither PDFium nor the parser's widgets show a `/V` held by a parent field: a group whose parent holds `/V 1234`, `true`, an array or an empty string read as `[ ]` (probed). The raw field tree, read once by docling-parse (`get_annotations().form`), does show it, and `form_evidence.field_tree` checks it.

| Case | Result |
|---|---|
| A `/V` of the wrong type, own or inherited, or a child's that differs from its parent's | button `[unclear mark]`, text or choice field held |
| A widget with a parent whose field is not in the tree | the same |
| Any button of a named group unclear, or two values in the group | every button of the group `[unclear mark]` |
| A widget only the parser lists | held; its text is left out, as it may be hidden |
| A widget in an optional content group that the flags show | not converted (it may be switched off); held |
| A file with form fields and a page or widget that cannot be checked or removed (also a wrong page count) | the conversion fails; a file without form fields converts as before |
| More widgets of a name at a place than the tree has there, one of them inheriting or a button | the name is not trusted: `[unclear mark]`, held |
| A button outside the tree whose name is used elsewhere; two values or two on-states of a field anywhere in the document | the same |
| A filled field or ticked button of the tree that no page lists | held |
| A visible button or a filled text or choice field only PDFium lists | held |
| PDFium reads a text or choice value the parser does not give (a value stored as a stream) | held |
| The annotations or the tree cannot be read in full, more than 1,000 widgets, the glyph limit, any failure of this step | no field text of the page at all; held |

  A `/V` that is `null` or points to a missing object is no value, as the PDF format defines it. When the tree of a document cannot be read, every page with a form is held.

- **Hidden fields are removed before anything reads the file.** A field draws outside its own place, the parser does not say which field drew a character, and the page picture that OCR reads shows them. So a document with a widget that is hidden or in optional content is converted from an in-memory copy without those widgets (`form_evidence.without_hidden`, made with PDFium and verified; the stored original is not changed): text cells, page pictures and OCR. Only the form evidence reads the original. A removed optional-content widget that the flags show holds the document. When the copy cannot be made, the conversion fails. Other documents are read as they are.

- Hidden, invisible and no-view fields are found by their flags, so their values are in no output, on sound pages too. What the parser lists and PDFium does not is judged by place, with PDFium's coordinates (`form_evidence.read`): the parser joins the text of neighbouring fields into one line, so each line is judged by the field characters in it, and one that stays although such a widget wrote in it holds the document.
- **Sound page** (`PageBackend._add_signs`): the check mark of the button's own appearance is taken out, a line with the button inside is split at its words, and the sign is written into the text beside it (at most 1.5 heights away; the right side first). When the words do not add up to the line, the sign stands before the line and counts as `unplaced`.
- **Page read by OCR** (`SignsPipeline`, a step after Docling's OCR stage): signs are painted white for the OCR. The words around a sign become one cell, because Docling orders single OCR words by column and would part `[x]` from `Yes`. The table stage still gets single words. OCR boxes that touch a sign and hold no glyph of the layer are pieces of its frame and are dropped.
- `text_repair` gets `buttons` and `unplaced`. Any `unplaced` holds the rendition with the new reason `signs_unplaced`; a failure or a cap (1,000 buttons or signs, or 2,000 raw symbol codes, of a page) counts there too, and so does a sign that an OCR word covers.
- A checkbox label that the layout model guessed is dropped where the text has the sign from the file (`worker._settle_checkboxes`), so two answers cannot disagree.

**Rejected:** reading the state from the picture (the file states it); invisible cells kept by Docling (they land at the end of a text block); painting signs white for the layout model (it then finds a false picture beside a table).

### 3.4 Boxes typed in a symbol font

A character that has only the name of its WinAnsi code (`enc_name` is `/WinAnsiEncoding`) in Webdings or Wingdings 1 to 3 is the raw code, so `text_repair.symbol` names it. `Symbol` is left out: its codes have names of their own. In a line the n-th occurrence of a letter belongs to the n-th glyph with it, and nothing changes when the numbers differ, so `T Travel` becomes `☒ Travel`. It counts as `symbols` and gives the mark `text_repaired`.

### 3.5 Synthetic form and tests

`scripts/make_form_pdf.py` writes `src/kh_convert/selftest-form.pdf` (three pages, no embedded or licensed font, invented data):

| Page | Released converter | This change |
|---|---|---|
| 1, broken: lines, five filled fields, a hidden field, boxes | 412 of 627 characters, held; no value, invented text, `£ T R` | 334 read, 270 fill, 0 lost, complete; all values and signs |
| 2, sound: yes/no buttons, two pairs inside one text run | no state, stray `✔` | `Smoker [x] Yes [ ] No` |
| 3, broken: one sentence nearly white | 229 of 274, passes | 11 words with losses, held with `words_lost` |

The two `Smoker` buttons are one radio group whose parent field holds `/V`, so the real converter reads an inherited value; a second copy with `/V 1234` on the parent reads `[unclear mark]` twice and is held. A third copy moves the hidden field's drawing onto a visible field and must not show its value.

`selftest.check_form` compares text, chunks and figures with the real converter in CI on both architectures. The hub test publishes page 1's figures, then feeds those of page 3 and proves that the published text stays. The check of page 1 allows no word outside the known text, in any order of the blocks; it was run against the output of the released converter and reports its invented text. `check_form` also asserts that each field value stands in a chunk of page 1, that the hidden value is in no chunk, and that a copy with one contradicted button (`/V /Off`, `/AS /Yes`) reads `[unclear mark]` and holds the document.

**End to end.** `tests/integration/test_form_retrieval.py` sends the converter's recorded answers (`tests/fixtures/form/`, the first two pages) through the hub to MCP `search` and `get_doc`: values and choices are retrieved, the hidden value never is, and the contradicted copy is held and displaces nothing.

Further synthetic pages, all as designed: 7 and 10 point text, a shaded table, a dark banner (held: words lost), fake bold, fields without appearance, a turned and a cropped page, tables with boxes, 900 buttons on a page.

### 3.6 Measurements

Released image against this tree on 4 cores. The form was converted twice with each, one after the other; the pages with 900 buttons once, beside other runs, so their seconds are rough and were measured before the fixes of the design review.

| File | Seconds before → after | Peak memory (MB) before → after |
|---|---|---|
| Synthetic form, 3 pages | 22.1 and 19.2 → 18.4 and 19.4 | 1,818 and 1,805 → 1,757 and 1,760 |
| Sound page with 900 buttons | not measured → 32 | not measured → 1,524 |
| Broken page with 900 buttons | 61.8 → 53.7 | 1,571 → 1,649 |

On that broken page the study took 0.4 seconds and placing 900 signs 4.4 seconds; the second time was measured before the boxes were kept in step.

### 3.7 Shared contract with plan 162

Plans 161 and 162 change the same converter parts. Agreed with the session that plans 162:

| Point | Rule |
|---|---|
| Order | 161 merges first. 162 is rebased on `main` after it and edits this code, not a parallel copy. |
| Owned by 161 | `form_evidence.py`, symbol decoding, the initialised form environment, OCR completeness |
| Owned by 162 | control placement, label–value and option association, table reconstruction, uncertainty propagation |
| Control evidence | `form_evidence.read(page, form, tree)` and `judge(widgets, boxes, shown)`; one `Widget(box, kind, hidden, state, listed, lost)` per parser widget, with `field_tree(form)` and `reconcile(tree, shown)` behind `read`, `unlisted(boxes, shown)` beside `judge`, and `without_hidden(data, password)` before anything reads the file. Incomplete evidence fails closed (3.3); 162 keeps that. 162 reads no widget annotation itself, and no drawn box or typed sign overrides `unclear`. |
| Placement | The signs this plan writes into the text are interim. 162 replaces them with its one mechanism and removes this one; the text `[unclear mark]` stays. |
| Versions | 161 sets 0.5.0, 162 sets 0.6.0 |
| Release | None between the two merges. One release after both self-tests and the whole suite pass together. |

**Incomplete until 162:** which label a field value belongs to. The converter stores the labels of page 1 of the synthetic form in one run and the values in another; this plan proves values, pages and the pairing of options with their labels only. Turned and cropped pages with fields belong in the combined tests.

## Manual steps

### Before implementation

None.

### After implementation

**ma1-private-form: check the private form on its own host (about 45 minutes)**

The original must not leave its host, so only the owner can do this. Do it on the combined release of plans 161 and 162 (section 3.7), or repeat it there: a result of this branch alone does not accept field–label pairing. Use a test installation. Its hub image and converter image are both built from the feature branch (before the merge) or taken from the release (after it); an older hub rejects the new converter's answer. The merge of the pull request closes issue 161, so reopen it at once and close it only when this check passes on the combined release.

1. Follow [Check a private file on its own host](https://github.com/tkcs-lab/knowledge-hub/blob/claude/bold-wright-ory3n9/docs/guides/document-processing.md#check-a-private-file-on-its-own-host), steps 1 to 3: build both images, upload the original and call `sync_document` under a policy that needs an approver. The revision then stays pending, so its review page shows the new text. Run `kh` inside the `knowledge-hub` container.
2. Run `kh renditions list --doc doc:<uuid>` until the newest row is `passed`, `degraded` or `failed`. Its `id` is the RENDITION of `kh renditions show RENDITION`.
3. Keep the stored text of the old extraction at hand if you have it (your current installation's document page, "Stored text" tab).
4. Open the review page next to the original. Compare every filled field, every blank field, every ticked and unticked box, every amount and date, and the reading order with the original and with the old text.
5. Approve it on the test installation only, then search for one field value and for one choice and check that the hit shows the right text and page.
6. When it is held, that can be right: `text_recovery.by_page` in `kh renditions show` says why. Do not accept it only to close the issue. Values typed over dotted lines are a known cause (see Risks).
7. Report in issue 161: pass or fail; state and reasons; `share`; the numbers and reason codes of `by_page`; `text_repair`; seconds and peak memory. Report no text, no file name, no hash and no screenshot.

When it stays held, keep or reopen the issue with these figures, or record the limitation there.

## Risks and open questions

- **More pages can be held.** A page that passed with a hidden loss is held after the reprocess. Its published text stays active, as for any degraded result.
- **Single lost letters pass** up to 1%. Numbers have no tolerance, but a digit or sign read as another character passes: `7%` read as `79` is not found.
- **More holds for numbers.** A full stop or comma dropped right beside a number holds the page, as a lost digit would.
- **Field and label apart.** Until plan 162, a value can stand far from its label in the text.
- **A label and value read as one word.** When the OCR returns one box for a label and a form value, the characters of the label can hide a lost character of the value.
- **Punctuation beside read text.** A lost mark that is not flat (a colon, a plus sign) within 2 points of a read word is not seen.
- **Text in page headers and footers** counts as read and is not stored, as on sound pages.
- **Values over dotted leaders** are often garbled or missed by the OCR, because dots under a value are not painted white. Such a page is held, which is right, and stays held. A later change could remove the dots under a field value.
- **Possible permanent holds.** Text that the page hides by clipping is still asked of the OCR. A form number written vertically in the margin becomes one word per glyph and can hold every such form.
- **Dense pages.** Glyphs are capped at 20,000 a page and 200,000 a document; a larger one is held, not compared. The limits are chosen, not measured on real documents.
- **Read is not read right.** A box over a word says that something was read there. OCR errors are not detected.
- **An unknown sign holds a page,** a mere bullet too, when its symbol font gives neither a code nor a map.
- **Labels and values in two columns** can be stored column after column, and the values of a page read by OCR as a block of their own after the other text, as Docling orders them. On the synthetic form all five values follow the signature lines. No value is lost, but the text does not say which label it belongs to.
- **A document with a hidden field is converted from a rewritten copy,** so PDFium's writer is in that path; documents without one are not rewritten.
- **Harder to read correctly is held:** fields left by a removed page, and one widget listed on two pages, hold the document.
- **Not detected:** a tree widget taken off its page and replaced by another of the same name at exactly the same place.
- **The field tree comes from docling-parse.** A release that stops giving it, or gives values in another form, holds every form with parent fields; the self-test fails then.
- **Turned pages** of a form with a broken text layer can lose field values in the text. They are held.
- **Digits damaged in the layer and not read** pass when their box returned no digit at all and the layer does not read them as digits.
- **A point or minus on the leader's own spacing** (`.....05`, or spaced dots) is taken for a leader dot and can be lost.
- **Small print** (6 pt) is often held, because the OCR does misread it.
- **A form table taken for a picture** has no text in the output. On a page read by OCR this is held; on a sound page nothing says so, as today.
- **A filled field that nothing draws** holds the document; its value is not added to the text.
- **A map that names a box as an ordinary letter** cannot be told from that letter.
- **Private Docling names.** `_make_ocr_model` and the order of cells can change with an update; the self-test then fails.
- **The converter code cannot run in the test environment.** Until the CI job `convert-image` runs the self-test, phases p2 to p4 are proven by unit tests with stubs. A worker never changes an expectation of `check_form` to get it green: it stops with `status=blocked`. OCR can differ on arm64; a failure there is reported, not patched over.
- **Version skew.** A hub without the new fields rejects the new converter's answer; `kh reprocess --all --retry-failed` repairs it.
- **`main` moves.** When the patch does not apply with `--3way`, the worker stops with `status=blocked`.

## Implementation manifest

```yaml
plan_slug: form-recovery
manifest_version: 2
feature_branch: claude/bold-wright-ory3n9
tracking_issue: 161
spec_change: form-recovery
max_parallel: 1
manual_before: []
manual_after:
  - id: ma1-private-form
    title: Check the private form on its own host
    why: The original must not leave its host, so no test and no worker can read it
verify_after_merge:
  - .venv/bin/python -m pytest -q -m unit
final_checks:
  - "`tld plan deviations check --file docs/plans/161/deviations.md --plan docs/plans/161/plan.md --all` exits 0"
  - "CHANGELOG.md has entries for plan 161 under ## [Unreleased] and no new version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `openspec/changes/form-recovery` does not exist"
phases:
  - id: p1-hub
    title: The hub judges a page read by OCR by what it lost
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/admin/bench_cmd.py
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/quality.py
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_quality.py
      - tests/integration/test_bench_cmd.py
      - tests/integration/test_process_revision.py
    edit:
      - src/knowledge_hub/admin/bench_cmd.py
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/quality.py
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_quality.py
      - tests/integration/test_bench_cmd.py
      - tests/integration/test_process_revision.py
    read:
      - docs/plans/161/code.patch
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/plans/161/plan.md (sections 3.2 and 3.3)
      1. git apply --3way --include='src/knowledge_hub/**' --include='web/**' --include=tests/support/fake_converter.py --include=tests/unit/test_processing_contract.py --include=tests/unit/test_processing_quality.py --include=tests/integration/test_bench_cmd.py --include=tests/integration/test_process_revision.py docs/plans/161/code.patch
      2. Read the changed files against the reason table of section 3.2. Change nothing to make a test pass; when the code and the plan disagree, stop with status=blocked.
      3. npm --prefix web ci, then npm --prefix web run verify must exit 0.
    acceptance:
      - "test_processing_quality.py passes and proves the spec scenarios Form with lines to write on, Lost sentence behind a high count, Digit missing on a full page, Figures of an older converter, State without a sure place, Recovery loses text and Recovery fails"
      - "test_process_revision.py passes: a held candidate with a lost sentence leaves the published text active"
      - "npm --prefix web run verify exits 0"
  - id: p2-recovery
    title: The converter's pure comparison of a page with its OCR boxes
    depends_on: [p1-hub]
    complexity: M
    touches:
      - src/kh_convert/recovery.py
      - tests/unit/test_recovery.py
    edit:
      - src/kh_convert/recovery.py
      - tests/unit/test_recovery.py
    read:
      - docs/plans/161/code.patch
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/161/plan.md (sections 3.2 and 3.3)
      1. git apply --3way --include=src/kh_convert/recovery.py --include=tests/unit/test_recovery.py docs/plans/161/code.patch
      2. Read both files against sections 3.2 and 3.3. Change nothing to make a test pass; when the code and the plan disagree, stop with status=blocked.
    acceptance:
      - "test_recovery.py passes: lost words and field characters are counted by place, a lost minus beside read digits counts, a box that returned far less than it covers covers nothing, and leaders are no text"
      - "grep -n '^import\\|^from' src/kh_convert/recovery.py shows the standard library only"
  - id: p3-converter
    title: The converter reads form fields, writes buttons and signs, and sends the counts
    depends_on: [p2-recovery]
    complexity: M
    touches:
      - src/kh_convert/__init__.py
      - src/kh_convert/form_evidence.py
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/table_marks.py
      - src/kh_convert/worker.py
      - tests/unit/test_form_evidence.py
      - tests/unit/test_kh_convert_table_marks.py
      - tests/unit/test_kh_convert_pages.py
      - tests/unit/test_pdf_backend_repair.py
    edit:
      - src/kh_convert/__init__.py
      - src/kh_convert/form_evidence.py
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/table_marks.py
      - src/kh_convert/worker.py
      - tests/unit/test_form_evidence.py
      - tests/unit/test_kh_convert_table_marks.py
      - tests/unit/test_kh_convert_pages.py
      - tests/unit/test_pdf_backend_repair.py
    read:
      - docs/plans/161/code.patch
      - src/kh_convert/recovery.py
      - src/kh_convert/text_repair.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/161/plan.md (sections 3.2 to 3.4)
      Section 3.3's table of incomplete evidence is a condition of the owner's approval: it must hold as written.
      1. git apply --3way with --include for each of src/kh_convert/__init__.py, form_evidence.py, pdf_backend.py, table_marks.py, worker.py and tests/unit/test_form_evidence.py, test_kh_convert_pages.py, test_kh_convert_table_marks.py, test_pdf_backend_repair.py, from docs/plans/161/code.patch.
      2. Read the changed files against sections 3.2 to 3.4. Docling is not installed in .venv, so the tests use stubs; change nothing to make a test pass and stop with status=blocked when the code and the plan disagree.
    acceptance:
      - "test_form_evidence.py and test_pdf_backend_repair.py prove the spec scenarios Malformed value on a parent field, Contradicting radio group, An annotation that cannot be read and A widget only one reader lists, and that no hidden value goes on when the widgets cannot be read or removed"
      - "Both test files pass and prove the spec scenarios Yes and no in one line, State that the file does not show, Value against appearance and Box typed in a symbol font without a character map at the level of the cells"
      - "grep -n '0.5.0' src/kh_convert/__init__.py prints one line"
  - id: p4-selftest
    title: The self-test converts a synthetic form with the real converter
    depends_on: [p3-converter]
    complexity: M
    touches:
      - scripts/make_form_pdf.py
      - src/kh_convert/selftest-form.pdf
      - src/kh_convert/selftest.py
      - tests/unit/test_selftest_pdf.py
      - tests/fixtures/form/complete.json
      - tests/fixtures/form/contradicted.json
      - tests/integration/test_form_retrieval.py
    edit:
      - scripts/make_form_pdf.py
      - src/kh_convert/selftest-form.pdf
      - src/kh_convert/selftest.py
      - tests/unit/test_selftest_pdf.py
      - tests/fixtures/form/complete.json
      - tests/fixtures/form/contradicted.json
      - tests/integration/test_form_retrieval.py
    read:
      - docs/plans/161/code.patch
      - Dockerfile.convert
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/plans/161/plan.md (section 3.5)
      1. git apply --3way with --include for scripts/make_form_pdf.py, src/kh_convert/selftest.py, tests/unit/test_selftest_pdf.py, 'tests/fixtures/form/*' and tests/integration/test_form_retrieval.py, from docs/plans/161/code.patch.
      2. .venv/bin/python scripts/make_form_pdf.py. The sha256 of src/kh_convert/selftest-form.pdf must be 471263fcf4c871fa30439cc8c726dc9c0b9d2506045be9def66b02111aa7e323; otherwise stop with status=blocked. Commit the file.
      3. Dockerfile.convert copies src/kh_convert as a whole; when it lists files instead, stop with status=blocked.
      4. Never change an expectation of check_form.
    acceptance:
      - "test_selftest_pdf.py passes: the committed form equals a fresh run of the generator"
      - "test_form_retrieval.py passes: retrieved text holds the values and choices, never the hidden value or a contradicted state"
      - "The CI job convert-image of the pull request prints selftest: ok on both architectures; check_form proves the spec scenarios Form with lines to write on, Filled form on a page read by OCR, Yes and no in one line and Box typed in a symbol font without a character map, its copies prove Malformed value on a parent field and A hidden field that draws outside its place with the real libraries, and the other self-test checks prove Page with a broken font, Healthy document and the kept scenarios of the two changed requirements"
  - id: p5-docs-retire
    title: Documentation, changelog and the spec archive
    depends_on: [p4-selftest]
    complexity: S
    touches:
      - docs/architecture/design.md
      - docs/guides/document-processing.md
      - docs/guides/runbook.md
      - docs/reference/configuration.md
      - docs/README.md
      - CHANGELOG.md
      - openspec/**
    edit:
      - docs/architecture/design.md
      - docs/guides/document-processing.md
      - docs/guides/runbook.md
      - docs/reference/configuration.md
      - docs/README.md
      - CHANGELOG.md
    read:
      - docs/plans/161/code.patch
    verify:
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/README.md, docs/guides/document-processing.md, docs/plans/161/plan.md (the sections "Design" and "Risks and open questions")
      1. git apply --3way --include='docs/**' --include=CHANGELOG.md docs/plans/161/code.patch
      2. Compare the texts with the merged code and docs/plans/161/deviations.md and correct what a deviation changed. runbook.md stays at 400 lines or fewer.
      3. docs/README.md: in the row of the document processing guide write "unreadable text and OCR recovery, forms, repaired characters".
      4. Spec archive: reconcile openspec/changes/form-recovery/ with docs/plans/161/deviations.md; git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs must exit 0, otherwise stop; tld ops spec archive --profile .tld/toolkit.yaml form-recovery; tld ops spec validate exits 0; grep -rn "TBD" openspec/specs prints nothing; commit.
      5. tld ops docs-index check --profile .tld/toolkit.yaml until it exits 0.
    acceptance:
      - "tld ops docs-index check and tld ops spec validate exit 0"
      - "openspec/changes/form-recovery does not exist and grep -rn TBD openspec/specs prints nothing"
      - "wc -l docs/guides/runbook.md is at most 400"
```
