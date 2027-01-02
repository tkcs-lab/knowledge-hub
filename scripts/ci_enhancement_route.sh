#!/usr/bin/env bash
# Checkpoint 4 (plan 163, p32b): the shipped enhancement services with the real converter image, on both routes
# of 3.10, and the refusals that keep a page from leaving. Runs in the CI runner only (converter-checkpoint.yml
# through scripts/checkpoint_extra.sh, amd64); no live system, no real model: a throwaway authority, throwaway
# keys (files, never printed) and scripts/fake_model_server.py.
#
# The model machine is a Docker network of its own (10.213.7.0/24). Its host address 10.213.7.1 publishes only
# the TLS proxy of deploy/model-host/Caddyfile (Caddy pinned by digest), which forwards to the fake model server
# on the proxy's loopback address. The hub's stack reaches it as another machine of the private network. The
# router stand-in runs on the hub's machine (host.docker.internal) and uses that proxy as its second hop.
#
# Both documents belong to a group marked local-only, so every page is a confidential page (3.10, local-only
# groups). Order: direct route (check, a cancel during a slow answer, the synthetic PDF), a changed endpoint after the
# check, the refusals of http, of a wrong authority and of a missing key, the router route (check, the PNG of the
# stage self-test) and a model server without a key check behind the router. Each refusal is checked for its code
# and for no page request at the model server. Then the database is read for each candidate (quality version 2,
# both source facts, kh.auto_eligibility). One JSON summary line goes to $KH_ENHANCEMENT_OUT.
# Needs docker, sudo, openssl, curl and python3 (standard library); the images kh-convert:checkpoint (built by the
# workflow) and knowledge-hub:ci (built here unless KH_CI_IMAGE names one).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d "${RUNNER_TEMP:-/tmp}/kh-enhance.XXXXXX")"
H=/var/lib/kh-ci-enhance # root-owned with root-owned parents, as khctl requires
HUB_IMAGE="${KH_CI_IMAGE:-knowledge-hub:ci}"
CONVERTER_IMAGE="${KH_CHECKPOINT_IMAGE:-kh-convert:checkpoint}"
CADDY_IMAGE="caddy:2.11.9@sha256:ba5419d52b77fc3e52d78418342ed27f009d9d36dbae790d12a5dfbbde1b4ab7"
OUT="${KH_ENHANCEMENT_OUT:-checkpoint-enhancement.jsonl}"
FIXTURE="$ROOT/tests/fixtures/distribution/deployment.enhancement.yaml"
MODEL=granite-docling-ci
PROVIDER=ci-local
BY=admin@example.com
NET=kh-ci-model
MODEL_HOST=10.213.7.1
ENDPOINT="https://$MODEL_HOST:8443/v1/chat/completions"
MOVED="https://$MODEL_HOST:8444/v1/chat/completions" # the same proxy under another port: a changed endpoint
OPEN="https://$MODEL_HOST:9443/v1/chat/completions"  # a model server with TLS and without a key check
ROUTER_PORT=8095
ROUTER="http://host.docker.internal:$ROUTER_PORT/v1/chat/completions"
PKI="$WORK/pki"
STATE="$WORK/state" # mode, slow_seconds and the page logs of the fake servers
export KHCTL_HOME="$H"

mkdir -p "$PKI" "$STATE/model" "$STATE/open" "$STATE/router"
chmod 700 "$PKI"
chmod 777 "$STATE/model" "$STATE/open" "$STATE/router"

khctl() { sudo env KHCTL_HOME="$H" KHCTL_IMAGE="$HUB_IMAGE" "$H/khctl" "$@"; }
dcompose() {
  local extra=()
  for x in enhancement networks; do
    if sudo test -f "$H/generated/compose.$x.yaml"; then extra+=(-f "$H/generated/compose.$x.yaml"); fi
  done
  sudo docker compose --project-directory "$H" -f "$H/current/compose.yaml" "${extra[@]}" --env-file "$H/generated/compose.env" "$@"
}
kh() { dcompose exec -T knowledge-hub kh "$@" </dev/null; }
sql() { dcompose exec -T postgres psql -X -At -v ON_ERROR_STOP=1 -U postgres -d kh -c "$1" </dev/null; }
pages() { # page requests that reached a model server or the router so far (a log exists after its first)
  local n=0 f
  for f in "$STATE/model/pages.log" "$STATE/open/pages.log" "$STATE/router/router.log"; do
    if [ -f "$f" ]; then n=$((n + $(wc -l <"$f"))); fi
  done
  echo "$n"
}
mode() { printf '%s\n' "$1" >"$STATE/model/mode"; }
step() { echo "== $*"; }
fail() { echo "checkpoint 4: $*" >&2; exit 1; }
RESULTS="$WORK/results.jsonl"
record() { printf '%s\n' "$1" >>"$RESULTS"; } # one JSON object per finding, summarised at the end

