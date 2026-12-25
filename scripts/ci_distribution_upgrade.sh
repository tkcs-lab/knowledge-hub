#!/usr/bin/env bash
# CI job `distribution-upgrade` (issue 136): install the published 0.11.0, fill a dataset, see its backup fail, upgrade
# with the khctl of this tree, compare the data, roll back.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="${RUNNER_TEMP:-$(mktemp -d)}"
H="/var/lib/kh-ci-upgrade" # root-owned with root-owned parents, as khctl requires
SRC="0.11.0"
SRC_IMAGE="ghcr.io/tkcs-lab/knowledge-hub:$SRC"
NEW_IMAGE="knowledge-hub:ci"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
KEYFILE="$TMP/ci.key"
DOCKEY="$TMP/ci-docs.key"

# `khctl upgrade` pulls its image; the one under test exists only on this machine, so that one pull is answered here.
SHIM="$TMP/shim"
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
check() { "$PY" "$ROOT/scripts/ci_distribution_check.py" "$@"; }
trap 'rc=$?; [ "$rc" -eq 0 ] || { dcompose ps --all || true; dcompose logs --tail 200 || true; }; exit "$rc"' EXIT

snapshot() { # the dataset rows, their mirror records, the other records and the revisions
  dcompose exec -T postgres psql -X -At -v ON_ERROR_STOP=1 -U postgres -d kh <<'SQL'
SELECT to_jsonb(t) FROM kh_data.deals t ORDER BY _key;
SELECT id, title, excerpt, blob_key, source, source_ref, audience, outdated, dataset_row FROM kh.records ORDER BY id;
SELECT id, document_id, number, blob_key, sha256 FROM kh.document_revisions ORDER BY id;
SQL
}
manifest() { sudo tar -xzOf "$1" ./manifest.json; }
objects() { sudo tar -xzOf "$1" ./objects.json | "$PY" -c 'import json,sys; print("\n".join(sorted(e["key"]+" "+e["sha256"] for e in json.load(sys.stdin))))'; }
search_all() {
  check search "$KEYFILE"; check search-row "$KEYFILE"; check search-document "$KEYFILE"
  dcompose exec -T knowledge-hub kh reindex --check # exits 1 when an item has no chunks
}
wait_ready() {
  for _ in $(seq 60); do
    dcompose exec -T knowledge-hub python -c 'import urllib.request as u; u.urlopen("http://127.0.0.1:8080/readyz", timeout=3)' 2>/dev/null && return 0
    sleep 2
  done
  echo "the hub is not ready"
  return 1
}
make_key() { # make_key <name> <policy> <tools> <file>
  dcompose exec -T knowledge-hub kh key create --group all --tools "$3" --name "$1" --policy "$2" --out "/tmp/$1.key" >/dev/null
  local key
  key="$(dcompose exec -T knowledge-hub cat "/tmp/$1.key" | sed -n 's/^key: //p' | tr -d '\r\n')"
  [ -n "$key" ] || { echo "no key in the key file"; exit 1; }
  echo "::add-mask::$key"
  (umask 077; printf '%s\n' "$key" >"$4")
}

docker pull "$SRC_IMAGE"
docker build -t "$NEW_IMAGE" "$ROOT"
V="$(docker run --rm --network none "$NEW_IMAGE" distribution version | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["product"])')"

echo "== install $SRC"
sudo install -d -m 0755 -o root -g root "$H"
docker run --rm "$SRC_IMAGE" distribution export | sudo tar -x --no-overwrite-dir -C "$H"
sudo install -m 0600 -o root -g root "$ROOT/tests/fixtures/distribution/deployment.ci.yaml" "$H/deployment.yaml"
cp "$ROOT/tests/fixtures/distribution/kh.ci.yaml" "$TMP/kh.yaml"
cat >>"$TMP/kh.yaml" <<'YAML'
  ci-docs:
    group: all
    kind: document
    sources: [ci-docs]
    authority: reference
    publish: auto
    on_update: publish
YAML
sudo install -d -m 0750 -o 10001 -g 10001 "$H/config"
sudo install -m 0640 -o 10001 -g 10001 "$TMP/kh.yaml" "$H/config/kh.yaml"
khctl_as "$SRC_IMAGE" "$H/khctl" setup

echo "== fill it"
ds() { dcompose exec -T knowledge-hub kh dataset "$@" --by admin@example.com; }
ds create deals --title Deals --audiences all
ds add-column deals name --type text --label Name --embed --filterable
ds add-column deals amount --type number
ds set deals --title-column name
make_key ci ci-records ingest_record,search,upsert_rows "$KEYFILE"
make_key ci-docs ci-docs sync_document "$DOCKEY"
check ingest "$KEYFILE"
check rows "$KEYFILE"
check document "$DOCKEY"
search_all
snapshot >"$TMP/before"
grep -q "Quagga" "$TMP/before"

echo "== the backup of $SRC fails and the hub comes back"
if khctl_as "$SRC_IMAGE" "$H/khctl" backup >"$TMP/backup.log" 2>&1; then echo "the backup of $SRC succeeded"; exit 1; fi
cat "$TMP/backup.log"
grep -q "backup: object  referenced by kh.records is missing" "$TMP/backup.log"
wait_ready

echo "== upgrade with the khctl of $V"
docker run --rm --network none "$NEW_IMAGE" distribution export | sudo tar -x --no-overwrite-dir -C "$H"
[ "$(sudo readlink "$H/current")" = "releases/$SRC" ]
khctl_as "$NEW_IMAGE" "$H/releases/$V/khctl" upgrade "$V"
[ "$(sudo readlink "$H/current")" = "releases/$V" ]
[ "$(sudo sed -n 1p "$H/.previous")" = "$SRC" ]
ARCHIVE="$(sudo sed -n 2p "$H/.previous")"
manifest "$ARCHIVE" | "$PY" -c '
import json, sys
m = json.load(sys.stdin)
assert (m["product_version"], m["written_by"]) == (sys.argv[1], sys.argv[2]), (m["product_version"], m["written_by"])
assert m["components"]["hub_image"].endswith(":" + sys.argv[1]) and "source-versions.json" in m["members"]' "$SRC" "$V"
khctl_as "$NEW_IMAGE" "$H/khctl" status --json
snapshot | diff -u "$TMP/before" -
search_all
OUT="$(khctl_as "$NEW_IMAGE" "$H/khctl" backup)"
objects "$ARCHIVE" >"$TMP/objects.before"
objects "$H/$(printf '%s\n' "$OUT" | sed -n 's/^backup: //p' | tail -n 1)" >"$TMP/objects.after"
test -s "$TMP/objects.before"
diff -u "$TMP/objects.before" "$TMP/objects.after"

echo "== roll back to $SRC"
# change the data first, so that only a real restore can bring it back
dcompose exec -T postgres psql -X -q -v ON_ERROR_STOP=1 -U postgres -d kh -c "DELETE FROM kh.records WHERE dataset_row <> ''"
if snapshot | diff -q "$TMP/before" - >/dev/null; then echo "the change before the rollback had no effect"; exit 1; fi
khctl_as "$SRC_IMAGE" "$H/khctl" rollback --yes
[ "$(sudo readlink "$H/current")" = "releases/$SRC" ]
khctl_as "$SRC_IMAGE" "$H/khctl" status --json
snapshot | diff -u "$TMP/before" -
search_all

khctl_as "$SRC_IMAGE" "$H/khctl" reset --yes
echo "distribution-upgrade job: ok"
