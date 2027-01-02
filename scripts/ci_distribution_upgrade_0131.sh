#!/usr/bin/env bash
# CI job `distribution-upgrade-0131` (plan 163, p38): install the published 0.13.1 (the last release before the staged
# document processing), fill a dataset, a record and a document, upgrade with the installed khctl, compare the rows
# and the search results of the hub (the fields that 0.13.1 has, `ci_distribution_check.py dump`), roll back and
# compare again. The sibling scripts/ci_distribution_upgrade.sh does the same from 0.11.0 and stays as it is.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP="${RUNNER_TEMP:-$(mktemp -d)}"
H="/var/lib/kh-ci-upgrade-0131" # root-owned with root-owned parents, as khctl requires
SRC="0.13.1"
SRC_IMAGE="ghcr.io/tkcs-lab/knowledge-hub:$SRC"
NEW_IMAGE="knowledge-hub:ci"
PY="${PYTHON:-$ROOT/.venv/bin/python}"
KEYFILE="$TMP/ci-0131.key"
DOCKEY="$TMP/ci-docs-0131.key"

khctl_as() { # khctl_as <image> <khctl> <args>
  local image="$1" script="$2"
  shift 2
  sudo env PATH="$SHIM:$PATH" KHCTL_HOME="$H" KHCTL_IMAGE="$image" "$script" "$@"
}
khctl_new() { # the installed khctl after the upgrade, as an operator runs it: no KHCTL_IMAGE
  sudo env PATH="$SHIM:$PATH" KHCTL_HOME="$H" "$H/khctl" "$@"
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
dump() { check dump "$KEYFILE"; } # the search results, for diff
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
# The tree keeps the number of its last release until the next one is cut, and khctl upgrades only to another number:
# the image under test is built from a copy of the tree that carries the next patch number.
TREE="$TMP/tree-0131"
mkdir -p "$TREE"
git -C "$ROOT" archive HEAD | tar -x -C "$TREE"
sed -i "s/^__version__ = \"$SRC\"\$/__version__ = \"${SRC%.*}.$((${SRC##*.} + 1))\"/" "$TREE/src/knowledge_hub/__init__.py"
docker build -t "$NEW_IMAGE" "$TREE"
V="$(docker run --rm --network none "$NEW_IMAGE" distribution version | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["product"])')"
[ "$V" != "$SRC" ] || { echo "the image under test still carries $SRC"; exit 1; }

# The upgrade runs as on a real install, without KHCTL_IMAGE: khctl takes the release image by its published name,
# which here is the built image under that tag. That name exists only on this machine, so the shim answers its
# `docker pull` and lets `compose pull` take only what is missing.
NEW_REF="ghcr.io/tkcs-lab/knowledge-hub:$V"
docker tag "$NEW_IMAGE" "$NEW_REF"
SHIM="$TMP/shim-0131"
mkdir -p "$SHIM"
REAL="$(command -v docker)"
cat >"$SHIM/docker" <<SH
#!/bin/sh
[ "\$*" != "pull $NEW_REF" ] || exit 0
case " \$* " in " compose "*" pull "*) exec $REAL "\$@" --policy missing ;; esac
exec $REAL "\$@"
SH
chmod 755 "$SHIM/docker"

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
dump >"$TMP/search.before"
grep -q "Quagga" "$TMP/search.before"
grep -q "Distribution upgrade note" "$TMP/search.before"

echo "== upgrade to $V with the installed khctl"
[ "$(sudo readlink "$H/current")" = "releases/$SRC" ]
khctl_new upgrade "$V"
[ "$(sudo readlink "$H/current")" = "releases/$V" ]
[ "$(sudo sed -n 1p "$H/.previous")" = "$SRC" ]
ARCHIVE="$(sudo sed -n 2p "$H/.previous")"
manifest "$ARCHIVE" | "$PY" -c '
import json, sys
m = json.load(sys.stdin)
# a 0.13 release writes its pre-upgrade backup itself, unlike the older releases that the new image writes it for
assert (m["product_version"], m["written_by"]) == (sys.argv[1], sys.argv[1]), (m["product_version"], m["written_by"])
assert m["components"]["hub_image"].endswith(":" + sys.argv[1]) and "source-versions.json" not in m["members"]' "$SRC"
khctl_new status --json
snapshot | diff -u "$TMP/before" -
search_all
dump | diff -u "$TMP/search.before" -
# the staged processing command is installed and reads the upgraded database (a dry run writes nothing)
dcompose exec -T knowledge-hub kh processing backfill --dry-run </dev/null
OUT="$(khctl_new backup)"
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
dump | diff -u "$TMP/search.before" -

khctl_as "$SRC_IMAGE" "$H/khctl" reset --yes
echo "distribution-upgrade-0131 job: ok"
