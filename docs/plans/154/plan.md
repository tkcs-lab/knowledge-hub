# Plan #154: table values keep their row and column headings through to a search answer

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** Upgrade the hub, then the converter, then run `kh reprocess` as for any converter update. A search hit in a table then shows the column headings and the rows that match. Where headings or checkboxes are not confirmed, the text says so and search and `get_doc` answers carry `table_uncertain`.

**Scope:** Search chunks of tables, tables that go on over a page, checkboxes drawn in PDF cells, the snippet of a hit, the uncertainty flag and its figures, and one defect that would block activation: a page holding only a table counted as empty. No migration, setting, dependency, model or cloud call is added, and no component changes, so there is no architecture-model change. Every document is converted again.

**Security:** The converter draws pages of an untrusted PDF that hold tables and looks for box shapes. Pages, cells, shapes, time and chunks are capped, and a limit is recorded, never silent. Figures hold counts and page numbers, never text.

**Performance:** Indexed chunks are about a third shorter and section reads 13% fewer tokens; search answers are 2% fewer and a single snippet can be larger. Conversion time and memory are unchanged within run variation.

**Review focus:**
- Headings count as confirmed only when the page itself shows them (section 3.2), with known gaps (section 4).
- An uncertain table is published with its flag, not held for review (section 3.5).
- OCR text in a box gives way only when the pixels explain it (section 3.4).
- The chunker replaces private methods of the pinned Docling release.

## Goal

A person or a model that gets one table row from search can read which row and heading each value belongs to, what is blank and what is selected. Where the file does not show this, the answer says so and nothing is taken from elsewhere. Issue: https://github.com/tkcs-lab/knowledge-hub/issues/154 (follow-up of #142, #144 and #145).

## Current state

Measured with the released converter image of 0.13.0 on synthetic PDFs, as text and as a scan (2026-12-28). The confidential originals of the issue were not seen.

| Stage | Finding |
|---|---|
| Docling structure and stored Markdown | Mostly right: amounts, dates, merged headings, blanks, side by side lists, repeated headings. OCR makes small errors on scans |
| Search chunks: **the main loss** | `src/kh_convert/chunks.py:22` uses Docling's default table text, `row, column = value` in one line. A blank becomes `Tax, Prior amount = .`, the first heading is lost and a long table is cut inside a value |
| Continued table without headings | The first data row is taken as headings, in the Markdown and the chunks |
| Drawn checkbox | OCR invents `4`, `L]`, `&` or `Xx` |
| Hub normalisation | `processing/normalize.py:13` strips `<LOQ ... >` as a tag, over cells and rows |
| Search hit | `tools/search.py:119` shows the first 400 characters of the chunk |
| Activation | `worker._page_numbers` counts a page holding only a table as a page without text. With more than 20% of such pages a rendition is degraded and never replaces the active one. The synthetic table file is one: 4 of 18 pages |

The loss is in this system, not only in the reasoning of a downstream model.

## Design

The code is [`code.patch`](code.patch) beside this file: one patch against `main` at 669b877, with the converter, the hub, the tests, the generator of the synthetic file and two recorded converter answers. Workers apply their own paths from it (manifest) and write only what section 3.8 names. Section 2.1 says what was run on exactly this tree.

### 2.1 What was run

- Applied phase by phase to a clean `main`: ruff and the unit tests pass after each of the four code phases.
- The whole repository suite with the patch: 3,911 tests, of which two cases of a new oracle test failed on cell padding; fixed, and that file passes. 9 skipped.
- `npm --prefix web run verify`: passes.
- The converter self-test with the final tree, in the released converter image with only `kh_convert` replaced: `selftest: ok`, text and scan.
- Not run: the image build from this tree, arm64, the CI workflows, real documents.

### 3.1 Chunks of whole rows (`kh_convert/tables.py`)

