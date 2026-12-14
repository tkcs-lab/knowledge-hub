#!/usr/bin/env python3
"""Release pin check (plan 118, 3.12). Stdlib only.

Prints one line per problem and exits 1, else prints `release pins: ok`.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = Path("src/knowledge_hub/distribution/converter.lock.json")
INIT = Path("src/kh_convert/__init__.py")
REQUIREMENTS = Path("convert/requirements.txt")


def _inputs_hash(root: Path) -> str:
    spec = importlib.util.spec_from_file_location(
        "convert_inputs_hash", root / "scripts" / "convert_inputs_hash.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module.compute())


def problems(root: Path) -> list[str]:
    root = Path(root)
    lock = json.loads((root / LOCK).read_text(encoding="utf-8"))
    found: list[str] = []
    digest = lock.get("digest")
    if digest is None:
        found.append("converter digest is null: publish the converter and pin it")
    elif not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        found.append("converter digest is not sha256:<64 hex>")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', (root / INIT).read_text(encoding="utf-8"), re.M)
    version = match.group(1) if match else "unknown"
    if lock.get("version") != version:
        found.append(
            f"converter lock version {lock.get('version')} differs from kh_convert.__version__ {version}"
        )
    if lock.get("inputs_sha256") != _inputs_hash(root):
        found.append("converter inputs changed: bump kh_convert.__version__ and the lock file")
    pin = re.search(r"^docling-slim==(\S+)", (root / REQUIREMENTS).read_text(encoding="utf-8"), re.M)
    pinned = pin.group(1) if pin else "unpinned"
    if lock.get("docling") != pinned:
        found.append(
            f"converter lock docling {lock.get('docling')} differs from convert/requirements.txt {pinned}"
        )
    return found


def main() -> int:
    found = problems(ROOT)
    if found:
        print("\n".join(found))
        return 1
    print("release pins: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