on_exit() {
  rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "::group::enhancement services"
    dcompose ps --all || true
    dcompose logs --tail 200 knowledge-hub kh-convert-enhance kh-docvlm-gate || true
    docker logs --tail 50 kh-ci-model-proxy 2>&1 || true
    for c in kh-ci-model-server kh-ci-router kh-ci-open-model; do docker logs --tail 50 "$c" 2>&1 || true; done
    echo "::endgroup::"
  fi
  [ ! -x "$H/khctl" ] || khctl reset --yes >/dev/null 2>&1 || true
  docker rm -f kh-ci-model-proxy kh-ci-proxy-empty kh-ci-proxy-absent kh-ci-model-server kh-ci-open-model kh-ci-router >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  rm -rf "$PKI"
  exit "$rc"
}
trap on_exit EXIT

wait_for() { # wait_for <seconds> <description> <command...>: until the command succeeds
  local limit="$1" what="$2" start
  shift 2
  start=$(date +%s)
  until "$@"; do
    [ $(($(date +%s) - start)) -lt "$limit" ] || fail "timed out after ${limit}s: $what"
    sleep 5
  done
}

# deployment <python statements on d, the parsed fixture>: write $H/deployment.yaml from the fixture, changed
deployment() {
  docker run --rm -i --network none --entrypoint python "$HUB_IMAGE" -c '
import sys, yaml
d = yaml.safe_load(sys.stdin)
e = d["converter"]["enhancement"]
exec(sys.argv[1])
sys.stdout.write(yaml.safe_dump(d, sort_keys=False))' "${1:-pass}" <"$FIXTURE" >"$WORK/deployment.yaml"
  sudo install -m 0600 -o root -g root "$WORK/deployment.yaml" "$H/deployment.yaml"
}
DIRECT='pass'
ROUTED="e.update(endpoint='$ROUTER', same_host=True, router='bifrost', router_provider='$PROVIDER', router_local_only=True, confidential_endpoints=['$ROUTER'], upstream={'endpoint': '$ENDPOINT', 'ca_file': '$H/pki/model-ca.pem'}); del e['ca_file']"
api_key() { # api_key <file in $PKI>: the key the gate sends (the next khctl setup gives it to the gate)
  sudo install -m 0400 -o 10001 -g 10001 "$PKI/$1" "$H/secrets/kh_docvlm_api_key"
}

# refused <name> <code> <pages before>: record a refusal and require that no page request was made
refused() {
  local now
  now="$(pages)"
  [ "$now" -eq "$3" ] || fail "$1: $(($now - $3)) page request(s) reached a model server"
  echo "refused: $1 ($2), no page request"
  record "{\"refusal\": \"$1\", \"code\": \"$2\", \"page_requests\": 0}"
}
gate_reason() { # the category of the gate's last readiness answer, from its log (status and category only)
  dcompose logs --no-log-prefix kh-docvlm-gate 2>/dev/null | sed -n 's/.*ready status=503 category=\([a-z0-9_]*\).*/\1/p' | tail -n 1
}
probe_state() { kh enhancement check --state | sed -n 's/^enhancement: //p' | tail -n 1; }

# --- the throwaway authority and keys ----------------------------------------------------------------------
step "a throwaway authority, a certificate for $MODEL_HOST, a wrong authority, the keys"
(
  cd "$PKI"
  umask 077
  authority() { # authority <name> <common name>: a self-signed authority that strict verifiers accept too
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 2 -subj "/CN=$2" \
      -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
      -keyout "$1.key" -out "$1.pem" 2>/dev/null
  }
  authority ca "kh-ci throwaway model authority"
  mv ca.pem model-ca.pem
  authority wrong "kh-ci wrong authority"
  mv wrong.pem wrong-ca.pem
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=$MODEL_HOST" \
    -keyout proxy.key -out proxy.csr 2>/dev/null
  printf '%s\n' "subjectAltName=IP:$MODEL_HOST" "extendedKeyUsage=serverAuth" "basicConstraints=critical,CA:FALSE" \
    "keyUsage=critical,digitalSignature" "subjectKeyIdentifier=hash" "authorityKeyIdentifier=keyid" >ext.cnf
  openssl x509 -req -in proxy.csr -CA model-ca.pem -CAkey ca.key -CAcreateserial -days 2 -extfile ext.cnf \
    -out proxy.pem 2>/dev/null
  openssl rand -hex 32 >model.key  # the proxy's key: the gate's on the direct route, the router's upstream key
  openssl rand -hex 32 >router.key # the router's key for the gate, limited to one provider and model
  "$ROOT/deploy/model-host/check-key" model.key # the alphabet Caddy's header matcher reads exactly (no `*`)
  "$ROOT/deploy/model-host/check-key" router.key
)

