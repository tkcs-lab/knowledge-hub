# Plan #142: unreadable PDF text is refused, and broken pages are read by OCR

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** Feed a PDF as before. When a page's font cannot be read, the converter reads that page by OCR and the review page says so. When the text is still unreadable, the extraction fails with a plain reason, nothing is published, and the approver can only reject or ask for changes. After the upgrade an administrator runs `kh reprocess --all`, or `--doc` for one document.

**Scope:** A new check covers the final Markdown and every chunk, page, table and heading. Smaller damage is held for an approver; isolated replacement characters pass. `kh reprocess` also covers pending updates. An extraction made before this release cannot be approved or published until it is reprocessed. A published document with bad text stays as it is until a reprocess passes or someone withdraws it. New reason codes and the metric `kh_text_recovery_total` appear. Not covered: text that is wrong but made of ordinary letters.

**Security:** The hub decides, not the converter, and Postgres refuses to approve or publish an unchecked extraction. Stored figures are counts and page numbers, never text. No new service, network access or model.

**Performance:** The upgrade changes every configuration hash, so the whole corpus is converted once more. A page read by OCR took about 1.5 seconds in a check; other pages cost the same as today.

**Review focus:** which damage fails and which is only held (section 3.1); a recovered page may still publish without an approver when OCR returned enough text (section 3.3); the two database functions that are replaced (section 3.2); drawing broken pages with a second renderer (section 3.3).

## 1. Goal

A PDF whose text comes out as replacement characters can no longer be passed, approved, published or indexed, and most such files are repaired on the host with the tools already installed. Tracking issue: https://github.com/tkcs-lab/knowledge-hub/issues/142.

## 2. Current state

- `src/knowledge_hub/processing/quality.py:71` `assess(resp, content_type)` looks at the status, page counts, character count and table errors. It never looks at the text, so 60.84% U+FFFD passes.
- `src/knowledge_hub/indexer/process_revision.py:268-281` normalizes the Markdown and the chunks, then calls `assess` with the raw answer. Normalizing keeps U+FFFD.
- `kh.publish_revision` (migration 0023) accepts any rendition of the same original in state `passed`, also one that is not the newest.
- `src/knowledge_hub/admin/reprocess_cmd.py:33` `_TARGETS` picks the published revision; a pending one only when nothing is published. A pending update with new content of a published document is never reprocessed.
- `src/knowledge_hub/processing/config.py` `config_hash` covers the settings and the converter's info. A change of the hub's own check does not change it.
- `src/kh_convert/worker.py:136-151` adds 1 to Docling's page number for the `ocr` list. In Docling 2.156.0 the number already starts at 1 (`get_expected_page_nos`), so the list is off by one.
- An answer with invalid UTF-8 or a lone surrogate is already refused by the contract (checked: `ValidationError`, so `converter_error`, with no retry). Valid UTF-8 that holds U+FFFD is accepted.

Checked on 2026-12-26 with the pinned Docling 2.156.0, docling-parse 7.28.0, pypdfium2 5.15.2 and Tesseract 5.3.4 (the image has 5.5.0), on synthetic PDFs whose fonts have a damaged ToUnicode map:

| Check | Result |
|---|---|
| Text from docling-parse and from pypdfium2 | both return U+FFFD (66% and 100% of a page); another text backend does not help |
| Docling's `replace_broken_text_layer`, embedded font | page flagged, text by OCR correct: Hungarian accents, amounts, table words; the good second page unchanged |
| The same, font not embedded | docling-parse draws the page from the damaged map, as question-mark signs; OCR turns them into digits such as `010000`. No U+FFFD is left, so **a check for U+FFFD would pass it** |
| The same page drawn by pypdfium2 | OCR text correct in both cases |
| Prototype of section 3.3 | correct in both cases; an ordinary PDF gives the same text as today; about 1.5 s per page read by OCR |

The layout and table models could not be downloaded here, so the whole pipeline was not run; preprocessing and OCR were. The CI job `convert-image` runs the whole pipeline (p3). That the private file has this fault is likely from its symptoms, not proven.

## 3. Design

### 3.1 The check (hub)

New module `src/knowledge_hub/processing/integrity.py`, pure:

- `GATE = 1`: the version of the check. A change of a limit raises it.
- Unreadable characters are U+FFFD and private-use characters (U+E000-F8FF, U+F0000-FFFFD, U+100000-10FFFD). One is ignored, as a bullet or an icon, only when both neighbours are whitespace, `|` or the end of the text and only whitespace, `|`, `-`, `*` or `#` precede it on its line.
- The share is unreadable characters divided by non-whitespace characters (`sum(map(len, text.split()))`). A text without unreadable characters is skipped at once. One is inside a word when a neighbour is a letter or a digit.
- `measure(markdown: str, chunks: list[dict]) -> Integrity`, a frozen dataclass with `verdict` (`ok`, `held`, `failed`) and `metrics`. The worst scope decides. It reads normalized text. A chunk with `ai` true is measured in the `block` scope only, can only hold, and counts in no other scope.

