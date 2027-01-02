#!/usr/bin/env bash
# Checkpoints 2 and 3 (plan 163, p14b and p22f): the real stages in the image that the workflow just built, with
# no network. recognize, derive and evidence with the real layout, table, form and OCR models, the presets
# native-standard and native-quality and the native reference profile (checkpoint 2), then the format fixtures
# (checkpoint 3): Word, PowerPoint, Excel and HTML files, and a PNG, a JPEG and a TIFF, each with its applicable
# checks and its source facts. The output is one JSON line per page, document and format (numbers and codes
# only); it is kept in checkpoint-stages.jsonl and summarised below, by stage and by format. Then, on amd64 only,
# checkpoint 4 (p32b): scripts/ci_enhancement_route.sh runs the shipped enhancement services with this image on
# both routes of 3.10, and their refusals. Needs docker and the image kh-convert:checkpoint.
set -euo pipefail

image="${KH_CHECKPOINT_IMAGE:-kh-convert:checkpoint}"
out="${KH_CHECKPOINT_OUT:-checkpoint-stages.jsonl}"

docker run --rm --network none -e KH_SELFTEST_DETAIL=1 --entrypoint python "$image" -m kh_convert.selftest --stages | tee "$out"
tail -n 1 "$out" | grep -qx 'selftest-stages: ok'

python3 - "$out" <<'PY'
import json
import sys

STAGES = ("recognize", "derive", "evidence")
FORMATS = ("docx", "pptx", "xlsx", "html", "png", "jpeg", "tiff")  # checkpoint 3 must have run each of them
total = dict.fromkeys(STAGES, 0.0)
stage_peak = dict.fromkeys(STAGES, 0)
by_format: dict[str, dict] = {}
peak = 0
documents = 0
reset = True
ran: set[str] = set()
limits: dict[str, dict[str, str]] = {}  # format -> check -> reason: applicable checks that did not run
doubt: dict[str, dict[str, dict[str, int]]] = {}  # format -> check -> reason -> items of all its fixtures
facts: dict[str, dict[str, str]] = {}  # fixture -> fact -> state:reason
for line in open(sys.argv[1], encoding="utf-8"):
    if not line.startswith("{"):
        continue
    row = json.loads(line)
    if row.get("stage") == "format" and "format" in row:
        ran.add(row["format"])
        limits.setdefault(row["format"], {}).update(row.get("not_run") or {})
        for check, reasons in (row.get("doubt_reasons") or {}).items():
            merged = doubt.setdefault(row["format"], {}).setdefault(check, {})
            for reason, count in reasons.items():
                merged[reason] = merged.get(reason, 0) + count
        for name, fact in (row.get("facts") or {}).items():
            facts.setdefault(row["document"], {})[name] = f"{fact['state']}:{fact['reason']}"
        continue
    if row.get("stage") != "document" or "stage_seconds" not in row:
        continue
    documents += 1
    kind = by_format.setdefault(row.get("format", "other"), {"seconds": dict.fromkeys(STAGES, 0.0), "peak": dict.fromkeys(STAGES, 0)})
    for name, value in row["stage_seconds"].items():
        total[name] += value
        kind["seconds"][name] += value
    for name, value in (row.get("stage_peak_rss_bytes") or {}).items():
        stage_peak[name] = max(stage_peak[name], value or 0)
        kind["peak"][name] = max(kind["peak"][name], value or 0)
    reset = reset and bool(row.get("peak_reset"))
    peak = max(peak, row.get("peak_rss_bytes") or 0)
missing = [name for name in FORMATS if name not in ran]
summary = {
    "runs": documents,
    "seconds": {k: round(v, 1) for k, v in total.items()},
    "peak_rss_bytes": peak,
    "stage_peak_rss_bytes": stage_peak,
    "peak_reset": reset,
    "formats": {
        name: {
            "stage_seconds": {k: round(v, 1) for k, v in kind["seconds"].items()},
            "stage_peak_rss_bytes": kind["peak"],
        }
        for name, kind in sorted(by_format.items())
    },
    "formats_run": sorted(ran),
    "not_run_by_format": {k: dict(sorted(v.items())) for k, v in sorted(limits.items())},
    "doubt_by_format": doubt,
    "facts_by_fixture": {k: dict(sorted(v.items())) for k, v in sorted(facts.items())},
}
print(json.dumps({"checkpoint_stages": summary}, sort_keys=True))
if missing:
    sys.exit(f"checkpoint 3: the format fixtures of {missing} did not run")
PY

# Checkpoint 4 (p32b): the enhancement services, after the stage self-test, on amd64 only
if [ "$(uname -m)" = x86_64 ]; then
  bash "$(dirname "$0")/ci_enhancement_route.sh"
else
  echo "checkpoint 4: runs on amd64 only; this runner is $(uname -m)"
fi