# --- the images -------------------------------------------------------------------------------------------
if [ -n "${KH_CI_IMAGE:-}" ]; then docker pull "$HUB_IMAGE"; else docker buildx build -q --load -t "$HUB_IMAGE" "$ROOT"; fi
docker image inspect "$HUB_IMAGE" >/dev/null || fail "the hub image $HUB_IMAGE is missing"
docker image inspect "$CONVERTER_IMAGE" >/dev/null || fail "the converter image $CONVERTER_IMAGE is missing"
docker pull -q "$CADDY_IMAGE"

# --- the model machine ------------------------------------------------------------------------------------
step "the model machine: TLS proxy on $MODEL_HOST, model server on its loopback address"
docker network create --subnet 10.213.7.0/24 --gateway "$MODEL_HOST" "$NET" >/dev/null
docker run -d --name kh-ci-model-proxy --network "$NET" \
  -p "$MODEL_HOST:8443:8443" -p "$MODEL_HOST:8444:8443" \
  -e MODEL_HOST_ADDRESS="$MODEL_HOST" -e MODEL_HOST_CERT=/certs/proxy.pem -e MODEL_HOST_CERT_KEY=/certs/proxy.key \
  -e MODEL_HOST_KEY_FILE=/certs/model.key \
  -v "$ROOT/deploy/model-host/Caddyfile:/etc/caddy/Caddyfile:ro" -v "$PKI:/certs:ro" "$CADDY_IMAGE" >/dev/null
fake() { # fake <name> <docker options...> -- <fake_model_server.py arguments...>
  local name="$1" opts=()
  shift
  while [ "$1" != "--" ]; do opts+=("$1"); shift; done
  shift
  docker run -d --name "$name" --user 0 "${opts[@]}" -v "$ROOT/scripts/fake_model_server.py:/srv/fake.py:ro" \
    --entrypoint python "$HUB_IMAGE" /srv/fake.py "$@" >/dev/null
}
fake kh-ci-model-server --network container:kh-ci-model-proxy -v "$STATE/model:/state" -- \
  serve --bind 127.0.0.1 --port 8000 --model "$MODEL" --state /state
