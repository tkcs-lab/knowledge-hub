"""Image self-test: convert the bundled PDF through the server's child path (plan 111, 3.8).

Run as ``python -m kh_convert.selftest`` (CI: ``docker run --network none --entrypoint python``). Exits 0 and
prints ``selftest: ok``, the /v1/info JSON and the peak resident memory, or exits with a message.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from kh_convert import server, worker
from kh_convert.chunks import tokenizer_dir
from kh_convert.settings import DEFAULT_ARTIFACTS_PATH

PDF = Path(__file__).with_name("selftest.pdf")
OPTIONS = {"timeout": 600, "max_pages": 10, "max_tokens": 512, "ocr_lang": "eng+hun"}
MEMORY_BYTES = 6442450944


def run() -> int:
    artifacts = Path(os.environ.get("KHC_ARTIFACTS_PATH") or DEFAULT_ARTIFACTS_PATH)
    if not tokenizer_dir(artifacts).is_dir():
        return fail(f"tokenizer folder missing: {tokenizer_dir(artifacts)}")
    args = (PDF.read_bytes(), "application/pdf", OPTIONS, str(artifacts))
    result = server.run_child(worker.convert, args, MEMORY_BYTES, OPTIONS["timeout"] + 30)
    if result.get("status") != "success":
        return fail(f"status {result.get('status')!r}: {result.get('errors')}")
    if "őrző" not in result.get("markdown", ""):
        return fail("the Hungarian text őrző is missing from the markdown")
    if not result.get("chunks"):
        return fail("no chunks were produced")
    print("selftest: ok")
    print(json.dumps(server.build_info(artifacts), ensure_ascii=False, sort_keys=True))
    print(f"peak resident memory: {result['stats']['peak_rss_bytes']} bytes")
    return 0


def fail(text: str) -> int:
    print(f"selftest: FAILED: {text}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(run())
