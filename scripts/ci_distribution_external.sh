#!/usr/bin/env bash
# CI job `distribution-external`: the real stack with embedding.mode external against a fake Ollama (plan 118, p15).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="${RUNNER_TEMP:-$(mktemp -d)}"
# khctl refuses a home that is not root-owned, or has a parent that is not: the runner temp directory is owned by the runner user
export KHCTL_HOME="/var/lib/kh-ci"
export KHCTL_IMAGE=knowledge-hub:ci
PY="${PYTHON:-$ROOT/.venv/bin/python}"
H="$KHCTL_HOME"
CHECK="$ROOT/scripts/ci_distribution_check.py"
PORT=11555
DOWN="$TMP/ollama.down"
FAKE_PID=""

khctl() { sudo env KHCTL_HOME="$H" KHCTL_IMAGE="$KHCTL_IMAGE" "$H/khctl" "$@"; }
dcompose() { sudo docker compose --project-directory "$H" -f "$H/current/compose.yaml" --env-file "$H/generated/compose.env" "$@"; }

on_failure() {
  echo "::group::khctl status"
  khctl status || true
  echo "::endgroup::"
  echo "::group::docker compose logs"
  dcompose logs --tail 200 || true
  echo "::endgroup::"
  echo "::group::fake ollama log"
  cat "$TMP/fake_ollama.log" || true
  echo "::endgroup::"
}
cleanup() {
  rc=$?
  [ "$rc" -eq 0 ] || on_failure
  if [ -n "$FAKE_PID" ]; then kill "$FAKE_PID" 2>/dev/null || true; fi
  exit "$rc"
}
trap cleanup EXIT

state() { # container ids and secret checksums: must not change on a second setup
  sudo docker ps -q --no-trunc | sort
  sudo sh -c "cd '$H/secrets' && sha256sum *" | sort
}

no_ollama() { # no container, image or volume of an Ollama may exist
  local found
  found="$( { sudo docker ps -a --format '{{.Names}} {{.Image}}'; sudo docker images --format '{{.Repository}}:{{.Tag}}'; \
    sudo docker volume ls --format '{{.Name}}'; } | grep -i ollama || true)"
  [ -z "$found" ] || { echo "found ollama objects in external mode:"; echo "$found"; exit 1; }
}

queued() {
  dcompose exec -T postgres psql -U postgres -d kh -Atc "SELECT count(*) FROM kh.index_jobs WHERE state = 'queued'" | tr -d '\r\n '
}

# Talks to the hub over MCP like ci_distribution_check.py: `ingest2` writes a second record, `mode` prints search mode.
cat >"$TMP/mcp_extra.py" <<'PYEOF'
import asyncio
import sys

sys.path.insert(0, sys.argv[1])
import ci_distribution_check as c  # noqa: E402
import httpx2  # noqa: E402
from mcp import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402


async def main(action: str, keyfile: str) -> None:
    key = open(keyfile, encoding="utf-8").read().strip()
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {key}"}, timeout=60) as http:
        async with streamable_http_client("http://127.0.0.1:8080/mcp", http_client=http) as (read, write, *_):
            async with ClientSession(read, write) as session:
                await session.initialize()
                if action == "ingest2":
                    args = {"source": "ci", "source_ref": "ci-2", "title": "ci-2 outage record",
                            "body": "A record ingested while the embedding service is down: quokka.",
                            "audience": "all", "occurred_at": "2026-01-02T00:00:00+00:00"}
                    print("ingest:", c._payload(await session.call_tool("ingest_record", args)).get("id"))
                else:
                    out = c._payload(await session.call_tool("search", {"query": "zanzibar", "audience": "all"}))
                    print(out.get("mode"))

asyncio.run(main(sys.argv[2], sys.argv[3]))
PYEOF
mcp_extra() { "$PY" "$TMP/mcp_extra.py" "$ROOT/scripts" "$1" "$KEYFILE"; }
wait_mode() { # wait_mode MODE SECONDS
  local end=$((SECONDS + $2)) m=""
  while [ "$SECONDS" -lt "$end" ]; do
    m="$(mcp_extra mode || true)"
    [ "$m" = "$1" ] && { echo "search mode: $m"; return 0; }
    sleep 5
  done
  echo "search mode is '$m', expected '$1'"; return 1
}

ADDR="$(hostname -I | awk '{print $1}')"
[ -n "$ADDR" ] || { echo "no runner address"; exit 1; }
echo "runner address: $ADDR"

