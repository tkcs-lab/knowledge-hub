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
dcompose() { sudo docker compose --project-directory "$H" -f "$H/current/compose.yaml" --env-file "$H/generated/compose.env" "$@"; }

on_failure() {
  echo "::group::khctl status"
  khctl status || true
  echo "::endgroup::"
  echo "::group::docker compose logs"
  dcompose logs --tail 200 || true
  echo "::endgroup::"
}
trap 'rc=$?; [ "$rc" -eq 0 ] || on_failure; exit "$rc"' EXIT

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
khctl down
echo "distribution job: ok"
