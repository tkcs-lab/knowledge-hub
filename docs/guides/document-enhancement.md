# Document enhancement

Enhancement lets a model on your own network read whole pages of a document again. The model's reading is never published by itself: it becomes a **candidate** beside the native text, is assessed like the native text, and takes its place only by a promotion. It is off by default, twice: `deployment.yaml` must enable it and a policy must ask for it.
Profiles are in [processing profiles](processing-profiles.md), stages and the assessment in [document processing](document-processing.md), every setting and command in the [processing reference](../reference/processing.md), local-only groups in [local confidential](local-confidential.md).

## Enable it

1. Decide the arrangement below (direct, or through a router) and make the model machine ready.
2. Put the key in the file `secrets/kh_docvlm_api_key` (one line of printable ASCII, no other text). `khctl` lists it in `required-secrets.txt`; it never goes into a variable or a file of the repository. `khctl` generates the two tokens between the hub, the second converter and the gate.
3. In `deployment.yaml`, with the converter on, write the block `converter.enhancement` (examples below). The model name has no default: it is the name the model server knows, and every page carries it. Declare what you approved behind that name with `model_revision` (the revision of the weights) and `model_runtime` (the runtime release that serves them), both optional. A changed name invalidates the check of the route. Name, revision and runtime are the [approved identity](#the-models-identity) of the model and part of the recognition fingerprint of every enhanced result: a change of any of them marks results made under the old identity outdated and reuses none of them. A new key or token changes no fingerprint.
4. `sudo khctl setup` (or `up`). This starts `kh-convert-enhance`, a second instance of the converter image with its own token on its own networks, and `kh-docvlm-gate`, the only service that holds the key and reaches the endpoint. The hub reaches the gate through the converter only. `khctl status` shows `enhancement`: `ready`, `waiting` (the converter or the model does not answer now), `probe needed` or `off`; only `ready` and `off` are ok.
5. `sudo khctl enhancement check --by ADMIN_EMAIL` runs the conformance probe (below) and stores its result. Repeat it after every change of the route and at least every 30 days.
6. In `kh.yaml`, give a policy an `enhancement` block. `kh processing validate` prints what is wrong or held.

```yaml
policies:
  manuals:
    group: eng
    kind: document
    sources: [drive:manuals]
    content_types: [application/pdf]
    authority: reference
    max_authority: reference
    publish: auto
    on_update: publish
    processing: hungarian-scans
    verification: none               # none | required: a person must have compared the text
    override_approvers: ops          # a group that may publish against a hold; null: nobody
    enhancement:
      mode: automatic                # off (default) | on_request | automatic
      profile: granite-pages         # a profile that sends pages
      provisional: hold              # hold (default) | allow
      promotion: auto                # review (default) | auto
      auto_requires: [source_text_layer, no_form_controls]
```

### What each policy does

| Policy | Native text | Enhanced text |
|---|---|---|
| no `enhancement` block, or `mode: off` | published by today's rules, never provisional | none |
| enhancement, `provisional` `hold` or not written: the enhancement is **required** | held with `awaiting_enhancement`; an earlier published text stays | becomes the published text by promotion |
| `provisional: allow` | published by today's rules and marked provisional | a candidate beside it |
| `verification: required` | held with `verification_required` until a person verified this exact text | the same for the candidate |

**When a request is made.** `mode: automatic` asks for an enhancement only when a **new revision is ingested**, after its native result (a job that crashed after publishing and before asking asks once when it is retried; a first ingestion that failed and is run again is still new). It never asks when a stage is repeated (`kh processing rederive`, `reassess`, `reindex`, `backfill`), when `kh reprocess` runs again over a published text (a full run, `--retry-failed`, `--new-attempt`, `--profile`), or when a policy is switched on later: existing published documents are not submitted by a migration or by downstream processing. The hub tells an ingestion job by a mark that only the submission writes (migration 0046), not by what its payload lacks, so a job queued before the upgrade never asks, and neither does a rerun of a revision whose run failed before the upgrade. The database holds the rule itself: an automatic request from anything but the running, marked ingestion job of that original is answered `refused_not_ingestion`, and the worker role cannot add a queue row directly. `kh enhancement request` asks for one explicitly, and follows the policy.

Under `hold` the reason is `awaiting_enhancement` while the request is missing, not queued, waiting or running, or its candidate waits for a decision; `enhancement_failed` after a failure; `enhancement_unresolved` after a cancellation or a rejection; `enhancement_not_available` for a content type the enhancement profile does not take. `on_request` follows the same rows (`kh enhancement request --document doc:<uuid> --by EMAIL` asks). `verification: required` with `promotion: auto` is refused, because no automatic rule can stand for a person.

**The state of the queue opens nothing.** A full queue, stopped admission, a runtime that is away, and a cancelled, failed or rejected request change neither a hold nor the provisional mark. Only a promotion or an override does.

## The queue

`kh enhancement status [--json]` prints: `admission`, `paused`, `draining`, `drained`, `converter_child`, `upstream_unconfirmed` (with the time of the last), `waiting`, `running`, `oldest_wait_seconds`, `not_queued`, and the sentence "This says nothing about the memory or the load of the model server."

| Statement | True when |
|---|---|
| `admission: off` | no new request enters the queue; running and waiting ones are untouched |
| `drained: true` | the queue is paused or draining and no row is `running`; a row whose lease ended more than 120 seconds ago goes back to `queued` with `upstream: unconfirmed` and `converter_child: unknown` |
| `converter_child: terminated` | the converter confirmed that the process group of the job is gone |
| `upstream: completed` | the model server answered every request of the run in full |

The four are never inferred from each other. Before a run contacts the model its row is set `unconfirmed`; only a finished run whose answers count as many full answers as requests sets `completed`. A cancelled, killed, timed-out or crashed run stays `unconfirmed`: the model server may still be computing, and nothing in its interface can prove the opposite. If you looked at the model server, `kh enhancement acknowledge-upstream --by EMAIL --note TEXT` records that (audited); it is your statement, not a measurement.

Controls, all audited and `--by EMAIL`: `admission on|off`, `pause` (claims nothing, a running row goes on), `drain` (claims nothing, the running row finishes), `resume`, `cancel ID`, `retry ID`. A worker that lost its lease changes nothing.

- **A full queue.** Above `KH_ENHANCEMENT_MAX_QUEUED` (10000) an automatic request is refused with `queue_full`. That ends no job and decides no publication: the native text is published only when the policy allows provisional text, else held. The request is kept as a row `not_queued`, outside the limit; the lane looks every 15 minutes, and when a place is free it moves such rows to `queued`, oldest first, while admission is on. A policy switched on later requests nothing for texts that are already published.
- **The runtime is away.** The converter relays the gate's readiness. Not ready moves nothing to `failed` and uses no attempt: a circuit breaker waits 1, 2, 4 up to 15 minutes. There is no fallback to any other route. A page with an inference error while the route is not ready moves the request to `waiting_runtime`; otherwise it counts as an attempt, and after `KH_ENHANCEMENT_MAX_ATTEMPTS` (3) the row is `failed` (retry by hand). A partial result (a failed page, a cut output, a repetition stop) is stored as `partial` and never promoted automatically.
- **Withdrawal, purge, a new original or a policy turned off** cancel queued and not queued rows. Every heartbeat and the store of a result re-check the document's group, zone, policy and state; a change that removes the permission stores nothing.

## Evaluate, promote, roll back

A candidate is not visible to readers. For an evaluation an administrator lets one person search it: `kh candidates grant --build ID --email PERSON --hours N --by ADMIN` (at most 168 hours; `revoke` ends it), `kh candidates search --as PERSON --build ID --by ADMIN "query"`, `kh candidates compare RENDITION --as PERSON --by ADMIN`, and `list` and `show`. The search runs with that person's groups and zone, so access rules apply as always.

Approvers decide on the review page next to the original and every finding: **Promote the other text**, **Reject the other text**, **Roll back to the earlier text**, **I compared this text with the original** (a verification of this derivation only), **Publish against the rule of the policy** (an override) and **Accept this text without the enhancement**. Only a person who is an approver of the policy, and for an override or acceptance also a member of `override_approvers`, with a written reason, may set a strict rule aside; the reason, person and derivation are in the audit log (`publication_overridden`, `enhancement_waived`). A decision counts only for what it names: the promotion of an enhanced text satisfies the enhancement for that text, never for a native one, and an override never counts as a verification. Rollback needs a retired build of the same original that fits the group and index identity.

**Automatic promotion** (`promotion: auto`) needs an empty list of unmet conditions, and no setting removes one: the recognition complete (`recognition_incomplete`), the text passed (`not_passed`), an assessment of this derivation with every applicable check run (`evidence_missing`), the newest quality version, equal hashes and the newest native reading (`evidence_stale`), no finding open (`finding_open`), every difference to the native reading resolved (`difference_unresolved`), no verification required, no person's earlier rejection, rollback or acceptance of the native text (`person_decided`), and the original still the newest (`outdated`). It means "nothing speaks against it", not "correct"; the text keeps the word `clear`.

**The further conditions** (`auto_requires`) can only be added: `source_text_layer`, `no_form_controls` and `recognitions_agree` (no difference to the native reading at all, resolved ones included). The first two read **source facts**: statements about the original, measured by the converter, stored per recognition result and original. Each has a state for the document and, for paged formats, for every page: `confirmed` (the original itself shows it), `disproven`, `unknown` (evidence missing or doubtful; the reason says which) and `not_applicable` (the format has no such property). **Only `confirmed` meets a condition.**

| Format | `source_text_layer` | `no_form_controls` |
|---|---|---|
| PDF | every page has words in its text layer, none unreadable, and independent OCR read one of its lines without doubt; else `no_text_layer`, `unreadable_characters` (disproven) or `ocr_unavailable`, `page_not_compared`, `text_layer_doubted`, `page_truncated` (unknown) | no form field, widget, check box glyph, drawn box or recognized control, and a form that was read in full and cannot hide a field; a page without a text layer is `unknown` (`page_without_text_layer`), found ones are `form_field`, `widget`, `box_glyph`, `drawn_box`, `recognized_control`; unknown also: `xfa_form` (an XFA form keeps its fields where the converter does not read them), `form_without_widgets` (the file has a form but no widget, so a field may exist that no page shows, an empty form included) and `form_unreadable` (the form could not be read in full) |
| picture | never confirmed: `raster_source` | a drawn box or recognized control disproves it; otherwise `raster_source` (a picture cannot prove that none is drawn) |
| DOCX, PPTX, XLSX, HTML | `not_applicable` (`no_pages`) | no control element or glyph in the raw parts of the file and no picture in any part (body, header, footer, footnote, master, fill, or a picture in a hidden HTML element or a style); unknown: `pictures_present`, `drawn_shapes`, `embedded_objects`, `unreadable_characters`, `source_unreadable`, and for **HTML with a script** (also a frame, object, canvas, SVG or math element) `unread_content`, because a script can make controls that the file does not list |

The text of the reading is never evidence for a text layer, and the absence of controls in the reading is never evidence on its own. `no_form_controls` is in version 2 (migration 0048): version 1 could confirm an XFA form or a form without widgets, so its facts no longer count, and a result meets the condition again after `kh processing reassess`. A result made **before the upgrade meets neither condition until `kh processing reassess` has run**, as does a new attempt, a new original or a new fact version. A database that ran an unreleased build of this branch must delete its `kh.source_facts` rows before `kh processing reassess`; the table refuses a plain `DELETE` while the recognition exists (`source_facts_guard`), so the database owner does it in one transaction, so that a failed `DELETE` rolls back the `DISABLE` and cannot leave the guard off:

```sql
BEGIN;
ALTER TABLE kh.source_facts DISABLE TRIGGER source_facts_guard;
DELETE FROM kh.source_facts;
ALTER TABLE kh.source_facts ENABLE TRIGGER source_facts_guard;
COMMIT;
```

Afterwards check that the guard is on: `SELECT tgname, tgenabled FROM pg_trigger WHERE tgrelid = 'kh.source_facts'::regclass AND tgname = 'source_facts_guard';` must show `O` (`D` means disabled). Automatic promotion also pauses after a new check set (a new quality version) until you reassess.

## Security conditions

- The converter of the enhancement shares no network with the native converter; neither has internet, database or blob access. The gate accepts one request shape (one PNG and one prompt whose hash is on its list), rebuilds it, pins the resolved address (private ranges only), follows no redirect, uses no proxy, requires the key, checks the model name of the answer, limits size, time and concurrency (one request at a time), replaces every upstream error text with a category and logs status, category and time only.
- A model server that answers in plain text over the network is good enough for an experiment and **never for this product**: the gate refuses `http` to another machine (`plaintext_route`), tunnels included. `same_host: true` is not taken on trust: with `http` only `host.docker.internal`, `127.0.0.1` and `::1` are accepted.
- The local instance never runs the lane and gets no address or token. A group that is `local_only` in `kh.yaml` or in the database needs the [confidential conditions](local-confidential.md); if one is missing the job is refused with a code (`route_not_confidential`, `group_not_enabled`, `upstream_unprotected`, `probe_invalid`, `runtime_unavailable`, `local_instance`, `enhancement_disabled`) and no byte is sent. `picture_description` stays refused for local-only groups.
- What the hub cannot prove: it sees one endpoint. A model name in an answer is a statement of that server. With a router, `router_local_only: true` is **your** recorded statement, and it is trust.

## The model's identity

Three identities of the model behind the route are kept apart; none of them is a proof of the weights.

| Identity | What it is | Where it is |
|---|---|---|
| configured | the model of the profile's Docling preset (for `granite-full` `ibm-granite/granite-docling-v2-2b`), with the revision the converter image pins | the effective options of the profile |
| approved | `converter.enhancement.model`, `model_revision` and `model_runtime`: what you approved, as you declare it; every page names `model` | the enhancement converter's security policy (`gate_model`, `gate_model_revision`, `gate_model_runtime`) |
| observed | what the model server says about itself in an answer | checked by the gate against `model` and by `khctl enhancement check`; never stored as the identity |

The recognition fingerprint of a profile that sends pages holds `route_model`: the configured and the approved identity, which one the requests name (`selected`: the approved name when `model` is set) and `attestation: none`. The address and the key of the route are not in it, so moving the route or rotating a credential recognizes nothing again, while a changed name, revision or runtime does: no recognition of the old identity is reused, and each enhanced recognition stores the identity its pages were sent under (`diagnostics.route_model`). The hub stores each profile's fingerprint in `kh.profile_state` at its start (retried every 30 s while the converter is not yet listening; a changed identity recreates the hub), and the lane resolves the profile again before every run: a queued request made under the stored fingerprint asked for the current profile and runs under the new identity, and the stored fingerprint follows; a request whose fingerprint was no longer the stored one (its profile changed since) ends `cancelled` with `profile_changed`. If the identity changes between the lane's resolve and the recognition, the converter refuses with `configuration_changed` before any page is sent; the request uses an attempt and its next run, while attempts are left, resolves again and runs with the new identity.

The hub cannot see the weights: a declared revision is your statement that the server runs them, and nothing here checks a hash of the weights.

### Acceptance on the model machine

The reference deployment is `ibm-granite/granite-docling-v2-2b` at revision `1188de9c73d1944d15bbd03ea8691fffe9d1ac09`, served by Python 3.15.3 on arm64 with MLX 0.33.0, MLX-VLM 0.8.6 and Transformers 5.27.1, one request at a time; it is often away for days. CI runs against a fake model server only, so accept a real machine by hand, and again after any change of the weights or the runtime:

1. Write `model`, `model_revision` and `model_runtime` as the machine runs them (`model_runtime: "Python 3.15.3 arm64; MLX 0.33.0; MLX-VLM 0.8.6; Transformers 5.27.1"`), run `sudo khctl setup`, then `sudo khctl enhancement check --by ADMIN_EMAIL`: it must pass, and the generated `docvlm-security.json` must hold the three values as written.
2. On the model machine, confirm the revision of the weights the server loaded (for example the snapshot folder of the revision in the model cache) and the runtime versions (`python -c` with each package's `__version__`); the hub cannot do this for you.
3. Enhance one synthetic PDF: the candidate's recognition names the approved identity in `diagnostics.route_model`, `model_requests_sent` equals `model_requests_answered`, and its assessment has both source facts.
4. While the server is away, `khctl status` shows `enhancement: waiting`, a request waits as `waiting_runtime` without using an attempt, and after the server is back it runs without a new request.
5. Change `model_runtime` (or `model_revision`), run `sudo khctl setup` and the check again: a request queued before the change ends with `profile_changed`, and a new request recognizes again instead of reusing the earlier result.

## Two machines

The usual arrangement is the hub on one machine and the model server on another in the same private network. Two routes are supported.

| Route | First hop | Second hop | Who proves it |
|---|---|---|---|
| direct | gate to a TLS proxy on the model machine: certificate of a private authority that the gate pins, and the key | proxy to the model server on the loopback address of the same machine | the gate, on every connection |
| router (Bifrost) on the hub's machine | gate to the router on the same machine (`same_host`) or over TLS, with a key limited to one provider and model | router to the same TLS proxy, with the authority set as `ca_cert_pem` in the provider's network settings | first hop the gate; second hop `khctl enhancement check` and your statement |

**On the model machine**

1. The model server listens on `127.0.0.1` only, with no request logging of bodies.
2. Make a private authority and a certificate for the name or address the gate connects to (the subject alternative name must match it, with `extendedKeyUsage=serverAuth`):

   ```sh
   openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 825 -subj "/CN=model authority" \
     -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
     -keyout ca.key -out model-ca.pem
   openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=model.example.internal" \
     -keyout proxy.key -out proxy.csr
   printf '%s\n' "subjectAltName=DNS:model.example.internal" "extendedKeyUsage=serverAuth" \
     "basicConstraints=critical,CA:FALSE" "keyUsage=critical,digitalSignature" >ext.cnf
   openssl x509 -req -in proxy.csr -CA model-ca.pem -CAkey ca.key -CAcreateserial -days 825 \
     -extfile ext.cnf -out proxy.pem
   openssl rand -hex 32 >model.key
   ```
3. Check the key file: `deploy/model-host/check-key model.key` accepts one line of `A-Za-z0-9._~-`, 32 to 128 characters, and refuses anything else. The Caddyfile holds the same rule: its one expression matcher requires the key read from the file to match it (a missing or empty file never does) and the whole `Authorization` field, all its values joined with a comma, to equal `Bearer <key>`, so two fields never pass, over HTTP/1.1 or HTTP/2. CI runs that against a real Caddy (`scripts/ci_enhancement_route.sh`: an empty and an absent key file, two fields, an empty key). Still unproven: that Caddy's comparison is constant time (it is a plain string comparison); that belongs to the hardware acceptance.
4. Run Caddy with `deploy/model-host/Caddyfile` (the tested example; CI runs it with Caddy 2.11.9). It listens with TLS only, answers 401 to a request without `Authorization: Bearer <key>`, forwards to `127.0.0.1` only and writes no log. Its settings are environment variables, none a secret: `MODEL_HOST_ADDRESS` (the name or address in the certificate), `MODEL_HOST_PORT` (8443), `MODEL_HOST_CERT`, `MODEL_HOST_CERT_KEY`, `MODEL_HOST_KEY_FILE` (the file with the key), `MODEL_SERVER_PORT` (8000).
5. Check from the hub machine: `curl --cacert model-ca.pem https://model.example.internal:8443/v1/models` answers 401, and with the key it answers 200.

**On the hub machine, direct route.** Copy `model-ca.pem` and the key (`secrets/kh_docvlm_api_key`, the same text as `model.key`):

```yaml
version: 1
converter:
  enabled: true
  enhancement:
    enabled: true
    endpoint: https://model.example.internal:8443/v1/chat/completions
    model: your-model-name
    ca_file: /etc/kh-ca/model-ca.pem
    timeout_seconds: 180
```

**Through a router.** The router runs on the hub machine and the gate reaches it as `same_host` (plain `http` to `host.docker.internal`) or over TLS. The router holds the model's key and the authority: in Bifrost's provider network settings put the text of `model-ca.pem` as `ca_cert_pem` and leave `insecure_skip_verify` off. The gate's key is a **virtual key of the router**, limited to one provider and one model, saved as `secrets/kh_docvlm_api_key`.

```yaml
version: 1
converter:
  enabled: true
  enhancement:
    enabled: true
    endpoint: http://host.docker.internal:8095/v1/chat/completions
    same_host: true
    model: your-model-name
    router: bifrost
    router_provider: local-model
    router_local_only: true          # your statement: the router sends nothing off the private network
    upstream:
      endpoint: https://model.example.internal:8443/v1/chat/completions
      ca_file: /etc/kh-ca/model-ca.pem
```

`khctl enhancement check` first runs `check_upstream` from the gate's network against `upstream`: the certificate must verify against that authority, a request without a key must be refused, and plain text at the same address must not be served. It prints one code (`ok`, or `tls_unverified`, `key_not_required`, `plaintext_served`, `ca_invalid`, `unreachable`, …). With a router the gate also sends the header that makes Bifrost pass unknown parameters on, an empty fallback list, and refuses an answer whose routing information is absent, names a fallback or names a provider other than `router_provider`. That the router really uses the upstream address stays your statement.

**Verify on the router and the model server** (steps you do yourself; the hub cannot): the virtual key lists exactly one provider and one model, with no fallback; content logging of the router is off; the model server logs no request body; the model server has no route on a public address; nothing else listens on the proxy's port.

## Availability is not authorization

The hub keeps four things apart. **Availability** (the gate's `ready`) only decides when a run is claimed and whether a failed page waits; it never authorizes. A **valid protected route** needs the route file, a passed probe and no failed security condition now. The **configuration identity** is the gate's hash; the gate computes it before it contacts the runtime, so a busy or offline runtime still reports it. The **document authorization** is zone, group and policy.

- A not-ready answer whose reason says only that the runtime is away (`unreachable`, `timeout`, `upstream_status`, `model_missing`, `bad_response`, `cut`, `upstream_unreachable`, `gate_unreachable`) keeps the route and the identity. Any other reason, known or new (a second hop that fails its check, `tls`, a changed or forbidden address, `gate_token`, an answer that is not understood), is a failed security condition: the check answers `upstream_unprotected` although the hash matches the probe, and the heartbeat ends the converter job, so no further page leaves.
- The gate checks the router's second hop **before every page**, not only on readiness: while it fails, every page is refused with 503 `upstream_<code>` before any byte of it leaves, whatever an earlier probe or readiness answer said.
- The single-threaded runtime may not answer its model list while it infers a page: the gate then says `timeout` with its hash, and the run goes on. If the readiness answer does not come at all, a run in flight keeps the hash its first check confirmed for 180 s (`IDENTITY_GRACE_SECONDS`); after that it stops with `runtime_unavailable`, the converter job is ended, nothing is stored and the row waits for the runtime without using an attempt; the third such end in a row of a run that had contacted the model (pages may have left) uses an attempt (`runtime_unavailable`), so the same pages are not sent for ever. The bridge never carries a page over a real change: every page names the hash the run confirmed (`X-KH-Configuration-Hash`), and the gate refuses a page with `configuration_changed`, before any contact, when its own hash differs. The first check before any page always needs the hash now.
- A runtime that is away when a text is ingested (offline for days in coding mode) does not stop the automatic request: it is queued and waits, and no page is sent before a run confirms the identity. An offline runtime claims nothing and uses no attempt (the breaker waits 1, 2, 4 up to 15 minutes).
- Time limits from the inside out: the gate's readiness answer ends within 4 s (the second-hop check gets at most 2.5 s), below the converter's 5 s for relaying it. A page gets 2.5 s for the second-hop check, then `converter.enhancement.timeout_seconds` (180) for the one request. Set the profile's request timeout (`vlm_options.model_spec.api_overrides.api.timeout`, default 180) **above** the gate's `timeout_seconds` plus 2.5 s, so the gate answers a slow page with its own `timeout` before Docling gives up on it; keep the request concurrency at 1 for a single-threaded runtime (the gate answers a second page with `busy`).

## The conformance probe

`khctl enhancement check` sends a synthetic page and verifies the model name, the opening and closing DocLang tags, the special tokens between them, and that nothing was cut. Codes when it fails: `model_mismatch`, `open_tag_missing`, `close_tag_missing`, `special_tokens_missing`, `cut`, `bad_answer`, `gate_not_ready`, `configuration_changed`, `gate_unreachable`, or the gate's own `gate_…`. Only the result is stored, never page content. The pass covers a hash of address, resolved address, SHA-256 of the key, model, router and gate settings, plus a hash of your route file; it expires after 30 days and any change invalidates it.

## What only real hardware shows (deferred acceptance)

The tests use a synthetic model server. For the target runtime (`ibm-granite/granite-docling-v2-2b` at revision `1188de9c73d1944d15bbd03ea8691fffe9d1ac09`, MLX 0.33.0, MLX-VLM 0.8.6, Transformers 5.27.1, Python 3.15.3 on arm64, `tkcs-inferencectl` 18.2g with manual mode switching) these stay to be accepted on the machine itself:

1. The answer contract the gate enforces: one choice, `finish_reason` `stop` or `length`, `usage.prompt_tokens` and `usage.completion_tokens`, and the `model` field equal to the configured name. A server that omits `usage` or names the model by its path fails every page with `bad_response` or `model_mismatch`.
2. The DocLang request parameters Docling sends and the gate forwards: `temperature` 0, `max_tokens` 16384, the stop strings, `skip_special_tokens: false` and `include_stop_str_in_output: true`. Whether MLX-VLM honours the last two, so that the special tokens and the closing tag survive (the probe's `special_tokens_missing` and `close_tag_missing`).
3. That the model list (`/v1/models`) answers, or times out within the gate's 4 s, while a page is inferred, and never blocks longer; that it lists the configured name only in the DocLang mode, so a switch to coding mode reads `model_missing` (away), not a security failure.
4. The time per page against the timeout layers above, the memory and load, and how often a page is cut.
5. With a router: what Bifrost answers on `is_fallback` and the routing provider, and that its proxy refuses a request without a key while the runtime is off.

Run the probe and a few real documents in each mode before you rely on it, and read the candidates.

## The contract with a runtime manager

Starting, stopping and scheduling the model server is not part of the hub. Its contract: the gate's readiness says whether the runtime answers; `kh enhancement status --json` gives `waiting`, `running`, `oldest_wait_seconds`, `paused`, `admission`, `drained`, `converter_child` and the runs with an unconfirmed upstream request; `pause`, `drain` and `resume` are safe to call from outside. **`drained` means that the hub sends nothing more. It is no statement that the model server finished, freed its memory or may be stopped**; a runtime manager must ask the model server itself. Before production the model server must listen on the loopback address behind the protected proxy; a server set up for an experiment may listen on the network address, and changing that belongs to the runtime management.

## What ends provisional, and the way back

Under `provisional: allow` a native text is published and marked provisional. The mark ends in two ways only: an enhanced text of the same original is promoted and active, or an approver who is a member of `override_approvers` accepts exactly this native text without the enhancement, with a reason. A finished job alone ends nothing; a new derivation or original is provisional again, and so is a native text after a rollback.

Under a strict policy (`hold`), the way back to the native text is an override or the acceptance above. Without `override_approvers` only a promotion helps, and `kh processing validate` warns `no_way_back_to_native`. Setting `enhancement.mode: off` removes the requirement for that policy (audited) and publishes nothing by itself; the held text then needs an ordinary approval.
