#!/usr/bin/env bash
# Egress check (plan 128, 3.8): run on the host, probes from inside the
# open-webui container. Exit 0 only if the two destinations connect and
# every other probe fails.
set -euo pipefail
cd "$(dirname "$0")"
ENV_FILE="${ENV_FILE:-env}"

# The env file is data (KEY=VALUE lines, # comments), never shell code: the last line of a name wins and
# one pair of surrounding quotes is dropped.
env_value() { # name -> value, empty when the name is absent
  local line value=""
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in "$1="*) value="${line#*=}" ;; esac
  done < "./$ENV_FILE"
  case "$value" in
    \"*\") value="${value:1:${#value}-2}" ;;
    \'*\') value="${value:1:${#value}-2}" ;;
  esac
  printf '%s' "$value"
}
HUB_PRIVATE_HOST="$(env_value HUB_PRIVATE_HOST)"
HUB_PUBLIC_HOST="$(env_value HUB_PUBLIC_HOST)"
HUB_UPSTREAM="$(env_value HUB_UPSTREAM)"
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

http_ok() { # url -> 0 when a GET answers 200
  "${COMPOSE[@]}" exec -T open-webui python3 -c '
import sys, urllib.request
try:
    r = urllib.request.urlopen(sys.argv[1], timeout=10)
except Exception:
    sys.exit(1)
sys.exit(0 if r.status == 200 else 1)
' "$1" >/dev/null 2>&1
}

resolves() { # name -> 0 when getaddrinfo finds an address
  "${COMPOSE[@]}" exec -T open-webui python3 -c '
import socket, sys
try:
    socket.getaddrinfo(sys.argv[1], 443)
except OSError:
    sys.exit(1)
' "$1" >/dev/null 2>&1
}

fail=0
reaches() { # host port: must connect
  if probe "$1" "$2"; then echo "ok    reaches $1 $2"; else echo "FAIL  cannot reach $1 $2"; fail=1; fi
}
blocked() { # host port: must not connect
  if probe "$1" "$2"; then echo "FAIL  reaches $1 $2"; fail=1; else echo "ok    blocked $1 $2"; fi
}
reaches gateway 11434
reaches "$HUB_PRIVATE_HOST" 443
# nginx listens whether or not Ollama runs: a real answer from the model host proves the forward.
OLLAMA_VERSION_URL="http://gateway:11434/api/version"
if http_ok "$OLLAMA_VERSION_URL"; then
  echo "ok    $OLLAMA_VERSION_URL answers 200"
else
  echo "FAIL  $OLLAMA_VERSION_URL (is Ollama running behind the gateway?)"; fail=1
fi
# A real, verified HTTPS request through the gateway to the hub.
HUB_METADATA_URL="https://$HUB_PRIVATE_HOST/.well-known/oauth-authorization-server"
if http_ok "$HUB_METADATA_URL"; then
  echo "ok    $HUB_METADATA_URL verified"
else
  echo "FAIL  $HUB_METADATA_URL (forward or certificate)"; fail=1
fi
blocked 1.1.1.1 443
blocked 8.8.8.8 53
blocked api.openai.com 443
blocked huggingface.co 443
blocked github.com 443
blocked "$HUB_PUBLIC_HOST" 443
# The name must not even resolve: a lookup that leaves the network is a leak of its own.
if resolves api.openai.com; then echo "FAIL  resolves api.openai.com"; fail=1; else echo "ok    api.openai.com does not resolve"; fi
if [ "$fail" -ne 0 ]; then
  echo "check: failed"
  exit 1
fi
echo "check: ok"