- Every chunk of a table is a Markdown table of whole rows under its headings. A table in more than one piece says in each `[Table on page 13; rows 1-21 of 31]`, with `columns 1, 4-6 of 13` and `part 2 of 3 of this row` where they apply. The first column is repeated when a table is cut by columns.
- A heading too long for the header row is cut there and written out in full in pieces labelled with its column number.
- A **group row** is only a cell that Docling gives the full width of the table. It is written `[group] Surgery` once, and repeated above the rows of its group in later pieces. A row with only a name, and empty cells around it, is a row. The older inference from blanks and neighbours is gone.
- Rows with a blank first cell are not attached to a neighbour. A row label that Docling gives as a spanning cell is in every row it covers.
- Limits: 5,000 table chunks in a document and 50,000 cells in a table, checked inside the loops. A table over them is split by Docling's line splitter instead, every piece flagged and marked as not split by rows (`not_split`). The hub still refuses more than 5,000 chunks, as today.
- A tag opener is written `&lt;` in cells, chunk text and headings, so the hub's normalisation keeps `<LOQ`.

### 3.2 Continued and doubtful tables

Nothing is taken over from another page. A candidate continuation is the first table of page p+1 after the last table of page p, with the same column count and both edges within 3% of the page width.

| Lower table | Result |
|---|---|
| Its own heading row equals the one above | confirmed |
| Nothing between the two, headings differ or none | **uncertain**: no row is bound as headings; the first row stays as a data row under empty headings |
| Text between them, and the heading row could be one more row of the table above (it breaks no number or date column) | **uncertain**: rows stay where they are, with the note |
| Text between them, and the heading row breaks such a column | confirmed |

A table that follows none but whose first row holds the numbers or dates of the columns below is uncertain and keeps its rows. The notes read `[Column headings of this table are not confirmed; it may continue the table on page 12]` or `[...; its first row may be data]`.

### 3.3 The Docling side (`table_chunks.py`)

The Docling document is read and never changed, so `document.json.gz` stays the raw result with every cell's row, column and span. One view of each table feeds the Markdown, the chunks and the AI description export. `map_chunk` sets `table_uncertain` true or false on every table chunk. A document whose tables are all clear keeps the Markdown of Docling's export, except that a full-width row is written once with `[group]`. `HOOKS` and `_count_header_rows` are private docling-core names; the self-test fails when one is gone.

### 3.4 Drawn checkboxes (`table_marks.py`)

- Squares of 5 to 20 points, closed on four sides, in the table's area of the page picture; a page is drawn once for all its tables.
- A square belongs to a cell only when its centre lies in exactly one column's and one row's own text extent. Otherwise it is given to no cell and the table says that some checkboxes may not have been read.
- Empty: blank inside. Selected: both diagonals drawn and less than 60% filled. Anything else, a solid square included, is `[unclear mark]`.
- Text typed by the file inside the square: the cell is left alone. OCR text is replaced only when the cell's text box lies in the square and is box signs, or one sign read from a cross. Anything else stays beside the mark, and beside a number the mark is unclear. There is no table-wide test for a text layer.
- A merged cell shows its mark in every row it covers.
- A limit or a failure removes every mark of that table and marks it.

### 3.5 Hub: flag, figures, activation

- Chunk field `table_uncertain`: true, false, or null for no table, a record, authored Markdown or an extraction from before this change. It is stored in the chunk locator and returned on search hits, section reads (true if any chunk is) and whole-document reads of processed files. REST returns the same fields. The MCP instructions say what true means and that null does not mean confirmed. The system prompt of any consumer is not changed.
- The notes and `[group]`, `[unclear mark]` are part of the stored text, so a consumer that ignores the field still reads them.
- Rendition figures `table_structure` (counts, first 20 pages) and the reason `table_unclear`, which does not change the state. So a new rendition with uncertain tables becomes active. Holding it would keep the old rendition, which holds the same associations unflagged.
- **A worse rendition can still stay active** when the new one is degraded for another reason (partial conversion, table errors, little or unreadable text). That is today's rule and is not changed. The old rendition answers `table_uncertain: null`. `kh renditions list` shows the held one and an approver can accept it. The table-only page defect, one such cause, is fixed.

### 3.6 The snippet (`search/snippet.py`)

The converter's notes, the headings and the matching rows, with the group row above; `…` where rows are left out; every column kept, long cells cut around the match; at most about 1,200 characters. A header too wide to show gives a sentence that says so instead of a broken table. Prose hits keep their first 400 characters.

### 3.7 Acceptance tests

