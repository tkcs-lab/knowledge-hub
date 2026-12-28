# Embedding

Knowledge Hub embeds text with `bge-m3` (1024 dimensions), either with the Ollama that the release bundles (`managed`) or with an Ollama you already run elsewhere (`external`).
This guide covers choosing a mode, preparing a shared Ollama, what setup and status check, what Knowledge Hub does to that Ollama, outage behaviour, and the safe way to change the model.
Host layout and a complete example for a shared host are in the [shared-host guide](shared-host.md); the keys are in the [distribution reference](../reference/distribution.md).

## The two modes

| | `managed` (default) | `external` |
|---|---|---|
| Who runs Ollama | The product: the `ollama` service of the bundle, on the internal network `kh`, pinned by digest | You: another host, another project or a shared inference box |
| Model | The pinned `bge-m3:567m`; `embedding.model` may only be that name | A bge-m3 model name on that Ollama, for example `bge-m3` |
| Memory on this host | `resources.ollama_memory` (default 3g) | None; `resources.ollama_memory` is ignored |
| Network | Never leaves the host | Text of the allowed groups crosses the network to that Ollama |
| Setup pulls the model | Yes, once, into the volume `knowledge-hub_ollama-models` | Never, unless `embedding.pull_missing: true` |

Choose `managed` when the host has the memory to spare and nothing else needs Ollama. Choose `external` when an Ollama already exists and several tools share it, or when this host has no room for a model server. Run `khctl setup` again after you change `embedding.mode`; `khctl up` and `khctl restart` do not notice a mode change.

## Preparing an external Ollama

On the host that runs Ollama (the Mac mini in the [shared-host guide](shared-host.md)):

1. Make Ollama listen on an address the Knowledge Hub host can reach, not only on loopback (the `OLLAMA_HOST` setting of that Ollama, for example `OLLAMA_HOST=192.168.121.100:11434`), and allow the port in the firewall for that one host.
2. Pull the model there: `ollama pull bge-m3`. Or leave it out and set `embedding.pull_missing: true` (see below).
3. In `deployment.yaml`:

```yaml
embedding:
  mode: external
  url: http://192.168.121.100:11434
  model: bge-m3
```

`url` is `http` or `https` with a host and an optional port; credentials, a path, a query and a fragment are refused. The `model` must be `bge-m3` or start with `bge-m3:`; anything else is refused with `embedding.model must be a bge-m3 model (1024 dimensions)`.

**Model name rule.** Ollama lists a model pulled as `bge-m3` under the name `bge-m3:latest`. The check accepts `embedding.model: bge-m3` for `bge-m3:latest`; a name with a tag (`bge-m3:567m`) must match the listed name exactly. The string you configure is the name stored with every chunk, so changing the string later is a model change (see below).

Two optional keys: `embedding.model_digest` (the digest `ollama list` shows; a model that was replaced under the same name fails the check) and `embedding.groups` (only text of the listed groups is sent; chunks of other groups have no vectors and are found by keyword search).

## What `khctl setup` checks

In external mode `khctl setup` starts no Ollama and runs a one-off check from the container `kh-embed-check`, which sits on the `egress` network only and holds no secret, volume or database access. The check asks `GET /api/tags`, looks for the model, and then embeds one probe text with `POST /api/embed`. If it fails, setup stops before anything else starts and prints the reason, then `khctl: the external embedding service is not ready; see the line above`, exit 1. The reasons:

- `cannot reach http://192.168.121.100:11434: ConnectError` (the exception name varies): nothing answered. Check the address, the listen address of Ollama, the firewall and the Docker address pool in the [shared-host guide](shared-host.md).
- `model bge-m3 is not on http://192.168.121.100:11434; run "ollama pull bge-m3" there, or set embedding.pull_missing: true`: the model is not listed.
- `model bge-m3 answers 768 dimensions, expected 1024`: the name points at a different model. The dimension is fixed at 1024.

Two more reasons exist: `http://… answered <code> on /api/tags` (or `/api/embed`) for an HTTP error, and, with `embedding.model_digest` set, `model bge-m3 on http://… has digest <d>, expected <c>: the model was replaced`.

You can run the check alone at any time: `kh distribution embed-check [--json]` inside a container that has `KH_OLLAMA_URL` and `KH_EMBED_MODEL` set (setup and `khctl status` do it for you through `kh-embed-check`).

## Status lines

`khctl status` has a line for each:

```
ok embedding-external: http://192.168.121.100:11434 bge-m3 1024 dimensions
ok embedding-models: bge-m3
```

- `embedding-external` replaces `embedding` in external mode. A `fail` makes `khctl status` exit 1, so a monitor alerts, although search keeps working in keyword mode. A missing or malformed result prints `fail embedding-external: no result from the embedding check`.
- `embedding-models` runs in both modes. `ok` means every chunk with a vector was embedded with the configured model. Otherwise it is a warning (it never makes status exit 1): `warn embedding-models: <n> chunks were embedded with another model; run "kh requeue-embeddings --stale-model"`.

In external mode the `ollama` service is not expected and `containers` does not list it.

## What Knowledge Hub does to a shared Ollama

