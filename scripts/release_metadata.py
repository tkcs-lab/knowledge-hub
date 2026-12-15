#!/usr/bin/env python3
"""Release metadata of the one release operation (plan 121). Stdlib only.

Subcommands: `check` (the source definitions), `fingerprint` (the converter inputs hash), `plan`
(version, fingerprint and repository for the release workflow), `write` (the generated, never
committed `release.json`), `verify-index`, `check-versions`, `product-versions` and `notes`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPONENTS = Path("src/knowledge_hub/distribution/components.json")
RELEASE = Path("src/knowledge_hub/distribution/release.json")
VERSION_FILE = Path("src/knowledge_hub/__init__.py")
VERSION_RE = re.compile(r'^__version__ = "(\d+\.\d+\.\d+)"$', re.M)
CONVERT_VERSION_FILE = Path("src/kh_convert/__init__.py")
CONVERT_VERSION_RE = re.compile(r'^__version__\s*=\s*"([^"]+)"', re.M)
REQUIREMENTS = Path("convert/requirements.txt")
DOCLING_RE = re.compile(r"^docling-slim==(\S+)", re.M)
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
LABEL = "org.tkcs.kh-convert.fingerprint"

CONVERTER_KEYS = {"build_epoch", "dockerfile", "docling", "inputs", "platforms", "repository"}


def _components(root: Path) -> dict:
    return json.loads((root / COMPONENTS).read_text(encoding="utf-8"))


def _input_files(root: Path, conv: dict) -> list[str]:
    found: set[str] = set()
    for pattern in conv["inputs"]:
        for path in sorted(root.glob(pattern)):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            found.add(path.relative_to(root).as_posix())
    return sorted(found)


def fingerprint(root: Path) -> str:
    root = Path(root)
    conv = _components(root)["converter"]
    h = hashlib.sha256()
    h.update(b"kh-convert-fingerprint/1\n")
    h.update(json.dumps(conv, sort_keys=True, separators=(",", ":")).encode() + b"\n")
    for rel in _input_files(root, conv):
        h.update(f"{rel}\0{hashlib.sha256((root / rel).read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()


def _copy_sources(dockerfile: str) -> list[str]:
    """Sources of every COPY line without --from (continuation lines joined)."""
    sources: list[str] = []
    for line in dockerfile.replace("\\\n", " ").splitlines():
        tokens = line.split()
        if not tokens or tokens[0].upper() != "COPY":
            continue
        args = tokens[1:]
        if any(t.startswith("--from") for t in args):
            continue
        sources.extend([t for t in args if not t.startswith("--")][:-1])
    return sources


def problems(root: Path) -> list[str]:
    root = Path(root)
    found: list[str] = []
    if (root / RELEASE).exists():
        found.append(f"release.json exists in the source tree: delete {RELEASE.as_posix()}")
    doc = _components(root)
    if doc.get("schema") != 1:
        found.append("components.json: schema must be 1")
    conv = doc.get("converter")
    if not isinstance(conv, dict) or set(conv) != CONVERTER_KEYS:
        found.append(
            "components.json: converter keys must be "
            "build_epoch, dockerfile, docling, inputs, platforms, repository"
        )
        return found
    platforms = conv["platforms"]
    if (
        not isinstance(platforms, list)
        or not platforms
        or not all(isinstance(p, str) and re.fullmatch(r"linux/[a-z0-9]+", p) for p in platforms)
        or len(set(platforms)) != len(platforms)
    ):
        found.append("components.json: platforms must be a non-empty list of linux/<arch>")
    repository = conv["repository"]
    if not isinstance(repository, str) or not re.fullmatch(
        r"ghcr\.io/tkcs-lab/[a-z0-9][a-z0-9._/-]*", repository
    ):
        found.append("components.json: repository must be ghcr.io/tkcs-lab/<name>")
    epoch = conv["build_epoch"]
    if not isinstance(epoch, int) or isinstance(epoch, bool) or epoch < 1:
        found.append("components.json: build_epoch must be a positive integer")
    inputs = conv["inputs"] if isinstance(conv["inputs"], list) else []
    files: set[str] = set()
    for pattern in inputs:
        matched = _input_files(root, {"inputs": [pattern]})
        if not matched:
            found.append(f"components.json: input {pattern} matches no file")
        files.update(matched)
    dockerfile = conv["dockerfile"]
    if dockerfile not in files:
        found.append(f"components.json: the dockerfile {dockerfile} is not an input")
    dockerfile_path = root / str(dockerfile)
    if dockerfile_path.is_file():
        for src in _copy_sources(dockerfile_path.read_text(encoding="utf-8")):
            prefix = src.rstrip("/") + "/"
            if src not in files and not any(f.startswith(prefix) for f in files):
                found.append(f"components.json: {dockerfile} COPY source {src} is not covered by an input")
    requirements = root / REQUIREMENTS
    if not requirements.is_file():
        found.append(f"{REQUIREMENTS.as_posix()} is missing")
        return found
    pin = DOCLING_RE.search(requirements.read_text(encoding="utf-8"))
    pinned = pin.group(1) if pin else "unpinned"
    if conv["docling"] != pinned:
        found.append(
            f"components.json: docling {conv['docling']} differs from {REQUIREMENTS.as_posix()} {pinned}"
        )
    return found


def _product_version(root: Path) -> str:
    match = VERSION_RE.search((root / VERSION_FILE).read_text(encoding="utf-8"))
    if not match:
        raise ValueError(f"{VERSION_FILE.as_posix()}: no __version__")
    return match.group(1)


def release_plan(root: Path) -> dict[str, str]:
    root = Path(root)
    return {
        "version": _product_version(root),
        "fingerprint": fingerprint(root),
        "converter_repository": _components(root)["converter"]["repository"],
    }


def release_document(root: Path, commit: str, converter_digest: str | None) -> dict:
    root = Path(root)
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("--commit must be 40 lowercase hex characters")
    if converter_digest is not None and not DIGEST_RE.fullmatch(converter_digest):
        raise ValueError("--converter-digest must be sha256:<64 hex>")
    converter = None
    if converter_digest is not None:
        conv = _components(root)["converter"]
        match = CONVERT_VERSION_RE.search((root / CONVERT_VERSION_FILE).read_text(encoding="utf-8"))
        converter = {
            "image": f"{conv['repository']}@{converter_digest}",
            "digest": converter_digest,
            "fingerprint": fingerprint(root),
            "version": match.group(1) if match else "unknown",
            "docling": conv["docling"],
            "platforms": conv["platforms"],
        }
    return {
        "schema": 1,
        "product": _product_version(root),
        "source_commit": commit,
        "converter": converter,
    }


INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}


def verify_index(
    index: dict, manifest: dict, platforms: list[str], expect: dict[str, str], raw: bytes | None = None
) -> str:
    """Check a raw image index against the declared platforms; return the index digest.

    With `raw` (the bytes the index was read as), the sha256 of those bytes must equal the digest."""
    if not isinstance(index, dict) or index.get("mediaType") not in INDEX_TYPES:
        raise ValueError("not an image index")
    entries = index.get("manifests") or []
    present: dict[str, str] = {}
    for entry in entries:
        plat = entry.get("platform") or {}
        present[f"{plat.get('os')}/{plat.get('architecture')}"] = entry.get("digest", "")
    missing = [p for p in platforms if p not in present]
    if missing:
        raise ValueError(f"missing platforms: {', '.join(missing)}")
    for plat, digest in expect.items():
        if present.get(plat) != digest:
            raise ValueError(f"{plat} is {present.get(plat)}, expected {digest}")
    digest = manifest.get("digest", "") if isinstance(manifest, dict) else ""
    if not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest):
        raise ValueError(f"unexpected digest: {digest}")
    if raw is not None:
        actual = "sha256:" + hashlib.sha256(raw).hexdigest()
        if actual != digest:
            raise ValueError(f"index bytes are {actual}, expected {digest}")
    return digest


def check_versions(listing: dict, root: Path, commit: str, converter_digest: str | None) -> list[str]:
    root = Path(root)
    found: list[str] = []
    version = _product_version(root)
    expected_fp = fingerprint(root) if converter_digest else None
    for key, got, want in (
        ("source_commit", listing.get("source_commit"), commit),
        ("product", listing.get("product"), version),
        ("converter_digest", listing.get("converter_digest"), converter_digest),
        ("converter_fingerprint", listing.get("converter_fingerprint"), expected_fp),
    ):
        if got != want:
            found.append(f"{key} is {got}, expected {want}")
    return found


def product_versions(listing: dict, hub_digest: str) -> dict:
    if not DIGEST_RE.fullmatch(hub_digest):
        raise ValueError("--hub-digest must be sha256:<64 hex>")
    return {
        **listing,
        "hub_image_digest": hub_digest,
        "hub_image_pinned": f"{listing['hub_image']}@{hub_digest}",
    }


def notes(versions: dict) -> str:
    image = versions.get("converter_image")
    if image:
        converter = f"`{image}` (fingerprint `{versions.get('converter_fingerprint')}`)"
    else:
        converter = "none"
    return (
        f"\n## Images\n\n- Hub: `{versions['hub_image_pinned']}`\n- Converter: {converter}\n"
        f"- Source commit: `{versions.get('source_commit')}`\n"
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="release_metadata.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="validate the source definitions")
    sub.add_parser("fingerprint", help="print the converter fingerprint")
    sub.add_parser("plan", help="print version, fingerprint and converter repository")
    write = sub.add_parser("write", help="write the generated release.json")
    write.add_argument("--commit", required=True)
    write.add_argument("--converter-digest")
    write.add_argument("--out", required=True)
    vi = sub.add_parser("verify-index", help="check an image index against the declared platforms")
    vi.add_argument("index")
    vi.add_argument("manifest")
    vi.add_argument("--platforms")
    vi.add_argument("--expect", action="append", default=[])
    cv = sub.add_parser("check-versions", help="compare `kh distribution version` with the release inputs")
    cv.add_argument("listing")
    cv.add_argument("--commit", required=True)
    cv.add_argument("--converter-digest")
    pv = sub.add_parser("product-versions", help="write the VERSIONS.json release asset")
    pv.add_argument("listing")
    pv.add_argument("--hub-digest", required=True)
    pv.add_argument("--out", required=True)
    nt = sub.add_parser("notes", help="print the Markdown images block")
    nt.add_argument("versions")
    args = parser.parse_args(argv)

    if args.command == "check":
        found = problems(ROOT)
        if found:
            print("\n".join(found), file=sys.stderr)
            return 1
        print("release metadata: ok")
    elif args.command == "fingerprint":
        print(fingerprint(ROOT))
    elif args.command == "plan":
        plan = release_plan(ROOT)
        bad = [key for key, value in plan.items() if "\n" in value or "\r" in value or "," in value]
        if bad:
            print(f"release plan: {', '.join(bad)} must not contain a newline or a comma", file=sys.stderr)
            return 1
        for key, value in plan.items():
            print(f"{key}={value}")
    elif args.command == "verify-index":
        try:
            platforms = (
                args.platforms.split(",") if args.platforms else _components(ROOT)["converter"]["platforms"]
            )
            expect = dict(item.split("=", 1) for item in args.expect)
            raw = Path(args.index).read_bytes()
            index = json.loads(raw)
            manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
            print(f"digest={verify_index(index, manifest, platforms, expect, raw)}")
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
    elif args.command == "check-versions":
        listing = json.loads(Path(args.listing).read_text(encoding="utf-8"))
        found = check_versions(listing, ROOT, args.commit, args.converter_digest)
        if found:
            print("\n".join(found), file=sys.stderr)
            return 1
        print("release versions: ok")
    elif args.command == "product-versions":
        listing = json.loads(Path(args.listing).read_text(encoding="utf-8"))
        try:
            doc = product_versions(listing, args.hub_digest)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        Path(args.out).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    elif args.command == "notes":
        sys.stdout.write(notes(json.loads(Path(args.versions).read_text(encoding="utf-8"))))
    else:
        try:
            doc = release_document(ROOT, args.commit, args.converter_digest)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        Path(args.out).write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
