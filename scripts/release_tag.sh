#!/usr/bin/env bash
# Point REPO:TAG at REPO@DIGEST (plan 121). immutable: an existing tag must already point at DIGEST.
# movable: an existing tag is moved. Prints what it did; exits 1 on any mismatch.
set -euo pipefail
[ $# -eq 4 ] || { echo "usage: release_tag.sh REPO TAG DIGEST immutable|movable" >&2; exit 2; }
repo="$1"; tag="$2"; digest="$3"; mode="$4"
case "$mode" in immutable | movable) ;; *) echo "release_tag.sh: mode must be immutable or movable" >&2; exit 2 ;; esac
printf '%s\n' "$digest" | grep -Eq '^sha256:[0-9a-f]{64}$' || { echo "release_tag.sh: $digest is not a digest" >&2; exit 2; }
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
current() {
  if docker buildx imagetools inspect "$repo:$tag" --format '{{json .Manifest}}' >"$tmp/m.json" 2>"$tmp/err"; then
    python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["digest"])' "$tmp/m.json"
  elif grep -Fq -- "$repo:$tag: not found" "$tmp/err" || grep -Eq "(manifest unknown|name unknown)" "$tmp/err"; then
    echo ""
  else
    cat "$tmp/err" >&2; exit 1
  fi
}
now="$(current)"
if [ "$now" = "$digest" ]; then echo "$repo:$tag already points at $digest"; exit 0; fi
if [ -n "$now" ] && [ "$mode" = immutable ]; then
  echo "$repo:$tag points at $now, not $digest: refusing to move it" >&2; exit 1
fi
docker buildx imagetools create --prefer-index=false -t "$repo:$tag" "$repo@$digest"
after="$(current)"
[ "$after" = "$digest" ] || { echo "$repo:$tag points at $after after tagging, expected $digest" >&2; exit 1; }
echo "$repo:$tag -> $digest"