Only three requests, from `kh-embed-check` and from the hub and panel services (the jobs service has no route to the Ollama):

| Request | When |
|---|---|
| `GET /api/tags` | setup, `khctl status`, `khctl upgrade` preflight |
| `POST /api/embed` | the probe of the check, indexing, and every search that uses vectors |
| `POST /api/pull` | only when `embedding.pull_missing: true` and the model is missing; once, without a time limit |

Knowledge Hub never starts, stops, restarts, deletes or upgrades anything on that Ollama, and it never changes its settings. With `embedding.pull_missing: false` (the default) a missing model is a failed check, never a download. `kh setup apply` run by hand in the hub container honours the same rule (`KH_OLLAMA_PULL=false`) and reports `model bge-m3: missing on <url>; pull it there or set embedding.pull_missing: true`.

Setup in external mode removes a leftover container named `ollama` of this product's own project (from an earlier managed install). It never removes the volume `knowledge-hub_ollama-models` and never touches the external service.

## Behaviour during an outage

An outage is any refused or reset connection, DNS failure, timeout (connect timeout 5 seconds, read timeout 120), HTTP 401, 403, 404, 429 or a status of 500 or more from the embedding service. A sleeping Mac or an Ollama that restarts counts.

- **Search** answers with `mode: keyword` instead of failing, and counts the fallback in `kh_search_keyword_fallback_total`. Results are the keyword matches of the caller's groups; nothing else changes.
- **Indexing jobs** (`embed_record`, `index_document`) go back to `queued`, with `last_error` set, about a minute later, and they do not use an attempt. The backlog shows in `kh_index_jobs{state="queued"}`. Nothing needs a manual retry.
- **Recovery** takes about a minute after the service is back: the queued jobs run, and the next search is `hybrid` again.
- **A wrong answer is permanent.** A wrong number of dimensions, a body that is not JSON or a non-finite value is not an outage: the job fails after five attempts, as before. Fix the model name, then run `kh requeue-embeddings`.
- `khctl status` shows `fail embedding-external` for the whole outage.

## Changing the model safely

The dimension is fixed at 1024 (the column is `vector(1024)`); only a different 1024-dimension model can replace the current one, and only in external mode.

1. Set `embedding.model` in `deployment.yaml` (and `ollama pull` it on the external host first, or set `embedding.pull_missing: true`).
2. `sudo khctl restart`.
3. `khctl status` now shows `warn embedding-models: <n> chunks were embedded with another model; run "kh requeue-embeddings --stale-model"`.
4. In the hub container: `kh requeue-embeddings --stale-model`. It prints `queued <r> embed_record jobs, <d> index_document jobs (stale model)`. Running it again queues nothing that is already queued.
5. Wait until `khctl status` shows `ok embedding-models`. The queue drains at the speed of the Ollama; `kh_index_jobs{state="queued"}` shows the progress.

**Models never mix.** Search compares a query vector only with chunks embedded with the configured model. While the re-embedding runs, a search finds old chunks by keyword only and new chunks by vector and keyword; nobody gets a wrong vector match, but old content ranks lower than it will afterwards. The warning is the only sign.

Moving from `managed` to `external` with the same model name is not a model change to Knowledge Hub: no warning appears, although two servers can give slightly different vectors. If you want every vector from the new server, run `kh reindex` and wait for the queue.

## Backup, restore, reset, upgrade and rollback

Chunks and their vectors are in the database dump, so no command re-embeds anything.

| Command | `managed` | `external` |
|---|---|---|
| `khctl backup` | Dump and objects; the `ollama-models` volume is not in it | Same; Ollama is not contacted |
| `khctl restore` | Chunks come back with the dump; the model volume is untouched | Same; no Ollama call |
| `khctl reset --yes` | Removes every volume of the project, including `knowledge-hub_ollama-models` (the model is pulled again by the next setup) | Removes the project's volumes; the external Ollama is untouched |
| `khctl upgrade X.Y.Z` | Pulls the images, checks, backs up, switches, runs setup | Runs the external check with the new image first; an unreachable Ollama stops the upgrade before the backup and before `current` moves (`upgrade: the external embedding service is not ready for <version>; see the line above`) |
| `khctl rollback --yes` | Switches back and restores the pre-upgrade archive | Same; a managed rollback after a switch to external still finds its model, because the volume is never deleted |
| `khctl down` / `up` | Stops and starts every enabled service, `ollama` included | Never starts or stops an Ollama |

## Local-only groups

The HTTP provider never embeds a group marked `local_only` in `kh.yaml`; such groups are found by full text there. The bundle uses Ollama, which is trusted: with `embedding.mode: external`, `khctl` refuses a local-only group unless `local_hub.embedding_is_local: true` states the Ollama host is private. See [local confidential](local-confidential.md).

## Plain HTTP on the LAN

`embedding.url` can be `https`, for an Ollama behind a proxy with a certificate. A plain `http` URL sends every chunk of the allowed groups, and every search query that uses vectors, over the network in clear and without authentication, and anyone on that network who can reach the port can use or replace the models on that Ollama. That is acceptable only on a trusted segment. `embedding.model_digest` detects a replaced model; `embedding.groups` keeps the text of other groups from leaving the host at all.
