## Why

Issue #163 splits document processing into separate stages, opens Docling's configuration behind a security boundary and adds an optional second recognition by a local model.

## What Changes

- New part `ProfileResolver`: checks declarative processing profiles against the installed Docling and the security policy.
- New part `Enhancement`: the durable queue of the optional second recognition.
- New part `DocumentGate`: the only way to the approved local document model.
- New part `CandidateReview`: evaluation, promotion and rollback of candidates.
- `DocumentProcessing` and `Converter` describe their separate stages.
- Amendment 1: `Converter` measures evidence against the original of each format and source facts; `DocumentProcessing` applies the checks per format and pipeline and stores the facts; `CandidateReview` names the facts the further conditions read.

## Impact

The model file of the ingestion package. No other package changes; `CandidateReview` uses the governance and sign-in parts that exist.