| Scope | failed | held |
|---|---|---|
| `document`: the Markdown; the native chunk texts together | at least 20 and 5% | at least 50; or at least 5 and 1%; or at least 10 inside words |
| `page`: the texts of the native chunks that lie on one page only | at least 20 and 10% | at least 5 and 1%; or at least 10 inside words |
| `table`: the `text` of a chunk with `table` set | at least 10 and 10% | at least 3 |
| `block`: a Markdown block (split at blank lines); a chunk's `text`; its `embed_text` | at least 50 and 20% | at least 5 and 1% |
| `heading`: the headings of a chunk, joined with a space | never | at least 3 |

A small scope never fails a whole document: one formula in a symbol font is held, and the approver can accept it.

- `metrics`: `{"gate": 1, "replacement_chars", "private_use_chars", "share" (the larger of the Markdown's and the chunks' share, 4 decimals), "affected_chunks", "affected_page_count", "affected_pages" (the first 20 numbers)}`. The two counts come from the Markdown or the chunks, whichever has more. A page or chunk is affected when a scope of it is held or failed.
- `normalize.py` gets `normalize_response(resp) -> tuple[str, list[dict]]`, the code of `process_revision.py:268-281` moved. The job and `kh bench-processing` both use it.
- `assess(resp, content_type, *, integrity: Integrity)`: the parameter is required, so no caller can forget it. `metrics["text_integrity"]` is always set. After the `no_pages` rule: verdict `failed` gives `Quality("failed", ["unreadable_text"])`. Verdict `held` adds the degraded reason `some_unreadable_text`.
- `client.py`: `ConverterBadEncoding(ConverterRejected)`, raised instead of `ConverterRejected` when validation failed and the body is not valid UTF-8, or parses as JSON whose text cannot be encoded as UTF-8. The job and the bench command give it the reason `invalid_encoding`.
- `config_hash` adds `"quality_gate": GATE` to its payload; the stored `config` gets the same key.
- Words in `reasons.ts`:
  - `unreadable_text`: `most of the text, or of one part of it, is unreadable (often a font problem in the file); ask for a new export or a scan`
  - `some_unreadable_text`: `some characters are unreadable; compare the text with the original`
  - `invalid_encoding`: `the converter returned text that is not valid; reprocess the document, and report it if it happens again`
  - `text_recovered`: `some pages were read by OCR because their text could not be read; compare names and amounts with the original`
  - `not_checked`: `this text is older than the check for unreadable text; an administrator must reprocess the document`

Rejected: failing on any U+FFFD (a text about Unicode would never publish); one ratio for the document (hides one bad page); severe damage as degraded (an approver could publish it); deleting the characters; a check in the converter (the hub does not trust it).

### 3.2 Old extractions and reprocessing

- Migration `0028_text_check.sql` replaces two functions, each with its whole latest body and its grants.
  - The five-argument `kh.publish_revision` (0023): the rendition query also needs `quality #> '{metrics,text_integrity}' IS NOT NULL`; otherwise `P0K15` as today. A page left open can send the id of an older `passed` rendition.
  - `kh.rendition_ready` (0023). (a) A `passed` rendition without that key publishes and activates nothing: it audits `rendition_held` with reason `not_checked`. Migrations run before the services restart, so an old worker can still finish a job. (b) When the rendition's content is the published content and the newest publishable pending revision has other content, it goes on to the activation branch instead of returning `none`. Without this a repaired published text stays inactive while an update is pending, and later runs queue nothing.
- `review/service.py`: for a pending proposal whose rendition is `passed` or `degraded` without that key, `allowed_decisions(state, checked=False)` returns only reject and changes, and the reason `not_checked` is added. `checked` is a required keyword.
- The version in the stored figures is not compared in SQL. A later, stricter `GATE` that must block older renditions needs a migration that compares it.
- `_TARGETS` returns one row per content that can be published: the published revision, and for each other content hash among the pending revisions whose `base_revision` is the published one, the newest revision with it. `--limit` counts conversions. After the upgrade a held update can publish by itself once it passes; the runbook says so.
- A failed reprocess never touches the published text (unchanged rule). When that text is itself the damaged one, the runbook says to withdraw the document.

Rejected: checking old artifacts when they are read (a second path for the same rule, and the review role cannot see the chunks); marking old renditions failed in a migration (SQL cannot read the artifacts, and good documents would be hit).