- `kh_convert/selftest_expected.py` holds every table of the 18-page synthetic file, cell by cell in document order: no lookup by heading or row name. The converter self-test compares the Markdown and the chunks with it, text and scan, and `box_rules_problem` covers on drawn pictures what a synthetic page cannot.
- Negative cases in the file: independent tables with numeric headings on consecutive pages; a name-only row; a box outside its column; a boxed number; a box beside a word; a solid and a dotted square.
- `tests/integration/test_table_structure.py` takes the converter's recorded answers through processing, normalisation, storage and indexing to MCP `get_doc` and `search`, and compares the stored body with the same list.
- A pattern replaces a cell only where OCR noise sits beside a mark, or one heading OCR misreads on the scan.

### 3.8 What the patch does not hold

`review/service.py` `_FIGURE_KEYS` and the figure keys of `admin/bench_cmd.py`; a fake-converter mode with the quality and review tests; the web texts (phase p5); documentation and the spec archive.

### 3.9 Measurements

Released 0.13.0 converter against this tree, on the same 18-page file, 4 cores. Sizes are exact. Memory is from two to five runs, seconds from the runs on an otherwise idle machine.

| Converter output | Text: before → after | Scan: before → after |
|---|---|---|
| Chunks | 22 → 23 | 23 → 23 |
| Characters in all chunks | 15,420 → 10,325 | 15,410 → 10,327 |
| Largest chunk (characters) | 1,428 → 1,065 | 1,439 → 1,076 |
| Indexed tokens (bge-m3) | 5,465 → 4,739 | 5,454 → 4,726 |
| Largest chunk (tokens) | 511 → 485 | 512 → 494 |
| Stored Markdown (characters) | 14,027 → 13,250 | 14,023 → 13,310 |
| Stored Markdown (tokens) | 4,325 → 4,458 | 4,328 → 4,470 |
| Seconds | 99-100 → 87-95 | 110-112 → 99-139 |
| Peak memory (MB) | 2,072-2,178 → 1,993-2,020 | 1,962-2,321 → 1,996-2,292 |

One further scan run of an intermediate tree peaked at 3,527 MB; three repeats and the final run did not. Its cause is unknown, so the check of the originals records memory.

What a client receives, 12 queries through the hub, text PDF. The released answer was measured with its empty-page list cleared, or it would not publish.

| Payload | Before → after (bytes) | Before → after (tokens) |
|---|---|---|
| 12 search answers | 16,315 → 15,238 | 5,980 → 5,863 |
| Largest search answer | 1,423 → 2,078 | |
| 12 section reads | 24,807 → 18,944 | 9,669 → 8,409 |
| Whole document | 16,923 → 16,616 | 5,650 → 5,919 |

No claim about inference speed follows from these figures.

## Review disposition

An independent review of the first version raised eight findings. A second pass over the revised code (a code-reviewer role) found five blocking and five smaller defects; all ten are fixed and each has a test. That pass did not see the fixes.

| # | Finding | What changed | Still a limitation | Evidence required |
|---|---|---|---|---|
| 1 | Continued tables | Nothing inherited; the table in 3.2; independent-tables fixture | Section 4, first three | Self-test tables 16 and 17; e2e test |
| 2 | Blank cells, group rows | Only a full-width cell; `_context`, `_named_by`, `_is_group` removed; snippet keys on `[group]` | Depends on Docling finding the span | Name-only row and merged group rows in the self-test |
| 3 | Checkboxes | 3.4: per cell, unique attribution, cross test, no table-wide `has_layer` | A box touching a rule is not seen and not flagged; a single sign under a full cross reads as selected | `box_rules_problem`, `test_kh_convert_table_marks.py`, page 18 |
| 4 | Uncertainty in MCP | `table_uncertain` on hits and reads, notes in the text, instructions | Old extractions answer null | `test_table_structure.py` |
| 4 | Older rendition stays active | Table-only page defect fixed; the mark never holds | Other degraded reasons, as today | A rendition of each affected document is `active` |
| 5 | Wide and long tables | Row, column and part labels; full long headings; snippet keeps columns | A table over the limits is split by lines | `test_kh_convert_tables.py`, `test_search_snippet.py` |
| 6 | End-to-end tests | Coordinate oracle; recorded answers through the hub to MCP | The hub test reads recorded answers; CI checks the live converter against the same list | CI `convert-image` green on both architectures |
| 7 | Limits in loops | Chunk and cell limits inside `pack`, `_split`, the box loop; page picture shared; `not_split` | Docling's own extraction is bounded only by the document timeout | `test_kh_convert_tables.py`; fallback run below |
| 8 | Payloads | Section 3.9 | Synthetic file only | Figures of the originals |

