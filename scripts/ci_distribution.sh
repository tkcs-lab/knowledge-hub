#!/usr/bin/env bash
# CI job `distribution`: install the real stack with khctl, ingest, back up, reset, restore (plan 112, p7).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="${RUNNER_TEMP:-$(mktemp -d)}"
# khctl refuses a home that is not root-owned, or has a parent that is not: the runner temp directory is owned by the runner user
export KHCTL_HOME="/var/lib/kh-ci"
export KHCTL_IMAGE="${KH_CI_IMAGE:-knowledge-hub:ci}"
DEPLOYMENT="$ROOT/${KH_CI_DEPLOYMENT:-tests/fixtures/distribution/deployment.ci.yaml}"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
H="$KHCTL_HOME"

khctl() { sudo env KHCTL_HOME="$H" KHCTL_IMAGE="$KHCTL_IMAGE" "$H/khctl" "$@"; }
dcompose() {
  local nets=()
  if sudo test -f "$H/generated/compose.networks.yaml"; then nets=(-f "$H/generated/compose.networks.yaml"); fi
  sudo docker compose --project-directory "$H" -f "$H/current/compose.yaml" "${nets[@]}" --env-file "$H/generated/compose.env" "$@"
}

on_failure() {
  echo "::group::khctl status"
  khctl status || true
  echo "::endgroup::"
  echo "::group::docker compose logs"
  dcompose logs --tail 200 || true
  echo "::endgroup::"
}
trap 'rc=$?; [ "$rc" -eq 0 ] || on_failure; docker rm -f kh-ci-decoy >/dev/null 2>&1 || true; docker network rm kh-ci-mon >/dev/null 2>&1 || true; exit "$rc"' EXIT

state() { # container ids and secret checksums: must not change on a second setup
  sudo docker ps -q --no-trunc | sort
  sudo sh -c "cd '$H/secrets' && sha256sum *" | sort
}

if [ -n "${KH_CI_IMAGE:-}" ]; then docker pull "$KHCTL_IMAGE"; else docker build -t "$KHCTL_IMAGE" "$ROOT"; fi

sudo install -d -m 0755 -o root -g root "$H"
docker run --rm "$KHCTL_IMAGE" distribution export | sudo tar -x --no-overwrite-dir -C "$H"
sudo install -m 0600 -o root -g root "$DEPLOYMENT" "$H/deployment.yaml"
sudo install -d -m 0750 -o 10001 -g 10001 "$H/config"
sudo install -m 0640 -o 10001 -g 10001 "$ROOT/tests/fixtures/distribution/kh.ci.yaml" "$H/config/kh.yaml"

namei -l "$H" # the owner and mode of the home and each parent, for the khctl owner check
khctl config check
khctl setup
state >"$TMP/state.1"
khctl setup
state >"$TMP/state.2"
diff -u "$TMP/state.1" "$TMP/state.2" || { echo "second setup changed the stack"; exit 1; }
khctl status --json

KEYFILE="$TMP/ci.key"
dcompose exec -T knowledge-hub kh key create --group all --tools ingest_record,search \
  --name ci --policy ci-records --out /tmp/ci.key >/dev/null
KEY="$(dcompose exec -T knowledge-hub cat /tmp/ci.key | sed -n 's/^key: //p' | tr -d '\r\n')"
[ -n "$KEY" ] || { echo "no key in the key file"; exit 1; }
echo "::add-mask::$KEY"
(umask 077; printf '%s\n' "$KEY" >"$KEYFILE")
unset KEY

"$PY" "$ROOT/scripts/ci_distribution_check.py" ingest "$KEYFILE"
"$PY" "$ROOT/scripts/ci_distribution_check.py" search "$KEYFILE"

OUT="$(khctl backup)"
echo "$OUT"
ARCHIVE="$H/$(printf '%s\n' "$OUT" | sed -n 's/^backup: //p' | tail -n 1)"
sudo test -s "$ARCHIVE"

