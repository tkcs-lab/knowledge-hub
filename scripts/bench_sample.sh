#!/bin/sh
# Samples the containers of the compose project knowledge-hub (and, optionally, the models an Ollama holds)
# into a CSV until interrupted.
# usage: bench_sample.sh <output.csv> [interval seconds, default 5] [ollama url]
# lines: timestamp,container,cpu_percent,mem_usage   and   timestamp,ollama,models,<n>
set -u

out=${1:-}
interval=${2:-5}
ollama=${3:-}
if [ -z "$out" ]; then
    echo "usage: bench_sample.sh <output.csv> [interval seconds] [ollama url]" >&2
    exit 2
fi
case $interval in
    '' | *[!0-9]* | 0)
        echo "bench_sample.sh: interval must be a positive whole number of seconds" >&2
        exit 2
        ;;
esac

trap 'exit 0' INT TERM
[ -s "$out" ] || : >>"$out"

while :; do
    ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    ids=$(docker ps --filter label=com.docker.compose.project=knowledge-hub -q)
    if [ -n "$ids" ]; then
        # shellcheck disable=SC2086
        docker stats --no-stream --format '{{.Name}},{{.CPUPerc}},{{.MemUsage}}' $ids |
            sed "s/^/$ts,/" >>"$out"
    fi
    if [ -n "$ollama" ]; then
        n=$(curl -s "$ollama/api/ps" | python3 -c 'import json,sys; print(len(json.load(sys.stdin).get("models", [])))' 2>/dev/null) || n=
        echo "$ts,ollama,models,${n:-unreachable}" >>"$out"
    fi
    sleep "$interval" &
    wait $!
done