The fallback over the limits was run in the image with the cell limit set to 50: 10 pieces, largest 1,753 characters, all flagged, all 60 codes present.

## Evidence required before acceptance

1. CI is green, `convert-image` on amd64 and arm64 included, with `selftest: ok` and its two table lines in the log.
2. The full suite and the web verify pass on the pull request.
3. On the originals (ma1): for every table kind of the issue, each sampled value is under its own heading in the stored text and in a search hit, or the answer says `table_uncertain`. **A wrong association without the flag is a failure of the change.**
4. Each affected document has its new rendition active, or a recorded reason why not.
5. Time and peak memory of those conversions are recorded.

## Manual steps

### Before implementation

None.

### After implementation

**ma1-private-documents: check the affected confidential documents (about 30 minutes)**

The originals must not leave their host, so only the owner can do this. Do it on a test installation built from the feature branch (`converter.image`) before the merge, or after the release.

1. Upgrade as the [upgrade order](https://github.com/tkcs-lab/knowledge-hub/blob/claude/sweet-galileo-ju5zvl/docs/guides/document-processing.md#reprocessing-and-upgrades) says, hub first.
2. Run `kh reprocess --doc doc:<uuid>` for each affected document.
3. Run `kh renditions list --doc doc:<uuid>` until the newest row is done. It must be the active one; if it is held, note its reason.
4. Compare the tab "Stored text" with the original: prior and new amounts, annual and monthly fields, selectable options, the classification list, one table over a page break.
5. Search for one row far down in a long table.
6. Report in the pull request or issue 154: pass or fail for each kind of table, any wrong association that had no note, the counts of `table_structure`, seconds and peak memory. Report no text and no file name.

## Risks and open questions

Known ways a wrong or unflagged association can remain:

- **A continuation that Docling reads with another column count or other edges** is not a candidate, so a data row can stand as headings without a note.
- **A headingless table that follows no table** and starts with words (`Dental | Yes`) is not detected. Only numbers and dates give it away.
- **A continuation behind a caption** whose first row breaks a number column is taken as confirmed.
- **A drawn box that touches a ruling line** is not seen, and nothing says so.
- **OCR errors** are neither detected nor marked: on the synthetic scan a heading `Policy` reads as `roy,`, another gains `_|`, and a boxed digit is not read at all.
- **Group rows and spans are Docling's.** A span it misses loses the group for later pieces; a span it wrongly finds makes a group.

Flags that are more cautious than needed:

- Independent tables of one shape right across a page break lose their heading binding (the cells stay, as the first row).
- With a title between them, two tables of one shape over text columns get the note.
- Headings that are plain numbers get the note.

Other:

- **Private Docling methods.** A docling-core update can rename them; the self-test then fails.
- **The converter code cannot run in the test environment.** Phase p3 is proven by its unit tests only until the CI job `convert-image` of the pull request runs the self-test. A worker never edits `selftest_expected.py` to get it green: it stops with `status=blocked`. OCR differs between architectures is possible; a failure there is reported, not patched over.
- **Automatic policies** publish a flagged text without a new approval, as with `text_repaired`.
- **Version skew.** A hub without the new fields rejects the new converter's answer; `kh reprocess --all --retry-failed` repairs it.
- **`main` moves.** When the patch no longer applies with `--3way`, the worker stops and reports.

## Implementation manifest

```yaml
plan_slug: table-structure
manifest_version: 2
feature_branch: claude/sweet-galileo-ju5zvl
tracking_issue: 154
spec_change: table-structure
max_parallel: 2
manual_before: []
manual_after:
  - id: ma1-private-documents
    title: Check the affected confidential documents after the upgrade
    why: The originals must not leave their host, so no test can read them
verify_after_merge:
  - .venv/bin/python -m pytest -q -m unit
final_checks:
  - "`tld plan deviations check --file docs/plans/154/deviations.md --plan docs/plans/154/plan.md --all` exits 0"
  - "CHANGELOG.md has entries for plan 154 under ## [Unreleased] and no new version heading"
  - "`tld ops docs-index check --profile .tld/toolkit.yaml` exits 0"
  - "`tld ops spec validate --profile .tld/toolkit.yaml` exits 0 and `openspec/changes/table-structure` does not exist"
phases:
  - id: p1-table-core
    title: Rows, headings and group rows stay together in every piece of a table
    depends_on: []
    complexity: S
    touches:
      - src/kh_convert/tables.py
      - tests/unit/test_kh_convert_tables.py
    edit:
      - src/kh_convert/tables.py
      - tests/unit/test_kh_convert_tables.py
    read:
      - docs/plans/154/code.patch
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/154/plan.md (sections 3.1 and 3.2)
      1. git apply --3way --include=src/kh_convert/tables.py --include=tests/unit/test_kh_convert_tables.py docs/plans/154/code.patch
      2. Read both files against sections 3.1 and 3.2. Change nothing to make a test pass; when the code and the plan disagree, stop with status=blocked.
    acceptance:
      - "test_kh_convert_tables.py passes: every value of a split wide table is under its own heading, no word of a long row or heading is lost, limits raise, nothing is inherited across pages, a marked row stays on its row"
      - "grep -n '^import\\|^from' src/kh_convert/tables.py shows the standard library only"
  - id: p2-hub
    title: Search and get_doc carry the table flag, and a hit shows the matching rows
    depends_on: [p1-table-core]
    complexity: M
    touches:
      - src/knowledge_hub/admin/bench_cmd.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/indexer/index_document.py
      - src/knowledge_hub/mcp/server.py
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/normalize.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/search/snippet.py
      - src/knowledge_hub/search/sql.py
      - src/knowledge_hub/tools/docs.py
      - src/knowledge_hub/tools/search.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - web/src/shared/mocks/hub/document.ts
      - web/src/shared/mocks/hub/search.ts
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_normalize.py
      - tests/unit/test_processing_quality.py
      - tests/unit/test_search_snippet.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_bench_cmd.py
      - tests/integration/test_rest_reviews.py
    edit:
      - src/knowledge_hub/admin/bench_cmd.py
      - src/knowledge_hub/api/models.py
      - src/knowledge_hub/indexer/index_document.py
      - src/knowledge_hub/mcp/server.py
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/normalize.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/search/snippet.py
      - src/knowledge_hub/search/sql.py
      - src/knowledge_hub/tools/docs.py
      - src/knowledge_hub/tools/search.py
      - web/openapi.json
      - web/src/shared/api/schema.d.ts
      - web/src/shared/mocks/hub/document.ts
      - web/src/shared/mocks/hub/search.ts
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_normalize.py
      - tests/unit/test_processing_quality.py
      - tests/unit/test_search_snippet.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_bench_cmd.py
      - tests/integration/test_rest_reviews.py
    read:
      - docs/plans/154/code.patch
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/plans/154/plan.md (sections 3.5 and 3.6), docs/architecture/ai-consumption.md
      1. git apply --3way --include='src/knowledge_hub/**' --include='web/**' --include=tests/unit/test_processing_contract.py --include=tests/unit/test_processing_normalize.py --include=tests/unit/test_search_snippet.py docs/plans/154/code.patch
      2. review/service.py: add "table_structure" to _FIGURE_KEYS. admin/bench_cmd.py: add it to the figures keys in _processed.
      3. tests/support/fake_converter.py: a mode "tables" answering with tables = {"unclear": 1, "marks": 4, "unclear_pages": [3]} and one table chunk with table_uncertain true; name it in the docstring.
      4. test_processing_quality.py: figures with unclear 0 give metrics and no reason; unclear above 0 gives table_unclear with state passed; a degraded result stays degraded; the order text_repaired, table_unclear, ai_descriptions; 30 pages are cut to 20 with the count 30; no figures, no key.
      5. test_process_revision.py: a copy of test_a_repaired_text_is_recorded_and_publishes_with_the_mark for the mode "tables", also asserting that the new rendition is the active one and that search and get_doc answer table_uncertain true. test_bench_cmd.py and test_rest_reviews.py: the figure comes through, as their text_repair cases show.
      6. npm --prefix web ci, then npm --prefix web run verify must exit 0.
    acceptance:
      - "The tests of steps 4 and 5 pass and prove the spec scenarios Rendition with a doubtful table, Rendition without a doubtful table and Uncertain table in an answer"
      - "test_search_snippet.py passes"
      - "grep -n table_structure src/knowledge_hub/review/service.py src/knowledge_hub/admin/bench_cmd.py prints a line for each file"
      - "npm --prefix web run verify exits 0"
  - id: p3-converter
    title: The converter builds Markdown, chunks and checkbox marks from the table views
    depends_on: [p1-table-core, p2-hub]
    complexity: M
    touches:
      - src/kh_convert/table_chunks.py
      - src/kh_convert/table_marks.py
      - src/kh_convert/chunks.py
      - src/kh_convert/worker.py
      - src/kh_convert/describe.py
      - src/kh_convert/__init__.py
      - tests/unit/test_kh_convert_table_marks.py
      - tests/unit/test_kh_convert_pages.py
    edit:
      - src/kh_convert/table_chunks.py
      - src/kh_convert/table_marks.py
      - src/kh_convert/chunks.py
      - src/kh_convert/worker.py
      - src/kh_convert/describe.py
      - src/kh_convert/__init__.py
      - tests/unit/test_kh_convert_table_marks.py
      - tests/unit/test_kh_convert_pages.py
    read:
      - docs/plans/154/code.patch
      - src/kh_convert/tables.py
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/154/plan.md (sections 3.3 and 3.4)
      1. git apply --3way with --include for each of src/kh_convert/table_chunks.py, table_marks.py, chunks.py, worker.py, describe.py, __init__.py and tests/unit/test_kh_convert_table_marks.py, from docs/plans/154/code.patch.
      2. test_kh_convert_pages.py: a page whose only item is a table with text in a cell is not in without_text; a page with a table of empty cells is.
    acceptance:
      - "The cases of step 2 and test_kh_convert_table_marks.py pass"
      - "grep -n '0.4.0' src/kh_convert/__init__.py prints one line"
      - "grep -rn 'export_to_markdown()' src/kh_convert/worker.py prints nothing"
      - ".venv/bin/python -c 'import kh_convert.table_marks' works in .venv, which has no numpy"
  - id: p4-acceptance
    title: The self-test and the hub test compare every table cell by cell, text and scan
    depends_on: [p3-converter]
    complexity: M
    touches:
      - scripts/make_tables_pdf.py
      - src/kh_convert/selftest-tables.pdf
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest_expected.py
      - tests/fixtures/table_structure/scan.json
      - tests/fixtures/table_structure/text.json
      - tests/integration/test_table_structure.py
      - tests/unit/test_selftest_pdf.py
      - tests/unit/test_selftest_tables.py
    edit:
      - scripts/make_tables_pdf.py
      - src/kh_convert/selftest-tables.pdf
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest_expected.py
      - tests/fixtures/table_structure/scan.json
      - tests/fixtures/table_structure/text.json
      - tests/integration/test_table_structure.py
      - tests/unit/test_selftest_pdf.py
      - tests/unit/test_selftest_tables.py
    read:
      - docs/plans/154/code.patch
      - Dockerfile.convert
    verify:
      - run: .venv/bin/python -m ruff check .
      - run: .venv/bin/python -m pytest -q
    brief: |
      Read first: docs/plans/154/plan.md (section 3.7)
      1. git apply --3way with --include for scripts/make_tables_pdf.py, src/kh_convert/selftest.py, selftest_expected.py, 'tests/fixtures/**', tests/integration/test_table_structure.py, tests/unit/test_selftest_pdf.py and tests/unit/test_selftest_tables.py, from docs/plans/154/code.patch.
      2. .venv/bin/python scripts/make_tables_pdf.py. The sha256 of src/kh_convert/selftest-tables.pdf must be 98a2f37a0176a8330558198eb10e3924fa37b37555d3051bb5f9f1d2cae2b9bb; otherwise stop with status=blocked. Commit the file.
      3. Dockerfile.convert copies src/kh_convert as a whole; when it lists files instead, stop with status=blocked.
    acceptance:
      - "test_table_structure.py passes and proves the spec scenarios at get_doc and search"
      - "test_selftest_tables.py passes: a moved value, a false group and another table's headings are refused"
      - "The CI job convert-image of the pull request prints selftest: ok on both architectures"
  - id: p5-web
    title: The web pages say which tables are not confirmed
    depends_on: [p2-hub]
    complexity: S
    touches:
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - web/src/reader/components/TextFigures.tsx
      - web/src/reader/components/TextFigures.test.tsx
      - web/src/reader/pages/Search.tsx
      - web/src/reader/pages/Search.test.tsx
      - web/src/reader/pages/Document.tsx
      - web/src/reader/pages/Document.test.tsx
    edit:
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - web/src/reader/components/TextFigures.tsx
      - web/src/reader/components/TextFigures.test.tsx
      - web/src/reader/pages/Search.tsx
      - web/src/reader/pages/Search.test.tsx
      - web/src/reader/pages/Document.tsx
      - web/src/reader/pages/Document.test.tsx
    read:
      - web/src/reader/components/ProcessingTab.tsx
    verify:
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/plans/154/plan.md (sections 3.5 and 3.6)
      1. reasons.ts: table_unclear: "some tables have column headings or checkboxes that are not confirmed; compare them with the original", with its row in reasons.test.ts.
      2. TextFigures.tsx: read metrics.table_structure with the guards the file has. Lines, each only above 0: "Tables not confirmed: N (pages 13, 15)", "Checkboxes read from the page: N, unclear: M", "Tables whose checkboxes were not all read: N" (skipped plus failures), "Tables too large to split by rows: N". More pages than listed end " and N more".
      3. Search.tsx, HitView: style={{ whiteSpace: "pre-wrap" }} on the snippet, show "&lt;" as "<" and "&#124;" as "|", and when hit.table_uncertain is true a visible line "Table headings or checkboxes not confirmed: check the original". Document.tsx: the same line when table_uncertain is true. null and false show nothing.
      4. Tests for each line, for null, and for the decoded snippet. npm --prefix web ci, then npm --prefix web run verify exits 0.
    acceptance:
      - "npm --prefix web run verify exits 0 and the cases of step 4 exist"
  - id: p6-docs-retire
    title: Documentation, changelog and the spec archive
    depends_on: [p4-acceptance, p5-web]
    complexity: S
    touches:
      - docs/guides/document-processing.md
      - docs/guides/governance.md
      - docs/guides/runbook.md
      - docs/architecture/design.md
      - docs/architecture/ai-consumption.md
      - docs/reference/configuration.md
      - docs/README.md
      - CHANGELOG.md
      - openspec/**
    edit:
      - docs/guides/document-processing.md
      - docs/guides/governance.md
      - docs/guides/runbook.md
      - docs/architecture/design.md
      - docs/architecture/ai-consumption.md
      - docs/reference/configuration.md
      - docs/README.md
      - CHANGELOG.md
    read: []
    verify:
      - run: .venv/bin/python -m pytest -q -m unit
    brief: |
      Read first: docs/README.md, docs/guides/document-processing.md, docs/plans/154/plan.md (sections 3 and 4)
      1. document-processing.md: a section "Tables": rows and headings in every chunk, the labels of split tables, group rows, the two notes and what "confirmed" means, drawn boxes and [unclear mark], table_uncertain and its three values, table_unclear and table_structure, the limits, and every limitation of section 4. In the upgrade order: the hub first because it must know the new fields; converter 0.4.0 changes every configuration hash.
      2. governance.md, under What an approver sees: table_unclear does not hold a rendition. runbook.md: table_structure in the row on renditions and one sentence in the upgrade note; at most 400 lines.
      3. design.md: the bullets on chunks and on the converter. ai-consumption.md: the snippet rule and table_uncertain. configuration.md: table_structure in the kh bench-processing row.
      4. CHANGELOG.md under ## [Unreleased]: Fixed (table chunks, continued tables, drawn boxes, values such as <LOQ, pages holding only a table), Added (table_uncertain, table_unclear, table_structure), Changed (snippets of table hits; converter 0.4.0, every document converted again, hub before converter). Name plan 154 and issue #154.
      5. docs/README.md: the row of the document processing guide also names tables.
      6. Spec archive: reconcile openspec/changes/table-structure/ with docs/plans/154/deviations.md; git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs must exit 0, otherwise stop; tld ops spec archive --profile .tld/toolkit.yaml table-structure; tld ops spec validate exits 0; grep -rn "TBD" openspec/specs prints nothing; commit.
      7. tld ops docs-index check --profile .tld/toolkit.yaml until it exits 0.
    acceptance:
      - "tld ops docs-index check and tld ops spec validate exit 0"
      - "openspec/changes/table-structure does not exist and grep -rn TBD openspec/specs prints nothing"
      - "wc -l docs/guides/runbook.md is at most 400"
```
