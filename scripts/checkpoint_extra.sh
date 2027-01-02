#!/usr/bin/env bash
# FIX5-DIAG (temporary, plan 163 fix-5): the stage self-test with three OCR data set-ups, fault detail on.
set -uo pipefail
image="${KH_CHECKPOINT_IMAGE:-kh-convert:checkpoint}"
sysdir="$(docker run --rm --network none --entrypoint sh "$image" -c 'ls -d /usr/share/tesseract-ocr/*/tessdata | head -n1')"
echo "FIX5-DIAG system tessdata: $sysdir"
docker run --rm --network none --entrypoint sh "$image" -c "tesseract --version; ls -l $sysdir /opt/kh/tessdata-best"
run() {
  local name="$1"; shift
  echo "FIX5-DIAG variant $name: begin"
  docker run --rm --network none -e KH_SELFTEST_DETAIL=1 "$@" --entrypoint python "$image" -m kh_convert.selftest --stages \
    | sed "s/^/FIX5-DIAG[$name] /"
  echo "FIX5-DIAG variant $name: end"
}
run best
run sysrec -e KH_DIAG_RECOGNIZE_SYSTEM_DATA=1
run sysall -e KH_DIAG_RECOGNIZE_SYSTEM_DATA=1 -e "KHC_TESSDATA_PATH=$sysdir"
