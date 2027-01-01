"""The JSON routes of contract v2 that read the installed Docling: info, catalog and resolve (plan 163, 3.5).

``run`` is a stage like the others (``kh_convert.control:run``): it runs in the watched child, so the service
process imports no model code, and it answers with one part, ``json``, that the service sends as it is. The
manifest names the operation (``op``) and, for ``resolve``, holds the hub's request:
``{"profile": name, "content_type": ct, "profiles": the administrator's profiles}``.

- ``info``: contract, stages, formats, versions, the model inventory with its revisions, the catalogue hash
  and the limits. No path, no address and no secret.
- ``catalog``: the option catalogue of the installed Docling under the security policy and the inventory.
- ``resolve``: the answer of the resolver for one profile and one content type: ``ok`` with the redacted
  effective configuration, ``recognition_input``, ``derived_input`` (with ``token_budget``) and
  ``sends_pages``, or ``ok: false`` with every problem found. The hub hashes both inputs itself.

Nothing here reads a document and nothing opens a connection; the OCR version comes from the command line of
the installed engine.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Mapping
from typing import Any

from kh_convert import __version__, child, stages
from kh_convert.frames import Part
from kh_convert.profiles import catalog as profile_catalog
from kh_convert.profiles import resolve as profile_resolve
from kh_convert.profiles.model import Problem, ProfileError
from kh_convert.recognize import EXTENSIONS, _inventory, _policy
from kh_convert.stages import StageSettings

CONTRACT = 2
MAX_PROBLEMS = 200  # the hub's bound on the errors of one answer
MAX_TEXT = 300
OCR_VERSION_SECONDS = 10


def ocr_version(settings: StageSettings) -> str | None:
    """The version of the OCR engine as the converter reads it (an input of the recognition fingerprint)."""
    command = settings.tesseract_cmd or "tesseract"
    if shutil.which(command) is None:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - the command is the administrator's setting
            [command, "--version"], capture_output=True, text=True, timeout=OCR_VERSION_SECONDS, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = (done.stdout or done.stderr).splitlines()  # older releases print --version to stderr
    words = lines[0].split() if lines else []
    return words[1] if len(words) >= 2 else None


def _problem(problem: Problem) -> dict[str, str]:
    return {
        "path": problem.path[:MAX_TEXT],
        "code": problem.code,
        "message": problem.message[:MAX_TEXT],
    }


def _catalog(settings: StageSettings) -> dict[str, Any]:
    return profile_catalog.catalog(_policy(settings), _inventory(settings))


def _limits(settings: StageSettings) -> dict[str, int]:
    ceilings = _policy(settings).ceilings
    return {
        "pages": ceilings.pages,
        "document_timeout": int(ceilings.document_timeout),
        "archive_bytes": ceilings.archive_bytes,
        "archive_members": ceilings.archive_members,
        "max_image_pixels": ceilings.max_image_pixels,
        "original_bytes": stages.ORIGINAL_BYTES,
        "native_gz_bytes": stages.NATIVE_GZ_BYTES,
        "markdown_bytes": stages.MARKDOWN_BYTES,
        "chunks_gz_bytes": stages.CHUNKS_GZ_BYTES,
        "json_bytes": stages.JSON_BYTES,
    }


def info(settings: StageSettings) -> dict[str, Any]:
    versions = {k: v for k, v in profile_resolve._versions().items() if v}  # noqa: SLF001
    versions["kh-convert"] = __version__
    tesseract = ocr_version(settings)
    if tesseract:
        versions["tesseract"] = tesseract
    return {
        "contract": CONTRACT,
        "stages": sorted(name for name, route in stages.ROUTES.items() if stages.available(route.target)),
        "formats": sorted(EXTENSIONS),
        "versions": dict(sorted(versions.items())),
        "models": [
            {"id": entry.repo_id, "revision": entry.revision} for entry in _inventory(settings).entries
        ],
        "catalog_hash": profile_catalog.catalog_hash(_catalog(settings)),
        "limits": _limits(settings),
    }


def resolve(manifest: Mapping[str, Any], settings: StageSettings) -> dict[str, Any]:
    name, content_type, book = manifest.get("profile"), manifest.get("content_type"), manifest.get("profiles")
    if not isinstance(name, str) or not isinstance(content_type, str):
        raise child.StageFailure("profile_invalid")
    if book is not None and not isinstance(book, dict):
        raise child.StageFailure("profile_invalid")
    try:
        found = profile_resolve.resolve(
            name,
            content_type,
            book,
            policy=_policy(settings),
            inventory=_inventory(settings),
            ocr_version=ocr_version(settings),
        )
    except ProfileError as exc:
        return {"ok": False, "errors": [_problem(p) for p in exc.problems[:MAX_PROBLEMS]]}
    return {
        "ok": True,
        "effective": found.effective,
        "operational": found.operational,
        "recognition_input": found.recognition_input,
        "derived_input": found.derived_input,
        "sends_pages": found.sends_pages,
    }


def run(
    manifest: dict[str, Any], parts: Mapping[str, bytes], settings: StageSettings
) -> tuple[dict[str, Any], list[Part]]:
    """The JSON answer of ``manifest["op"]`` as the part ``json``; a request that is not valid is
    ``profile_invalid`` and never an error text."""
    del parts
    op = manifest.get("op")
    if op == "info":
        value = info(settings)
    elif op == "catalog":
        value = _catalog(settings)
    elif op == "resolve":
        value = resolve(manifest, settings)
    else:
        raise child.StageFailure("profile_invalid")
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return {}, [Part("json", data.encode("utf-8"))]
