r"""Download the models of the kh-convert image as convert/models.json lists them (plan 163, 3.6, 3.13).

Standard library and huggingface_hub. The build calls it once: every listed file is fetched by repository and
commit, its size and SHA-256 are checked, and the result is written with an inventory manifest. Any difference
fails the build: a wrong size or hash, a revision that is not a 40 character commit, an unsafe path, or a file
in the target folders that the manifest does not list. Entries with use "external" (Granite Docling V2) have
no files; they run on the model server, not in the image.

    python fetch_models.py --manifest models.json --models /opt/kh-convert/models \
        --tessdata /opt/kh/tessdata-best

Hugging Face models go to <models>/<owner>--<name>/<path>, the folder name Docling looks for. Files of a
github.com repository go to the tessdata folder; a leading "tessdata/" of the path is dropped, so the TSV
configuration lands in <tessdata>/configs/tsv.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path, PurePosixPath

REVISION = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
GITHUB = "github.com/"
INVENTORY = "inventory.json"

Download = Callable[[str, str, str, Path], None]  # repo_id, revision, path, target file


class FetchError(Exception):
    pass


def load(path: Path) -> list[dict]:
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise FetchError("the manifest is not a list")
    for entry in entries:
        check_entry(entry)
    return entries


def check_entry(entry: object) -> None:
    if not isinstance(entry, dict) or set(entry) != {"repo_id", "revision", "files", "use"}:
        raise FetchError(f"entry needs exactly repo_id, revision, files, use: {entry!r}")
    repo = entry["repo_id"]
    if not isinstance(repo, str) or not repo:
        raise FetchError("repo_id is empty")
    if not isinstance(entry["revision"], str) or not REVISION.fullmatch(entry["revision"]):
        raise FetchError(f"{repo}: revision is not a 40 character commit: {entry['revision']!r}")
    files = entry["files"]
    if not isinstance(files, list) or (entry["use"] != "external" and not files):
        raise FetchError(f"{repo}: files must list the files of a model that is not external")
    if entry["use"] == "external" and files:
        raise FetchError(f"{repo}: an external model has no files")
    for item in files:
        if not isinstance(item, dict) or set(item) != {"path", "sha256", "size"}:
            raise FetchError(f"{repo}: a file needs exactly path, sha256, size: {item!r}")
        path = PurePosixPath(str(item["path"]))
        if path.is_absolute() or ".." in path.parts or not path.parts or str(path) != item["path"]:
            raise FetchError(f"{repo}: unsafe path {item['path']!r}")
        if not SHA256.fullmatch(str(item["sha256"])):
            raise FetchError(f"{repo}/{item['path']}: sha256 is not 64 lowercase hex characters")
        if not isinstance(item["size"], int) or isinstance(item["size"], bool) or item["size"] < 0:
            raise FetchError(f"{repo}/{item['path']}: size is not a number")


def target_of(entry: dict, path: str, models: Path, tessdata: Path) -> Path:
    repo = entry["repo_id"]
    if repo.startswith(GITHUB):
        return tessdata / (path[len("tessdata/") :] if path.startswith("tessdata/") else path)
    return models / repo.replace("/", "--") / path


def digest(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
            size += len(block)
    return h.hexdigest(), size


def fetch(manifest: Path, models: Path, tessdata: Path, download: Download) -> dict:
    """Download, verify and inventory; returns the inventory. Raises FetchError on any difference."""
    entries = load(manifest)
    expected: dict[Path, tuple[dict, dict]] = {}
    for entry in entries:
        for item in entry["files"]:
            target = target_of(entry, item["path"], models, tessdata)
            if target in expected:
                raise FetchError(f"two files go to {target}")
            expected[target] = (entry, item)
    for target, (entry, item) in expected.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        download(entry["repo_id"], entry["revision"], item["path"], target)
        if not target.is_file():
            raise FetchError(f"{entry['repo_id']}/{item['path']}: not downloaded")
        sha, size = digest(target)
        if size != item["size"]:
            raise FetchError(f"{entry['repo_id']}/{item['path']}: size {size}, expected {item['size']}")
        if sha != item["sha256"]:
            raise FetchError(f"{entry['repo_id']}/{item['path']}: sha256 {sha}, expected {item['sha256']}")
    for root in (models, tessdata):
        for found in sorted(root.rglob("*")) if root.is_dir() else []:
            if found.is_file() and found not in expected and found != models / INVENTORY:
                raise FetchError(f"extra file not in the manifest: {found}")
    inventory = {
        "schema": 1,
        "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "models": [
            {
                "repo_id": e["repo_id"],
                "revision": e["revision"],
                "use": e["use"],
                "files": [{"path": i["path"], "sha256": i["sha256"], "size": i["size"]} for i in e["files"]],
            }
            for e in entries
        ],
    }
    models.mkdir(parents=True, exist_ok=True)
    (models / INVENTORY).write_text(json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return inventory


def download_real(repo_id: str, revision: str, path: str, target: Path) -> None:
    if repo_id.startswith(GITHUB):
        url = f"https://raw.githubusercontent.com/{repo_id[len(GITHUB) :]}/{revision}/{path}"
        with urllib.request.urlopen(url, timeout=120) as response, target.open("wb") as out:  # noqa: S310
            while block := response.read(1 << 20):
                out.write(block)
        return
    from huggingface_hub import hf_hub_download

    with tempfile.TemporaryDirectory() as scratch:  # the hub's metadata files stay out of the model folders
        got = hf_hub_download(repo_id=repo_id, filename=path, revision=revision, local_dir=scratch)
        shutil.move(got, target)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--tessdata", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        fetch(args.manifest, args.models, args.tessdata, download_real)
    except FetchError as error:
        print(f"fetch_models: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
