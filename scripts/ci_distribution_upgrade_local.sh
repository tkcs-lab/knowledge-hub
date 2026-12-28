#!/usr/bin/env bash
# CI job `distribution-upgrade`, second step (plan 151, 3.4): install the published 0.12.3 with the local instance in the
# block `local`, upgrade with the khctl of this tree and a deployment.yaml.next that uses `local_hub`, then roll back.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="${RUNNER_TEMP:-$(mktemp -d)}"
H="/var/lib/kh-ci-upgrade-local" # root-owned with root-owned parents, as khctl requires
SRC="0.12.3"
SRC_IMAGE="ghcr.io/tkcs-lab/knowledge-hub:$SRC"
NEW_IMAGE="knowledge-hub:ci"
PY="${PYTHON:-$ROOT/.venv/bin/python}"

# `khctl upgrade` pulls its image; the one under test exists only on this machine, so that one pull is answered here.
SHIM="$TMP/shim-local"
mkdir -p "$SHIM"
printf '#!/bin/sh\n[ "$*" != "pull %s" ] || exit 0\nexec %s "$@"\n' "$NEW_IMAGE" "$(command -v docker)" >"$SHIM/docker"
chmod 755 "$SHIM/docker"

khctl_as() { # khctl_as <image> <khctl> <args>
  local image="$1" script="$2"
  shift 2
  sudo env PATH="$SHIM:$PATH" KHCTL_HOME="$H" KHCTL_IMAGE="$image" "$script" "$@"
}
dcompose() {
  sudo docker compose --project-directory "$H" -f "$H/current/compose.yaml" --env-file "$H/generated/compose.env" "$@"
}
trap 'rc=$?; [ "$rc" -eq 0 ] || { dcompose ps --all || true; dcompose logs --tail 200 || true; }; exit "$rc"' EXIT

running() { # both hub services run
  local services
  services="$(dcompose ps --status running --services)"
  printf '%s\n' "$services" | grep -qx knowledge-hub
  printf '%s\n' "$services" | grep -qx knowledge-hub-local
}

docker pull "$SRC_IMAGE"
docker build -t "$NEW_IMAGE" "$ROOT"
V="$(docker run --rm --network none "$NEW_IMAGE" distribution version | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["product"])')"

echo "== install $SRC with the local instance in the block local"
sudo install -d -m 0755 -o root -g root "$H"
docker run --rm "$SRC_IMAGE" distribution export | sudo tar -x --no-overwrite-dir -C "$H"
"$PY" - "$ROOT/tests/fixtures/distribution/deployment.ci.yaml" "$TMP" <<'PYEOF'
import sys
import yaml

doc = yaml.safe_load(open(sys.argv[1]))
doc["hub"].update(
    public_url="https://hub.ci.invalid",
    oidc={"issuer": "https://idp.ci.invalid", "client_id": "ci", "allowed_domains": ["example.com"]},
)
old = {**doc, "local": {"enabled": True, "public_url": "https://hub-local.ci.invalid", "port": 8082}}
new = {**doc, "local_hub": old["local"]}
new["hub"] = {**doc["hub"], "read_page": True}
yaml.safe_dump(old, open(f"{sys.argv[2]}/deployment.old.yaml", "w"))
yaml.safe_dump(new, open(f"{sys.argv[2]}/deployment.new.yaml", "w"))
PYEOF
sudo install -m 0600 -o root -g root "$TMP/deployment.old.yaml" "$H/deployment.yaml"
sudo install -d -m 0750 -o 10001 -g 10001 "$H/config"
sudo install -m 0640 -o 10001 -g 10001 "$ROOT/tests/fixtures/distribution/kh.ci.yaml" "$H/config/kh.yaml"
# the OIDC client secret, as khctl's ensure_secret writes a secret: owner 10001, mode 0400
sudo install -d -m 0700 -o root -g root "$H/secrets"
(umask 077; printf 'ci-oidc-secret\n' >"$TMP/oidc.secret")
sudo install -m 0400 -o 10001 -g 10001 "$TMP/oidc.secret" "$H/secrets/kh_oidc_client_secret"
khctl_as "$SRC_IMAGE" "$H/khctl" setup
running

echo "== upgrade to $V with deployment.yaml.next"
docker run --rm --network none "$NEW_IMAGE" distribution export | sudo tar -x --no-overwrite-dir -C "$H"
[ "$(sudo readlink "$H/current")" = "releases/$SRC" ]
sudo install -m 0600 -o root -g root "$TMP/deployment.new.yaml" "$H/deployment.yaml.next"
khctl_as "$NEW_IMAGE" "$H/releases/$V/khctl" upgrade "$V"
[ "$(sudo readlink "$H/current")" = "releases/$V" ]
sudo grep -q "local_hub:" "$H/deployment.yaml"
sudo grep -q "local:" "$H/deployment.yaml.before-$V"
[ ! -e "$H/deployment.yaml.next" ]
khctl_as "$NEW_IMAGE" "$H/khctl" status --json
running

echo "== roll back to $SRC"
khctl_as "$SRC_IMAGE" "$H/khctl" rollback --yes
[ "$(sudo readlink "$H/current")" = "releases/$SRC" ]
sudo grep -q "local:" "$H/deployment.yaml"
if sudo grep -q "local_hub:" "$H/deployment.yaml"; then exit 1; fi
khctl_as "$SRC_IMAGE" "$H/khctl" status --json

khctl_as "$SRC_IMAGE" "$H/khctl" reset --yes
echo "distribution-upgrade local-hub step: ok"
