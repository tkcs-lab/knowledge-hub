"""The Tesseract data that recognition reads (plan 163, fix-5).

Recognition of the native presets reads the language data of the image's system packages, which
``Dockerfile.convert`` pins (Debian ``tesseract-ocr-eng`` and ``tesseract-ocr-hun`` 1:4.1.0-2, built from
tessdata_fast 4.1.0), and the TSV configuration of ``libtesseract5``: the data of the recognition runs of the
first checkpoints. ``recognize`` passes the folder as ``ocr_options.path``, so what is read is the folder
named here, whatever Tesseract's own default is. The tessdata_best data of ``convert/models.json`` is read
only by the OCR of the evidence checks (``KHC_TESSDATA_PATH``), which so reads with other data than
recognition.

The recognition fingerprint names ``SOURCE`` and the SHA-256 of each file of its languages. The service at
start and the self-test in the image check each file against its size and hash: a changed package is
``model_unavailable`` and the service does not start. Other files of the folder (``osd``, other
configurations) are the system's and not checked.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from .inventory import MODEL_UNAVAILABLE, ModelFile, _digest
from .model import Problem

DEFAULT_PATH = "/usr/share/tesseract-ocr/5/tessdata"
SOURCE = "debian:tesseract-ocr-eng=1:4.1.0-2,tesseract-ocr-hun=1:4.1.0-2,libtesseract5"
CONFIG = "tessdata/configs/tsv"  # the key of the TSV configuration, as the fingerprint named it before
FILES: Mapping[str, ModelFile] = {
    "eng.traineddata": ModelFile(
        "eng.traineddata", "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2", 4113088
    ),
    "hun.traineddata": ModelFile(
        "hun.traineddata", "35067e7cfe102dcdc953f9a758fdfaa6296b17a1ee6d874ee780fa306430b9fb", 5296273
    ),
    CONFIG: ModelFile(CONFIG, "59d079bb75d8b3d7c839a3564580cb559e362c93a9d70f234e421c0c3e767e04", 22),
}


def hashes(languages: list[str]) -> tuple[dict[str, str], list[str]]:
    """The SHA-256 of the data of ``languages`` and of the TSV configuration; the languages without data."""
    names = {lang: f"{lang}.traineddata" for lang in languages}
    found = {name: FILES[name].sha256 for name in names.values() if name in FILES}
    missing = [lang for lang, name in names.items() if name not in FILES]
    found[CONFIG] = FILES[CONFIG].sha256
    return dict(sorted(found.items())), missing


def verify(folder: Path | str | None) -> list[Problem]:
    """Each file of ``FILES`` in ``folder``, with its size and hash; a difference is ``model_unavailable``."""
    if not folder or not Path(folder).is_dir():
        return [Problem(str(folder), MODEL_UNAVAILABLE, "the recognition OCR data folder is missing")]
    problems: list[Problem] = []
    for key, item in FILES.items():
        target = Path(folder) / (key[len("tessdata/") :] if key.startswith("tessdata/") else key)
        where = f"{SOURCE}/{key}"
        if target.is_symlink() or not target.is_file():
            problems.append(Problem(where, MODEL_UNAVAILABLE, "the file is missing or is a link"))
            continue
        digest, size = _digest(target)
        if size != item.size:
            problems.append(Problem(where, MODEL_UNAVAILABLE, f"size {size}, pinned {item.size}"))
        elif digest != item.sha256:
            problems.append(Problem(where, MODEL_UNAVAILABLE, "the hash differs from the pinned one"))
    return problems