khctl reset --yes
khctl setup
khctl restore "$ARCHIVE" --yes
"$PY" "$ROOT/scripts/ci_distribution_check.py" search "$KEYFILE"

# External networks (plan 131, 3.3): attachment survives a restart, a decoy cannot take a private name, metrics stay protected.
MON=kh-ci-mon
TOKEN="$H/secrets/kh_metrics_token"
docker network create --internal "$MON" >/dev/null
yaml_set() { # yaml_set <python statement on d, the parsed deployment.yaml>
  sudo "$PY" - "$H/deployment.yaml" "$1" <<'PYEOF'
import sys, yaml
path, stmt = sys.argv[1], sys.argv[2]
d = yaml.safe_load(open(path))
exec(stmt)
yaml.safe_dump(d, open(path, "w"))
PYEOF
}
yaml_set "d.setdefault('hub', {})['metrics'] = True; d['hub']['networks'] = [{'name': 'kh-ci-mon', 'aliases': ['kh-metrics']}]"
khctl up
docker run -d --name kh-ci-decoy --network "$MON" --network-alias postgres --entrypoint sleep "$KHCTL_IMAGE" 3600 >/dev/null

metrics_check() { # 200 with the token, 401 without; the token is read inside the container and never printed
  sudo docker run --rm --user 0 --network "$MON" --entrypoint python -v "$TOKEN:/token:ro" "$KHCTL_IMAGE" -c '
import urllib.request, urllib.error
url = "http://kh-metrics:8080/metrics"
token = open("/token").read().strip()
def code(headers):
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10).status
    except urllib.error.HTTPError as e:
        return e.code
assert code({"Authorization": "Bearer " + token}) == 200, "metrics with the token"
assert code({}) == 401, "metrics without the token"
print("metrics: 200 with the token, 401 without")'
}
metrics_check
khctl restart
metrics_check
dcompose exec -T knowledge-hub python -c '
import urllib.request
assert urllib.request.urlopen("http://127.0.0.1:8080/readyz", timeout=10).status == 200'
ROUTE_GW="$(dcompose exec -T knowledge-hub python -c '
for line in open("/proc/net/route").read().splitlines()[1:]:
    f = line.split()
    if f[1] == "00000000":
        b = bytes.fromhex(f[2])[::-1]
        print(".".join(str(x) for x in b))
        break')"
EGRESS_GW="$(sudo docker network inspect knowledge-hub_egress --format '{{range .IPAM.Config}}{{.Gateway}}{{end}}')"
ROUTE_GW="$(printf '%s' "$ROUTE_GW" | tr -d '\r\n')"
[ -n "$ROUTE_GW" ] && [ "$ROUTE_GW" = "$EGRESS_GW" ] || { echo "default gateway $ROUTE_GW is not the egress gateway $EGRESS_GW"; exit 1; }

yaml_set "d['hub']['networks'].append({'name': 'kh-ci-missing', 'aliases': ['kh-other']})"
set +e
MSG="$(khctl restart 2>&1)"; RC=$?
set -e
[ "$RC" -eq 2 ] && printf '%s' "$MSG" | grep -q "kh-ci-missing" || { echo "restart with a missing network: exit $RC"; printf '%s\n' "$MSG"; exit 1; }
[ "$(dcompose ps -q knowledge-hub | wc -l)" -ge 1 ] && sudo docker inspect -f '{{.State.Running}}' "$(dcompose ps -q knowledge-hub)" | grep -q true ||
  { echo "the hub stopped on a refused restart"; exit 1; }
yaml_set "d['hub']['networks'] = d['hub']['networks'][:1]"

khctl reset --yes
docker network inspect "$MON" >/dev/null
docker rm -f kh-ci-decoy >/dev/null
docker network rm "$MON" >/dev/null
khctl down
echo "distribution job: ok"
