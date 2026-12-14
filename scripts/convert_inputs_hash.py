#!/usr/bin/env python3
"""Hash of everything that goes into the kh-convert image (plan 118, 3.7). Stdlib only.

No flag: print the hash. --write: store it in the lock file. --check: exit 1 when the lock file is stale.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "src" / "knowledge_hub" / "distribution" / "converter.lock.json"
FIXED = ("Dockerfile.convert", "convert/requirements.txt", "convert/requirements-torch.txt")
MESSAGE = "converter inputs changed: bump kh_convert.__version__ and the lock file"


def input_paths() -> list[str]:
    paths = list(FIXED)
    for f in (ROOT / "src" / "kh_convert").rglob("*"):
        if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc":
            paths.append(f.relative_to(ROOT).as_posix())
    return sorted(paths)


def compute() -> str:
    outer = hashlib.sha256()
    for rel in input_paths():
        digest = hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
        outer.update(f"{rel}\0{digest}\n".encode())
    return outer.hexdigest()


def main(argv: list[str]) -> int:
    value = compute()
    if "--write" in argv:
        lock = json.loads(LOCK.read_text(encoding="utf-8"))
        lock["inputs_sha256"] = value
        LOCK.write_text(json.dumps(lock, indent=1) + "\n", encoding="utf-8")
        return 0
    if "--check" in argv:
        lock = json.loads(LOCK.read_text(encoding="utf-8"))
        if lock.get("inputs_sha256") != value:
            print(MESSAGE, file=sys.stderr)
            return 1
        return 0
    print(value)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
