## Why

Issue #163: recognition, checking, chunking, indexing and publication of a converted document are one step with one identity today. A new table format needs new OCR, a doubtful reading looks like a sound one, Docling can be configured only through a few settings, and a better but slow local model cannot be used at all.

## What Changes

- Conversion runs in separate stages that are stored and repeated on their own.
- Administrators describe processing in profiles with Docling's own option names; a separate security policy keeps addresses, paths, code and downloads out of their reach.
- A converted text carries an assessment: not assessed, clear under the stated checks, uncertain or failed.
- PDFs, pictures, Word, PowerPoint, Excel and HTML originals are each checked against their own original; which checks apply is fixed per format and pipeline.
- The further conditions of an automatic promotion about a text layer and form controls read facts measured from the original.
- The text and its index are published in one step.
- An optional second recognition by a local model runs in a durable queue and gives a candidate that a person or an explicit rule promotes.
- Full pages of a local-only group may reach only an approved private endpoint, under stated conditions.
- Existing installations keep their behaviour until an administrator chooses a profile.

## Capabilities

### New Capabilities
- `processing-profiles`: declarative processing profiles, discovery, validation and the security policy.
- `document-enhancement`: the optional second recognition, its queue, candidates, promotion and rollback.

### Modified Capabilities
- `document-indexing`: stages, assessment, atomic publication, re-running one stage and registering old results.
- `knowledge-governance`: approval with a prepared index, and purge of all processing results.
- `mcp-search-and-read`: assessment fields in answers.
- `trust-zones`: conditions for full pages of a local-only group.
- `distribution`: the enhancement services.
- `admin-panel-and-ops`: processing and queue controls.
- `web-ui`: assessment and candidates in the application.

## Impact

Additive database migrations, a new converter image with Docling 2.159.2, optional services that are off by default, and new optional keys in kh.yaml and deployment.yaml. No document is reprocessed by the upgrade.