printf 'header = "Authorization: Bearer %s"\n' "$(cat "$PKI/model.key")" >"$PKI/curl-key.cfg"
status() { curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$@" || true; }
proxy_serves() { [ "$(status --cacert "$PKI/model-ca.pem" -K "$PKI/curl-key.cfg" "https://$MODEL_HOST:8443/v1/models")" = 200 ]; }
wait_for 60 "the TLS proxy" proxy_serves
[ "$(status --cacert "$PKI/model-ca.pem" "https://$MODEL_HOST:8443/v1/models")" = 401 ] || fail "the proxy served a request without the key"
[ "$(status "http://$MODEL_HOST:8443/v1/models")" = 400 ] || fail "the proxy answered plain text"
# one credential semantics (fix-9 A): the whole Authorization field must be "Bearer <key>", over HTTP/1.1 and
# HTTP/2; two fields never pass, whatever either of them holds
printf '%s\n' "header = \"Authorization: Bearer $(cat "$PKI/model.key")\"" 'header = "Authorization: Bearer x"' \
  >"$PKI/curl-two.cfg"
for proto in --http1.1 --http2; do
  [ "$(status "$proto" --cacert "$PKI/model-ca.pem" -K "$PKI/curl-key.cfg" "https://$MODEL_HOST:8443/v1/models")" = 200 ] \
    || fail "the proxy refused the key over $proto"
  [ "$(status "$proto" --cacert "$PKI/model-ca.pem" -K "$PKI/curl-two.cfg" "https://$MODEL_HOST:8443/v1/models")" = 401 ] \
    || fail "the proxy served two Authorization fields over $proto"
  [ "$(status "$proto" --cacert "$PKI/model-ca.pem" -H "Authorization: Bearer " "https://$MODEL_HOST:8443/v1/models")" = 401 ] \
    || fail "the proxy served an empty key over $proto"
done
# a key file that is empty or absent: no request passes, also not an empty key or two fields of which one is empty
: >"$PKI/empty.key"
for kind in empty absent; do
  docker run -d --name "kh-ci-proxy-$kind" --network "$NET" -p "$MODEL_HOST:$([ $kind = empty ] && echo 8445 || echo 8446):8443" \
    -e MODEL_HOST_ADDRESS="$MODEL_HOST" -e MODEL_HOST_CERT=/certs/proxy.pem -e MODEL_HOST_CERT_KEY=/certs/proxy.key \
    -e MODEL_HOST_KEY_FILE="/certs/$kind.key" \
    -v "$ROOT/deploy/model-host/Caddyfile:/etc/caddy/Caddyfile:ro" -v "$PKI:/certs:ro" "$CADDY_IMAGE" >/dev/null
done
for port in 8445 8446; do
  up() { [ "$(status --cacert "$PKI/model-ca.pem" "https://$MODEL_HOST:$port/v1/models")" = 401 ]; }
  wait_for 60 "the TLS proxy on $port" up
  for proto in --http1.1 --http2; do
    for auth in "Authorization: Bearer " "Authorization: Bearer" "Authorization:"; do
      [ "$(status "$proto" --cacert "$PKI/model-ca.pem" -H "$auth" "https://$MODEL_HOST:$port/v1/models")" = 401 ] \
        || fail "the proxy with an empty or absent key file served '$auth' over $proto ($port)"
    done
    [ "$(status "$proto" --cacert "$PKI/model-ca.pem" -H "Authorization: Bearer " -H "Authorization: Bearer x" \
      "https://$MODEL_HOST:$port/v1/models")" = 401 ] \
      || fail "the proxy with an empty or absent key file served two Authorization fields over $proto ($port)"
  done
done
docker rm -f kh-ci-proxy-empty kh-ci-proxy-absent >/dev/null
[ "$(pages)" -eq 0 ] || fail "a model listing counted as a page"
record '{"model_host": {"tls": true, "without_key": 401, "plain_text": 400, "two_fields": 401, "empty_or_absent_key_file": 401}}'

# --- the stack with the enhancement on the direct route ---------------------------------------------------
step "install the stack with the enhancement on the direct route"
sudo install -d -m 0755 -o root -g root "$H" "$H/pki"
docker run --rm "$HUB_IMAGE" distribution export | sudo tar -x --no-overwrite-dir -C "$H"
sudo install -m 0644 -o root -g root "$PKI/model-ca.pem" "$H/pki/model-ca.pem"
sudo install -m 0644 -o root -g root "$PKI/wrong-ca.pem" "$H/pki/wrong-ca.pem"
sudo install -d -m 0700 -o root -g root "$H/secrets"
api_key model.key
deployment "$DIRECT"
cp "$ROOT/tests/fixtures/distribution/kh.ci.yaml" "$WORK/kh.yaml"
cat >>"$WORK/kh.yaml" <<'YAML'
  ci-enhance:
    group: all
    kind: document
    sources: [ci-enhance]
    content_types: [application/pdf, image/png]
    authority: reference
    max_authority: reference
    publish: auto
    on_update: publish
    processing: native-standard
    enhancement:
      mode: on_request
      profile: granite-full
      provisional: allow
      promotion: review
      auto_requires: [source_text_layer, no_form_controls]
YAML
sudo install -d -m 0750 -o 10001 -g 10001 "$H/config"
sudo install -m 0640 -o 10001 -g 10001 "$WORK/kh.yaml" "$H/config/kh.yaml"
khctl config check
khctl setup

check_passes() { # check_passes <route> <expected line>: khctl enhancement check passes the probe on the route
  local out
  out="$(khctl enhancement check --by "$BY" 2>&1)" || { echo "$out"; fail "khctl enhancement check failed on $1"; }
  echo "$out"
  grep -qx "$2" <<<"$out" || fail "the probe did not pass on $1"
  [ "$(probe_state)" = ready ] || fail "the route is not ready after the check on $1"
}
step "khctl enhancement check on the direct route"
before="$(pages)"
check_passes "the direct route" "enhancement: probe passed (ok)"
[ "$(pages)" -gt "$before" ] || fail "the probe reached no model server"
record '{"route": "direct", "check": "passed"}'

# --- the two synthetic originals --------------------------------------------------------------------------
step "the synthetic PDF and the PNG of the stage self-test"
cp "$ROOT/src/kh_convert/selftest.pdf" "$WORK/synthetic.pdf"
docker run --rm --network none --entrypoint python "$CONVERTER_IMAGE" -c \
  'import sys; from kh_convert.selftest_stages import make_png; sys.stdout.buffer.write(make_png())' >"$WORK/synthetic.png"
into_hub() { # into_hub <file> <path in the hub container>: through stdin (/tmp there is a tmpfs, the rest read-only)
  dcompose exec -T knowledge-hub python -c 'import sys; open(sys.argv[1], "wb").write(sys.stdin.buffer.read())' "$2" <"$1"
}
into_hub "$WORK/synthetic.pdf" /tmp/synthetic.pdf
into_hub "$WORK/synthetic.png" /tmp/synthetic.png
kh key create --group all --tools upload,sync_document --name ci-enhance --policy ci-enhance --out /tmp/ci-enhance.key >/dev/null
ingest() { # ingest <file in the hub container> <content type> <title>: prints the document id
  dcompose exec -T knowledge-hub python - "$@" <<'PY'
import asyncio, json, sys, urllib.request
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

path, content_type, title = sys.argv[1:4]
key = next(l.split(": ", 1)[1].strip() for l in open("/tmp/ci-enhance.key") if l.startswith("key: "))
data = open(path, "rb").read()
req = urllib.request.Request("http://127.0.0.1:8080/ingest/upload", data=data, method="POST", headers={
    "Authorization": f"Bearer {key}", "Content-Type": content_type, "X-KH-Source": "ci-enhance",
    "Content-Length": str(len(data))})
upload = json.load(urllib.request.urlopen(req, timeout=60))["upload"]

async def sync() -> str:
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {key}"}, timeout=60) as http:
        async with streamable_http_client("http://127.0.0.1:8080/mcp", http_client=http) as (read, write, *_):
            async with ClientSession(read, write) as session:
                await session.initialize()
                out = await session.call_tool("sync_document", {
                    "source": "ci-enhance", "source_ref": path.rsplit("/", 1)[1], "title": title,
                    "content_type": content_type, "upload": upload, "body": ""})
                if out.is_error:
                    raise SystemExit(f"sync_document failed: {out.content}")
                value = out.structured_content or json.loads(out.content[0].text)
                return value["id"]

print(asyncio.run(sync()).removeprefix("doc:"))
PY
}
PDF_DOC="$(ingest /tmp/synthetic.pdf application/pdf "Synthetic enhancement PDF" | tr -d '\r\n')"
PNG_DOC="$(ingest /tmp/synthetic.png image/png "Synthetic enhancement PNG" | tr -d '\r\n')"
echo "documents: pdf $PDF_DOC, png $PNG_DOC"
native_done() {
  [ "$(sql "SELECT count(*) FROM kh.recognitions WHERE document_id = '$1' AND kind = 'native' AND state = 'succeeded'")" -ge 1 ]
}
wait_for 1800 "the native recognition of the PDF" native_done "$PDF_DOC"
wait_for 1800 "the native recognition of the PNG" native_done "$PNG_DOC"

# Confidential pages: the group becomes local-only (kh.yaml and the database), so each page of these documents
# leaves only on an approved confidential route (3.10). It is marked after the feed, because the public /mcp
# refuses a key of a local-only group and this stack has no local instance.
step "mark the group of both documents local-only"
sed '/^  all:$/a\    local_only: true' "$WORK/kh.yaml" >"$WORK/kh.local.yaml"
grep -q "^    local_only: true" "$WORK/kh.local.yaml" || fail "the group was not marked in kh.yaml"
sudo install -m 0640 -o 10001 -g 10001 "$WORK/kh.local.yaml" "$H/config/kh.yaml"
khctl setup
[ "$(sql "SELECT local_only FROM kh.groups WHERE name = 'all'")" = t ] || fail "the database does not mark the group"

request() { # request <document>: the id of its enhancement row (retries while the profile is not resolved)
  local out start
  start=$(date +%s)
  while true; do
    out="$(kh enhancement request --document "doc:$1" --by "$BY" --json || true)"
    case "$out" in *'"id"'*) printf '%s' "$out" | python3 -c 'import json,sys; print(json.loads(sys.stdin.read().strip().splitlines()[-1])["id"])'; return 0 ;; esac
    [ $(($(date +%s) - start)) -lt 600 ] || fail "the enhancement request of $1 was refused: $out"
    sleep 10
  done
}
row() { sql "SELECT state || ' ' || coalesce(reason, '-') || ' ' || upstream || ' ' || coalesce(converter_child, '-') FROM kh.enhancements WHERE id = '$1'"; }
succeeded() {
  local r
  r="$(row "$1")"
  case "$r" in succeeded*) return 0 ;; failed* | cancelled*) fail "enhancement $1 ended: $r" ;; esac
  return 1
}

# --- a cancel during a slow answer ------------------------------------------------------------------------
step "a cancel during a slow answer of the model server"
mode slow
before="$(pages)"
PDF_ROW="$(request "$PDF_DOC")"
more_pages() { [ "$(pages)" -gt "$1" ]; }
wait_for 900 "a page request of the PDF at the model server" more_pages "$before"
kh enhancement cancel "$PDF_ROW" --by "$BY"
cancelled() {
  local st
  st="$(kh enhancement status --json | tail -n 1)"
  printf '%s' "$st" | python3 -c '
import json, sys
st, row = json.loads(sys.stdin.read()), sys.argv[1]
ok = st["converter_child"] == "terminated" and any(i["id"] == row for i in st["unconfirmed"]["items"])
sys.exit(0 if ok and st["running"] == 0 else 1)' "$PDF_ROW"
}
wait_for 300 "converter_child terminated and upstream unconfirmed after the cancel" cancelled
r="$(row "$PDF_ROW")"
case "$r" in "cancelled "*" unconfirmed terminated") ;; *) fail "the cancelled row is $r" ;; esac
echo "cancel: $r"
record '{"cancel_during_slow_answer": {"state": "cancelled", "upstream": "unconfirmed", "converter_child": "terminated"}}'
mode normal # the held answer returns at once; the next run gets full answers

# --- the synthetic PDF on the direct route ----------------------------------------------------------------
step "the enhancement of the synthetic PDF on the direct route"
kh enhancement retry "$PDF_ROW" --by "$BY"
wait_for 1800 "the enhancement of the PDF" succeeded "$PDF_ROW"
record "{\"route\": \"direct\", \"enhanced\": \"application/pdf\", \"row\": \"$PDF_ROW\"}"

# --- a changed endpoint after the check -------------------------------------------------------------------
step "a changed endpoint after the check"
deployment "e.update(endpoint='$MOVED', confidential_endpoints=['$MOVED'])"
khctl setup
before="$(pages)"
[ "$(probe_state)" = "probe needed" ] || fail "a changed endpoint kept the probe valid"
PNG_ROW="$(request "$PNG_DOC")"
reason_is() { case "$(row "$1")" in *" $2 "*) return 0 ;; esac; return 1; }
wait_for 600 "the refusal of the changed endpoint" reason_is "$PNG_ROW" probe_invalid
reason_is "$PNG_ROW" not_contacted || fail "the refused row reached the model server: $(row "$PNG_ROW")"
kh enhancement cancel "$PNG_ROW" --by "$BY" || true
refused changed_endpoint_after_check probe_invalid "$before"

# --- http to the other machine ----------------------------------------------------------------------------
for same in False True; do
  step "http to the other machine, same_host: $same"
  before="$(pages)"
  deployment "e.update(endpoint='http://$MODEL_HOST:8000/v1/chat/completions', confidential_endpoints=['http://$MODEL_HOST:8000/v1/chat/completions'], same_host=$same); del e['ca_file']"
  if out="$(khctl config check 2>&1)"; then fail "khctl config check took http to another machine"; fi
  grep -q "converter.enhancement.endpoint is refused (plaintext_route)" <<<"$out" ||
    { echo "$out"; fail "http to another machine was not refused with plaintext_route"; }
  # the gate itself refuses the address before it reads any file
  if out="$(docker run --rm --network none -e KHD_ENDPOINT="http://$MODEL_HOST:8000/v1/chat/completions" \
    -e KHD_SAME_HOST="$(printf '%s' "$same" | tr '[:upper:]' '[:lower:]')" --entrypoint python "$HUB_IMAGE" \
    -m knowledge_hub.docvlm_gate 2>&1)"; then fail "the gate started with http to another machine"; fi
  grep -q "plaintext_route" <<<"$out" || { echo "$out"; fail "the gate did not refuse with plaintext_route"; }
  refused "http_to_other_machine_same_host_$(printf '%s' "$same" | tr '[:upper:]' '[:lower:]')" plaintext_route "$before"
done

# --- a wrong authority ------------------------------------------------------------------------------------
step "a wrong authority"
deployment "e.update(ca_file='$H/pki/wrong-ca.pem')"
khctl setup
before="$(pages)"
if out="$(khctl enhancement check --by "$BY" 2>&1)"; then echo "$out"; fail "the probe passed with a wrong authority"; fi
echo "$out"
grep -q "probe failed (gate_not_ready)" <<<"$out" || fail "a wrong authority did not fail the probe"
[ "$(gate_reason)" = tls ] || fail "the gate did not report tls for a wrong authority: $(gate_reason)"
[ "$(probe_state)" = "probe needed" ] || fail "a failed probe left the route open"
refused wrong_authority tls "$before"

# --- a missing key ----------------------------------------------------------------------------------------
step "a missing key"
deployment "$DIRECT"
before="$(pages)"
sudo rm -f "$H/secrets/kh_docvlm_api_key"
if out="$(khctl setup 2>&1)"; then fail "khctl setup ran without the key"; fi
grep -q "secrets/kh_docvlm_api_key is missing or empty" <<<"$out" || { echo "$out"; fail "a missing key was not refused"; }
refused missing_key key_missing "$before"
api_key model.key

# --- the router route -------------------------------------------------------------------------------------
GW="$(docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}')"
router() { # router <upstream URL>: (re)start the router stand-in on the hub's machine
  docker rm -f kh-ci-router >/dev/null 2>&1 || true
  fake kh-ci-router --network host -v "$STATE/router:/state" -v "$PKI:/pki:ro" -- \
    router --bind "$GW" --port "$ROUTER_PORT" --model "$MODEL" --state /state --key-file /pki/router.key \
    --upstream "$1" --upstream-ca /pki/model-ca.pem --upstream-key-file /pki/model.key --provider "$PROVIDER"
  sleep 2
}
step "the router route: the stand-in on the hub's machine, the TLS proxy as its second hop"
router "$ENDPOINT"
api_key router.key
deployment "$ROUTED"
khctl setup
before="$(pages)"
check_passes "the router route" "enhancement: probe passed (ok, second hop ok)"
[ -s "$STATE/router/router.log" ] || fail "the probe did not pass the router"
record '{"route": "router", "check": "passed", "second_hop": "ok"}'

step "the enhancement of the PNG on the router route"
kh enhancement retry "$PNG_ROW" --by "$BY" || row "$PNG_ROW" # a row that is still queued is claimed again
wait_for 1800 "the enhancement of the PNG" succeeded "$PNG_ROW"
record "{\"route\": \"router\", \"enhanced\": \"image/png\", \"row\": \"$PNG_ROW\"}"

# --- a model server without a key check behind the router -------------------------------------------------
step "a model server without a key check behind the router"
openssl_open() {
  (
    cd "$PKI"
    umask 077
    openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj "/CN=$MODEL_HOST" \
      -keyout open.key -out open.csr 2>/dev/null
    openssl x509 -req -in open.csr -CA model-ca.pem -CAkey ca.key -CAcreateserial -days 2 -extfile ext.cnf \
      -out open.pem 2>/dev/null
  )
}
openssl_open
fake kh-ci-open-model --network "$NET" -p "$MODEL_HOST:9443:9443" -v "$STATE/open:/state" -v "$PKI:/pki:ro" -- \
  serve --bind 0.0.0.0 --port 9443 --model "$MODEL" --state /state --tls-cert /pki/open.pem --tls-key /pki/open.key
open_serves() { [ "$(status --cacert "$PKI/model-ca.pem" "$OPEN")" != 000 ]; }
wait_for 60 "the model server without a key check" open_serves
router "$OPEN"
deployment "$ROUTED; e['upstream']['endpoint'] = '$OPEN'"
khctl setup
before="$(pages)"
if out="$(khctl enhancement check --by "$BY" 2>&1)"; then echo "$out"; fail "the probe passed behind an unprotected model server"; fi
echo "$out"
grep -q "second hop key_not_required" <<<"$out" || fail "the second hop was not refused with key_not_required"
[ "$(gate_reason)" = upstream_key_not_required ] || fail "the gate was ready behind an unprotected model server: $(gate_reason)"
refused model_server_without_key_check key_not_required "$before"

# --- the database, for each candidate ---------------------------------------------------------------------
step "the assessment, the source facts and kh.auto_eligibility of each candidate"
candidate() { # one JSON object: the newest enhanced rendition of the document and what the database holds for it
  sql "
SELECT json_build_object(
  'document', rn.document_id, 'rendition', rn.id, 'rendition_state', rn.state, 'content_type', t.ct,
  'result_id', rec.result_id, 'newest_quality', (SELECT max(quality_version) FROM kh.required_checks),
  'required', (SELECT q.checks FROM kh.required_checks q
                WHERE q.quality_version = 2 AND q.content_type = t.ct AND q.pipeline = 'vlm'),
  'assessment', (SELECT json_build_object('quality_version', a.quality_version, 'applicable', a.applicable,
                          'outcome', a.outcome, 'compared', a.compared_result_id IS NOT NULL,
                          'checks', (SELECT json_agg(json_build_object('check', c.v ->> 'check',
                                                                       'outcome', c.v ->> 'outcome',
                                                                       'reason', c.v ->> 'reason'))
                                       FROM jsonb_array_elements(a.checks) c(v)))
                   FROM kh.assessments a WHERE a.rendition_id = rn.id AND a.quality_version = 2
                  ORDER BY a.created_at DESC LIMIT 1),
  'facts', (SELECT json_agg(json_build_object('fact', f.fact, 'version', f.version, 'current', fv.version,
                                              'state', f.state, 'reason', f.reason,
                                              'recognition', f.recognition_id = rec.id))
              FROM kh.source_facts f LEFT JOIN kh.fact_versions fv ON fv.fact = f.fact
             WHERE f.document_id = rn.document_id AND f.result_id = rec.result_id AND f.sha256 = rn.sha256),
  'auto_requires', (SELECT p.auto_requires FROM kh.documents d JOIN kh.policies p ON p.name = d.policy
                     WHERE d.id = rn.document_id),
  'eligibility', kh.auto_eligibility(rn.id))
  FROM kh.renditions rn JOIN kh.recognitions rec ON rec.id = rn.recognition_id
  CROSS JOIN LATERAL (SELECT min(v.content_type) AS ct FROM kh.document_revisions v
                       WHERE v.document_id = rn.document_id AND v.sha256 = rn.sha256) t
 WHERE rec.kind = 'enhanced' AND rn.document_id = '$1'
 ORDER BY rn.created_at DESC LIMIT 1"
}
judge() { # judge <candidate JSON>: prints the summary of the candidate, exits 1 with the first unmet requirement
  python3 - "$1" <<'PY'
import json
import sys

c = json.loads(sys.argv[1])
FIXED = {"recognition_incomplete", "not_passed", "evidence_missing", "evidence_stale", "finding_open",
         "difference_unresolved", "verification_required", "person_decided", "outdated"}
# what the answer of the fake model can explain: a reading that differs from the page and from the native one
EXPLAINED = {"not_passed", "finding_open", "difference_unresolved"}
FACTS = ("source_text_layer", "no_form_controls")


def need(ok: bool, text: str) -> None:
    if not ok:
        sys.exit(f"{c.get('content_type')}: {text}")


a, required = c["assessment"], c["required"] or []
need(a is not None, "no assessment of quality version 2")
need(c["newest_quality"] == 2 and a["quality_version"] == 2, "not the newest quality version")
need(len(required) > 0, "kh.required_checks names no check for the vlm pipeline")
lacking = sorted(set(required) - set(a["applicable"]))
need(not lacking, f"applicable lacks {lacking}")
checks = a["checks"] or []
outcomes = {x["check"]: x["outcome"] for x in checks}
missing = [k for k in required if k not in outcomes]
need(not missing, f"checks missing: {missing}")
not_run = {x["check"]: x["reason"] for x in checks if x["check"] in required and x["outcome"] == "not_run"}
need(not not_run, f"checks not run: {not_run}")
facts = {}
for f in c["facts"] or []:
    if f["version"] == f["current"] and f["recognition"]:
        need(f["fact"] not in facts, f"two rows of {f['fact']}")
        facts[f["fact"]] = f
need(set(FACTS) <= set(facts), f"source facts missing: {sorted(set(FACTS) - set(facts))}")
if c["content_type"] == "image/png":
    f = facts["source_text_layer"]
    need((f["state"], f["reason"]) == ("disproven", "raster_source"), f"source_text_layer of the PNG is {f}")
codes = list(c["eligibility"])
need(list(c["auto_requires"]) == list(FACTS), f"the policy asks for {c['auto_requires']}")
unexplained = sorted((set(codes) & FIXED) - EXPLAINED)
need(not unexplained, f"fixed conditions the fake answer does not explain: {unexplained} of {codes}")
need(not (set(codes) - FIXED - set(FACTS)), f"unknown conditions: {codes}")
for name in FACTS:
    state = facts[name]["state"]
    need((name in codes) == (state != "confirmed"), f"{name} is {state} but eligibility names {codes}")
print(json.dumps({"candidate": {
    "content_type": c["content_type"], "rendition_state": c["rendition_state"], "quality_version": 2,
    "outcome": a["outcome"], "checks": {k: outcomes[k] for k in required},
    "facts": {k: f"{facts[k]['state']}:{facts[k]['reason']}" for k in FACTS}, "eligibility": codes}},
    sort_keys=True))
PY
}
assessed() { # the candidate has an assessment of quality version 2 and source facts
  candidate "$1" | python3 -c 'import json,sys; t=sys.stdin.read().strip(); c=json.loads(t) if t else {}; sys.exit(0 if c.get("assessment") and c.get("facts") else 1)'
}
for doc in "$PDF_DOC" "$PNG_DOC"; do
  wait_for 900 "the assessment of the candidate of $doc" assessed "$doc"
  c="$(candidate "$doc")"
  [ -n "$c" ] || fail "no candidate for $doc"
  summary="$(judge "$c")" || { echo "$c"; fail "the candidate of $doc does not meet the requirements"; }
  echo "$summary"
  record "$summary"
done

python3 - "$RESULTS" <<'PY' | tee "$OUT"
import json, sys
rows = [json.loads(line) for line in open(sys.argv[1], encoding="utf-8") if line.strip()]
print(json.dumps({"checkpoint_enhancement": {
    "refusals": {r["refusal"]: r["code"] for r in rows if "refusal" in r},
    "routes": sorted({r["route"] for r in rows if "route" in r}),
    "cancel": next(r["cancel_during_slow_answer"] for r in rows if "cancel_during_slow_answer" in r),
    "model_host": next(r["model_host"] for r in rows if "model_host" in r),
    "candidates": [r["candidate"] for r in rows if "candidate" in r],
}}, sort_keys=True))
PY
echo "checkpoint 4: ok"