### 3.3 Recovery (converter)

New module `src/kh_convert/pdf_backend.py`, imported only inside `convert()`:

```python
class PageBackend(ThreadedDoclingParsePageBackend):
    """docling-parse text; a page with a broken text layer is drawn by pypdfium2."""

    def __init__(self, result, rendered, owner):
        super().__init__(result, rendered)
        self._owner = owner
        self._drawn = None  # None: not decided; False: docling-parse draws; else the pypdfium2 page

    def unload(self):
        if self._drawn:
            self._drawn.unload()
            self._drawn = None

    def get_page_image(self, scale=1, cropbox=None):
        if self._drawn is None:
            cells = self.get_visible_text_cells() or []
            broken = is_broken_text_layer("\n".join(c.text for c in cells))
            if broken:
                count = sum(len(w) for c in cells for w in c.text.split())
                self._owner.broken_chars[self.page_no] = count
            self._drawn = self._owner.pdfium_page(self.page_no) if broken else False
        if self._drawn:
            return self._drawn.get_page_image(scale, cropbox).convert("RGB")
        return super().get_page_image(scale, cropbox)


class PdfBackend(ThreadedDoclingParseDocumentBackend):
    _pdfium = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.broken_chars = {}  # page number -> characters of the dropped text layer

    def unload(self):
        with pypdfium2_lock:
            if self._pdfium is not None:
                self._pdfium.close()
                self._pdfium = None
        super().unload()

    def iter_pages(self):
        for page in super().iter_pages():
            yield PageBackend(page._result, page._rendered, self)

    def pdfium_page(self, page_no):
        with pypdfium2_lock:
            if self._pdfium is None:
                source = self.path_or_stream
                self._pdfium = pdfium.PdfDocument(
                    source.getvalue() if isinstance(source, BytesIO) else source
                )
            return PyPdfiumPageBackend(self._pdfium, self.document_hash, page_no - 1)
```

- Imports: `is_broken_text_layer` from `docling.utils.text_quality`, `pypdfium2_lock` from `docling.utils.locks`, `PyPdfiumPageBackend` from `docling.backend.pypdfium2_backend`, `pypdfium2 as pdfium`.
- `convert()`: `PdfFormatOption(pipeline_options=pdf_options, backend=PdfBackend)` and `replace_broken_text_layer=True` in the Tesseract options. Docling's detector judges each page: at least 20 characters, and unreadable characters at 3% or more, or on many lines, or implausible letters. Such a page is read by full-page OCR and its PDF text dropped; other pages keep theirs.
- It is one pass, in the same child process, under the same time and memory limits. There is no retry. If pypdfium2 cannot open the file, the page fails; it is never drawn from the damaged map.
- Contract: `ReplacedPage(page: int, chars_before: int, chars_after: int)` and `ConvertPages.ocr_replaced: list[ReplacedPage] = []`, one entry per page with Docling's `_broken_text_layer` set. `chars_before` is `broken_chars[page]` of the backend (`result.input._backend`, or 0 when it is gone). `chars_after` is the non-whitespace characters of the OCR cells in `page.assembled.elements[].cluster.cells`, each cell once. The off-by-one of `ocr` is fixed.
- A replaced page is incomplete when `chars_after` is 0 or below 0.7 of `chars_before`: OCR drops the whole old layer, so what it misses leaves no unreadable character behind.
- Hub: when `ocr_replaced` is not empty, `metrics["text_recovery"] = {"method": "page_ocr", "pages": [first 20], "page_count": n, "incomplete_pages": [first 20], "outcome": "recovered" | "not_recovered"}`. `recovered` means no incomplete page and a check verdict of `ok`. An incomplete page adds the degraded reason `recovery_incomplete` (words: `some pages read by OCR are missing text; compare them with the original`). A `recovered`, passed or degraded result also gets the reason `text_recovered`, which, like `ai_descriptions`, does not change the state. The time is the existing `seconds` of the conversion.
- Metric: `kh_text_recovery_total{outcome}`.
- `kh_convert.__version__` becomes `0.2.0`.
- Fixture: `src/kh_convert/selftest-broken.pdf`, written by `scripts/make_broken_pdf.py`, invented text only. Pages 1 and 2 use fonts whose ToUnicode map keeps `a` to `m` and sends every other code from 33 to 255 to U+FFFD. Page 3 uses Helvetica with WinAnsi encoding and no map. Fonts are not embedded, which is the harder case. The standard fonts of pypdfium2 have no ő and ű, so the script draws the two strokes over `o` and `u` as lines.

Rejected: Docling's switch alone (digits without U+FFFD, section 2); pypdfium2 for all PDFs (changes the text of every good document); a second full conversion (double time and memory); full-page OCR for the whole file (loses the good text of the other pages).

