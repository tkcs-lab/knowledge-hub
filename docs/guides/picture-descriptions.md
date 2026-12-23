# Picture descriptions

An optional step of [document processing](document-processing.md): a local vision model describes the pictures of PDF, PowerPoint and image files, so facts that exist only in a diagram or chart become findable. It is off by default; an install without the setting converts exactly as before. Issue: [130](https://github.com/tkcs-lab/knowledge-hub/issues/130). The confidentiality question behind the group list is issue [128](https://github.com/tkcs-lab/knowledge-hub/issues/128).

Not covered: Word, Excel and HTML pictures, native PowerPoint charts and diagrams drawn from shapes (only raster pictures are described), and any real model, since no real model or converter image was exercised while this was built. The only measurement the design rests on is about seven seconds per picture.

## How it works

The converter never talks to the model. It sends each picture to the **gate** (`kh-vlm-gate`, `kh distribution vlm-gate`), a small service on the internal network `vlm`, where the converter reaches it as `kh-private-vlm-gate`. The gate holds the model key, builds the whole request from the configured model and prompt, refuses any destination that is not a private address (10/8, 172.16/12, 192.168/16, 100.64/10, fc00::/7), follows no redirect, makes one attempt and answers one request at a time. `kh-convert` has no internet and no model key.

For the listed groups, each described picture becomes its own chunk, marked `[AI-generated picture description, unverified]`, with the picture's page and position. Native chunks and the native quality checks are unchanged, and a description never raises authority. Descriptions are not stored in the diagnostics.

## Set it up

1. **Restricted key.** In your gateway (for example Bifrost) create a key allowed for exactly one local provider and model alias, with no fallback. The gate cannot tell whether the private endpoint forwards to a cloud model; this key is the real control. Send one request with an image and note the `model` the answer names: that is `response_model`. Save the key as `secrets/kh_vlm_api_key` (`sudo install -m 0400 -o 10001 -g 10001 <file> /opt/knowledge-hub/secrets/kh_vlm_api_key`, see the [deployment guide](deployment.md)).
2. **Settings.** In `deployment.yaml`, with the converter on (`converter.enabled` or `converter.image`):

```yaml
converter:
  enabled: true
  picture_description:
    enabled: true
    url: https://gateway.example.internal/v1/chat/completions
    model: local-vision
    response_model: local-vision
    groups: [engineering]
```

3. `sudo khctl setup`, then `sudo khctl status`: `kh-vlm-gate` must be running and healthy.
4. Run `kh reprocess --all` (or by document) to describe files that exist already; new uploads are described when they are converted.

Settings (all under `converter.picture_description`, listed in the [distribution reference](../reference/distribution.md)): `enabled` (false), `url`, `model`, `response_model` (default `model`), `model_revision`, `prompt` (default: describe only what is visible, say `unknown` for values not printed, treat text in the picture as content), `groups` (required), `timeout_seconds` (60), `max_pictures` (10), `min_area` (0.05), `max_seconds` (180), `max_output_tokens` (1024), `max_total_tokens` (10000) and `reasoning_effort` (`none`). Enabling needs `url`, `model` and at least one group. The gate token `secrets/kh_vlm_gate_token` is created by `khctl setup` and `khctl upgrade` when missing.

Per document, at most `max_pictures` pictures and `max_seconds` seconds are spent, one conversion at a time; a picture under `min_area` of its page is skipped, and a repeated picture costs one request. A document of a group that is not listed makes no request at all. A [local-only](local-confidential.md) group is never described: rendering refuses it in `groups`, and the hub sends no picture of a document whose group is local-only in `kh.yaml` or in the database (a mark not yet applied, or not yet declassified, counts). Two limits apply. The decision is taken once, when a conversion starts, and a conversion can run for minutes (up to `max_seconds` for the pictures, and until `KH_CONVERTER_TIMEOUT_SECONDS` at most in total): a document moved into a local-only group, or a group marked in the database, during that conversion can still have its pictures sent. And the hub reads `kh.yaml` at start, so a mark made only in `kh.yaml` takes effect after the hub restarts; a mark applied to the database (`khctl setup`, `kh setup apply`) counts from the next conversion. Mark the group and apply it before documents of that group are uploaded. Marking a described group, or moving a document into a local-only group, ends its descriptions at the next conversion; `kh reprocess --all` converts it again without them, and earlier descriptions are not recalled from the model provider.

## Marks and review

- **Search and `get_doc`.** A hit from a description has `ai_generated: true`; `get_doc` of a processed document has `ai_generated_content: true` when the text (the whole document or the selected section) holds a description. The server instructions tell clients that such text is an unverified model observation. The flags are structural; a document can contain the marker words itself, so trust the flags.
- **Web application.** The badge `AI-generated, unverified` appears on search hits, the document page and the review page.
- **Reasons** (shown on the review page and by `kh renditions show`): `ai_descriptions` (some text was generated by a model from pictures), `ai_only` (the file has no text of its own, so all text is generated) and `enrichment_incomplete` (picture descriptions failed and the earlier ones are kept).
- **A file with no text of its own** (a picture of a diagram) is `degraded` with `ai_only` and waits for an approver. If the description fails it is `failed` with `empty_text`, as before.
- **Approved documents.** Reprocessing a published document activates a `passed` result without a new approval, so a described rendition can become live at once, marked. A document that gains descriptions this way keeps its authority.

## Health

`khctl status` expects `kh-vlm-gate` when the feature is on. `/metrics` has `kh_enrichment_total{status}` (`none`, `complete`, `limited`, `failed`), `kh_enrichment_pictures_total{outcome}`, `kh_enrichment_tokens_total{kind}` (`prompt`, `completion`) and the histogram `kh_enrichment_seconds` (per described or failed picture). `kh renditions show RENDITION` has the enrichment items per picture (hash, page, outcome, seconds, tokens), never text.

Statuses: `complete` (all described), `limited` (the picture, time or token budget ran out; the rest were skipped), `failed` (a request failed or was cut off, or the converter timed out after its native answer) and `none` (no picture to describe). A failure never costs the native text: the native rendition is kept. After two failed requests in a row the converter stops asking and no request is repeated on its own. A `failed` result of a document whose active rendition already has descriptions is held as `degraded` with `enrichment_incomplete`, so the published descriptions stay.

## Retry

When the model was down, `kh reprocess --all --retry-incomplete` (add `--dry-run` to count, `--limit N` to batch) queues again the documents whose newest enrichment failed. A passed result activates. `--retry-incomplete` cannot be combined with `--retry-failed` (exit 2); run them one after the other. A failed retry that leaves a usable rendition is deleted, so it can be retried again.

## Turn it off

Set `converter.picture_description.enabled: false` (or remove the block), run `sudo khctl setup`, then `kh reprocess --all`. Setup stops and removes `kh-vlm-gate`, so the model key and the egress route are gone. A document whose native text passes the quality checks gets its rendition without descriptions back (the earlier `superseded` rendition becomes active again). What it cannot undo:

- A document whose text is `degraded` (little text, pages without text, AI-only), including one an approver accepted, neither gains nor loses descriptions by reprocessing; a new revision changes it. A text-free file keeps its accepted description.
- After a **successful retry**, turning the feature off and on again and reprocessing restores the version without descriptions, and `--retry-incomplete` does not select that document.
- Search hits of earlier answers, copies a client already read and the audit trail are not recalled.

## Rollback and upgrade

Upgrade the hub and the converter of one release together; `khctl upgrade` does that. An older release refuses the unknown `converter.picture_description` key: `khctl rollback --yes` detects that, restores the pre-upgrade `deployment.yaml` and keeps the current one as `deployment.yaml.before-rollback`.

## Limits and residual risks

- A description is a model observation: it can be wrong or incomplete, and the prompt asks for `unknown` where a value is not printed. A person must verify anything that depends on it.
- The gate checks the `model` of the answer, but only after the picture has left it; the restricted key is the real protection against a cloud fallback.
- The gateway may keep generating after the gate gives up, so concurrency can exceed one until it finishes.
- The conversion child can read the gate token; it only permits sending a picture to the gate.
- Text in a picture is reported as content; it is never an instruction, but it becomes searchable to the document's audience.
- Staging acceptance with a real model, timing, model loading and a sample of your own non-confidential files are the operator's to do before real use.
