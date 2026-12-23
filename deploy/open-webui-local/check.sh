#!/usr/bin/env bash
# Egress check (plan 128, 3.8): run on the host, probes from inside the
# open-webui container. Exit 0 only if the two destinations connect and
# every other probe fails.
set -u
cd "$(dirname "$0")"
ENV_FILE="${ENV_FILE:-env}"
set -a
# shellcheck disable=SC1090
. "./$ENV_FILE"
set +a
: "${HUB_PRIVATE_HOST:?HUB_PRIVATE_HOST is not set}"
: "${HUB_PUBLIC_HOST:?HUB_PUBLIC_HOST is not set}"
: "${HUB_UPSTREAM:?HUB_UPSTREAM is not set}"
if [ "$HUB_UPSTREAM" = "$HUB_PRIVATE_HOST" ]; then
  echo "check: HUB_UPSTREAM must differ from HUB_PRIVATE_HOST (the alias resolves to the gateway itself)"
  exit 1
fi
COMPOSE=(docker compose --env-file "$ENV_FILE" --env-file secrets.env)

probe() { # host port -> 0 when the TCP connection opens
  "${COMPOSE[@]}" exec -T open-webui python3 -c '
import socket, sys
s = socket.socket()
s.settimeout(5)
try:
    s.connect((sys.argv[1], int(sys.argv[2])))
except Exception:
    sys.exit(1)
' "$1" "$2" >/dev/null 2>&1
}

fail=0
for target in "gateway 11434" "$HUB_PRIVATE_HOST 443"; do
  if probe $target; then echo "ok    reaches $target"; else echo "FAIL  cannot reach $target"; fail=1; fi
done
# A real, verified HTTPS request through the gateway to the hub.
if "${COMPOSE[@]}" exec -T open-webui python3 -c '
import sys, urllib.request
r = urllib.request.urlopen("https://" + sys.argv[1] + "/.well-known/oauth-authorization-server", timeout=10)
sys.exit(0 if r.status == 200 else 1)
' "$HUB_PRIVATE_HOST" >/dev/null 2>&1; then
  echo "ok    https://$HUB_PRIVATE_HOST/.well-known/oauth-authorization-server verified"
else
  echo "FAIL  https://$HUB_PRIVATE_HOST/.well-known/oauth-authorization-server (forward or certificate)"; fail=1
fi
for target in "1.1.1.1 443" "8.8.8.8 53" "api.openai.com 443" "huggingface.co 443" "github.com 443" "$HUB_PUBLIC_HOST 443"; do
  if probe $target; then echo "FAIL  reaches $target"; fail=1; else echo "ok    blocked $target"; fi
done
if [ "$fail" -ne 0 ]; then
  echo "check: failed"
  exit 1
fi
echo "check: ok"
