# Plan 118: Deployment readiness and shared infrastructure support

> Historical record once merged: read it only to understand why a change was made.

## Summary

**Use it:** An operator unpacks the release under `/srv/tkcs/knowledge-hub`, sets `embedding: {mode: external, url: http://192.168.121.100:11434, model: bge-m3}` and `converter: {enabled: true}` in `deployment.yaml`, and runs `khctl setup`. No Ollama container starts, setup checks the Mac mini endpoint (reachable, model present, 1024 dimensions), the converter image is pulled from GHCR, and `khctl status` shows `embedding-external` on its own line. Open WebUI connects to `<hub.public_url>/mcp` with its per-user OAuth 2.1 mode after one `hub.oauth_redirect_uris` entry.

**Scope:** Changes: embedding modes managed and external; search and embedding jobs that survive an Ollama outage; a warning and `kh requeue-embeddings --stale-model` after a model change; a published, digest-pinned converter image for amd64 and arm64 with a health check; memory and CPU limits in `deployment.yaml`; the install directory taken from the wrapper's location; two OAuth keys (extra redirect URIs, optional read-only scopes); four guides, two benchmark scripts, a CI job for external mode and a release gate. Not changed: the knowledge model, policies, the SysML model (no new part, port or dependency), khctl as the only deployment system, Open WebUI code (none is needed).

**Security:** A new one-off `kh-embed-check` service sits on `egress` only, with no secret, volume or database access; `kh-init` gains no network. Nothing on the external Ollama is started, stopped, changed or pulled unless `embedding.pull_missing` is true. A new publish workflow uses an approval environment and pinned actions. The release workflow change goes through the protected-change flow. `hub.oauth_scopes` can make every OAuth client read-only.

**Performance:** Default memory limits for the hub (3g), PostgreSQL (2g) and Garage (512m) are new, and converter CPUs fall from 6 to 4. These numbers are starting points; the benchmark guide measures them.

**Review focus:** compose profiles and the khctl lifecycle in both embedding modes (3.3); retrying jobs without using attempts (3.5); the converter publish, pin and release-gate chain (3.7, 3.12); the OAuth scope limit (3.10); the new default limits (3.8).

## 1. Goal

Make the existing product install and run cleanly on the Dell (Ubuntu, amd64, 32 GB, shared with OpenCode, code-server, Bifrost, Grafana and Open WebUI) using the Ollama on the Mac mini, a converter image nobody builds by hand, and Open WebUI as a per-user MCP client, with no patches and no Compose overrides. Tracking issue: https://github.com/tkcs-lab/knowledge-hub/issues/118.

## 2. Current state

Verified by reading the code at `784440b` (main). Baseline in this session: `ruff check .` clean and `pytest -q -m unit` 1565 passed (integration tests need PostgreSQL and were not run).

- Embedding is hard-wired to a bundled Ollama: `compose.yaml` has the `ollama` service and the `ollama-pull` tool, the hub `depends_on` it (`compose.yaml:90-93`), `render.py:149-150` fixes `KH_OLLAMA_URL=http://ollama:11434` and the pinned model, `khctl` always runs `compose stop ollama`, `run ollama-pull` and `up ... ollama` (`khctl:286-288`), and `status.py:27` always expects the `ollama` container. `kh-init` and the `kh` network are internal, so nothing in the stack can reach another host's Ollama except the hub through `egress`.
- A refused or reset connection to Ollama is not an `EmbeddingError`: `OllamaEmbedder.embed` (`embed/ollama.py:45-55`) lets `httpx.ConnectError` escape, and `tools/search.py:157-160` catches only `EmbeddingError` and `TimeoutError`, so search fails instead of falling back to keyword mode.
- Index jobs die after about five minutes of outage: `MAX_ATTEMPTS = 5` with a 30 s times attempts backoff (`indexer/worker.py:17-18`, `_finish` at the end of the file); only the panel retry or `kh requeue-embeddings` revives them.
- Search compares vectors only with chunks of the configured model (`search/sql.py:66`), so models never mix, but chunks of an old model silently lose vector search after a model change; nothing reports it, and `kh requeue-embeddings` queues only records without chunks (`jobs/requeue.py`).
- The setup step `OllamaStep.apply` pulls a missing model onto whatever Ollama `KH_OLLAMA_URL` names (`setup/ollama.py:56-65`): unsafe against a shared external instance.
- The converter image is built by hand (`docs/guides/deployment.md`, "The converter"); `release.yml` publishes only the hub image; `Dockerfile.convert:5` uses the moving tag `python:3.13-slim`; `kh-convert` has no health check and a fixed `cpus: 6` and `KHC_MEMORY_BYTES=6442450944` regardless of `resources.converter_memory` (`render.py:229`, `compose.yaml:171-173`); the CI job `convert-image` builds on arm64 only.
- `khctl` takes its home from `KHCTL_HOME` or `/opt/knowledge-hub` (`khctl:12`), not from where the wrapper lives. Ports are configurable (`hub.port`, `panel.port`, `hub.bind_address`); only PostgreSQL, Garage and Ollama are unpublished.
- `deployment.yaml` cannot set the OAuth redirect allowlist (`render.py` never writes `KH_OAUTH_REDIRECT_ALLOWLIST`, default claude.ai plus loopback) or the OAuth scopes (`oauth/routes.py:28`, `SCOPES`).
- `release.yml` requires the checks `lint`, `test (3.12)`, `test (3.13)` and `image` only; `web`, `convert-image` and `distribution` are not release prerequisites. The profile marks `release.yml` as guarded: no session edits it.
- Open WebUI v0.14.0 (research report r-20261214-1, 2026-12-14): per-user OAuth 2.1 with dynamic client registration, PKCE S256, `resource` from the protected-resource metadata, callback `{WEBUI_URL}/oauth/clients/<type>:<server_id>/callback`, tokens per user and refreshed; it registers with `client_secret_post` unless the server metadata lists other methods. The hub already advertises `token_endpoint_auth_methods_supported: ["none"]` (`oauth/routes.py:89`), accepts only `none` and exact https redirect URIs (`oauth/provider.py:86-95`, `oauth/allowlist.py`), and issues tokens only for `kh:read` and `kh:write`; OAuth callers can never use the key-only ingestion tools (`auth/bearer.py:12-36`).

## 3. Design

### 3.1 Change register

Kind: **A** architecture or behaviour, **K** configuration, **D** documentation, **O** operational. "Mandatory" means the first deployment cannot work or is unsafe without it.

| # | Problem now | Mandatory | Kind | Components | Solution | Phase |
|---|---|---|---|---|---|---|
| C1 | Bundle always owns Ollama | yes | A | config, render, compose, khctl | `embedding` block, compose profiles, khctl branches (3.2, 3.3) | p1, p4 |
| C2 | External endpoint never checked; setup can pull onto it | yes | A | setup step, distribution cli, status | `kh distribution embed-check`, pull gate, `embedding-external` status line (3.4) | p5 |
| C3 | Unreachable Ollama breaks search; jobs exhaust attempts | yes | A | embed providers, index worker | `EmbeddingUnavailable`; requeue without using an attempt (3.5) | p2 |
| C4 | Model change silently degrades search | yes | A | status, requeue job | `embedding-models` check, `--stale-model` (3.6) | p6 |
| C5 | Converter built by hand, unpinned, no health check, limits ignore each other | yes | A | Dockerfile.convert, new workflow, versions, config, compose | published image, lock file, `converter.enabled`, health check (3.7) | p3, p7 |
| C6 | Memory and CPU only partly configurable | yes (shared host) | K | config, render, compose | new `resources.*` keys (3.8) | p8 |
| C7 | khctl assumes `/opt/knowledge-hub` | yes | A | khctl | home from the wrapper's location (3.9) | p9 |
| C8 | Open WebUI redirect URI cannot be allowed | yes | K | config, render | `hub.oauth_redirect_uris` (3.10) | p10 |
| C9 | OAuth clients always get write tools | optional, recommended | A | settings, oauth routes, bearer | `hub.oauth_scopes` (3.10) | p11 |
| C10 | Two-user MCP behaviour has no test | no | test | tests | focused integration test (3.10) | p12 |
| C11 | No guide for external mode, shared host, capacity, Open WebUI | yes | D | docs | four guides and updates (3.13) | p13, p14 |
| C12 | External mode has no end-to-end test | yes | test | scripts, CI | `distribution-external` job with a fake Ollama (3.11) | p15 |
| C13 | Release does not require web, converter, distribution checks or a converter pin | yes | O (protected) | release.yml, script | check script and a protected-change report (3.12) | p16 |
| C14 | Spec and changelog | yes | D | openspec, changelog, docs index | retirement phase | p17 |

### 3.2 `deployment.yaml`: the `embedding` block

```yaml
embedding:
  mode: managed        # managed | external
  url: null            # external only
  model: bge-m3:567m   # managed: must be the pinned model; external: the model name on that Ollama
  pull_missing: false  # external only
  model_digest: null   # optional, external only: the digest `ollama list` shows; mismatch fails the check
  groups: null         # optional, external only: groups whose text may go to the external service; null = all
```

Implementation in `distribution/config.py`: `EmbeddingConfig(BaseModel)` with `model_config = _strict()`, `mode: Literal["managed", "external"] = "managed"`, `url: str | None = None`, `model: str = Field(versions.EMBED_MODEL, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")`, `pull_missing: bool = False`, `model_digest: str | None = Field(None, pattern=r"^(sha256:)?[0-9a-f]{12,64}$")`, `groups: list[str] | None = None`, and `DeploymentConfig.embedding: EmbeddingConfig = EmbeddingConfig()`. Rules, checked in this order, each message exact (the loader prefixes `deployment.yaml: `):

1. mode external and no url: `embedding.url is required with embedding.mode external`
2. mode managed and a url: `embedding.url is only valid with embedding.mode external`
3. mode managed and `pull_missing` true: `embedding.pull_missing is only valid with embedding.mode external`
4. mode managed and `model` other than `versions.EMBED_MODEL`: `embedding.model must be bge-m3:567m with embedding.mode managed` (write the pinned name from `versions.EMBED_MODEL`, not a literal)
5. external mode and a `model` that is neither `bge-m3` nor starts with `bge-m3:`: `embedding.model must be a bge-m3 model (1024 dimensions)` (a different model family is a separately justified change; anyone on the LAN can replace a model under a name on an unauthenticated Ollama, `model_digest` is the guard)
6. `model_digest` or `groups` with mode managed: `embedding.model_digest is only valid with embedding.mode external` / `embedding.groups is only valid with embedding.mode external`
7. a url whose scheme is not `http` or `https`, with no host, with userinfo, with a path other than empty or `/`, or with a query or fragment: `embedding.url must be an http or https URL without credentials, path, query or fragment`

