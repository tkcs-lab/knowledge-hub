# docling-processing

## Why

Issue #111: the hub must accept heterogeneous originals (PDF, scans, Office files, HTML, images) and turn them into searchable,
citable text with established open-source document processing (Docling), while the hub keeps identity, storage, authorization,
authority, approval, provenance and retrieval.

## What Changes

- New part def `Ingestion::DocumentProcessing`: renditions, quality check, artifact store, activation.
- New part def `Ingestion::Converter`: the stateless Docling conversion service, without credentials.
- New part def `HubRuntime::UploadIngress`: the hub-key upload endpoint for originals.
- `Indexer` depends on `DocumentProcessing`; `ReviewPage`, `McpTools` and `AdminSetup` read or reprocess renditions.

## Impact

One more container (the converter) on an internal network; the hub image does not gain Docling or torch.
