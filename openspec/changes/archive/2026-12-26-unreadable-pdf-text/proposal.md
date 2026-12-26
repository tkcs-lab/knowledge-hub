## Why

Issue #142: a PDF whose extracted text was 60.84% replacement characters got a passed extraction with no reason, so it could be approved, published and searched.

## What Changes

- The extracted text and every chunk are checked for unreadable characters; mostly unreadable text fails, a little damage is held, isolated characters pass.
- A PDF page whose text layer is broken is read by OCR during the same conversion.
- An extraction made before the check cannot be approved until the document is reprocessed.
- `kh reprocess` also covers a pending update of a published document.

## Capabilities

### Modified Capabilities
- `document-indexing`: the check, the recovery and the wider reprocessing.

## Impact

One migration. Every configuration hash changes, so the corpus is converted once more after the upgrade. No new setting.