`groups` implements the data-egress decision (3.15a): text of groups not listed is never sent to the external service; their chunks stay without vectors and are found by keyword search, as for any record the embedder may not embed. `OllamaEmbedder.may_embed` honours the list the way `HttpEmbedder` honours `KH_EMBED_HTTP_ALLOWED_AUDIENCES` (read `embed/http.py` and `embed/factory.py`, reuse that setting's shape; render as `KH_EMBED_ALLOWED_AUDIENCES`).

The dimension is not configurable: it stays `versions.EMBED_DIM` (1024) in both modes; the `embed-check` and the provider refuse anything else.

Rendering (`distribution/render.py`):
- `COMPOSE_PROFILES` gains `managed-ollama` when the mode is managed (after `convert`, joined with commas).
- `KH_OLLAMA_URL` is `http://ollama:11434` (managed) or the url without a trailing `/` (external), in `hub.env`, `panel.env`, `jobs.env`, `init.env` (the `services` dict); `KH_EMBED_MODEL` is `embedding.model`; new `KH_OLLAMA_PULL` is `true` (managed) or `true`/`false` from `pull_missing` (external).
- `init.env` gains `KH_DISTRIBUTION_EMBEDDING=managed|external`. `hub.env`, `jobs.env`, `panel.env` and `embed.env` get `KH_EMBED_ALLOWED_AUDIENCES` (the groups joined by commas, each through `_safe`) when `groups` is set, and `KH_EMBED_MODEL_DIGEST` when `model_digest` is set.
- A new generated file `embed.env` holds `KH_ENV='prod'`, `KH_OLLAMA_URL`, `KH_EMBED_MODEL`, `KH_OLLAMA_PULL` and, when set, `KH_EMBED_MODEL_DIGEST` for the one-off `kh-embed-check` service.
- `compose.env`: `KH_EMBED_MODEL` is `embedding.model` (it feeds `ollama-pull`).

### 3.3 Compose and `khctl` in both modes

`compose.yaml`:
- `ollama`: `profiles: [managed-ollama]`. `ollama-pull`: `profiles: [managed-tools]` (replaces `tools`); `up` never starts it because `managed-tools` is never in `COMPOSE_PROFILES`.
- `knowledge-hub.depends_on.ollama` becomes `{condition: service_healthy, required: false}` (Compose 2.24 supports `required`).
- New one-off service, no secrets, no volumes, no database:

```yaml
  kh-embed-check:
    image: ${KH_IMAGE}
    profiles: [tools]
    entrypoint: ["kh"]
    read_only: true
    tmpfs: [/tmp]
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    networks: [egress]
    env_file: ./generated/embed.env
```

`khctl` (`embedding_managed() { profile_on managed-ollama; }`):
- `setup`, managed: unchanged except `compose --profile tools --profile managed-tools pull` and `compose --profile managed-tools run --rm ollama-pull`.
- `setup`, external: pull with `--profile tools` only (no Ollama image); `compose --profile managed-ollama rm -sf ollama` (removes only this product's own container left from a managed install, never its volume `knowledge-hub_ollama-models`, never the external service); then `embed_check` (below); on failure `khctl: the external embedding service is not ready; see the line above` and exit 1 before anything else starts; then `compose up -d --wait postgres garage`.
- `embed_check [args]`: `compose run --rm -T kh-embed-check distribution embed-check [args] </dev/null`. `setup` passes `--pull` only when `generated/embed.env` holds `KH_OLLAMA_PULL='true'`.
- `run_status` external: `emb="$(embed_check --json || true)"` (when the output is empty or not a single JSON line, or the container could not run, build `{"id":"embedding-external","status":"fail","detail":"the embedding check could not run"}` so setup, restore and status behave the same), then `compose ps --all --format json | compose run --rm -T -e "KH_EMBED_CHECK_RESULT=$emb" kh-init distribution status "$@"`. Managed: unchanged.
- `up`, `restart`, `down`, `backup`, `restore`, `reset`, `upgrade`, `rollback` need no embedding branch: in external mode the `ollama` service is not in an active profile, so `up -d --remove-orphans` never starts it, `down -v` removes only this project's volumes, and backup, restore and upgrade never contact Ollama. `docs/guides/embedding.md` records this table.

Network isolation: nothing joins `db`, `s3` or `convert` that did not before; `kh-embed-check` is on `egress` only; `kh-init` stays on `db`, `s3`, `kh`. The hub already reaches an external Ollama through `egress`.

### 3.4 `kh distribution embed-check` and the status line

New module `distribution/embedcheck.py`: `async def check(url, model, dim, *, pull, digest=None, transport=None) -> dict` returning `{"id": "embedding-external", "status": "ok"|"fail", "detail": str}`. Steps with a 10 s timeout (pull: no timeout): `GET {url}/api/tags` (any `httpx.TransportError`: detail `cannot reach {url}: {ExceptionName}`; non-200: `{url} answered {code} on /api/tags`); model listed by the existing `_same_model` rule of `setup/ollama.py` (move that function to `knowledge_hub/embed/ollama.py`? No: import it from `knowledge_hub.setup.ollama`); if missing and `pull`: `POST /api/pull {"model", "stream": false}` once, else detail `model {model} is not on {url}; run "ollama pull {model}" there, or set embedding.pull_missing: true`; when a digest is configured the `/api/tags` entry's `digest` must equal it (else detail `model {model} on {url} has digest {d}, expected {c}: the model was replaced`); then `POST /api/embed {"model", "input": "kh setup probe"}`; length other than `dim`: detail `model {model} answers {n} dimensions, expected {dim}`; ok detail `{url} {model} {dim} dimensions`.

CLI `kh distribution embed-check [--json] [--pull]`: reads `KH_OLLAMA_URL`, `KH_EMBED_MODEL` and optional `KH_EMBED_MODEL_DIGEST` from the environment (missing: `distribution: KH_OLLAMA_URL is not set`, exit 2); `--pull` requires `KH_OLLAMA_PULL=true` (else `distribution: --pull needs KH_OLLAMA_PULL=true`, exit 2). Text output is `ok embedding-external: <detail>` or `fail embedding-external: <detail>`; `--json` prints the dict on one line. Exit 0 ok, 1 fail.

`distribution/status.py`: `CORE_SERVICES` loses `ollama`; `expected_services` adds it when `env.get("KH_DISTRIBUTION_EMBEDDING", "managed") == "managed"`. The `setup` drift check skips the `ollama` step in external mode. In external mode the check list has `embedding-external` (from the JSON in `KH_EMBED_CHECK_RESULT`; missing or invalid: `fail embedding-external: no result from the embedding check`; the value comes from a LAN host and is untrusted: parse it as JSON with exactly the keys `id`, `status`, `detail`, accept only status `ok` or `fail`, strip control characters and cap `detail` at 300 characters) where `embedding` was; managed keeps `embedding`. An unreachable external service is `fail`, so `khctl status` exits 1 (monitoring alerts), while search keeps working in keyword mode. `distribution/cli.py::_setup` skips the `ollama` step in external mode; `--only ollama` there exits 2 with `distribution: the ollama step is not run with embedding.mode external; use khctl status`.

`setup/ollama.py` and `settings.py`: new `Settings.ollama_pull: bool = True` (`KH_OLLAMA_PULL`). When it is false, `OllamaStep.plan` and `apply` answer a missing model with `Change("!", f"model {model}: missing on {url}; pull it there or set embedding.pull_missing: true")` and never call `/api/pull`. This protects `kh setup apply` run by hand in the hub container.

### 3.5 Outage-proof search and jobs

`embed/ollama.py`: `class EmbeddingUnavailable(EmbeddingError)`. `OllamaEmbedder.embed` uses `httpx.Timeout(120, connect=5)` (a sleeping Mac black-holes TCP; without it each job blocks a worker for 120 s) and raises it for `httpx.TransportError` (refused, reset, DNS, every timeout), HTTP 401, 403, 404, 429 and any status of 500 or more (message `ollama unreachable: <ExceptionName>` or `ollama returned status <code>`); any other non-200 status, a body that is not JSON, a wrong number of vectors or a wrong dimension stay `EmbeddingError`; `check_vectors` also refuses non-finite values (`math.isfinite`), which pgvector would reject at insert. `HttpEmbedder.embed` does the same (messages say `embedding endpoint`). `tools/search.py` needs no change: it already catches `EmbeddingError` and counts the fallback.

`indexer/worker.py`: constant `UNAVAILABLE_BACKOFF_SECONDS = 60`. In `run_once`, `except Exception as exc`: when `isinstance(exc, EmbeddingUnavailable)`, log one warning line (`index job %s: embedding service unavailable: %s`, no traceback) and run

```sql
UPDATE kh.index_jobs SET state = 'queued', attempts = GREATEST(attempts - 1, 0),
       last_error = %s, run_after = now() + make_interval(secs => %s) WHERE id = %s
```

(`attempts` was incremented by the claim, so the net change is zero), then return True; every other exception keeps `_finish`. Result: during an outage jobs stay `queued`, `kh_index_jobs{state="queued"}` shows the backlog, nothing needs a manual retry, and the queue drains within about a minute of the service returning. A wrong dimension still fails after five attempts.

### 3.6 Model change safety

`jobs/requeue.py`: `async def requeue_stale_model(indexer_pool, model: str) -> tuple[int, int]` inserts (a) one `embed_record` job for each record that has a chunk with `embedding IS NOT NULL AND embedding_model IS DISTINCT FROM model`, and (b) one `index_document` job (`{"revision_id": d.published_revision}`) for each published document with such a chunk, skipping what already has a queued job; returns the two counts. `kh requeue-embeddings --stale-model` (parser in `cli.py`, `_requeue` at line 156) calls it with `settings.embed_model` and prints `queued <r> embed_record jobs, <d> index_document jobs (stale model)`. Without the flag the command is unchanged.

`distribution/status.py`: check `embedding-models` after the embedding check, using the superuser connection: `SELECT count(*) FROM kh.chunks WHERE embedding IS NOT NULL AND embedding_model IS DISTINCT FROM %s`. Zero: `ok embedding-models: <model>`. Otherwise `warn embedding-models: <n> chunks were embedded with another model; run "kh requeue-embeddings --stale-model"` (a warn never sets exit 1). Test seam: a `models` callable like `database`.

Rule documented in `docs/guides/embedding.md`: the dimension stays 1024 (the column is `vector(1024)`); a different 1024-dimension model is allowed in external mode; until the chunks are re-embedded, search uses vectors for the new chunks only and keyword matching for the rest, and the status says so.

### 3.7 Converter distribution

Decision: keep the isolated `kh-convert` service; publish it as `ghcr.io/tkcs-lab/knowledge-hub-convert`, independent of the hub image so the hub release workflow (guarded) stays untouched, and pin it by digest inside the hub release.

- **Lock file** `src/knowledge_hub/distribution/converter.lock.json` (package data, added to `pyproject.toml`):

```json
{
 "image": "ghcr.io/tkcs-lab/knowledge-hub-convert",
 "version": "0.1.0",
 "digest": null,
 "docling": "2.156.0",
 "platforms": ["linux/amd64", "linux/arm64"],
 "inputs_sha256": "<computed>"
}
```

  `scripts/convert_inputs_hash.py [--write|--check]`: SHA-256 over the lines `<path>\0<sha256 of file>\n` (sorted by path) for `Dockerfile.convert`, `convert/requirements.txt`, `convert/requirements-torch.txt` and every file under `src/kh_convert` except `__pycache__`; `--write` stores it in the lock file, `--check` exits 1 with `converter inputs changed: bump kh_convert.__version__ and the lock file` on a mismatch. A unit test runs the same check, so a converter change without a new version fails CI. Rule for a converter change: bump `src/kh_convert/__init__.py` `__version__`, run `--write`, set `version` in the lock and `digest` to null; publish; pin the digest.
- `versions.py` reads the lock: `CONVERT_VERSION`, `CONVERT_DIGEST`, `CONVERT_IMAGE` (`<image>:<version>@<digest>` or `None` when the digest is null), `DOCLING_VERSION`; `as_dict()` adds `converter_image`, `converter_version`, `converter_digest`, `docling_version`, so `VERSIONS.json` and `khctl version` record them.
- **Workflow** `.github/workflows/convert-release.yml` (new, ordinary, not guarded): `workflow_dispatch` with `dry_run` (default true); `permissions: contents: read`; concurrency group `convert-release`. Both jobs carry `if: github.ref == 'refs/heads/main'`. Job `build` runs on a matrix of `amd64` on `ubuntu-24.04` and `arm64` on `ubuntu-24.04-arm` (both native, no QEMU, because Docling and PyTorch under emulation are too slow to test): checkout, read the version, `python3 scripts/convert_inputs_hash.py --check`, check lock version equals `__version__`, build with `load: true`, run the self-test `docker run --rm --network none --entrypoint python kh-convert:release-test -m kh_convert.selftest`; when not a dry run: log in to GHCR, push by digest to `ghcr.io/${{ github.repository }}-convert`, upload the digest as an artifact. Job `publish` (needs `build`, only when not a dry run, `environment: release`, `packages: write`): fail when the tag `<version>` already exists (`docker buildx imagetools inspect <image>:<version>` succeeds; message `tag <version> exists: bump kh_convert.__version__`), `docker buildx imagetools create -t <image>:<version> <image>@<amd64> <image>@<arm64>`, read the index digest, verify both platforms are present, and print `converter digest: sha256:<hex>` to `$GITHUB_STEP_SUMMARY`. Actions are pinned by commit SHA exactly as `release.yml` does: `docker/setup-buildx-action@8d2750c68a42422c14e847fe6c8ac0403b4cbd6f`, `docker/build-push-action@10e90e3645eae34f1e60eeb005ba3a3d33f178e8`, `docker/login-action@c94ce9fb468520275223c153574b00df6fe4bcc9` (the existing `# v3` or `# v6` comments kept), `actions/checkout@v4`, `actions/upload-artifact@v4`, `actions/download-artifact@v4`.
- **Supported architectures**: linux/amd64 (required) and linux/arm64 (supported: the CI job `convert-image` builds and self-tests it on arm64, and the hub image is multi-arch). Both are built natively and self-tested before anything is pushed.
- **Base image**: `Dockerfile.convert` pins `python:3.13-slim@sha256:<index digest>`; the owner supplies the digest (manual step mb1). Python packages are exact versions already (`convert/requirements.txt`, `convert/requirements-torch.txt`); hashes stay the existing follow-up. Tesseract comes from the pinned base image's Debian repository and is fixed by the image digest after publication; a rebuild is a new converter version.
- **Offline**: unchanged and verified by the self-test with `--network none`; at run time the service sits on the internal `convert` network, `HF_HUB_OFFLINE=1`.
- **Enable**: `converter: {enabled: true}` (new, bool); `converter.image` stays as the custom override; both set is `converter.enabled and converter.image are mutually exclusive`; enabled while `versions.CONVERT_IMAGE` is `None` is `deployment.yaml: converter.enabled needs a published converter image; this release pins none: build one and set converter.image`. `render` uses `converter.image or versions.CONVERT_IMAGE` for `KH_CONVERTER_IMAGE` and the `convert` profile; khctl lists the profiles of the pull explicitly (`--profile convert` when `profile_on convert`) because a `--profile` flag may replace the profiles of `COMPOSE_PROFILES`; p15 shows it in CI.
- **Health**: `kh-convert` gets a compose healthcheck that reads `/run/secrets/kh_convert_token` and requests `GET http://127.0.0.1:8090/v1/info` with the bearer token (python one-liner, interval 30s, timeout 20s, retries 3, start_period 60s); `khctl status` already fails `containers` for an unhealthy service.
- **Memory coherence**: `KHC_MEMORY_BYTES` = bytes of `resources.converter_memory` minus 1 GiB (default `7g` gives 6442450944, the current value); `resources.converter_memory` below `3g` is `resources.converter_memory must be at least 3g`. Concurrency stays 1 (the server's semaphore and the single processing worker) and is not configurable.
- **Compatible upgrade and rollback**: the converter version is part of the hub release (`VERSIONS.json`), so `khctl upgrade X` renders and starts the new converter with the new hub, and `khctl rollback --yes` switches `current` to the old release and so renders the old converter pin. `khctl upgrade` prints `khctl: the converter changes from <old> to <new>; run "kh reprocess" as docs/guides/runbook.md says` when `converter_version` differs. The existing offline self-test stays in CI (`convert-image`, now amd64 and arm64) and in `convert-release.yml`.

### 3.8 Resource limits

New `resources` keys (all optional): `hub_memory` (default `3g`), `postgres_memory` (`2g`), `garage_memory` (`512m`), `converter_cpus` (float 0.5 to 64, default `4`). Existing: `ollama_memory` (`3g`, ignored in external mode), `converter_memory` (`7g`), `postgres_shared_buffers` (`256MB`). `converter_cpus` above `os.cpu_count()` is refused at render, only when the converter is enabled, with `resources.converter_cpus exceeds the CPUs of this host`. Memory strings use the existing pattern; `postgres_shared_buffers` must be below `postgres_memory` (`resources.postgres_shared_buffers must be below resources.postgres_memory`). Rendered as `KH_HUB_MEMORY`, `KH_POSTGRES_MEMORY`, `KH_GARAGE_MEMORY`, `KH_CONVERTER_CPUS`; compose `mem_limit` on `knowledge-hub`, `postgres`, `garage`, and `cpus: ${KH_CONVERTER_CPUS}` on `kh-convert`. These are ceilings, not reservations.

Deliberately not configurable: converter concurrency (1), the number of index workers (two lanes, one job each) and the embedding batch (32 texts), because each protects the shared Ollama and the 32 GB host and no measurement justifies a knob; the benchmark guide says which measurement would. Initial budget on the Dell (worst case, all at limit): hub 3, PostgreSQL 2, Garage 0.5, converter 7 (only while converting), total 12.5 GB of 32 GB, leaving the rest to OpenCode, code-server, Bifrost, Grafana and Open WebUI. Starting values, not measured; `docs/guides/capacity.md` carries the seven-step benchmark (idle, representative ingestion, OCR PDF, bulk ingestion, hybrid search latency, concurrent search and processing, concurrent LLM and embedding on the shared Ollama) with two scripts: `scripts/bench_sample.sh` (samples `docker stats` and the external `/api/ps` into a CSV) and `scripts/bench_search.py` (N concurrent MCP `search` calls with a hub key, reports p50, p95, p99 and the count per `mode`).

### 3.9 Shared host

- `khctl` home: replace `H="${KHCTL_HOME:-/opt/knowledge-hub}"` by `H="${KHCTL_HOME:-$(default_home)}"`, with `SELF_DIR` computed first and `default_home` printing the directory two levels above `SELF_DIR` when `SELF_DIR` matches `*/releases/*` and that directory holds `releases/`, else `/opt/knowledge-hub`. `KHCTL_HOME` still wins.
- Hand-over across `exec`: `khctl upgrade` and `rollback` `exec $H/current/khctl` directly, so `khctl` does `export KHCTL_HOME="$H"` before both, and the `WRAPPER` script in `distribution/cli.py` does `export KHCTL_HOME="${KHCTL_HOME:-$(dirname "$(readlink -f "$0")")}"` so a symlinked wrapper resolves to the real directory. A test runs upgrade and rollback in a home other than `/opt/knowledge-hub`.
- One install per host: `khctl setup` refuses with `khctl: another install of project knowledge-hub runs from <dir>; one install per host` when containers of project `knowledge-hub` exist whose label `com.docker.compose.project.working_dir` is not this install's `current` directory (project name and volumes are fixed; a second install would share, and `reset` would wipe, the first one's data).
- Rollback with a changed schema: before it switches `current`, `khctl rollback` renders `deployment.yaml` with the previous release image into `generated.check`; if the previous release rejects the current file (new keys), it swaps in `reference/deployment.yaml` from the pre-upgrade archive, keeps the current one as `deployment.yaml.before-rollback`, and says so. A managed-to-external switch never deletes the `ollama-models` volume, so a managed rollback still finds its model.
- Upgrade preflight: in external mode `khctl upgrade` runs `embed_check` with the new image before the pre-upgrade backup and before `current` moves, so an Ollama outage stops the upgrade early.
- Independent lifecycle: the compose project is `knowledge-hub`; it has no `container_name`, publishes only `hub.port` and `panel.port` on `hub.bind_address`, and owns the volumes `knowledge-hub_pgdata`, `_garage-meta`, `_garage-data` (and `_ollama-models` in managed mode) and the networks `knowledge-hub_db`, `_s3`, `_kh`, `_convert`, `_egress`. `khctl` never runs `docker compose` without `-f current/compose.yaml` and the project directory, so it cannot touch Bifrost, OpenCode, code-server or Grafana projects.
- Default ports 8080 and 8081 collide with common defaults (code-server, Bifrost). The Dell example uses `hub.port: 8480` and `panel.port: 8481`, both on `127.0.0.1` behind the reverse proxy; manual step ma2 checks them against `ss -ltnp` on the real host.
- Generated versus operator-managed: operator-managed are `deployment.yaml`, `config/kh.yaml`, `secrets/`; generated, never edited, are `generated/`, `current`, `releases/`. Backups are the portable copy of database, objects and `config/kh.yaml`; `backups/` and `config/` share a filesystem under `/srv/tkcs/knowledge-hub`.
- Secure connectivity: n8n reaches the hub through the reverse proxy at `hub.public_url` with a hub key; sign-in goes out through `egress`; the allow-list of egress hosts is in the guide (OIDC issuer, the Mac mini `192.168.121.100:11434` in external mode).

### 3.10 Open WebUI

Evaluation result: the hub's MCP and OAuth implementation already meets the standard (RFC 8414, 9728, 7591, PKCE S256, per-user tokens, refresh rotation) and keeps identity, groups and row-level security, so **no middleware and no new endpoint** is needed. Gaps, smallest first:

1. **Redirect URI (mandatory)**: `hub.oauth_redirect_uris` (list of strings, default `[]`). Each entry must be `https`, with a host, no userinfo, no query, no fragment: `hub.oauth_redirect_uris[<i>] must be an https URL without query, fragment or credentials`; a non-empty list without `hub.oidc` is `hub.oauth_redirect_uris needs hub.oidc`. Rendered as `KH_OAUTH_REDIRECT_ALLOWLIST` = the Settings default (`Settings.model_fields["oauth_redirect_allowlist"].default`) plus the entries, deduplicated; unset when the list is empty. The operator copies the callback URL that Open WebUI shows for the server (pattern `{WEBUI_URL}/oauth/clients/<type>:<server_id>/callback`; the `<type>` literal is not verified, so the guide says copy, never type).
2. **Read-only scope (optional, recommended)**: `hub.oauth_scopes` (list, default `[kh:read, kh:write]`, must contain `kh:read`: `hub.oauth_scopes must include kh:read`; the hub-side `KH_OAUTH_SCOPES must be a subset of kh:read,kh:write that includes kh:read`). New `Settings.oauth_scopes: str = "kh:read,kh:write"` (`KH_OAUTH_SCOPES`, rendered only when it differs from the default and `hub.oidc` is set); `oauth/routes.py` replaces the module constant `SCOPES` by the configured tuple for registration `valid_scopes`/`default_scopes`, authorization-server metadata and protected-resource metadata; `oauth/provider.py` `DEFAULT_SCOPES` uses it; `auth/bearer.py::_resolve_oauth` grants tools only for scopes that are also configured, so the restriction applies at once to every token already issued, refresh tokens included (up to `oauth_refresh_ttl_days`), and to clients registered earlier, which may still list `kh:write` but receive no write tool; `authorize` and the token mint also clamp new grants to the configured scopes. With `[kh:read]` Open WebUI (whose request scope comes from the advertised scopes) and every other OAuth client are read-only. Reason: ingestion must stay with n8n and the policy engine, and the only OAuth write tools are `mark_record_outdated` and `save_query`. If the owner prefers to leave Claude connectors able to save queries, drop phase p11; nothing else depends on it.
3. **Modes not used**: Open WebUI's bearer (a static key), session (forwards Open WebUI's own JWT) and system_oauth (forwards the OIDC access token) modes are not accepted by the hub, which validates only its own `kha_` tokens and hub keys, and a shared key would violate the requirement; the guide says so.
4. **Verification (mandatory, manual, ma3)**: two users in different groups, procedure in `docs/guides/open-webui.md`. Automated companion `tests/integration/test_two_users_oauth_search.py`: a client registers the way Open WebUI does (public client, redirect from the allowlist, exactly the two grant types), two people of different groups search and each sees only their own items, every hit carries `authority`, `get_doc` of the other group's item is refused, and the OAuth tool list has `search` and `get_doc` but neither `ingest_record` nor `sync_document`.

### 3.11 Tests and CI for external mode

`scripts/ci_distribution_external.sh` plus `tests/support/fake_ollama.py` (stdlib `http.server`: `GET /api/tags` lists `bge-m3`, `POST /api/embed` returns deterministic 1024-dimension vectors, a control file switches it to answering 503) and a new job `distribution-external` in `ci.yml`, modelled on `scripts/ci_distribution.sh` with `tests/fixtures/distribution/deployment.ci-external.yaml` (mode external, `url: http://<runner ip>:<port>`; the script substitutes the runner's address from `hostname -I`). The fake runs on the runner host, bound to all interfaces. The script asserts: setup succeeds and creates no container, image or volume named `ollama`; a second setup changes nothing; `khctl status --json` holds `embedding-external` with status ok; ingest then search returns the record with `mode` `hybrid`; stop the fake: status exits 1 with `fail embedding-external`, search answers `mode` `keyword`, an ingest queues jobs that stay `queued`; restart the fake: jobs finish and a search is `hybrid` again; backup, reset, setup, restore, search. Existing `distribution` stays the managed-mode test. Nothing here is claimed verified until the job has run.

### 3.12 Release readiness

Release number: **0.11.0** (a minor bump while `0.x`: the unreleased changelog already holds breaking changes). The release itself is the `release` playbook run after the plan merges and after manual step ma1 (pinning the converter digest); no phase edits the version or the changelog heading.

Readiness matrix (what proves what; "evidence" is where the proof lives, none of it claimed as run by this plan):

| Area | Evidence |
|---|---|
| Fresh install, idempotent setup, backup, reset, restore | existing CI job `distribution`; new `distribution-external` for external mode |
| Upgrade and rollback | `tests/unit/test_khctl_upgrade.py` (fake docker); real stack: manual ma2 |
| OIDC, directory sync, groups | unit and integration suites (`test_oauth_*`, `test_directory_*`); real IdP: manual ma2, ma3 |
| n8n ingestion, authority approval | integration suites (`test_ingest_record`, `test_review_actions`, `test_rest_reviews`); real n8n: manual ma2 |
| Document conversion offline | `convert-image` self-test with `--network none` (amd64, arm64), `convert-release.yml` |
| Health and metrics | `/healthz`, `/metrics` (`KH_METRICS_TOKEN_FILE`), `kh_index_jobs`, `kh_search_keyword_fallback_total`; guide shows the scrape |
| Ollama outage recovery | `tests/integration/test_embedding_outage.py`, `distribution-external` |

**Release gate (protected change, p16).** `.github/workflows/release.yml` is guarded; no phase edits it. Phase p16 adds `scripts/check_release_pins.py` and reports this one-file diff as `protected-change: .github/workflows/release.yml`, applied through the board flow after the owner's `apply`:

1. In the step `Require the ci checks on this commit`, the loop becomes `for name in "lint" "test (3.12)" "test (3.13)" "image" "web" "convert-image (amd64)" "convert-image (arm64)" "distribution" "distribution-external"; do`.
2. A new step after `Check changelog heading`:

```yaml
      - name: Check the pinned converter image
        env:
          GH_TOKEN: ${{ github.token }}
        run: |
          set -euo pipefail
          python3 scripts/check_release_pins.py
          echo "$GH_TOKEN" | docker login ghcr.io -u "${{ github.actor }}" --password-stdin
          IMAGE=$(python3 -c 'import json; l = json.load(open("src/knowledge_hub/distribution/converter.lock.json")); print(l["image"] + "@" + l["digest"])')
          docker buildx imagetools inspect "$IMAGE" > /dev/null
```

`check_release_pins.py` prints one of these exact lines per problem (`converter digest is null: publish the converter and pin it`; `converter digest is not sha256:<64 hex>`; `converter lock version <v> differs from kh_convert.__version__ <w>`; `converter inputs changed: bump kh_convert.__version__ and the lock file`; `converter lock docling <a> differs from convert/requirements.txt <b>`) and exits 1 unless the lock has a non-null `sha256:<64 hex>` digest, its version equals `kh_convert.__version__`, its inputs hash matches, and `docling` equals the `docling-slim==` pin of `convert/requirements.txt`; it prints `release pins: ok`.

### 3.13 Documentation

New: `docs/guides/embedding.md` (modes, external prerequisites on the Mac mini, what setup checks, the status line, outage behaviour, safe model change and reindex, the backup, restore, reset, upgrade, rollback table for both modes, the sharing rules: only `/api/tags`, `/api/embed` and, if allowed, `/api/pull`), `docs/guides/shared-host.md` (the Dell install, ports, layout, egress list, backup cron, independent lifecycle, the complete tested `deployment.yaml`), `docs/guides/capacity.md` (3.8 and the benchmark and the monitoring scrape), `docs/guides/open-webui.md` (3.10 with the two-user procedure). Updated: `deployment.md`, `distribution.md`, `runbook.md`, `configuration.md`, `document-processing.md`, root `README.md`. The retirement phase adds the four index rows.

### 3.14 Spec and architecture change

OpenSpec: change `deployment-readiness` (committed with this plan, validated): modified `distribution` (three requirements), `mcp-search-and-read` (Embedding guard); added to `distribution`, `oauth-server`, `document-indexing`. Scenarios of the modified requirements that this plan does not change (for example `Unknown key refused`, `Setup ends ready`, `Multi-group caller without audience`) stay covered by the existing tests, which every phase keeps green through `pytest -q -m unit`. Architecture (SysML): none. The change adds no part def, port or dependency: `Distribution` already depends on `Adapters::EmbedBlobs`, the converter is already `Converter`, and the new one-off service and workflow are deployment artefacts below the model's level.

### 3.15a Decisions the architect review forced

- **Content leaves the host in external mode.** Every chunk and search query of the allowed groups goes to the Mac mini over the LAN, in clear unless `embedding.url` is https. The brief calls the LAN trusted and the Mac an inference box, so the default is all groups; `embedding.groups` lets a stricter deployment exclude groups (keyword search only for them). Stated in `embedding.md`; the owner confirms in section 6.
- **Model identity.** External accepts only bge-m3 names; `embedding.model_digest` (optional) makes a replaced model a `fail`. The digest of the managed model is not known in this session (needs research), so none is pinned by default.
- **Workflow protection.** The converter workflow is a new ordinary file but holds `packages: write`: it runs only from `main` (`if: github.ref == 'refs/heads/main'`), only after the `release` environment approval, refuses an existing tag, and its pull request is reviewed by the owner. ma1 advises adding it to the guarded set (a profile change is itself protected, so no phase does it).

### 3.15 Rejected alternatives

- A separate `distribution external` product or compose override file: violates "no second deployment system, no manual overrides".
- Giving `kh-init` an egress network so setup and status run from it: would put the PostgreSQL superuser password on a network with internet reach; the one-off `kh-embed-check` has no secret.
- A new embedding abstraction: the existing Ollama provider already takes any URL; only its errors and the setup step change.
- Merging the converter publish into `release.yml`: the file is guarded, and a converter change would force a hub release; the lock file gives the same coordination with an independent cadence and a release gate.
- Embedding the converter digest through a Docker build argument at release: needs the same guarded file and an ordering inside one workflow; the lock file is reviewable in a normal pull request.
- Configurable converter concurrency and embedding concurrency now: no measurement yet; each multiplies memory on a shared host.
- Open WebUI middleware, Open WebUI session or system_oauth forwarding, or a shared hub key: break per-user identity or add a service.
- A `fail` versus `warn` split for an unreachable external Ollama: chosen `fail`, because indexing stops and a monitor should alert; search is not affected either way.

## 4. ADRs

None: the profile has no ADR directory.

## 5. Manual steps

### mb1-base-image-digest

**Before implementation** (about 3 minutes; needed by phase p3, which pins the converter base image and stops without it):

1. On any machine with Docker, run `docker buildx imagetools inspect python:3.13-slim` (or open https://hub.docker.com/_/python/tags?name=3.13-slim and open the multi-platform entry). You see a line `Digest: sha256:<64 hex>` for the image index.
2. Post exactly one comment on https://github.com/tkcs-lab/knowledge-hub/issues/118 with the text `python:3.13-slim digest: sha256:<64 hex>` (the index digest, which covers amd64 and arm64).

Done when: the issue holds that comment, written by you.

### ma1-publish-and-pin-converter

**After implementation** (about 30 minutes plus the build, about an hour in total):

1. Open https://github.com/tkcs-lab/knowledge-hub/actions/workflows/convert-release.yml, choose **Run workflow** on `main`, leave `dry_run` true. You see both `build` matrix jobs pass, including the self-test step.
2. Run it again with `dry_run` false. Approve the `release` environment when asked (https://github.com/tkcs-lab/knowledge-hub/actions). You see `publish` finish and the run summary show `converter digest: sha256:<64 hex>`.
3. Open a pull request that changes only `"digest": null` to that digest in `src/knowledge_hub/distribution/converter.lock.json`, and merge it after CI is green.
4. Consider adding `.github/workflows/convert-release.yml` to the guarded `release.workflow` set of `.tld/toolkit.yaml` (it holds `packages: write`; a profile change is protected, so sessions do not make it), and check the Dell can pull the package (a first push with `GITHUB_TOKEN` may create it private).
5. Start the `release` command for version 0.11.0 (it asks the board for its own yes).

Report back: `ma1: pass, digest sha256:<first 12 hex>` or `ma1: fail, <step>`.

### ma2-dell-fresh-install

**After implementation** (about 90 minutes): follow https://github.com/tkcs-lab/knowledge-hub/blob/feature/deployment-readiness/docs/guides/shared-host.md on the Dell with the Mac mini Ollama.

1. Check that the ports of the example are free: `ss -ltnp`; change them in `deployment.yaml` if not.
2. Unpack the release under `/srv/tkcs/knowledge-hub`, edit the two files, place the OIDC secret, run `khctl setup`. You see setup stop at the external check if the Mac mini is wrong, or end with status lines all `ok` including `embedding-external`.
3. Run `khctl setup` a second time (nothing changes), then the guide's "Verify" list: ingest through n8n, approve a document, search, a PDF with OCR, `khctl backup`, `khctl reset --yes`, `khctl setup`, `khctl restore`.
4. Stop Ollama on the Mac mini for two minutes during a search: the answer has `mode: keyword`; start it again and `khctl status` returns to `ok`.
5. Run `khctl upgrade` to the next release when one exists, and `khctl rollback --yes`.

Report back: `ma2: pass` or `ma2: fail, <step number and the line that failed>`.

### ma3-open-webui-two-users

**After implementation** (about 45 minutes): follow https://github.com/tkcs-lab/knowledge-hub/blob/feature/deployment-readiness/docs/guides/open-webui.md with two company accounts in different Knowledge Hub groups.

1. Add the hub as an MCP server in Open WebUI with OAuth 2.1 (dynamic registration), add the callback URL it shows to `hub.oauth_redirect_uris`, run `khctl restart`.
2. Sign in as user one, run the guide's search prompt, and note the tool names and hits (each with its authority and document reference).
3. Repeat as user two. Each user must see only their own group's items.
4. Confirm the tool list shows no write or ingestion tool, and note whether Open WebUI offers a scope field.

Report back: `ma3: pass` or `ma3: fail, <what a user saw>`, plus the Open WebUI version.

### ma4-benchmark

**After implementation** (about 3 hours): run the seven steps of https://github.com/tkcs-lab/knowledge-hub/blob/feature/deployment-readiness/docs/guides/capacity.md on the Dell and the Mac mini.

Report back: `ma4: done` and the idle and peak memory per container and the p95 hybrid search latency, or `ma4: fail, <step>`; the limits in `shared-host.md` are adjusted in a follow-up pull request if the numbers say so.

## 6. Risks and open questions

- **Open WebUI details unverified.** The research report is from sources, not from a run against this hub. Unknown: the `<type>` part of the callback URL (hence "copy it"), whether Open WebUI's admin UI offers a scope field for MCP servers, and its behaviour when `WEBUI_URL` is unset or not https. A worker never guesses: p10 and p13/p14 write what the report says and label the rest unverified; ma3 settles it. If Open WebUI cannot send `kh:read` only, p11's `hub.oauth_scopes: [kh:read]` is the fix.
- **The Mac mini model name.** Ollama may list `bge-m3:latest` or `bge-m3:567m`. `embedding.model: bge-m3` matches `bge-m3:latest`; the stored `embedding_model` is the configured string, so changing the string later triggers the stale-model warning. A worker that finds the matching rule different from `_same_model` stops with `status=blocked`.
- **Docker address pools.** If the Dell's Docker networks overlap `192.168.121.0/24`, traffic to the Mac mini fails. ma2 step 2 shows it as the external check failing; `docker network inspect knowledge-hub_egress` is in the guide.
- **Embedding text crosses the LAN in clear.** Documents' text goes to the Mac mini over HTTP on the trusted network; `embedding.url` accepts `https` for a fronted Ollama. Stated in the guide.
- **Unverified numbers.** Memory defaults and the 12.5 GB budget are starting values. No phase may state a measured figure.
- **Compose `required: false`.** Needs Compose 2.24 (already required); a worker that sees `docker compose config` reject it in CI stops with `status=blocked`.
- **Mode switch with data.** Moving from managed to external with the same model name is not detected as a change; the guide recommends `kh reindex` and `kh requeue-embeddings --stale-model` because two servers can differ numerically.
- **First-release ordering.** `converter.lock.json` has `digest: null` until ma1; until then `converter.enabled: true` is refused and the release gate fails by design, so the release cannot be cut before the pin.
- **Data leaves the host (owner decision).** External mode sends text of all groups to the Mac mini unless `embedding.groups` restricts it; the default follows the brief's trusted-LAN statement. Say so if groups should be excluded by default; the plan then changes one default.
- **Mac sleep, eviction and shared model loads.** A sleeping Mac or a model evicted by an Open WebUI model load gives `keyword` searches and waiting jobs; the 5 s connect timeout bounds the cost. A circuit breaker, a `keep_alive` request field and a deferred-job metric are not planned (follow-ups if ma4 shows the need). A different Ollama build can give slightly different vectors for one digest.
- **Refresh tokens of Open WebUI users** last 30 days (`oauth_refresh_ttl_days`); a shorter value is an operator decision.
- **Converter reproducibility.** Hugging Face downloads in `Dockerfile.convert` and the requirements are not revision- or hash-pinned; the image digest is the pin.
- **Mode change by `up` or `restart`** is not detected; the guide says run `khctl setup` after changing `embedding.mode`. External-mode setup removes a leftover own Ollama container (never its volume).
- **Stop condition for every phase**: a file or symbol a brief names does not exist at the stated place, a test the brief expects to fail first passes, or an exact message of the Design contradicts an existing test that the brief does not name: stop with `status=blocked` and say which.

## Implementation manifest

```yaml
plan_slug: deployment-readiness
feature_branch: feature/deployment-readiness
tracking_issue: 118
spec_change: deployment-readiness
max_parallel: 3
manual_before:
  - id: mb1-base-image-digest
    title: "Post the digest of python:3.13-slim on the tracking issue"
    why: "p3 pins the converter base image by digest and cannot choose it; without the comment it stops"
    done_when: "Issue 118 holds a comment by the owner that starts with \"python:3.13-slim digest: sha256:\" and 64 hex characters"
manual_after:
  - id: ma1-publish-and-pin-converter
    title: "Publish the converter image and pin its digest"
    why: "the release gate and converter.enabled need a published digest, and the publish workflow needs the release environment approval that only a person gives"
  - id: ma2-dell-fresh-install
    title: "Fresh install on the Dell with the Mac mini Ollama"
    why: "CI has no real identity provider, n8n, reverse proxy, shared host or second machine"
  - id: ma3-open-webui-two-users
    title: "Verify Open WebUI with two users of different groups"
    why: "needs a real Open WebUI and two company accounts"
  - id: ma4-benchmark
    title: "Run the capacity benchmark on the Dell"
    why: "the resource defaults are starting values that only the real hardware can confirm"
verify_after_merge:
  - .venv/bin/python -m pytest -q -m unit -k distribution
  - .venv/bin/python -m pytest -q -m unit -k khctl
  - .venv/bin/python -m pytest -q -m unit -k embed
  - .venv/bin/python -m pytest -q -m unit -k converter
  - .venv/bin/python -m pytest -q -m unit -k oauth
final_checks:
  - tld plan deviations check --file docs/plans/118/deviations.md --plan docs/plans/118/plan.md --all exits 0
  - the changelog has entries under ## [Unreleased] and no new version heading
  - tld ops docs-index check --profile .tld/toolkit.yaml exits 0
  - tld ops spec validate --profile .tld/toolkit.yaml exits 0 and openspec/changes/deployment-readiness does not exist
phases:
  - id: p1-embedding-config
    title: "The embedding block of deployment.yaml and its rendering"
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
    brief: |
      Read first: docs/plans/118/plan.md sections 3.2 and 3.15a, src/knowledge_hub/distribution/config.py, src/knowledge_hub/distribution/render.py, tests/unit/test_distribution_config.py, tests/unit/test_distribution_render.py. Pattern commit: 9d29fbe (hub.web_app: a config key, its rule and its rendering).
      1. config.py: add `EmbeddingConfig` exactly as section 3.2 says (fields, the pattern, the rules in that order with the exact messages, including the digest and groups rules; the url check uses `urllib.parse.urlsplit`; import `versions` from `knowledge_hub.distribution`). Add `embedding: EmbeddingConfig = EmbeddingConfig()` to `DeploymentConfig`.
      2. render.py: in `render()` set `profiles.append("managed-ollama")` for mode managed (after the convert line). Compute `ollama_url` (`http://ollama:11434` for managed, else `embedding.url.rstrip("/")` through `_safe`), `model = _safe("embedding.model", embedding.model)`, `pull` (`"true"` for managed, else `_bool(pull_missing)`). Use them in `compose["KH_EMBED_MODEL"]` and in the `services` dict (`KH_OLLAMA_URL`, `KH_EMBED_MODEL`, new `KH_OLLAMA_PULL`). Add `"KH_DISTRIBUTION_EMBEDDING": embedding.mode` to `init_env`. Add `KH_EMBED_ALLOWED_AUDIENCES` and `KH_EMBED_MODEL_DIGEST` to the env files of section 3.2 when set (a render test for each). Add the new generated file `embed.env` with `KH_ENV='prod'`, `KH_OLLAMA_URL`, `KH_EMBED_MODEL`, `KH_OLLAMA_PULL` and the two optional keys, returned in the dict as `"embed.env"`.
      3. deployment.example.yaml: add the `embedding:` block of section 3.2 (four keys with the comments shown there) between `converter:` and `resources:` and keep `test_deployment_example_loads` passing.
      4. Tests. config: one test per rule (message exact), an external config that loads, a managed config with the pinned model that loads, `url` normalisation cases (path `/` ok, `/x` refused). render: managed default has profile `managed-ollama`, `KH_OLLAMA_URL='http://ollama:11434'` and `KH_OLLAMA_PULL='true'` in hub.env, jobs.env, panel.env, init.env, embed.env; external has no `managed-ollama` profile, its url and `KH_OLLAMA_PULL='false'`, and with `pull_missing: true` `'true'`; init.env has `KH_DISTRIBUTION_EMBEDDING`; update `test_files_have_header_and_names` for `embed.env` and `test_profiles_follow_config` for the new default profile.
      Stop: if a rendered value or message of an existing test conflicts with the Design and the test is not one named here, stop with status=blocked.
    acceptance:
      - "spec scenarios made true here and checked by this phase's tests: Managed model is the pinned one; Profiles follow the configuration"
      - ".venv/bin/python -m pytest tests/unit/test_distribution_config.py tests/unit/test_distribution_render.py -q passes"
      - ".venv/bin/python -m pytest tests/unit/test_distribution_config.py -q -k embedding passes and selects at least 7 tests"
      - "grep -n 'embedding.url is required with embedding.mode external' src/knowledge_hub/distribution/config.py matches"
      - ".venv/bin/python -m ruff check src tests passes"
  - id: p2-embedding-outage-resilience
    title: "Search and index jobs survive an embedding outage"
    depends_on: []
    complexity: M
    touches:
      - src/knowledge_hub/embed/ollama.py
      - src/knowledge_hub/embed/http.py
      - src/knowledge_hub/embed/factory.py
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/indexer/worker.py
      - tests/unit/test_embed_providers.py
      - tests/unit/test_search_fallback.py
      - tests/integration/test_embedding_outage.py
    brief: |
      Read first: docs/plans/118/plan.md section 3.5, src/knowledge_hub/embed/ollama.py, src/knowledge_hub/embed/http.py, src/knowledge_hub/indexer/worker.py, tests/unit/test_embed_providers.py, tests/unit/test_search_fallback.py, tests/integration/test_jobs_retry.py.
      1. embed/ollama.py: add `class EmbeddingUnavailable(EmbeddingError)`. In `OllamaEmbedder.embed` wrap the `post` in `try/except httpx.TransportError as exc` raising `EmbeddingUnavailable(f"ollama unreachable: {type(exc).__name__}") from exc`; for status 404, 429 or >= 500 raise `EmbeddingUnavailable(f"ollama returned status {resp.status_code}")`; keep `EmbeddingError(f"ollama returned status {code}")` for any other non-200; wrap `resp.json()` so a decode error raises `EmbeddingError("ollama returned an unexpected body")`.
      2. embed/http.py: the same three rules in `HttpEmbedder.embed` with the message prefix `embedding endpoint` (import `EmbeddingUnavailable` from `embed.ollama`).
      3. indexer/worker.py: add `UNAVAILABLE_BACKOFF_SECONDS = 60`, import `EmbeddingUnavailable`, and in `run_once` handle it exactly as section 3.5 says (one `log.warning`, the SQL there, stop the heartbeat, return True) before the generic `_finish` branch. Keep `_finish` unchanged.
      3a. embed/ollama.py also: the `httpx.Timeout(120, connect=5)`, the 401/403 rule and `math.isfinite` in `check_vectors` of section 3.5; `may_embed` returns False for groups outside `KH_EMBED_ALLOWED_AUDIENCES` when set (reuse how embed/http.py reads its allowed audiences; wire it in embed/factory.py and the Settings field `embed_allowed_audiences: str | None = None` (None means all groups); add unit tests for allowed, excluded and unset).
      4. tools/search.py is NOT edited (it already catches EmbeddingError). Do not touch process_revision.py; if a conversion job swallows embedding errors itself, leave it and report it as a deviation.
      5. Tests. unit (test_embed_providers.py): `httpx.MockTransport` raising `httpx.ConnectError`, `httpx.ReadTimeout`, answering 503, 404, 429, 401, 403 each raise `EmbeddingUnavailable` for both providers; 400, a non-JSON body and a wrong dimension raise `EmbeddingError` and not `EmbeddingUnavailable`. unit (test_search_fallback.py): a real `OllamaEmbedder` on a transport that raises `ConnectError` makes `search` answer `mode == "keyword"` and count the fallback (copy the existing test's fixture). integration (new tests/integration/test_embedding_outage.py, follow tests/integration/test_jobs_retry.py for the database fixtures): an `embed_record` job whose embedder raises `EmbeddingUnavailable` on 7 consecutive `run_once` calls (set `run_after = now()` between calls) is still `queued` with `attempts == 0` and `last_error` set, and finishes `done` once the embedder works; an embedder returning vectors of the wrong size leaves the job `failed` with `attempts == 5` after five runs.
      Stop: if `run_once` already differs from the description (for example no `attempts` column), stop with status=blocked.
    acceptance:
      - "spec scenarios made true here and checked by this phase's tests: Outage then recovery; Wrong dimension is permanent; Embedder unreachable; Embedder down"
      - ".venv/bin/python -m pytest tests/unit/test_embed_providers.py tests/unit/test_search_fallback.py -q passes"
      - ".venv/bin/python -m pytest tests/integration/test_embedding_outage.py -q passes"
      - "grep -n 'class EmbeddingUnavailable' src/knowledge_hub/embed/ollama.py matches"
      - "grep -n 'UNAVAILABLE_BACKOFF_SECONDS = 60' src/knowledge_hub/indexer/worker.py matches"
      - ".venv/bin/python -m ruff check src tests passes"
  - id: p3-converter-publish
    title: "Converter lock file, publish workflow and two-architecture CI"
    depends_on: []
    complexity: M
    touches:
      - Dockerfile.convert
      - .github/workflows/convert-release.yml
      - .github/workflows/ci.yml
      - src/knowledge_hub/distribution/converter.lock.json
      - src/knowledge_hub/distribution/versions.py
      - scripts/convert_inputs_hash.py
      - pyproject.toml
      - tests/unit/test_converter_lock.py
    brief: |
      Read first: docs/plans/118/plan.md section 3.7, Dockerfile.convert, src/knowledge_hub/distribution/versions.py, .github/workflows/release.yml (read only, for the pinned action SHAs), .github/workflows/ci.yml (job convert-image), pyproject.toml.
      0. Read the owner's comment on issue 118 that starts `python:3.13-slim digest: sha256:` (author must be the repository owner or a collaborator). If there is none, stop with status=blocked and say mb1 is not done.
      1. Dockerfile.convert: replace the `FROM python:3.13-slim` line by `FROM python:3.13-slim@sha256:<that digest>` and keep a comment `# base image pinned by digest (plan 118)`.
      2. scripts/convert_inputs_hash.py: implement `--write` and `--check` exactly as section 3.7 says (stdlib only; paths relative to the repository root; ignore `__pycache__` and `*.pyc`); with no flag print the hash.
      3. src/knowledge_hub/distribution/converter.lock.json: the JSON of section 3.7 with `"version": "0.1.0"`, `"digest": null`, `"docling": "2.156.0"`, and `inputs_sha256` produced by running the script with `--write` AFTER step 1. Add `"distribution/*.json"` to `[tool.setuptools.package-data] knowledge_hub` in pyproject.toml.
      4. versions.py: read the lock with `importlib.resources.files("knowledge_hub.distribution") / "converter.lock.json"` and add `CONVERT_VERSION`, `CONVERT_DIGEST`, `CONVERT_IMAGE`, `DOCLING_VERSION` and the four keys of `as_dict()` named in section 3.7 (`converter_image` is `None` in JSON when the digest is null). grep the tests for `as_dict` and `VERSIONS.json` and update any test that pins the exact key set.
      5. .github/workflows/convert-release.yml: write the workflow described in section 3.7 (jobs `build` and `publish`, both with `if: github.ref == 'refs/heads/main'`, the action SHAs listed there, `persist-credentials: false` on checkout, no `pull_request` trigger). `publish` fails with the message `tag <version> exists: bump kh_convert.__version__` when the tag exists.
      6. .github/workflows/ci.yml: turn job `convert-image` into a matrix `include: [{arch: amd64, runner: ubuntu-24.04}, {arch: arm64, runner: ubuntu-24.04-arm}]` with `runs-on: ${{ matrix.runner }}` and `name: convert-image (${{ matrix.arch }})`; the build and the offline self-test steps stay as they are; add a step before the build: `python3 scripts/convert_inputs_hash.py --check`.
      7. Tests (new tests/unit/test_converter_lock.py): the lock parses and has the keys; `version == kh_convert.__version__`; `docling` equals the `docling-slim==` pin in convert/requirements.txt; `digest` is None or matches `^sha256:[0-9a-f]{64}$`; the inputs hash recomputed by importing scripts/convert_inputs_hash.py with `importlib.util.spec_from_file_location` equals the lock's; `versions.CONVERT_IMAGE is None` exactly when the digest is null; every `uses:` line of convert-release.yml that is not `actions/*@v4` is pinned to a 40-hex SHA; the file contains `--network none` and `kh_convert.selftest`.
      The pull request names under Security: .github/workflows/convert-release.yml and .github/workflows/ci.yml. Do not edit .github/workflows/release.yml (guarded).
      Stop: if convert/requirements.txt has no `docling-slim==` line, or the owner's digest comment is absent or malformed, stop with status=blocked.
    acceptance:
      - "spec scenarios made true here and checked by this phase's tests: Converter change needs a version change"
      - ".venv/bin/python -m pytest tests/unit/test_converter_lock.py -q passes"
      - ".venv/bin/python scripts/convert_inputs_hash.py --check exits 0"
      - "grep -n 'refs/heads/main' .github/workflows/convert-release.yml matches"
      - "grep -n 'FROM python:3.13-slim@sha256:' Dockerfile.convert matches"
      - "grep -c 'convert-image (' .github/workflows/ci.yml prints at least 1"
      - ".venv/bin/python -m pytest -q -m unit passes"
      - ".venv/bin/python -m ruff check . passes"
  - id: p4-embedding-compose-khctl
    title: "Compose profiles and khctl lifecycle for both embedding modes"
    depends_on: [p1-embedding-config]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/khctl
      - tests/unit/test_khctl.py
      - tests/unit/test_distribution_bundle.py
      - tests/support/fake_docker.sh
    brief: |
      Read first: docs/plans/118/plan.md section 3.3, src/knowledge_hub/distribution/bundle/compose.yaml, src/knowledge_hub/distribution/bundle/khctl, tests/unit/test_khctl.py, tests/unit/test_distribution_bundle.py, tests/support/fake_docker.sh.
      1. compose.yaml: `ollama` gets `profiles: [managed-ollama]`; `ollama-pull` changes `profiles: [tools]` to `profiles: [managed-tools]`; `knowledge-hub.depends_on.ollama` becomes `{condition: service_healthy, required: false}`; add the service `kh-embed-check` exactly as in section 3.3 after `ollama-pull`; add a comment that it holds no secret.
      2. khctl: add `embedding_managed()` next to `profile_on`. Add `embed_check()` as in section 3.3. Rewrite the pull and ollama lines of `cmd_setup` into the managed and external branches of section 3.3 (managed: `compose --profile tools --profile managed-tools pull`, `compose stop ollama`, `compose --profile managed-tools run --rm ollama-pull`, `compose up -d --wait postgres garage ollama`; external: pull with `--profile tools`, `compose --profile managed-ollama rm -sf ollama`, `embed_check` with `--pull` only when `grep -q "^KH_OLLAMA_PULL='true'" "$H/generated/embed.env"`, die 1 with `khctl: the external embedding service is not ready; see the line above` on failure, `compose up -d --wait postgres garage`). In both branches add `--profile convert` to the pull when `profile_on convert` (section 3.7). Keep the `KHCTL_IMAGE` branch (`--policy missing`) in both. Rewrite `run_status` as in section 3.3. Add the new service name to nothing else.
      3. tests/support/fake_docker.sh: the fake render must also write `embed.env` (with `KH_OLLAMA_PULL='${FAKE_OLLAMA_PULL:-false}'`); update the header comment with `FAKE_OLLAMA_PULL`.
      4. test_khctl.py: managed (`FAKE_COMPOSE_PROFILES=managed-ollama`): the setup log keeps the old order and holds `--profile managed-tools run --rm ollama-pull` and `up -d --wait postgres garage ollama`; external (profiles empty): the setup log has no `ollama-pull`, no `stop ollama`, no `postgres garage ollama`, has `--profile managed-ollama rm -sf ollama`, a `kh-embed-check` call before the first `up -d --wait postgres garage`, `--pull` only with `FAKE_OLLAMA_PULL=true`; `FAKE_FAIL_MATCH=kh-embed-check` makes setup exit 1 with the message above and no `up` call; external `status` passes `-e KH_EMBED_CHECK_RESULT=` to kh-init. Fix existing tests that asserted the old sequence by setting the managed profile.
      5. test_distribution_bundle.py: `ollama` has profiles `["managed-ollama"]`, `ollama-pull` `["managed-tools"]`, the hub's ollama dependency has `required: False`, `kh-embed-check` has networks `["egress"]`, no `secrets`, no `volumes`, `cap_drop == ["ALL"]`; update `test_tools_profile` and `test_tool_services_are_hardened` accordingly; `test_superuser_and_admin_token_only_in_init` still passes.
      Stop: if `sh -n` fails or a test outside the files above fails because of the profile rename, stop with status=blocked.
    acceptance:
      - "spec scenarios made true here and checked by this phase's tests: External mode starts no Ollama; Switching from managed to external"
      - ".venv/bin/python -m pytest tests/unit/test_khctl.py tests/unit/test_distribution_bundle.py -q passes"
      - "sh -n src/knowledge_hub/distribution/bundle/khctl exits 0"
      - "grep -n 'managed-tools' src/knowledge_hub/distribution/bundle/compose.yaml matches"
      - ".venv/bin/python -m pytest -q -m unit passes"
  - id: p5-external-embedding-check
    title: "embed-check command, pull gate and the embedding-external status line"
    depends_on: [p1-embedding-config, p2-embedding-outage-resilience]
    complexity: M
    touches:
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/setup/ollama.py
      - src/knowledge_hub/distribution/cli.py
      - src/knowledge_hub/distribution/embedcheck.py
      - src/knowledge_hub/distribution/status.py
      - tests/unit/test_setup_ollama.py
      - tests/unit/test_distribution_status.py
      - tests/unit/test_distribution_embedcheck.py
    brief: |
      Read first: docs/plans/118/plan.md section 3.4, src/knowledge_hub/setup/ollama.py, src/knowledge_hub/distribution/status.py, src/knowledge_hub/distribution/cli.py, tests/unit/test_setup_ollama.py, tests/unit/test_distribution_status.py. Pattern commit: b7f40f2 (status checks and kh-init commands).
      1. settings.py: add `ollama_pull: bool = True` next to `ollama_url` (env `KH_OLLAMA_PULL`).
      2. setup/ollama.py: `OllamaStep` stores `settings.ollama_pull`; in `plan` and `apply`, a missing model with pulling off returns `[Change("!", f"model {model}: missing on {url}; pull it there or set embedding.pull_missing: true")]` and never calls `/api/pull`. With pulling on nothing changes.
      3. distribution/embedcheck.py: `check(url, model, dim, *, pull, digest=None, transport=None)` exactly as section 3.4, including the digest comparison (import `_same_model` from `knowledge_hub.setup.ollama`; the exact detail strings of section 3.4).
      4. distribution/cli.py: add the subcommand `embed-check` with `--json` and `--pull` (handler `_embed_check`, reads `KH_OLLAMA_URL` and `KH_EMBED_MODEL`, uses `versions.EMBED_DIM`, exit codes and messages of section 3.4); in `_setup`, when `os.environ.get("KH_DISTRIBUTION_EMBEDDING") == "external"` drop `ollama` from the default step list and refuse `--only ollama` with the message in section 3.4.
      5. status.py: `CORE_SERVICES` without `ollama`; `expected_services` adds it when `env.get("KH_DISTRIBUTION_EMBEDDING", "managed") == "managed"`; the `setup` check skips the `ollama` step when external; in external mode the check `embedding-external` (parsed from `env["KH_EMBED_CHECK_RESULT"]`) replaces `embedding`; keep `embedding` for managed.
      6. Tests: test_distribution_embedcheck.py with `httpx.MockTransport`: ok, unreachable (ConnectError), tags non-200, model missing without pull, model missing with pull (one `/api/pull` call then ok), wrong dimension, `_same_model` alias (`bge-m3:latest` for `bge-m3`), digest mismatch (detail `model bge-m3 on http://x has digest <d>, expected <c>: the model was replaced`) and digest match, CLI exit codes 0, 1 and 2 (missing env, `--pull` without `KH_OLLAMA_PULL=true`); test_setup_ollama.py: the pull gate in plan and apply (no `/api/pull` request); test_distribution_status.py: managed list unchanged (still has `ollama` and `embedding`), external list has no `ollama` service and an `embedding-external` check for ok, fail and missing result, and an unreachable external service makes `exit_code` 1.
      Stop: if `status.py` builds its check list differently from the description, adapt and record a deviation; if kh-init cannot import the new module, stop with status=blocked.
    acceptance:
      - "spec scenarios made true here and checked by this phase's tests: External endpoint checked during setup; Missing model is not pulled without permission; External availability reported on its own line"
      - ".venv/bin/python -m pytest tests/unit/test_distribution_embedcheck.py tests/unit/test_setup_ollama.py tests/unit/test_distribution_status.py -q passes"
      - "grep -n 'embedding-external' src/knowledge_hub/distribution/embedcheck.py src/knowledge_hub/distribution/status.py matches in both files"
      - "grep -n 'ollama_pull' src/knowledge_hub/settings.py src/knowledge_hub/setup/ollama.py matches in both files"
      - ".venv/bin/python -m pytest -q -m unit passes"
  - id: p6-stale-model-safety
    title: "embedding-models status check and requeue-embeddings --stale-model"
    depends_on: [p5-external-embedding-check]
    complexity: S
    touches:
      - src/knowledge_hub/jobs/requeue.py
      - src/knowledge_hub/cli.py
      - src/knowledge_hub/distribution/status.py
      - tests/integration/test_requeue_stale_model.py
      - tests/unit/test_distribution_status.py
    brief: |
      Read first: docs/plans/118/plan.md section 3.6, src/knowledge_hub/jobs/requeue.py, src/knowledge_hub/cli.py (lines 140-260), src/knowledge_hub/distribution/status.py, tests/integration/test_jobs_retry.py.
      1. jobs/requeue.py: add `requeue_stale_model(indexer_pool, model)` as in section 3.6 (two INSERT ... SELECT statements in one transaction, skipping a record or document that already has a queued job of the same kind and payload, as `requeue_embeddings` does); return `(records, documents)`.
      2. cli.py: `kh requeue-embeddings` accepts `--stale-model` (read how `daily` parses `--every` and use the same mechanism); with it call `requeue_stale_model(deps.indexer_pool, deps.settings.embed_model)` and print `queued <r> embed_record jobs, <d> index_document jobs (stale model)`; without it the output and behaviour are unchanged.
      3. status.py: add the check `embedding-models` after `embedding`/`embedding-external` with a `models` test seam, messages as in section 3.6; it runs in both modes.
      4. Tests: integration test with real PostgreSQL: a record with chunks of model `old` and one with chunks of the configured model, a published document with a stale chunk; `requeue_stale_model` queues exactly one embed_record job and one index_document job, and a second call queues none; unit: the status check is ok for zero, warns with the exact message for a count, and a warn does not change `exit_code`.
      Stop: if `kh.chunks` has no `embedding_model` column in the migrations, stop with status=blocked.
    acceptance:
      - "spec scenarios made true here and checked by this phase's tests: Chunks of another model; Stale records and documents queued; Models never mixed"
      - ".venv/bin/python -m pytest tests/integration/test_requeue_stale_model.py tests/unit/test_distribution_status.py -q passes"
      - "grep -n 'stale-model' src/knowledge_hub/cli.py matches"
      - ".venv/bin/python -m ruff check src tests passes"
  - id: p7-converter-enable-health
    title: "converter.enabled, health check and memory derived from the limit"
    depends_on: [p1-embedding-config, p3-converter-publish, p4-embedding-compose-khctl]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/khctl
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_bundle.py
      - tests/unit/test_khctl_upgrade.py
      - tests/support/fake_docker.sh
    brief: |
      Read first: docs/plans/118/plan.md section 3.7, tests/support/fake_docker.sh, src/knowledge_hub/distribution/config.py, render.py, bundle/compose.yaml (service kh-convert), bundle/khctl (function cmd_upgrade), tests/unit/test_khctl_upgrade.py.
      1. config.py: `ConverterConfig.enabled: bool = False`; a model validator: enabled and image both set is `converter.enabled and converter.image are mutually exclusive`. Add the helper `memory_bytes(text: str) -> int` (units `b`, `k`, `m`, `g`, `kB`, `MB`, `GB`, `TB`, case-insensitive, powers of 1024, no unit means bytes) and a `ResourcesConfig` validator: `memory_bytes(converter_memory) < 3 * 1024**3` is `resources.converter_memory must be at least 3g`.
      2. render.py: `converter = deployment.converter.image or (versions.CONVERT_IMAGE if deployment.converter.enabled else None)`; when enabled and `versions.CONVERT_IMAGE is None` raise `DeploymentError("deployment.yaml: converter.enabled needs a published converter image; this release pins none: build one and set converter.image")`. `KHC_MEMORY_BYTES` becomes `str(memory_bytes(converter_memory) - 1024**3)`.
      3. compose.yaml: add to `kh-convert` the healthcheck of section 3.7: `test: ["CMD", "python", "-c", "import urllib.request,sys; t=open('/run/secrets/kh_convert_token').read().strip(); r=urllib.request.Request('http://127.0.0.1:8090/v1/info', headers={'Authorization': 'Bearer '+t}); sys.exit(0 if urllib.request.urlopen(r, timeout=15).status==200 else 1)"]`, `interval: 30s`, `timeout: 20s`, `retries: 3`, `start_period: 60s`. Leave `cpus: 6` for p8.
      4. khctl: in `cmd_upgrade`, after the new release is unpacked and before the backup, compare `converter_version` of `$H/current/VERSIONS.json` and `$NEW_REL/releases/$target/VERSIONS.json` with `version_key` (the older file may lack the key: treat empty as different only when the new value is non-empty and not `null`) and print `khctl: the converter changes from <old> to <new>; run "kh reprocess" as docs/guides/runbook.md says` to stdout.
      5. deployment.example.yaml: under `converter:` add the line `enabled: false                # true uses the converter image this release pins; image is a custom override and excludes it`.
      6. Test hook: tests/support/fake_docker.sh writes the exported `VERSIONS.json` from a fixed template, so add `FAKE_CONVERTER_VERSION` (adds `"converter_version"` to it) and document it in the header comment. Tests: config (mutual exclusion, memory below 3g refused, `memory_bytes` cases including `7g` equals 7516192768), render (enabled with a monkeypatched `versions.CONVERT_IMAGE` sets `KH_CONVERTER_IMAGE`, profile `convert`, and `KHC_MEMORY_BYTES='6442450944'` for the default; enabled with `None` raises the exact message; custom image still works), bundle (kh-convert has a healthcheck that references `/v1/info` and `kh_convert_token`), khctl upgrade (the hint line appears when the versions differ and not when equal).
      Stop: if `test_khctl_upgrade.py` cannot express the VERSIONS.json difference with the fake docker, stop with status=blocked.
    acceptance:
      - "spec scenarios made true here and checked by this phase's tests: Enabling needs only configuration; Release without a published converter; Image and enabled switch exclude each other; Converter memory too small"
      - ".venv/bin/python -m pytest tests/unit/test_distribution_config.py tests/unit/test_distribution_render.py tests/unit/test_distribution_bundle.py tests/unit/test_khctl_upgrade.py -q passes"
      - "grep -n 'mutually exclusive' src/knowledge_hub/distribution/config.py matches"
      - "sh -n src/knowledge_hub/distribution/bundle/khctl exits 0"
      - ".venv/bin/python -m pytest -q -m unit passes"
  - id: p8-resource-limits
    title: "Memory and CPU limits in deployment.yaml"
    depends_on: [p7-converter-enable-health]
    complexity: S
    touches:
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - src/knowledge_hub/distribution/bundle/compose.yaml
      - src/knowledge_hub/distribution/bundle/deployment.example.yaml
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
      - tests/unit/test_distribution_bundle.py
    brief: |
      Read first: docs/plans/118/plan.md section 3.8, config.py (`ResourcesConfig`, `memory_bytes`), render.py (the `compose` dict), bundle/compose.yaml.
      1. config.py: add to `ResourcesConfig`: `hub_memory: str = Field("3g", pattern=...)`, `postgres_memory: str = Field("2g", pattern=...)`, `garage_memory: str = Field("512m", pattern=...)` (the same pattern as `ollama_memory`), `converter_cpus: float = Field(4.0, ge=0.5, le=64)`; render refuses a value above `os.cpu_count()` only when the converter is enabled (or `converter.image` set), with `resources.converter_cpus exceeds the CPUs of this host` (tests monkeypatch `os.cpu_count`). A validator: `memory_bytes(postgres_shared_buffers) >= memory_bytes(postgres_memory)` is `resources.postgres_shared_buffers must be below resources.postgres_memory`.
      2. render.py: add `KH_HUB_MEMORY`, `KH_POSTGRES_MEMORY`, `KH_GARAGE_MEMORY` (through `_safe`) and `KH_CONVERTER_CPUS` (`str(converter_cpus)`) to the `compose` dict.
      3. compose.yaml: `mem_limit: ${KH_HUB_MEMORY}` on `knowledge-hub`, `mem_limit: ${KH_POSTGRES_MEMORY}` on `postgres`, `mem_limit: ${KH_GARAGE_MEMORY}` on `garage`, and replace `cpus: 6` by `cpus: ${KH_CONVERTER_CPUS}` on `kh-convert`.
      4. deployment.example.yaml: list the four new keys under `resources:` with their defaults and a one-line comment each.
      5. Tests: defaults render to `3g`, `2g`, `512m`, `4.0`; custom values reach compose.env; `converter_cpus: 0.1` and a shared-buffers value above `postgres_memory` are refused with the exact message; the bundle test asserts the four templated values (no literal limits) and that `cpus: 6` is gone.
      Stop: none beyond the plan-wide ones.
    acceptance:
      - "spec scenarios made true here and checked by this phase's tests: Limits reach the services"
      - ".venv/bin/python -m pytest tests/unit/test_distribution_config.py tests/unit/test_distribution_render.py tests/unit/test_distribution_bundle.py -q passes"
      - "grep -n 'KH_CONVERTER_CPUS' src/knowledge_hub/distribution/bundle/compose.yaml matches"
      - "grep -n 'cpus: 6' src/knowledge_hub/distribution/bundle/compose.yaml matches nothing"
  - id: p9-khctl-home
    title: "khctl install directory, one install per host, safe rollback"
    depends_on: [p4-embedding-compose-khctl, p5-external-embedding-check, p7-converter-enable-health]
    complexity: M
    touches:
      - src/knowledge_hub/distribution/bundle/khctl
      - src/knowledge_hub/distribution/cli.py
      - tests/unit/test_khctl.py
      - tests/unit/test_khctl_upgrade.py
      - tests/unit/test_distribution_cli.py
      - tests/support/fake_docker.sh
    brief: |
      Read first: docs/plans/118/plan.md section 3.9 (all bullets), src/knowledge_hub/distribution/bundle/khctl (lines 1-20, cmd_upgrade, cmd_rollback, cmd_setup), src/knowledge_hub/distribution/cli.py (`WRAPPER`), tests/unit/test_khctl.py (class Env), tests/unit/test_khctl_upgrade.py.
      1. khctl: move the `SELF_DIR=...` line above the `H=` line; add the function `default_home` of section 3.9 (POSIX sh, no bashisms) and set `H="${KHCTL_HOME:-$(default_home)}"`. Update the header comment: `KHCTL_HOME  install directory, default: the directory that holds khctl and releases/, else /opt/knowledge-hub`.
      2. Tests: the Env helper's home is `<tmp>/home` with `releases/1.2.3/khctl`; add tests that run khctl WITHOUT `KHCTL_HOME` and with `KHCTL_TEST=1` hooks (so the root check passes) and check the lock path or the generated-files path is under the temporary home (use `config check` on a configured home and read the fake-docker log or the error text naming `<home>/deployment.yaml`); a test with `KHCTL_HOME` set elsewhere wins; a test where `SELF_DIR` does not match `*/releases/*` falls back to `/opt/knowledge-hub` (assert the error text names `/opt/knowledge-hub/deployment.yaml`, run in a copy of khctl placed in a plain directory).
      3. The other bullets of section 3.9: `export KHCTL_HOME="$H"` before both `exec` calls and the WRAPPER change in cli.py (add the WRAPPER behaviour test (KHCTL_HOME exported through a symlinked wrapper) in the new tests/unit/test_distribution_cli.py; `test_export_tar_members` compares against the constant and needs no edit); the one-install-per-host refusal in `cmd_setup` (`docker ps -a --filter label=com.docker.compose.project=knowledge-hub --format '{{.Label "com.docker.compose.project.working_dir"}}'`; add hooks to tests/support/fake_docker.sh and document them in its header: `FAKE_PS_WORKDIRS` (lines printed for `docker ps`) and `FAKE_RENDER_FAIL_IMAGE` (a render run with that image exits 2); the rollback check uses a variant of `render_to` that returns non-zero instead of calling `die`); the rollback render check and `deployment.yaml` swap; the external-mode upgrade preflight. Tests: upgrade then rollback in a temporary home that is not `/opt/knowledge-hub` finds that home both times; a second install directory is refused; rollback where the previous release rejects the current file swaps the reference file in and keeps `deployment.yaml.before-rollback`.
      Stop: if the pre-upgrade archive holds no `reference/deployment.yaml`, stop with status=blocked; if the existing tests pass `KHCTL_HOME` everywhere and none can run without it, add the new tests with their own subprocess call and do not change `Env.run`.
    acceptance:
      - "spec scenarios made true here and checked by this phase's tests: Install under another directory"
      - ".venv/bin/python -m pytest tests/unit/test_khctl.py -q passes"
      - "sh -n src/knowledge_hub/distribution/bundle/khctl exits 0"
      - "grep -n 'default_home' src/knowledge_hub/distribution/bundle/khctl matches"
  - id: p10-oauth-redirect-uris
    title: "hub.oauth_redirect_uris in deployment.yaml"
    depends_on: [p8-resource-limits]
    complexity: S
    touches:
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
    brief: |
      Read first: docs/plans/118/plan.md section 3.10 item 1, config.py (`HubConfig`), render.py (`sign_in`), src/knowledge_hub/oauth/allowlist.py, tests/unit/test_oauth_allowlist.py.
      1. config.py: `HubConfig.oauth_redirect_uris: list[str] = []`; in `_rules`, the two errors of section 3.10 item 1 (the https/host/userinfo/query/fragment check with `urlsplit`; the message names the index).
      2. render.py: when the list is non-empty put `KH_OAUTH_REDIRECT_ALLOWLIST` into `sign_in` as `",".join(dict.fromkeys([*Settings.model_fields["oauth_redirect_allowlist"].default.split(","), *entries]))`, each entry through `_safe` (config also refuses entries containing a comma or whitespace). Import `Settings` from `knowledge_hub.settings`.
      3. Tests: valid entry renders with the three default entries kept first; http, query, fragment, userinfo and a missing host are refused with the exact message and index; list without `hub.oidc` refused; empty list renders no `KH_OAUTH_REDIRECT_ALLOWLIST`.
      Stop: if `Settings.model_fields[...]default` is not a plain string, stop with status=blocked.
    acceptance:
      - "spec scenarios made true here and checked by this phase's tests: Extra redirect URI allowed; Defaults stay; Unsafe redirect URI refused"
      - ".venv/bin/python -m pytest tests/unit/test_distribution_config.py tests/unit/test_distribution_render.py -q passes"
      - "grep -n 'KH_OAUTH_REDIRECT_ALLOWLIST' src/knowledge_hub/distribution/render.py matches"
  - id: p11-oauth-readonly-scopes
    title: "hub.oauth_scopes limits the scopes every OAuth client can get (optional, recommended)"
    depends_on: [p10-oauth-redirect-uris, p5-external-embedding-check]
    complexity: M
    touches:
      - src/knowledge_hub/settings.py
      - src/knowledge_hub/oauth/routes.py
      - src/knowledge_hub/oauth/provider.py
      - src/knowledge_hub/auth/bearer.py
      - src/knowledge_hub/deps.py
      - src/knowledge_hub/distribution/config.py
      - src/knowledge_hub/distribution/render.py
      - tests/unit/test_oauth_routes.py
      - tests/unit/test_oauth_provider.py
      - tests/unit/test_bearer_middleware.py
      - tests/unit/test_distribution_config.py
      - tests/unit/test_distribution_render.py
    brief: |
      Read first: docs/plans/118/plan.md section 3.10 item 2, src/knowledge_hub/oauth/routes.py (`SCOPES`, `build_oauth_routes`), oauth/provider.py (`DEFAULT_SCOPES`), auth/bearer.py (`_resolve_oauth`), settings.py (`oauth_*`), tests/unit/test_oauth_routes.py.
      1. settings.py: `oauth_scopes: str = "kh:read,kh:write"` and a property `oauth_scopes_tuple` (comma split, stripped, empty items dropped); in the existing validator block refuse values outside `kh:read`/`kh:write` or without `kh:read` with `KH_OAUTH_SCOPES must be a subset of kh:read,kh:write that includes kh:read`.
      2. oauth/routes.py: `build_oauth_routes` takes the scopes from `settings.oauth_scopes_tuple` for `valid_scopes`, `default_scopes` and `scopes_supported` (remove the use of the module constant; keep the name `SCOPES` only if another module imports it, grep first).
      3. oauth/provider.py: the provider gets the configured scopes (constructor argument or from `self._settings`) and `authorize` uses them where it used `DEFAULT_SCOPES`.
      4. auth/bearer.py: `_resolve_oauth` builds `scopes = set(access.scopes or []) & set(configured)` before choosing `READ_TOOLS` and `WRITE_TOOLS`; the configured set reaches the bearer through the constructor the way the other settings do (follow how `_resource_url` arrives, through `src/knowledge_hub/deps.py:159` where `BearerResolver` is built); the new constructor parameter defaults to `("kh:read", "kh:write")` so other construction sites and tests stay valid.
      5. config.py: `HubConfig.oauth_scopes: list[Literal["kh:read", "kh:write"]] = ["kh:read", "kh:write"]` and the rule `hub.oauth_scopes must include kh:read`; render.py: `KH_OAUTH_SCOPES` only when the list differs from the default and `hub.oidc` is set.
      6. Tests: with `kh:read` only, authorization-server metadata and protected-resource metadata list only `kh:read`, registration with `scope` `kh:write` is refused, a token that carries both scopes yields only READ_TOOLS; default settings keep today's behaviour (the existing tests stay green); config and render cases including the exact error text.
      Stop: if the MCP SDK validates scopes in a place outside these files that rejects a read-only configuration, stop with status=blocked and name it.
    acceptance:
      - "spec scenarios made true here and checked by this phase's tests: Read-only deployment"
      - ".venv/bin/python -m pytest tests/unit/test_oauth_routes.py tests/unit/test_oauth_provider.py tests/unit/test_bearer_middleware.py tests/unit/test_distribution_config.py tests/unit/test_distribution_render.py -q passes"
      - ".venv/bin/python -m pytest -q -m unit passes"
      - "grep -n 'KH_OAUTH_SCOPES' src/knowledge_hub/settings.py src/knowledge_hub/distribution/render.py matches in both files"
  - id: p12-two-user-oauth-test
    title: "Two users, different groups, through OAuth as Open WebUI uses it"
    depends_on: []
    complexity: S
    touches:
      - tests/integration/test_two_users_oauth_search.py
    brief: |
      Read first: docs/plans/118/plan.md section 3.10 item 4, tests/integration/test_oauth_login_to_group_flow.py, tests/support/oauth_app.py (fixture `oauth_stack`, loaded through `pytest_plugins`), tests/integration/test_oauth_flow_db.py.
      1. New test file using the `oauth_stack` fixture; extend the fixture usage (not the fixture) so the settings allow the redirect `https://chat.example.com/oauth/clients/hub/callback` (set the allowlist through the fixture's settings override the way the existing tests set theirs; if the fixture offers no override, build the settings in the test and report a deviation).
      2. Tests: (a) `GET /.well-known/oauth-authorization-server` lists `token_endpoint_auth_methods_supported == ["none"]`; (b) registration with `token_endpoint_auth_method: none`, `grant_types: [authorization_code, refresh_token]` and that redirect succeeds, and with `client_secret_post` is refused; (c) two people in different groups each complete the flow (as the existing test does) and `search` for a shared word returns only their own group's items; every hit has a non-empty `authority`; (d) `get_doc` of the other group's item is refused; (e) the tools listed for an OAuth token include `search` and `get_doc` and exclude `ingest_record`, `sync_document` and `upsert_rows`.
      Stop: if the existing flow helper cannot log in a second user, stop with status=blocked.
    acceptance:
      - ".venv/bin/python -m pytest tests/integration/test_two_users_oauth_search.py -q passes"
      - ".venv/bin/python -m ruff check tests passes"
  - id: p13-docs-embedding-and-host
    title: "Guides for external embedding and the shared host, and the reference updates"
    depends_on: [p4-embedding-compose-khctl, p5-external-embedding-check, p6-stale-model-safety, p7-converter-enable-health, p8-resource-limits, p9-khctl-home, p10-oauth-redirect-uris, p11-oauth-readonly-scopes]
    complexity: M
    touches:
      - docs/guides/embedding.md
      - docs/guides/shared-host.md
      - docs/guides/deployment.md
      - docs/reference/distribution.md
      - docs/guides/runbook.md
      - tests/unit/test_shared_host_doc.py
    brief: |
      Read first: docs/plans/118/plan.md sections 3.2 to 3.9 and 3.13, docs/guides/deployment.md, docs/guides/runbook.md (sections Backup and restore, Upgrade, Document processing), docs/reference/distribution.md. Do not edit docs/README.md or CLAUDE.md (the retirement phase does); report `docs-changed: added docs/guides/embedding.md` and `docs-changed: added docs/guides/shared-host.md`.
      1. docs/guides/embedding.md (new, at most 300 lines, starts with `# Embedding` and a summary of three lines): the two modes and when to choose each; external prerequisites on the Mac mini (Ollama listening on the LAN address, `ollama pull bge-m3`, model name rule `embedding.model: bge-m3` matches `bge-m3:latest`); what `khctl setup` checks and its three failure messages verbatim; the `embedding-external` and `embedding-models` status lines; what Knowledge Hub does to a shared Ollama (only `/api/tags`, `/api/embed`, and `/api/pull` only with `embedding.pull_missing: true`; never start, stop, restart, delete or upgrade); behaviour during an outage (search mode keyword, jobs wait queued, recovery within about a minute, no manual retry; a wrong dimension is a permanent failure); the safe model change procedure (set `embedding.model`, `khctl restart`, read `embedding-models`, run `kh requeue-embeddings --stale-model`, wait until the check is ok; dimension fixed at 1024; models never mix because search compares only chunks of the configured model, and what the user sees meanwhile); a table of backup, restore, reset, upgrade and rollback in both modes; the plain-HTTP-on-the-LAN note.
      2. docs/guides/shared-host.md (new, at most 300 lines): the Dell and Mac mini topology; install under `/srv/tkcs/knowledge-hub` with the three bootstrap commands using that path; the operator-managed versus generated files table; ports and the non-conflicting example; independent compose project, volume and network names; egress allow-list; the backup cron with the `/srv` path; n8n and OIDC connectivity; and one complete `deployment.yaml` for the Dell in a fenced block whose info string is exactly ```yaml deployment-dell (external embedding at `http://192.168.121.100:11434` with `model: bge-m3`, `converter.enabled: true`, `hub.port: 8480`, `panel.port: 8481`, a placeholder `hub.public_url: https://kh.example.com`, an `oidc` block with example values, `web_app: true`, `metrics: true`, the `resources` block with the defaults) and the Verify list used by manual step ma2; a Docker address-pool check (`ip route get 192.168.121.100` on the host, and `docker run --rm --network knowledge-hub_egress alpine ip route`; 192.168.121.0/24 is also the vagrant-libvirt default) and statements that text of the listed groups crosses the LAN and that one install runs per host. `converter.enabled: true` is allowed in the example only because the test below monkeypatches the pin.
      3. tests/unit/test_shared_host_doc.py: extract the block with info string `yaml deployment-dell` from docs/guides/shared-host.md and load it with `load_deployment` and `render` (monkeypatch `versions.CONVERT_IMAGE` to a sample `ghcr.io/x/y:1@sha256:` plus 64 zeros; render against a `kh.example.yaml` parsed with `parse_config`), asserting no error and that `COMPOSE_PROFILES` has no `managed-ollama`.
      4. docs/guides/deployment.md: replace the paragraph and table rows that say the release does not publish the converter and that you build it (section "The converter"): enabling is `converter.enabled: true`, khctl pulls and health-checks it, `converter.image` remains for a custom build; the architecture and ports text says Ollama is managed or external; add links to the two new guides; keep the file under 400 lines.
      5. docs/reference/distribution.md: add rows for `embedding.*`, `converter.enabled`, the new `resources.*` keys, `hub.oauth_redirect_uris`, `hub.oauth_scopes`; the `kh distribution embed-check` command; `khctl` home resolution; update the `status` checks list (`embedding-external`, `embedding-models`).
      6. docs/guides/runbook.md: in Upgrade add the converter-change hint and the rollback note (the converter returns with the release); in Document processing point to `converter.enabled`; add a pointer to embedding.md for model changes.
      Every behaviour stated must be one that earlier phases implemented; where this plan marks something unverified (Open WebUI), do not state it here.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_shared_host_doc.py -q passes"
      - "wc -l docs/guides/embedding.md docs/guides/shared-host.md reports each at most 300 and docs/guides/deployment.md below 400"
      - "grep -n 'embedding.pull_missing' docs/guides/embedding.md matches"
      - "grep -c 'you build it' docs/guides/deployment.md prints 0"
  - id: p14-docs-capacity-and-open-webui
    title: "Capacity guide with benchmark scripts, and the Open WebUI guide"
    depends_on: [p11-oauth-readonly-scopes, p13-docs-embedding-and-host]
    complexity: M
    touches:
      - docs/guides/capacity.md
      - docs/guides/open-webui.md
      - docs/reference/configuration.md
      - docs/guides/document-processing.md
      - scripts/bench_sample.sh
      - scripts/bench_search.py
      - tests/unit/test_bench_scripts.py
    brief: |
      Read first: docs/plans/118/plan.md sections 3.8, 3.10 and 6, docs/guides/document-processing.md (Benchmark and thresholds), docs/reference/configuration.md (OAuth and embedding rows), scripts/ci_distribution_check.py (the MCP client pattern). Report `docs-changed: added docs/guides/capacity.md` and `docs-changed: added docs/guides/open-webui.md`.
      1. scripts/bench_sample.sh: POSIX sh; arguments `<output.csv> [interval seconds, default 5] [ollama url]`; every interval append `timestamp,container,cpu_percent,mem_usage` for the containers of the compose project `knowledge-hub` (`docker stats --no-stream --format` filtered with `docker ps --filter label=com.docker.compose.project=knowledge-hub -q`) and, when an Ollama url is given, one `timestamp,ollama,models,<n>` line from `GET <url>/api/ps` (`curl -s`); stops on SIGINT.
      2. scripts/bench_search.py: argparse `--url`, `--key-file`, `--queries-file`, `--concurrency` (default 4), `--duration` seconds (default 60); opens one MCP streamable-HTTP session per worker the way scripts/ci_distribution_check.py does, calls `search` in a loop with the queries round robin, and prints one JSON object: `requests`, `errors`, `p50_ms`, `p95_ms`, `p99_ms`, `modes` (count per `mode` of the answers). Pure functions `percentile(values, q)` and `summarise(samples)` are importable.
      3. tests/unit/test_bench_scripts.py: `percentile` and `summarise` cases; `sh -n scripts/bench_sample.sh`.
      4. docs/guides/capacity.md (new, at most 300 lines): the budget table of section 3.8 and the initial `resources` block; the seven benchmark steps B1 to B7 (idle; one representative document ingested by n8n; a scanned PDF with OCR through `kh bench-processing`; initial bulk ingestion of a folder; hybrid search latency with `bench_search.py`; search while processing; LLM and embedding together on the shared Ollama: run an LLM prompt loop against the Mac mini's `/api/generate` while `bench_search.py` runs and record the `modes` count and `kh_search_keyword_fallback_total`); for each step the command, what to record and what a bad result looks like in words, with no invented thresholds (go-live thresholds of document processing are linked, not restated); how to adjust limits; the monitoring section: scraping `/metrics` with `KH_METRICS_TOKEN_FILE`'s token, and the metrics to chart (`kh_index_jobs`, `kh_search_keyword_fallback_total`, `kh_conversion_seconds_*`, `kh_renditions_total`); a record table to fill in (empty cells).
      5. docs/guides/open-webui.md (new, at most 250 lines): why no middleware; prerequisites (`hub.public_url`, `hub.oidc`, `hub.oauth_redirect_uris`, optional `hub.oauth_scopes: [kh:read]`); the Open WebUI steps with a note that labels follow the version tested (v0.14.0 in the 2026-12-14 research) and may differ; the connection URL `<hub.public_url>/mcp`; OAuth 2.1 with dynamic registration, copying the callback URL Open WebUI shows; the modes not to use and why; what the user sees (authority and document references in tool results); the two-user verification procedure with expected results and the pass/fail lines of ma3; Open WebUI must reach the hub through `hub.public_url` (issuer, resource and allowed hosts are the public URL; the internal service name does not work) and its `WEBUI_URL` must be https; what is unverified (scope field, callback type literal, behaviour without `WEBUI_URL`).
      6. docs/reference/configuration.md: add `KH_OLLAMA_PULL` and `KH_OAUTH_SCOPES` rows; document-processing.md: the converter is a published image, with the rollback rule.
      Stop: if `kh bench-processing` options differ from the README table, quote the real ones from `kh bench-processing --help`.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_bench_scripts.py -q passes"
      - "sh -n scripts/bench_sample.sh exits 0"
      - "wc -l docs/guides/capacity.md reports at most 300 and docs/guides/open-webui.md at most 250"
      - "grep -n 'KH_OAUTH_SCOPES' docs/reference/configuration.md matches"
  - id: p15-ci-external-embedding
    title: "CI job for external embedding mode with a fake Ollama"
    depends_on: [p2-embedding-outage-resilience, p3-converter-publish, p4-embedding-compose-khctl, p5-external-embedding-check]
    complexity: M
    touches:
      - scripts/ci_distribution_external.sh
      - tests/support/fake_ollama.py
      - tests/fixtures/distribution/deployment.ci-external.yaml
      - .github/workflows/ci.yml
      - tests/unit/test_fake_ollama.py
    brief: |
      Read first: docs/plans/118/plan.md section 3.11, scripts/ci_distribution.sh, scripts/ci_distribution_check.py, tests/fixtures/distribution/deployment.ci.yaml, .github/workflows/ci.yml (job distribution).
      1. tests/support/fake_ollama.py: stdlib `http.server` on `0.0.0.0` and a port argument; `GET /api/tags` answers `{"models":[{"name":"bge-m3:latest"}]}`; `POST /api/embed` answers `{"embeddings": [...]}` with one deterministic 1024-float vector per input (derived from a SHA-256 of the text) unless the file named by `--down-file` exists, then 503; `POST /api/pull` answers 200 `{"status":"success"}`; logs each request path to stdout.
      2. tests/unit/test_fake_ollama.py: start the server on port 0 in a thread (give the module a `serve(port, down_file)` function) and check tags, embed length 1024, determinism, and 503 when the down file exists.
      3. tests/fixtures/distribution/deployment.ci-external.yaml: as deployment.ci.yaml plus `embedding: {mode: external, url: http://FAKE_OLLAMA, model: bge-m3}` (the script replaces `FAKE_OLLAMA` with `<runner ip>:<port>`; keep the placeholder literally `http://FAKE_OLLAMA:11434` and replace the whole token `FAKE_OLLAMA:11434`).
      4. scripts/ci_distribution_external.sh: bash, `set -euo pipefail`, structure of ci_distribution.sh; start the fake on port 11555 in the background, runner address `$(hostname -I | awk '{print $1}')`; steps and assertions exactly as section 3.11 (no container, image or volume matching `ollama` after setup: `docker ps -a`, `docker images`, `docker volume ls`; setup twice with the unchanged `state` function; `khctl status --json` contains `embedding-external` with `ok`; ingest then search through ci_distribution_check.py; `touch` the down file: `khctl status` exits 1 and prints `fail embedding-external`; a search through the MCP check script reports mode keyword (extend scripts/ci_distribution_check.py only if it cannot print the mode: it is not in `touches`, so instead read the mode with a small inline python call using the same client code and report a deviation if needed); ingest during the outage and assert the job count `queued` through `docker compose exec -T postgres psql` as the superuser; remove the down file and wait up to 120 s for no queued jobs; search mode hybrid; backup, reset, setup, restore, search; always stop the fake in a trap).
      5. ci.yml: new job `distribution-external` with the structure of `distribution` (timeout 60) running `bash scripts/ci_distribution_external.sh`.
      The pull request names .github/workflows/ci.yml under Security.
      Stop: if `hostname -I` is unusable on the runner image (cannot be tested here), use the default-route address from `ip -4 route get 1.1.1.1` and record a deviation; if the compose `egress` network cannot reach the runner address, stop with status=blocked.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_fake_ollama.py -q passes"
      - "bash -n scripts/ci_distribution_external.sh exits 0"
      - "grep -n 'distribution-external' .github/workflows/ci.yml matches"
      - "the CI job distribution-external passes on the pull request (not runnable in this session)"
  - id: p16-release-gate
    title: "Release pin check script and the protected release.yml change"
    depends_on: [p3-converter-publish]
    complexity: S
    touches:
      - scripts/check_release_pins.py
      - tests/unit/test_check_release_pins.py
    brief: |
      Read first: docs/plans/118/plan.md section 3.12, scripts/convert_inputs_hash.py, src/knowledge_hub/distribution/converter.lock.json, docs/plans (policies: protected changes are reported, never edited).
      1. scripts/check_release_pins.py: stdlib; function `problems(root: Path) -> list[str]` returning one line per problem and `main()` printing them and exiting 1, else printing `release pins: ok`; problems: digest null (`converter digest is null: publish the converter and pin it`), digest not `sha256:` plus 64 hex, lock version differs from `src/kh_convert/__init__.py` `__version__`, inputs hash differs (reuse the hashing function by loading scripts/convert_inputs_hash.py with importlib), `docling` differs from the `docling-slim==` pin in convert/requirements.txt.
      2. tests/unit/test_check_release_pins.py: build a temporary tree with the files the script reads and assert each problem line and the ok case; the real repository with its null digest reports the first problem.
      3. Do not edit .github/workflows/release.yml. In your final report put one line `protected-change: .github/workflows/release.yml - release prerequisites: web, converter and distribution checks and the converter pin` followed by the unified diff (git diff --no-index style, paths relative to the repository root, one file) that applies the two edits of section 3.12 to the current file, with the step text exactly as written there.
      Stop: if release.yml has changed so that the loop line of section 3.12 is not found, stop with status=blocked.
    acceptance:
      - ".venv/bin/python -m pytest tests/unit/test_check_release_pins.py -q passes"
      - ".venv/bin/python scripts/check_release_pins.py exits 1 and prints the line 'converter digest is null'"
      - "the report holds one protected-change line and one diff for .github/workflows/release.yml"
  - id: p17-retire
    title: "Archive the spec change, changelog, docs index and entry text"
    depends_on: [p1-embedding-config, p2-embedding-outage-resilience, p3-converter-publish, p4-embedding-compose-khctl, p5-external-embedding-check, p6-stale-model-safety, p7-converter-enable-health, p8-resource-limits, p9-khctl-home, p10-oauth-redirect-uris, p11-oauth-readonly-scopes, p12-two-user-oauth-test, p13-docs-embedding-and-host, p14-docs-capacity-and-open-webui, p15-ci-external-embedding, p16-release-gate]
    complexity: S
    touches:
      - openspec/**
      - CHANGELOG.md
      - docs/README.md
      - README.md
    brief: |
      Read first: docs/plans/118/plan.md sections 3.14 and 3.13, docs/plans/118/deviations.md, openspec/changes/deployment-readiness/, docs/README.md, CHANGELOG.md (the [Unreleased] section), README.md.
      1. Reconcile openspec/changes/deployment-readiness/ with the deviations file so the deltas describe what was built (edit the delta files only where a deviation changed observable behaviour).
      2. `git diff --quiet $(git merge-base HEAD origin/main) origin/main -- openspec/specs` must exit 0, otherwise stop with status=blocked (main changed the specs).
      3. `tld ops spec archive --profile .tld/toolkit.yaml deployment-readiness`.
      4. `tld ops spec validate --profile .tld/toolkit.yaml` must exit 0 and `grep -rn "TBD" openspec/specs` must print nothing.
      5. CHANGELOG.md under `## [Unreleased]`: `### Added` entries for the embedding modes (`embedding.mode`, `embedding.url`, `embedding.model`, `embedding.pull_missing`, `embedding-external`, `embedding-models`, `kh distribution embed-check`, `kh requeue-embeddings --stale-model`), the published converter image (`converter.enabled`, `convert-release` workflow, `converter.lock.json`, health check), `resources.hub_memory`, `postgres_memory`, `garage_memory`, `converter_cpus`, `hub.oauth_redirect_uris`, `hub.oauth_scopes`, the two benchmark scripts, the four guides and the `distribution-external` CI job; `### Changed` entries: search falls back on any connection failure, index jobs wait out an embedding outage without using attempts, khctl takes its install directory from its own location, default limits (hub 3g, postgres 2g, garage 512m) and converter CPUs 4 instead of 6, `KHC_MEMORY_BYTES` follows `resources.converter_memory`. No version heading.
      6. docs/README.md: add rows in the Guides section, in the existing row format, for `guides/embedding.md`, `guides/shared-host.md`, `guides/capacity.md` and `guides/open-webui.md` (each with what it answers and a `read when` condition). Update the row of `guides/deployment.md` only if its description became untrue.
      7. README.md (root): the sentence that the release image carries "a compose bundle with PostgreSQL 16 and pgvector, Garage (the S3 store) and Ollama" becomes `... Garage (the S3 store) and Ollama (or the address of your own Ollama)`; nothing else.
      8. `tld ops docs-index check --profile .tld/toolkit.yaml` until it exits 0; commit the moved change, the specs and the docs.
      Do not edit CLAUDE.md. Do not change a version number or add a version heading.
    acceptance:
      - "tld ops spec validate --profile .tld/toolkit.yaml exits 0"
      - "openspec/changes/deployment-readiness does not exist and openspec/changes/archive holds it"
      - "tld ops docs-index check --profile .tld/toolkit.yaml exits 0"
      - "grep -c 'guides/embedding.md' docs/README.md prints 1"
      - "grep -n '^## \\[0.11.0\\]' CHANGELOG.md matches nothing"
```