### 3.4 Specs and architecture

Spec change `unreadable-pdf-text`, capability `document-indexing`. No architecture change: no component, port or dependency is added.

## 5. Manual steps

### Before implementation

None.

### After implementation

**ma1: accept the fix on the original file (45 minutes).** Do it on the host that holds the file. Nothing of it leaves the host; report only the outcome.
1. In a checkout of the branch run `docker build -t knowledge-hub:check .` and `docker build -f Dockerfile.convert -t kh-convert:check .`.
2. Set up a test installation as "Bootstrap" and "First setup" of the [deployment guide](https://github.com/tkcs-lab/knowledge-hub/blob/fix/unreadable-pdf-text/docs/guides/deployment.md) say, with `KHCTL_IMAGE=knowledge-hub:check` on every `khctl` call and `converter.image: kh-convert:check` in `deployment.yaml`. `khctl status` shows every line ok.
3. Upload the file and call `sync_document` under a policy that needs an approver, as the [feeds guide](https://github.com/tkcs-lab/knowledge-hub/blob/fix/unreadable-pdf-text/docs/guides/feeds.md) says.
4. Run `kh renditions list --doc doc:<uuid>` until the newest row is `passed`, `degraded` or `failed`. It prints counts and reasons, no text.
5. When it is `failed`: open the review page. Only Reject and Request changes are offered. The fix holds, the recovery does not cover this file.
6. When it is `passed` or `degraded`: open the review page and the original side by side. Compare five sentences, every amount, every date and every table.
7. Report: state, reasons, `share`, `page_count` and `incomplete_pages` of `text_recovery`, and pass or fail. No text and no file name.

## 6. Risks and open questions

- The recovery uses names that Docling does not promise to keep (`_result`, `_rendered`, `_broken_text_layer`). Docling is pinned, and the self-test fails when one changes.
- Text that is wrong but made of ordinary letters (a shifted map) is found neither by Docling nor by the check. The guide says so. Checked: a map shifted by seven letters passes.
- OCR can misread an amount. That holds for every scan today; the reason `text_recovered` tells the approver. With a policy that publishes by itself nobody reads it first.
- The limits come from synthetic files and Docling's own 3%. A file with many unmapped formula signs may be held; the approver can accept it.
- A filled form field on a replaced page may be missing from the second renderer's picture. The character count catches a large loss only.
- A scan with an invisible broken text layer is not flagged by Docling; the check still judges its text.
- Before the release, `kh bench-processing` on a private corpus shows whether the limits hold ordinary files.
- The CI job `convert-image` runs on the pull request only, so it first runs when implement opens it. A failure there is a code fix in the files of p3.
- Whether the private file is repaired is known only after ma1. If not, it stays refused, which the issue accepts.
- The worker of p3 cannot run the full pipeline: the models are blocked in its network.
- The upgrade queues a conversion of every processed document. The runbook already does this in batches.

## Implementation manifest

```yaml
plan_slug: unreadable-pdf-text
manifest_version: 2
feature_branch: fix/unreadable-pdf-text
tracking_issue: 142
spec_change: unreadable-pdf-text
max_parallel: 2
manual_before: []
manual_after:
  - id: ma1-private-original
    title: Accept the fix on the original file
    why: The original is confidential, so only its owner can run it, on its own host
verify_after_merge:
  - .venv/bin/python -m pytest -q -m unit
final_checks:
  - tld plan deviations check --file docs/plans/142/deviations.md --plan docs/plans/142/plan.md --all exits 0
  - CHANGELOG.md has entries under "## [Unreleased]" and no new version heading
  - tld ops docs-index check --profile .tld/toolkit.yaml exits 0
  - tld ops spec validate --profile .tld/toolkit.yaml exits 0 and openspec/changes/unreadable-pdf-text does not exist
  - npm --prefix web run verify exits 0
phases:
  - id: p1-text-check
    title: Check the extracted text and refuse unreadable text
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/processing/integrity.py
      - src/knowledge_hub/processing/normalize.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/processing/config.py
      - src/knowledge_hub/processing/client.py
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/admin/bench_cmd.py
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - tests/support/fake_converter.py
      - tests/unit/test_processing_integrity.py
      - tests/unit/test_processing_normalize.py
      - tests/unit/test_processing_quality.py
      - tests/unit/test_processing_config.py
      - tests/unit/test_processing_client.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_bench_cmd.py
    edit:
      - src/knowledge_hub/processing/integrity.py
      - src/knowledge_hub/processing/normalize.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/processing/config.py
      - src/knowledge_hub/processing/client.py
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/admin/bench_cmd.py
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - tests/support/fake_converter.py
      - tests/unit/test_processing_integrity.py
      - tests/unit/test_processing_normalize.py
      - tests/unit/test_processing_quality.py
      - tests/unit/test_processing_config.py
      - tests/unit/test_processing_client.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_bench_cmd.py
    read:
      - src/knowledge_hub/processing/contract.py
      - tests/fixtures/convert/response-v1.json
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_processing_integrity.py tests/unit/test_processing_normalize.py tests/unit/test_processing_quality.py tests/unit/test_processing_config.py tests/unit/test_processing_client.py tests/integration/test_process_revision.py tests/integration/test_bench_cmd.py tests/integration/test_reprocess.py
    brief: |
      Read first: docs/guides/document-processing.md (sections "The pipeline" and "Quality rules")
      Design: section 3.1, with its exact names, limits and texts.
      1. integrity.py: GATE, the limits as named constants, Integrity, measure().
      2. normalize.py: normalize_response(resp), the code of process_revision.py lines 268-281 moved without a change in its result.
      3. quality.py: the required integrity parameter, metrics["text_integrity"], the two reasons at the places section 3.1 names.
      4. config.py: "quality_gate" in the payload of config_hash. process_revision.py: the same key in the stored config.
      5. client.py: ConverterBadEncoding as section 3.1 says. Never put a part of the body into the exception text.
      6. process_revision.py and bench_cmd.py: normalize_response, measure, assess; the reason invalid_encoding for ConverterBadEncoding (catch it before ConverterRejected).
      7. reasons.ts: the five texts. reasons.test.ts (create it if it does not exist): each code has its text.
      8. fake_converter.py: mode "unreadable" (Markdown and chunks with 5065 U+FFFD among 8325 non-whitespace characters, generated, 5 pages) and mode "unreadable_page" (40 clean pages, page 7 unreadable; one chunk per page).
      9. Unit tests, one case at and one just below each limit of the table; 60.84%; damage only in Markdown, only in text, only in embed_text, only in a table chunk (each failed) and only in headings (held); a seven-character private-use formula block is held, not failed; 45 U+FFFD inside words of 5000 characters are held; a damaged AI chunk holds and never fails; two U+FFFD in Hungarian text pass; private-use bullets at line starts pass; lone private-use characters in the middle of a line count; an empty text. Client: a body with byte 0xFF, a body with a lone surrogate, a body with a valid U+FFFD, a body that is no JSON. Update the pinned hash in test_processing_config.py: the change is intended.
      10. Integration tests in test_process_revision.py: "unreadable" under the auto policy and under a review policy gives failed, a pending revision, no artifacts and no chunks, and kh.publish_revision refuses with and without accept; "unreadable_page" gives failed with affected_pages [7]; a fake mode "some_unreadable" (30 U+FFFD among 2000 characters) gives degraded with some_unreadable_text; an unreadable update of a published document keeps the published revision, active rendition and chunks; the blob key, sha256 and digest of the revision are unchanged; quality and diagnostics hold no text of the document.
      Stop with status=blocked if a caller of assess outside process_revision.py, bench_cmd.py and the tests exists.
    acceptance:
      - "Scenarios \"Mostly unreadable document\", \"Damage on one page\", \"Damage in only one of the texts\" \"Isolated replacement characters\" and \"A little damage\" are covered by named tests"
      - "npm --prefix web run verify exits 0; the worker runs it and pastes the result"
  - id: p2-old-extractions
    title: Refuse unchecked extractions and reprocess pending updates
    depends_on: [p1-text-check]
    complexity: S
    touches:
      - src/knowledge_hub/migrations/0028_text_check.sql
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/admin/reprocess_cmd.py
      - tests/unit/test_review_service.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/integration/test_publish_definers.py
      - tests/integration/test_rendition_definers.py
      - tests/integration/test_rest_reviews.py
      - tests/integration/test_review_actions.py
      - tests/integration/test_reprocess.py
    edit:
      - src/knowledge_hub/migrations/0028_text_check.sql
      - src/knowledge_hub/review/service.py
      - src/knowledge_hub/admin/reprocess_cmd.py
      - tests/unit/test_review_service.py
      - tests/integration/test_migrate_runner.py
      - tests/integration/test_migration_0017.py
      - tests/integration/test_publish_definers.py
      - tests/integration/test_rendition_definers.py
      - tests/integration/test_rest_reviews.py
      - tests/integration/test_review_actions.py
      - tests/integration/test_reprocess.py
    read:
      - src/knowledge_hub/migrations/0023_rendition_hardening.sql
      - src/knowledge_hub/migrations/0026_trust_zone.sql
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_review_service.py tests/integration/test_migrate_runner.py tests/integration/test_migration_0017.py tests/integration/test_publish_definers.py tests/integration/test_rendition_definers.py tests/integration/test_rest_reviews.py tests/integration/test_review_actions.py tests/integration/test_reprocess.py
    brief: |
      Read first: docs/architecture/design.md (section "Document processing")
      Design: section 3.2.
      1. 0028_text_check.sql: CREATE OR REPLACE of the five-argument kh.publish_revision and of kh.rendition_ready, both copied from 0023, with the changes of section 3.2; repeat their REVOKE and GRANT. Before that, `grep -ln "FUNCTION kh.publish_revision(\|FUNCTION kh.rendition_ready(" src/knowledge_hub/migrations/*.sql` must show 0023 as the last file for both; otherwise copy from the later one.
      2. Add the file name to the lists in test_migrate_runner.py and test_migration_0017.py.
      3. service.py: allowed_decisions(state, *, checked: bool); proposal() passes checked=False and adds the reason not_checked when the rendition is passed or degraded, the revision is pending and processing.quality.metrics.text_integrity is missing.
      4. reprocess_cmd.py: _TARGETS as section 3.2 says (published revision UNION ALL DISTINCT ON (sha256) of the pending revisions with base_revision IS NOT DISTINCT FROM published_revision and another sha256, newest first). Order by document id, then created_at. Update the comment above it and the module text.
      5. Tests that insert a passed or degraded rendition by hand and then publish or activate it: add {"metrics": {"text_integrity": {"gate": 1}}} to its quality.
      6. New tests: publish_revision refuses a passed and an accepted degraded rendition without the key (P0K15), also when a newer checked one exists; rendition_ready on an unchecked passed rendition neither publishes nor activates and audits not_checked; with a newer pending update of other content and rule now, rendition_ready activates the published content's checked rendition; the review page offers only reject and changes and shows not_checked.
      7. test_reprocess.py: a published document with a pending update of other content prints "queued 2", and "queued 1" when only the title differs; two pending revisions of two different contents print "queued 3"; --limit 1 queues one; with a policy that updates by itself, a failing pending update leaves the published content's new rendition active, in both job orders; a reprocess that ends unreadable (mode "unreadable", with a changed info["kh_convert"]) leaves active_rendition and the chunks; a pending, never published document whose old rendition passed becomes failed and cannot be approved, also not with the old rendition id.
      Stop with status=blocked if an approval path exists that does not call the five-argument kh.publish_revision for a processed revision.
    acceptance:
      - "Scenarios \"Extraction older than the check\", \"Pending update of a published document\", \"Failed reprocessing keeps the published text\", \"Reprocessing while an update is pending\", \"Auto policy publishes after a passed rendition\", \"Auto policy does not publish before conversion\", \"Degraded rendition is held\", \"Failed conversion keeps the published revision\", \"Reprocess with a new configuration activates a passed rendition\" and \"Reprocess with an unchanged configuration queues nothing\" are covered by named tests"
  - id: p3-page-recovery
    title: Read broken PDF pages by OCR
    depends_on: [p1-text-check]
    complexity: M
    touches:
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/worker.py
      - src/kh_convert/__init__.py
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest-broken.pdf
      - scripts/make_selftest_pdf.py
      - scripts/make_broken_pdf.py
      - tests/unit/test_selftest_pdf.py
      - tests/unit/test_kh_convert_requirements.py
      - tests/unit/test_kh_convert_pages.py
    edit:
      - src/kh_convert/pdf_backend.py
      - src/kh_convert/worker.py
      - src/kh_convert/__init__.py
      - src/kh_convert/selftest.py
      - src/kh_convert/selftest-broken.pdf
      - scripts/make_selftest_pdf.py
      - scripts/make_broken_pdf.py
      - tests/unit/test_selftest_pdf.py
      - tests/unit/test_kh_convert_requirements.py
      - tests/unit/test_kh_convert_pages.py
    read:
      - src/kh_convert/server.py
      - Dockerfile.convert
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_selftest_pdf.py tests/unit/test_kh_convert_requirements.py tests/unit/test_kh_convert_pages.py tests/unit/test_kh_convert_server.py tests/unit/test_kh_convert_chunks.py tests/unit/test_release_metadata.py
    brief: |
      Read first: docs/architecture/design.md (section "Document processing"), docs/architecture/release.md
      Design: section 3.3, with its code and exact names.
      1. pdf_backend.py: the two classes of section 3.3 with type hints and both unload methods. worker.py imports it inside convert().
      2. worker.py: backend and replace_broken_text_layer as section 3.3 says; _page_numbers no longer adds 1 and returns (count, without_text, ocr, replaced), replaced being the list of {page, chars_before, chars_after} of section 3.3, sorted by page; pages.ocr_replaced in the answer; failure() answers with ocr_replaced []. Correct the comment about 0-based numbers.
      3. __init__.py: 0.2.0.
      4. make_selftest_pdf.py: move the part of build() that writes offsets, xref and trailer into assemble(objects: dict[int, bytes]) -> bytes. selftest.pdf must not change by one byte.
      5. make_broken_pdf.py: uses the helpers of make_selftest_pdf. Objects: 1 catalog, 2 pages, 3 to 5 the three pages, 6 to 8 their contents, 9 Helvetica and 10 Helvetica-Bold with the /Encoding and /Differences of make_selftest_pdf and /ToUnicode 11, 11 the damaged map (bfchar blocks of at most 100 entries for codes 33 to 255: 97 to 109 map to themselves, all others to FFFD), 12 the encoding dictionary, 13 Helvetica and 14 Helvetica-Bold with /WinAnsiEncoding and no ToUnicode. Page 3 uses 13 and 14 and draws page_two() of make_selftest_pdf.
         Page 1: Helvetica-Bold 20 at (72, 760) "Broken font self-test"; Helvetica 14 at (72, 725) "Az őrző és a tűzoltó"; 12 at (72, 695) "Budget by role:"; table_ops(72, 675, [130, 120, 170], 24, rows) with the rows Beosztas, Osszeg, Megjegyzes / Portas, 1 250 000 Ft, ejszakai muszak / Gondnok, 640 500 Ft, kulso szolgalat / Takarito, 385 200 Ft, napi muszak. Page 2: Helvetica 12 at (72, 760) "The second broken page lists the dates." and at (72, 735) "2026-03-15 and 2026-11-30".
         The base letters of ő and ű are written as o and u. Over each come two lines from (x + w*d, y + 0.58*size) to (x + w*d + 0.09*size, y + 0.73*size) for d in 0.30 and 0.62, line width 0.07*size, where w is the letter's width. Helvetica widths in 1/1000: space 278, A 667, z 500, o 556, r 333, é 556, s 500, a 556, t 278, u 556, l 222, ó 556.
      6. selftest.py: check_broken_font(artifacts), called in run() after the first conversion. It converts selftest-broken.pdf and fails with a message unless: status success; the pages of ocr_replaced are [1, 2] and every entry has chars_after at least 0.7 of chars_before; no U+FFFD in the Markdown or in a chunk; with all whitespace removed the Markdown has Azőrzőésatűzoltó, 2026-03-15 and 2026-11-30; the Markdown line with Portas has 1250000Ft and ejszakaimuszak and neither 640500 nor 385200, and the same way for Gondnok (640500Ft) and Takarito (385200Ft); every chunk with a table has page_from 1 and page_to 1; the sentences of page 3 are in the Markdown unchanged. run() also fails when the ordinary selftest.pdf has a non-empty ocr_replaced.
      7. Tests: test_selftest_pdf.py also covers the new script and file; test_kh_convert_requirements.py asserts replace_broken_text_layer=True and backend=PdfBackend in the worker source; test_kh_convert_pages.py tests _page_numbers with small fake objects (a page 1 with OCR text gives [1]; a replaced page gives its two counts).
      Do not try to download models. The CI job convert-image runs the self-test on the pull request; say in the report that it did not run here. Run `python3 scripts/release_metadata.py check` and paste the result.
      Stop with status=blocked if docling 2.156.0 is no longer the pinned version in convert/requirements.txt.
    acceptance:
      - "Scenario \"Page with a broken font\" is covered by check_broken_font in the self-test, which run() calls"
      - "python3 scripts/release_metadata.py check exits 0"
  - id: p4-recovery-record
    title: Record the recovery and hold incomplete pages
    depends_on: [p1-text-check]
    complexity: S
    touches:
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/metrics.py
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_quality.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_metrics.py
    edit:
      - src/knowledge_hub/processing/contract.py
      - src/knowledge_hub/processing/quality.py
      - src/knowledge_hub/indexer/process_revision.py
      - src/knowledge_hub/metrics.py
      - web/src/reader/components/reasons.ts
      - web/src/reader/components/reasons.test.ts
      - tests/support/fake_converter.py
      - tests/unit/test_processing_contract.py
      - tests/unit/test_processing_quality.py
      - tests/integration/test_process_revision.py
      - tests/integration/test_metrics.py
    read:
      - src/knowledge_hub/processing/integrity.py
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_processing_contract.py tests/unit/test_processing_quality.py tests/integration/test_process_revision.py tests/integration/test_metrics.py
    brief: |
      Read first: docs/guides/document-processing.md (section "Quality rules")
      Design: section 3.3, the contract, hub and metric points.
      1. contract.py: ReplacedPage and ConvertPages.ocr_replaced with the default [].
      2. quality.py: metrics["text_recovery"] and the reasons recovery_incomplete and text_recovered as section 3.3 says; text_recovered goes in where ai_descriptions does. A failed result keeps only its own reason; its metrics still hold text_recovery.
      3. metrics.py: text_recovery(outcome) and kh_text_recovery_total{outcome}, copied from the pattern of rendition_final; process_revision.py calls it once per conversion with a text_recovery.
      4. reasons.ts and reasons.test.ts: recovery_incomplete.
      5. Tests: fake modes "recovered" (one replaced page, chars 100 and 98, clean text), "incomplete" (chars 100 and 0) and "not_recovered" (as "unreadable", with five replaced pages); unit cases at chars_after 70 and 69 of 100; integration tests for all three, with the metric and with an earlier published revision left alone; a contract case without the field (an old converter).
      Run `npm --prefix web run verify` and paste the result.
      Stop with status=blocked if processing/integrity.py does not exist.
    acceptance:
      - "Scenarios \"Recovery fails\" and \"Recovery loses text\" are covered by named integration tests"
      - "npm --prefix web run verify exits 0"
  - id: p5-docs-and-retirement
    title: Documents, changelog and specs
    depends_on: [p2-old-extractions, p3-page-recovery, p4-recovery-record]
    complexity: M
    touches:
      - docs/guides/document-processing.md
      - docs/guides/runbook.md
      - docs/guides/governance.md
      - docs/guides/capacity.md
      - docs/architecture/design.md
      - docs/reference/configuration.md
      - docs/README.md
      - CHANGELOG.md
      - openspec/**
    edit:
      - docs/guides/document-processing.md
      - docs/guides/runbook.md
      - docs/guides/governance.md
      - docs/guides/capacity.md
      - docs/architecture/design.md
      - docs/reference/configuration.md
      - docs/README.md
      - CHANGELOG.md
      - openspec/specs/document-indexing/spec.md
    read:
      - src/knowledge_hub/processing/integrity.py
    verify:
      - run: .venv/bin/python -m pytest -q tests/unit/test_docs_links.py
    brief: |
      Read first: docs/guides/document-processing.md, docs/guides/runbook.md (section "Document processing"), docs/architecture/design.md (section "Document processing")
      1. document-processing.md: the new reasons in "Quality rules" with the table of limits of section 3.1; a section "Unreadable text and OCR recovery" (form fields, invisible broken scans, what is detected, what the converter does, what the stored figures mean, that letters mapped to other ordinary letters are not found, that recovered amounts need a look); "Reprocessing" (pending updates, extractions older than the check cannot be approved); a section "Check a private file on its own host" with the steps of ma1 in section 5 in general words; kh_text_recovery_total in "Metrics"; in "Upgrade order" the hub is deployed before the converter, because an older hub rejects the new answer.
      2. runbook.md: the reprocess row (pending updates), the reasons some_unreadable_text, unreadable_text, recovery_incomplete and invalid_encoding with the action for each (a failed rendition is queued again only with --retry-failed, and the same file fails the same way), and in "Upgrade of the converter": this release converts everything again, a held update can then publish by itself, the hub goes first, pending originals cannot be approved until then, a published document whose new rendition failed with unreadable_text still shows its old text: withdraw it, or feed a new export or a scan.
      3. governance.md: the approver's view of not_checked, text_recovered and unreadable_text. capacity.md: the metric. configuration.md: the kh reprocess row and the sentence on the configuration hash, edited in place; the file is at its limit of 400 lines and must not grow.
      4. design.md: in "Renditions", "The gate" and "The converter", the check, migration 0028 (a later stricter GATE needs a migration that compares the version) and the second renderer, each with its reason from section 3.
      5. CHANGELOG.md under "## [Unreleased]": Fixed (unreadable text passed, issue #142; page numbers of OCR pages were one too high), Added (OCR recovery, the reasons, the metric), Changed (every document is converted again; old extractions cannot be approved until reprocessed; kh reprocess covers pending updates).
      6. Specs, in this order: (a) reconcile openspec/changes/unreadable-pdf-text with the deviations file; (b) `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs` must exit 0, otherwise stop with status=blocked; (c) `tld ops spec archive --profile .tld/toolkit.yaml unreadable-pdf-text`; (d) `tld ops spec validate --profile .tld/toolkit.yaml` exits 0; (e) `grep -rn "TBD" openspec/specs` prints nothing; (f) commit.
      7. docs/README.md: no new row; adjust the row of the document processing guide when it does not mention unreadable text. Run `tld ops docs-index check --profile .tld/toolkit.yaml` until it exits 0.
    acceptance:
      - "tld ops docs-index check and tld ops spec validate exit 0"
      - "no document has more than 400 lines"
```