rm -f "$DOWN"
"$PY" "$ROOT/tests/support/fake_ollama.py" "$PORT" --down-file "$DOWN" >"$TMP/fake_ollama.log" 2>&1 &
FAKE_PID=$!
for _ in $(seq 1 20); do
  curl -fsS "http://127.0.0.1:$PORT/api/tags" >/dev/null 2>&1 && break
  sleep 0.5
done
curl -fsS "http://127.0.0.1:$PORT/api/tags" >/dev/null

docker build -t "$KHCTL_IMAGE" "$ROOT"

sudo install -d -m 0755 -o root -g root "$H"
docker run --rm "$KHCTL_IMAGE" distribution export | sudo tar -x --no-overwrite-dir -C "$H"
sed "s/FAKE_OLLAMA:11434/$ADDR:$PORT/" "$ROOT/tests/fixtures/distribution/deployment.ci-external.yaml" >"$TMP/deployment.yaml"
grep -q "$ADDR:$PORT" "$TMP/deployment.yaml"
sudo install -m 0600 -o root -g root "$TMP/deployment.yaml" "$H/deployment.yaml"
sudo install -d -m 0750 -o 10001 -g 10001 "$H/config"
sudo install -m 0640 -o 10001 -g 10001 "$ROOT/tests/fixtures/distribution/kh.ci.yaml" "$H/config/kh.yaml"

namei -l "$H" # the owner and mode of the home and each parent, for the khctl owner check
khctl config check
khctl setup
no_ollama
state >"$TMP/state.1"
khctl setup
state >"$TMP/state.2"
diff -u "$TMP/state.1" "$TMP/state.2" || { echo "second setup changed the stack"; exit 1; }
no_ollama

JSON="$(khctl status --json)"
echo "$JSON"
printf '%s' "$JSON" | "$PY" -c '
import json, sys
text = sys.stdin.read()
start = text.index("{") if "{" in text else text.index("[")
data = json.loads(text[start:])
checks = data.get("checks", data) if isinstance(data, dict) else data
hit = [c for c in checks if isinstance(c, dict) and c.get("id") == "embedding-external"]
assert hit and hit[0].get("status") == "ok", hit
print("embedding-external: ok")
'

KEYFILE="$TMP/ci.key"
dcompose exec -T knowledge-hub kh key create --group all --tools ingest_record,search \
  --name ci --policy ci-records --out /tmp/ci.key >/dev/null
KEY="$(dcompose exec -T knowledge-hub cat /tmp/ci.key | sed -n 's/^key: //p' | tr -d '\r\n')"
[ -n "$KEY" ] || { echo "no key in the key file"; exit 1; }
echo "::add-mask::$KEY"
(umask 077; printf '%s\n' "$KEY" >"$KEYFILE")
unset KEY

"$PY" "$CHECK" ingest "$KEYFILE"
"$PY" "$CHECK" search "$KEYFILE"
wait_mode hybrid 60

# Outage: the fake answers 503.
touch "$DOWN"
rc=0
OUT="$(khctl status 2>&1)" || rc=$?
echo "$OUT"
[ "$rc" -eq 1 ] || { echo "khctl status exited $rc during the outage, expected 1"; exit 1; }
printf '%s\n' "$OUT" | grep -q 'fail embedding-external' || { echo "no 'fail embedding-external' line"; exit 1; }
wait_mode keyword 60
mcp_extra ingest2
end=$((SECONDS + 90)); n=0
while [ "$SECONDS" -lt "$end" ]; do
  n="$(queued)"
  [ "${n:-0}" -ge 1 ] && break
  sleep 3
done
[ "${n:-0}" -ge 1 ] || { echo "no queued index job during the outage"; exit 1; }
echo "queued jobs during the outage: $n"

# Recovery: the queue drains within about a minute.
rm -f "$DOWN"
end=$((SECONDS + 120)); n=1
while [ "$SECONDS" -lt "$end" ]; do
  n="$(queued)"
  [ "$n" = "0" ] && break
  sleep 5
done
[ "$n" = "0" ] || { echo "$n jobs still queued 120 s after the service returned"; exit 1; }
wait_mode hybrid 60

OUT="$(khctl backup)"
echo "$OUT"
ARCHIVE="$H/$(printf '%s\n' "$OUT" | sed -n 's/^backup: //p' | tail -n 1)"
sudo test -s "$ARCHIVE"

khctl reset --yes
khctl setup
khctl restore "$ARCHIVE" --yes
"$PY" "$CHECK" search "$KEYFILE"
no_ollama
khctl down
echo "distribution-external job: ok"
