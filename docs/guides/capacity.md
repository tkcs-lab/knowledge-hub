# Capacity and benchmark

How much memory and CPU Knowledge Hub may take on a shared host, and how to measure what it really takes. The limits below are starting values, not measurements: the seven steps replace them with numbers from your host. Nothing here states a measured figure.
For the operator of the Dell install ([shared host](shared-host.md)) with embeddings on another machine ([embedding](embedding.md)).

## Starting budget

Every limit is a ceiling for one container, not a reservation. Set them under `resources:` in `deployment.yaml` ([reference](../reference/distribution.md)); `khctl restart` applies a change.

| Key | Default | Container | Note |
|---|---|---|---|
| `resources.hub_memory` | `3g` | hub, jobs | `mem_limit` |
| `resources.postgres_memory` | `2g` | PostgreSQL | must stay above `postgres_shared_buffers` |
| `resources.garage_memory` | `512m` | object store | |
| `resources.converter_memory` | `7g` | converter | at least `3g`; conversions are killed 1 GiB below it; busy only while converting |
| `resources.converter_cpus` | `4.0` | converter | 0.5 to 64; refused above the CPUs of the host |
| `resources.ollama_memory` | `3g` | managed Ollama | ignored with `embedding.mode: external` |
| `resources.postgres_shared_buffers` | `256MB` | PostgreSQL | |

Worst case at the limits in external mode: hub 3 GB, PostgreSQL 2 GB, Garage 0.5 GB and converter 7 GB, together 12.5 GB of the 32 GB, which leaves the rest to OpenCode, code-server, Bifrost, Grafana and Open WebUI. The initial block:

```yaml
resources:
  hub_memory: 3g
  postgres_memory: 2g
  garage_memory: 512m
  converter_memory: 7g
  converter_cpus: 4.0
  postgres_shared_buffers: 256MB
```

**The second converter.** With `converter.enhancement.enabled` a second instance of the converter image, `kh-convert-enhance`, runs with the **same** limits as the first (`resources.converter_memory` and `resources.converter_cpus` apply to each), plus the gate `kh-docvlm-gate` at 256 MB. Budget both: at `7g` each the two converters can reach 14 GB together, so the worst case above grows by up to 7.3 GB. The enhancement instance is busy only while it reads pages through the model, one request at a time; the memory and load of the model server are on another machine and are not measured here.

Not configurable on purpose: the converter handles one document at a time, there are two index lanes of one job each, and an embedding call carries 32 texts. Each protects the shared Ollama and the host. Only a measurement of steps B5 to B7 that shows the Ollama or the host starved while these hold would justify a setting.

## Tools

- `scripts/bench_sample.sh <output.csv> [interval seconds, default 5] [ollama url]` appends one `timestamp,container,cpu_percent,mem_usage` line for each container of the compose project `knowledge-hub`, and, when an Ollama url is given, `timestamp,ollama,models,<n>` from `GET <url>/api/ps`. Stop it with Ctrl-C. Run it on the Dell for the whole benchmark, one file per step.
- `scripts/bench_search.py --url <hub.public_url>/mcp --key-file KEYFILE --queries-file QUERIES [--concurrency 4] [--duration 60]` opens one MCP session per worker, calls `search` with the queries round robin and prints one JSON object: `requests`, `errors`, `p50_ms`, `p95_ms`, `p99_ms` and `modes` (the count of answers per `mode`, `hybrid` or `keyword`). It needs the Python packages of the hub (`mcp`, `httpx2`); run it inside the hub image or an environment with the project installed. The queries file holds one query per line, about 30, half of them Hungarian, taken from questions people ask. Use a hub key of a group that holds the benchmark corpus: `kh key create --group <group> --name bench --tools search --expires-days 1`, secret into a 0400 file.

Keep every result in the table at the end. Do not commit queries, corpus or results that contain company content.

## The seven steps

Do them in order. Between steps wait until `kh_index_jobs{state="queued"}` and `{state="running"}` are 0 (see "Monitoring").

### B1. Idle

Start `bench_sample.sh idle.csv 5 http://192.168.121.100:11434` with the stack running and nothing else going on, and let it run for 15 minutes.
Record: memory and CPU per container, and the model count of the Ollama.
A bad result: a container that grows over the 15 minutes with no work, or an idle CPU that is not near zero. A memory figure close to its limit with no work means the limit is too low for this host.

### B2. One representative document through n8n

Ingest one typical document (a few pages, text layer) by the n8n workflow, approve it and watch it until it is searchable.
Record: peak memory of the hub, converter, PostgreSQL and Garage, time from upload to `search` finding it, and the jobs queue while it ran.
A bad result: a converter near `resources.converter_memory`, or a document that stays searchable only by keyword for long after approval (the embedding service did not answer).

### B3. A scanned PDF with OCR

Run the converter alone on a scanned PDF, with `KH_CONVERTER_URL` set as the hub has it:

```bash
kh bench-processing DIR --out bench.jsonl
```

`DIR` holds the scan; the options are `DIR` and `--out FILE` and nothing else. Run `bench_sample.sh ocr.csv 2` next to it.
Record: seconds per page, peak memory in the summary line and in the CSV, and the state and reasons.
A bad result: the conversion fails with `timeout_total`, the converter is killed (the state is `failed` and the container restarts), or memory sits at the limit. The thresholds for go-live are in [document processing](document-processing.md), "Benchmark and thresholds"; they are not repeated here.

### B4. Initial bulk ingestion of a folder

