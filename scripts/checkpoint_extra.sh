#!/usr/bin/env bash
# Checkpoint 2 (plan 163, p14b): the real stages in the image that the workflow just built, with no network.
# recognize, derive and evidence with the real layout, table, form and OCR models, the presets native-standard
# and native-quality and the native reference profile. The output is one JSON line per page (numbers only);
# it is kept in checkpoint-stages.jsonl and summarised below. Needs docker and the image kh-convert:checkpoint.
set -euo pipefail

image="${KH_CHECKPOINT_IMAGE:-kh-convert:checkpoint}"
out="${KH_CHECKPOINT_OUT:-checkpoint-stages.jsonl}"

docker run --rm --network none -e KH_SELFTEST_DETAIL=1 --entrypoint python "$image" -m kh_convert.selftest --stages | tee "$out"
tail -n 1 "$out" | grep -qx 'selftest-stages: ok'

python3 - "$out" <<'PY'
import json
import sys

total = {"recognize": 0.0, "derive": 0.0, "evidence": 0.0}
stage_peak = {"recognize": 0, "derive": 0, "evidence": 0}
peak = 0
documents = 0
reset = True
for line in open(sys.argv[1], encoding="utf-8"):
    if not line.startswith("{"):
        continue
    row = json.loads(line)
    if row.get("stage") != "document" or "stage_seconds" not in row:
        continue
    documents += 1
    for name, value in row["stage_seconds"].items():
        total[name] += value
    for name, value in (row.get("stage_peak_rss_bytes") or {}).items():
        stage_peak[name] = max(stage_peak[name], value or 0)
    reset = reset and bool(row.get("peak_reset"))
    peak = max(peak, row.get("peak_rss_bytes") or 0)
summary = {
    "runs": documents,
    "seconds": {k: round(v, 1) for k, v in total.items()},
    "peak_rss_bytes": peak,
    "stage_peak_rss_bytes": stage_peak,
    "peak_reset": reset,
}
print(json.dumps({"checkpoint_stages": summary}, sort_keys=True))
PY
