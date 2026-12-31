"""The inventory of models a profile may use (plan 163, 3.6, "Models").

``convert/models.json`` pins each model by repository, commit and file hashes. More models come from the
read-only directories that the security policy names (``model_paths``); each holds a manifest of the same
format, ``models.json``, whose SHA-256 the policy gives (``extra_manifest_sha256``). At start the service
verifies every file against its manifest and refuses to run on any difference:

- a file whose extension or name is not on the list below, in the manifest or on disk (an extra ``.py``
  or ``.bin`` next to the weights), is refused: only safetensors, ONNX, JSON and tokenizer files are
  accepted, plus the form classifier's ``.npz`` (read without pickle: an array of objects is refused) and
  the OCR language data of the Tesseract repositories;
- a size, a hash, a missing file, an extra file, a link or a manifest that does not match its inventory
  or the hash in the policy is ``model_unavailable``.

Nothing is downloaded here or at run time; a model outside the inventory is a problem of the profile
(``model_unavailable``) and no download function is called. Docling's presets name the revision ``main``;
``Inventory.pin`` replaces it by the pinned commit.
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .model import Problem, ProfileError
from .security import SecurityPolicy

MODEL_UNAVAILABLE = "model_unavailable"
MANIFEST_NAME = "models.json"
INVENTORY_NAME = "inventory.json"  # written by the image build next to the models
GITHUB = "github.com/"
TESSERACT = "github.com/tesseract-ocr/"
EXTERNAL = "external"

REVISION = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")

WEIGHT_SUFFIXES = frozenset({".safetensors", ".onnx", ".json"})
# Tokenizer files that are not JSON. They are data read by the tokenizer libraries, never code.
TOKENIZER_NAMES = frozenset(
    {"sentencepiece.bpe.model", "tokenizer.model", "spiece.model", "vocab.txt", "merges.txt"}
)
ARRAY_SUFFIX = ".npz"
OCR_DATA_SUFFIX = ".traineddata"
OCR_CONFIG_PREFIX = "tessdata/configs/"
# Never accepted whatever else is said; listed so the reason names the danger.
EXECUTABLE_SUFFIXES = frozenset(
    {
        ".py",
        ".pyc",
        ".so",
        ".dll",
        ".dylib",
        ".sh",
        ".bin",
        ".pt",
        ".pth",
        ".pkl",
        ".pickle",
        ".ckpt",
        ".joblib",
    }
)

_POSIX_REPO = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")


@dataclass(frozen=True)
class ModelFile:
    path: str
    sha256: str
    size: int


@dataclass(frozen=True)
class ModelEntry:
    repo_id: str
    revision: str
    files: tuple[ModelFile, ...]
    use: str

    @property
    def external(self) -> bool:
        return self.use == EXTERNAL


def _problem(where: str, message: str) -> Problem:
    return Problem(where, MODEL_UNAVAILABLE, message)


def file_refusal(repo_id: str, path: str) -> str | None:
    """Why a file of a model is not accepted, or None when it is."""
    name = PurePosixPath(path).name
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in WEIGHT_SUFFIXES or name in TOKENIZER_NAMES or suffix == ARRAY_SUFFIX:
        return None
    if repo_id.startswith(TESSERACT) and (suffix == OCR_DATA_SUFFIX or path.startswith(OCR_CONFIG_PREFIX)):
        return None
    if suffix in EXECUTABLE_SUFFIXES:
        return (
            f"{name}: code or a pickle format; only safetensors, ONNX, JSON and tokenizer files are accepted"
        )
    return f"{name}: not a safetensors, ONNX, JSON or tokenizer file"


def _entry(raw: Any, where: str, problems: list[Problem]) -> ModelEntry | None:
    if not isinstance(raw, dict) or set(raw) != {"repo_id", "revision", "files", "use"}:
        problems.append(_problem(where, "an entry needs exactly repo_id, revision, files and use"))
        return None
    repo, revision, use, files = raw["repo_id"], raw["revision"], raw["use"], raw["files"]
    if not isinstance(repo, str) or not repo or not isinstance(use, str):
        problems.append(_problem(where, "repo_id and use must be text"))
        return None
    here = f"{where}[{repo}]"
    if not isinstance(revision, str) or not REVISION.fullmatch(revision):
        problems.append(_problem(here, f"revision is not a 40 character commit: {revision!r}"))
        return None
    if not isinstance(files, list) or (use != EXTERNAL and not files) or (use == EXTERNAL and files):
        problems.append(_problem(here, "files are listed for every model except an external one"))
        return None
    found: list[ModelFile] = []
    ok = True
    for item in files:
        if not isinstance(item, dict) or set(item) != {"path", "sha256", "size"}:
            problems.append(_problem(here, f"a file needs exactly path, sha256 and size: {item!r}"))
            ok = False
            continue
        path, digest, size = item["path"], item["sha256"], item["size"]
        posix = PurePosixPath(str(path))
        if (
            not isinstance(path, str)
            or posix.is_absolute()
            or ".." in posix.parts
            or str(posix) != path
            or not path
        ):
            problems.append(_problem(here, f"unsafe path {path!r}"))
            ok = False
        elif not isinstance(digest, str) or not SHA256.fullmatch(digest):
            problems.append(_problem(f"{here}/{path}", "sha256 is not 64 lowercase hex characters"))
            ok = False
        elif not isinstance(size, int) or isinstance(size, bool) or size < 0:
            problems.append(_problem(f"{here}/{path}", "size is not a number"))
            ok = False
        else:
            refusal = file_refusal(repo, path)
            if refusal is not None:
                problems.append(_problem(f"{here}/{path}", refusal))
                ok = False
            else:
                found.append(ModelFile(path, digest, size))
    paths = [f.path for f in found]
    if len(set(paths)) != len(paths):
        problems.append(_problem(here, "a file is listed twice"))
        ok = False
    return ModelEntry(repo, revision, tuple(found), use) if ok else None


def parse_manifest(text: str | bytes, where: str = "models") -> tuple[ModelEntry, ...]:
    """The entries of a manifest; every problem, not the first, in one ``ProfileError``."""
    try:
        raw = json.loads(text)
    except ValueError:
        raise ProfileError([_problem(where, "the manifest is not JSON")]) from None
    if not isinstance(raw, list):
        raise ProfileError([_problem(where, "the manifest is not a list")])
    problems: list[Problem] = []
    entries = [e for item in raw if (e := _entry(item, where, problems)) is not None]
    repos = [e.repo_id for e in entries]
    for repo in sorted({r for r in repos if repos.count(r) > 1}):
        problems.append(_problem(f"{where}[{repo}]", "the model is listed twice"))
    if problems:
        raise ProfileError(problems)
    return tuple(entries)


def load_manifest(path: Path) -> tuple[ModelEntry, ...]:
    """The entries of the manifest at ``path``; nothing is checked on disk."""
    try:
        data = path.read_bytes()
    except OSError:
        raise ProfileError([_problem(str(path), "the manifest cannot be read")]) from None
    return parse_manifest(data, str(path))


# ---------------------------------------------------------------------------------------------
# files on disk
# ---------------------------------------------------------------------------------------------


def location(entry: ModelEntry, path: str, models: Path, tessdata: Path | None) -> Path | None:
    """Where a file of an entry lies: Hugging Face models by ``owner--name``, Tesseract data in its folder."""
    if entry.repo_id.startswith(GITHUB):
        if tessdata is None:
            return None
        return tessdata / (path[len("tessdata/") :] if path.startswith("tessdata/") else path)
    return models / entry.repo_id.replace("/", "--") / path


def _digest(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            h.update(block)
            size += len(block)
    return h.hexdigest(), size


def array_refusal(path: Path) -> str | None:
    """Why an ``.npz`` cannot be read without pickle, or None. Only plain numeric arrays are accepted."""
    import numpy as np
    from numpy.lib import format as npy

    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if not info.filename.endswith(".npy"):
                    return f"{info.filename}: not an array"
                with archive.open(info) as member:
                    version = npy.read_magic(member)
                    if version == (1, 0):
                        _, _, dtype = npy.read_array_header_1_0(member)
                    elif version == (2, 0):
                        _, _, dtype = npy.read_array_header_2_0(member)
                    else:
                        _, _, dtype = npy.read_array_header_3_0(member)  # type: ignore[attr-defined]
                if np.dtype(dtype).hasobject:
                    return f"{info.filename}: an array of objects needs pickle"
    except (zipfile.BadZipFile, ValueError, OSError):
        return "not a readable array archive"
    return None


def read_npz(path: Path) -> dict[str, Any]:
    """The arrays of an accepted ``.npz`` file, read without pickle."""
    import numpy as np

    with np.load(path, allow_pickle=False) as archive:
        return {name: archive[name] for name in archive.files}


def verify(entries: Iterable[ModelEntry], models: Path, tessdata: Path | None = None) -> list[Problem]:
    """Compare the folders with the entries; every difference is a problem, nothing is repaired or fetched."""
    problems: list[Problem] = []
    expected: dict[Path, str] = {}
    for entry in entries:
        for item in entry.files:
            where = f"{entry.repo_id}/{item.path}"
            target = location(entry, item.path, models, tessdata)
            if target is None:
                problems.append(_problem(where, "there is no folder for this data"))
                continue
            expected[target] = where
            if target.is_symlink() or not target.is_file():
                problems.append(_problem(where, "the file is missing or is a link"))
                continue
            digest, size = _digest(target)
            if size != item.size:
                problems.append(_problem(where, f"size {size}, the manifest says {item.size}"))
            elif digest != item.sha256:
                problems.append(_problem(where, "the hash differs from the manifest"))
            elif target.suffix.lower() == ARRAY_SUFFIX and (why := array_refusal(target)) is not None:
                problems.append(_problem(where, why))
    for root in (models, tessdata):
        if root is None or not root.is_dir():
            continue
        for found in sorted(root.rglob("*")):
            if found.is_dir() and not found.is_symlink():
                continue
            if found in expected or found.parent == root and found.name in (INVENTORY_NAME, MANIFEST_NAME):
                continue
            reason = "a link" if found.is_symlink() else file_refusal("", found.name) or "not in the manifest"
            problems.append(_problem(str(found.relative_to(root)), f"extra file: {reason}"))
    return problems


# ---------------------------------------------------------------------------------------------
# the inventory
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Inventory:
    """The models that this converter may use, with the manifests they came from."""

    entries: tuple[ModelEntry, ...]
    manifests: tuple[tuple[str, str], ...] = ()  # (where, sha256 of the manifest)

    def find(self, repo_id: str) -> ModelEntry | None:
        return next((e for e in self.entries if e.repo_id == repo_id), None)

    def status(self, repo_id: str | None, revision: str | None = None) -> str:
        """``none`` without a model, ``provisioned``, ``external`` or ``not_provisioned``."""
        if repo_id is None:
            return "none"
        entry = self.find(repo_id)
        if entry is None or (revision not in (None, "main", entry.revision)):
            return "not_provisioned"
        return EXTERNAL if entry.external else "provisioned"

    def pin(self, repo_id: str, revision: str | None, path: str = "") -> str:
        """The pinned commit for a preset's revision (``main`` or none) or the commit itself.

        Raises ``ProfileError`` with ``model_unavailable`` for a model or a revision outside the inventory.
        """
        entry = self.find(repo_id)
        if entry is None:
            raise ProfileError([_problem(path, f"{repo_id} is not in the model inventory")])
        if revision not in (None, "main", entry.revision):
            raise ProfileError(
                [
                    _problem(
                        path,
                        f"{repo_id} at {revision} is not in the model inventory; pinned: {entry.revision}",
                    )
                ]
            )
        return entry.revision

    def check(self, repo_id: str, revision: str | None, path: str) -> list[Problem]:
        """The problems of naming a model: empty when it is provisioned. Nothing is fetched."""
        try:
            self.pin(repo_id, revision, path)
        except ProfileError as exc:
            return list(exc.problems)
        return []

    def describe(self) -> list[dict[str, Any]]:
        """What ``GET /v2/info`` lists: repository, revision, use and file hashes of every model."""
        return [
            {
                "repo_id": e.repo_id,
                "revision": e.revision,
                "use": e.use,
                "files": [{"path": f.path, "sha256": f.sha256, "size": f.size} for f in e.files],
            }
            for e in self.entries
        ]


def load_inventory(
    manifest: Path,
    models: Path,
    tessdata: Path | None = None,
    policy: SecurityPolicy | None = None,
) -> Inventory:
    """Load the manifests, verify every file and return the inventory, or raise ``ProfileError``.

    ``manifest`` and ``models`` are the image's own; the image build wrote ``inventory.json`` into
    ``models``, and its manifest hash must still be the hash of ``manifest``. Each folder in
    ``policy.model_paths`` holds a ``models.json`` whose hash is ``policy.extra_manifest_sha256``.
    A model that two manifests both name is refused: an extra folder cannot replace a pinned model.
    """
    problems: list[Problem] = []
    data = _read(manifest, problems)
    entries = list(parse_manifest(data, str(manifest))) if data is not None else []
    manifests = [(str(manifest), hashlib.sha256(data).hexdigest())] if data is not None else []
    if data is not None:
        problems += _inventory_file(models, hashlib.sha256(data).hexdigest())
        problems += verify(entries, models, tessdata)
    for folder in (Path(p) for p in (policy.model_paths if policy else ())):
        problems += _extra(folder, policy, entries, manifests)
    if problems:
        raise ProfileError(problems)
    return Inventory(tuple(entries), tuple(manifests))


def _read(path: Path, problems: list[Problem]) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        problems.append(_problem(str(path), "the manifest cannot be read"))
        return None


def _inventory_file(models: Path, manifest_sha256: str) -> list[Problem]:
    try:
        recorded = json.loads((models / INVENTORY_NAME).read_text(encoding="utf-8")).get("manifest_sha256")
    except (OSError, ValueError, AttributeError):
        return [_problem(str(models / INVENTORY_NAME), "the inventory written by the build cannot be read")]
    if recorded != manifest_sha256:
        return [_problem(str(models / INVENTORY_NAME), "the manifest changed since the models were fetched")]
    return []


def _extra(
    folder: Path, policy: SecurityPolicy | None, entries: list[ModelEntry], manifests: list[tuple[str, str]]
) -> list[Problem]:
    problems: list[Problem] = []
    path = folder / MANIFEST_NAME
    data = _read(path, problems)
    if data is None:
        return problems
    digest = hashlib.sha256(data).hexdigest()
    if policy is None or policy.extra_manifest_sha256 != digest:
        return [_problem(str(path), "the hash of the manifest is not the one in the security policy")]
    try:
        extra = parse_manifest(data, str(path))
    except ProfileError as exc:
        return list(exc.problems)
    for entry in extra:
        if any(e.repo_id == entry.repo_id for e in entries):
            problems.append(_problem(f"{path}[{entry.repo_id}]", "the model is already in the inventory"))
    if problems:
        return problems
    entries.extend(extra)
    manifests.append((str(path), digest))
    return verify(extra, folder, folder / "tessdata")