Ingest a real folder (hundreds of files) through the normal path, with `bench_sample.sh bulk.csv 5 <ollama url>` running, until the queue is empty.
Record: wall time, the largest `queued` count of `kh_index_jobs`, peak memory per container, `kh_conversion_seconds_sum` divided by `kh_conversion_seconds_count`, and `kh_renditions_total` by state.
A bad result: the queue never drains, many `failed` renditions, PostgreSQL or the hub at their limit, or the Ollama model count dropping to 0 during the run (the model was evicted).

### B5. Hybrid search latency

With the stack idle after B4:

```bash
python3 scripts/bench_search.py --url https://<hub.public_url host>/mcp --key-file bench.key \
  --queries-file queries.txt --concurrency 4 --duration 60
```

Repeat with `--concurrency 1` and `--concurrency 8`.
Record: the JSON of each run.
A bad result: `modes` with any `keyword` while the Ollama is up (the hub did not get a vector), `errors` above 0, or a p95 or p99 far above the p50, which says some searches wait for something. Decide what is acceptable for your users; this guide sets no threshold.

### B6. Search while processing

Start a bulk ingestion of a few hundred files (as B4) and run the `--concurrency 4` search of B5 during it, with `bench_sample.sh mixed.csv 5 <ollama url>`.
Record: the JSON, the queue, and memory per container.
A bad result: p95 clearly above B5, `keyword` answers, or errors, which say ingestion takes what search needs.

### B7. LLM and embedding together on the shared Ollama

The Ollama of the Mac mini also serves the language models. In one shell run a prompt loop against it, for example

```bash
while :; do curl -s http://192.168.121.100:11434/api/generate \
  -d '{"model":"<the LLM you use>","prompt":"Summarise the history of the printing press.","stream":false}' >/dev/null; done
```

and in another the `--concurrency 4` search of B5, with `bench_sample.sh shared.csv 5 http://192.168.121.100:11434`. Stop the loop afterwards. Read `kh_search_keyword_fallback_total` before and after (see "Monitoring").
Record: the JSON including `modes`, the rise of `kh_search_keyword_fallback_total`, and the model count of the Ollama over time.
A bad result: `keyword` answers or a rising fallback counter while the loop runs (embedding waited behind the LLM, or the embedding model was evicted to load the LLM), or p95 far above B5. The Ollama's `OLLAMA_MAX_LOADED_MODELS` and its memory decide this; it is configured on the Mac mini, not in this product.

## Adjusting the limits

Change one key of `resources` at a time, run `khctl restart`, and repeat the step that showed the problem.

- A container at its limit in the CSV, or restarted by Docker: raise its `resources.*_memory`, within what the host can spare.
- Conversions that time out or the converter killed: raise `resources.converter_memory` (keep it at least `3g`) and `resources.converter_cpus`, or lower `KH_PROCESSING_MAX_PAGES` and `KH_PROCESSING_DOCUMENT_TIMEOUT` ([document processing](document-processing.md)).
- Slow PostgreSQL or a large index: raise `resources.postgres_memory` and `resources.postgres_shared_buffers` together, the second always below the first.
- Other projects starved while the converter runs: lower `resources.converter_cpus`.

## Monitoring

Set `hub.metrics: true` in `deployment.yaml`. `/metrics` stays internal (the reverse proxy does not forward it) and answers only with the bearer token that `khctl` created in `secrets/kh_metrics_token` (the file `KH_METRICS_TOKEN_FILE` names; it is read on every request, so it can be rotated). Prometheus on the same host scrapes the published hub port:

```yaml
scrape_configs:
  - job_name: knowledge-hub
    metrics_path: /metrics
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/kh_metrics_token   # a copy of secrets/kh_metrics_token
    static_configs:
      - targets: ['127.0.0.1:8480']                         # hub.port
```

By hand, with the token passed to curl as a config on standard input, so that it never shows in the process list: `sudo cat secrets/kh_metrics_token | tr -d '\n' | { printf 'header = "Authorization: Bearer '; cat; echo '"'; } | curl -s -K - http://127.0.0.1:8480/metrics`. Chart these:

| Metric | What it shows |
|---|---|
| `kh_index_jobs{state}` | the queue; `queued` that does not fall is a backlog, and during an embedding outage it holds the waiting jobs |
| `kh_search_keyword_fallback_total` | searches answered by keyword only because no query vector came; a rise means the embedding service was unavailable or slow |
| `kh_conversion_seconds_sum`, `kh_conversion_seconds_count` | total seconds and number of conversions; the quotient of their rates is the mean conversion time |
| `kh_renditions_total{state}` | conversions by outcome; watch `failed` and `degraded` |
| `kh_text_recovery_total{outcome}` | documents with pages read by OCR because their text was unreadable, `recovered` or `not_recovered`; each such page costs about 1.5 s more |

Container memory and CPU come from cAdvisor or `docker stats`, as in `bench_sample.sh`.

## Record

Fill one row per step. Leave the cells empty until measured.

| Step | Date | Concurrency | p50 ms | p95 ms | p99 ms | `modes` | Peak memory hub | Peak memory PostgreSQL | Peak memory converter | Fallback rise | Note |
|---|---|---|---|---|---|---|---|---|---|---|---|
| B1 idle | | | | | | | | | | | |
| B2 one document | | | | | | | | | | | |
| B3 OCR PDF | | | | | | | | | | | |
| B4 bulk | | | | | | | | | | | |
| B5 search | | | | | | | | | | | |
| B6 search and processing | | | | | | | | | | | |
| B7 LLM and embedding | | | | | | | | | | | |
