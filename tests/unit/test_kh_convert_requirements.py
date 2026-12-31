"""kh-convert image pins: every module the conversion path imports is pinned (plan 111, 3.8).

Dockerfile.convert installs convert/requirements-torch.txt and convert/requirements.txt with --no-deps,
so a package that is not pinned is simply missing in the image. pip check cannot see a module that a
package imports without declaring it (docling-ibm-models imports cv2 but declares OpenCV only as an extra),
and Docling imports its model stages lazily, so a missing pin surfaced only as "conversion error:
ModuleNotFoundError" in the image self-test (fix-4: torchvision, docling-ibm-models, cv2, scipy, rtree
were missing). These checks run without Docling installed: they compare the pins with the imports that the
conversion path is known to make.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
CONVERT = ROOT / "convert"
KH_CONVERT = ROOT / "src" / "kh_convert"

# Top-level module -> the distribution that provides it, for every third-party module imported on the
# conversion path. Comments name the importer when it is not kh_convert itself.
MODULE_DISTRIBUTIONS: dict[str, str] = {
    "starlette": "starlette",
    "uvicorn": "uvicorn",
    "docling": "docling-slim",
    "docling_core": "docling-core",
    "docling_parse": "docling-parse",  # docling: the default PDF backend
    "pypdfium2": "pypdfium2",  # docling: page images of PDFs
    "docling_ibm_models": "docling-ibm-models",  # docling: TableFormer (table_structure_model*.py)
    "cv2": "opencv-python-headless",  # docling_ibm_models.tableformer: undeclared, an extra only
    "torch": "torch",  # docling_ibm_models, docling layout and table stages
    "torchvision": "torchvision",  # docling: table_structure_model_v2; docling_ibm_models
    "accelerate": "accelerate",  # docling-slim[models-local]: model loading
    "scipy": "scipy",  # docling: base_ocr_model (OCR bitmap areas)
    "rtree": "rtree",  # docling: pypdfium2_backend, spatial index, reading order
    "transformers": "transformers",  # docling layout model, the chunker tokenizer
    "tokenizers": "tokenizers",  # transformers fast tokenizers (bge-m3)
    "safetensors": "safetensors",  # transformers, docling_ibm_models: model weights
    "huggingface_hub": "huggingface-hub",  # docling_core: tokenizer folder; transformers
    "semchunk": "semchunk",  # docling_core HybridChunker
    "PIL": "pillow",
    "numpy": "numpy",
    "docx": "python-docx",  # docling: DOCX backend
    "pptx": "python-pptx",  # docling: PPTX backend
    "openpyxl": "openpyxl",  # docling: XLSX backend
    "bs4": "beautifulsoup4",  # docling: HTML backend
    "lxml": "lxml",  # docling: DOCX and HTML backends
}

# The modules the PDF and image pipeline of the self-test imports beyond kh_convert's own imports. Dropping
# the pin of one again must fail here, not only in the image.
CONVERSION_PATH_MODULES = (
    "docling_parse",
    "pypdfium2",
    "docling_ibm_models",
    "cv2",
    "torch",
    "torchvision",
    "accelerate",
    "scipy",
    "rtree",
    "transformers",
    "tokenizers",
    "safetensors",
    "semchunk",
)

# docling-slim extras that pull the dependencies of the PDF and image pipeline and the processed formats.
REQUIRED_EXTRAS = {
    "format-pdf",
    "format-docx",
    "format-pptx",
    "format-xlsx",
    "format-html",
    "feat-chunking",
    "convert-core",
    "models-local",
}

PIN = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;]+)(\s*;[^\\]*?)?(\s+--hash=sha256:[0-9a-f]{64})*\s*$"
)
HASH = re.compile(r"--hash=sha256:[0-9a-f]{64}")


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(path: Path) -> dict[str, str]:
    """Distribution -> version of an exact-pinned requirements file; any other requirement line fails."""
    found: dict[str, str] = {}
    text = path.read_text(encoding="utf-8").replace("\\\n", " ")  # a pin and its --hash options are one entry
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("--index-url "):
            continue
        match = PIN.match(line)
        assert match, f"{path.name}: not an exact pin: {line!r}"
        found[normalize(match.group(1))] = match.group(2)
    return found


def imported_roots(path: Path) -> set[str]:
    """Top-level modules imported anywhere in a file (also inside functions), relative imports excluded."""
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def third_party(roots: set[str]) -> set[str]:
    return {r for r in roots if r not in sys.stdlib_module_names and r not in ("kh_convert", "__future__")}


@pytest.fixture(scope="module")
def pypi_pins() -> dict[str, str]:
    return pins(CONVERT / "requirements.txt")


@pytest.fixture(scope="module")
def torch_pins() -> dict[str, str]:
    return pins(CONVERT / "requirements-torch.txt")


@pytest.mark.parametrize("name", ["requirements.txt", "requirements-torch.txt"])
def test_every_pin_has_a_hash(name):
    """Dockerfile.convert installs both files with --require-hashes: no pin may lack a hash."""
    text = (CONVERT / name).read_text(encoding="utf-8").replace("\\\n", " ")
    entries = [
        ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith(("#", "--index-url "))
    ]
    assert entries
    for entry in entries:
        assert HASH.search(entry), f"{name}: no hash for {entry.split()[0]}"
    docker = (ROOT / "Dockerfile.convert").read_text(encoding="utf-8")
    installs = [
        ln for ln in docker.splitlines() if "pip install" in ln or ln.strip().startswith("&& PIP_CONFIG")
    ]
    assert len(installs) == 2 and all("--require-hashes" in ln for ln in installs)


def test_every_kh_convert_import_is_mapped_and_pinned(pypi_pins, torch_pins):
    installed = set(pypi_pins) | set(torch_pins)
    for path in sorted(KH_CONVERT.glob("*.py")):
        for root in sorted(third_party(imported_roots(path))):
            where = f"{path.name} imports {root}"
            assert root in MODULE_DISTRIBUTIONS, f"{where}: map it to its distribution here"
            assert normalize(MODULE_DISTRIBUTIONS[root]) in installed, f"{where}: not pinned"


def test_conversion_path_modules_are_pinned(pypi_pins, torch_pins):
    installed = set(pypi_pins) | set(torch_pins)
    missing = [
        f"{module} ({MODULE_DISTRIBUTIONS[module]})"
        for module in CONVERSION_PATH_MODULES
        if normalize(MODULE_DISTRIBUTIONS[module]) not in installed
    ]
    assert not missing, f"not pinned, so missing from the --no-deps image: {missing}"


def test_worker_imports_the_docling_stages_these_pins_cover():
    """The worker still builds the PDF pipeline with OCR and table structure, which need the modules above."""
    source = (KH_CONVERT / "worker.py").read_text(encoding="utf-8")
    assert "do_table_structure=True" in source
    assert "do_ocr=True" in source
    assert {"docling", "docling_core"} <= imported_roots(KH_CONVERT / "worker.py")


def test_worker_reads_broken_pages_by_ocr_with_the_second_renderer():
    """Plan 142, 3.3: the recovery needs Docling's switch and the backend that draws a broken page again."""
    source = (KH_CONVERT / "worker.py").read_text(encoding="utf-8")
    assert "replace_broken_text_layer=True" in source
    assert "backend=configured(" in source


def test_requirements_in_requests_the_pipeline_extras():
    text = (CONVERT / "requirements.in").read_text(encoding="utf-8")
    match = re.search(r"^docling-slim\[([^\]]+)\]==", text, re.MULTILINE)
    assert match, "requirements.in has no pinned docling-slim line with extras"
    extras = {e.strip() for e in match.group(1).split(",")}
    assert REQUIRED_EXTRAS <= extras, f"missing docling-slim extras: {sorted(REQUIRED_EXTRAS - extras)}"
    assert re.search(r"^docling-ibm-models\[opencv-python-headless\]", text, re.MULTILINE), (
        "docling-ibm-models imports cv2 but declares OpenCV only as an extra"
    )


def test_torch_index_serves_torch_and_torchvision_only(pypi_pins, torch_pins):
    assert set(torch_pins) == {"torch", "torchvision"}
    assert not set(torch_pins) & set(pypi_pins), "a name pinned in both files could come from either index"
    lines = (CONVERT / "requirements-torch.txt").read_text(encoding="utf-8").splitlines()
    assert "--index-url https://download.pytorch.org/whl/cpu" in lines
    inputs = (CONVERT / "requirements-torch.in").read_text(encoding="utf-8")
    for name, version in torch_pins.items():
        pin = f"{name}=={version}"
        assert pin in inputs.splitlines(), f"requirements-torch.in does not pin {pin}"


def test_no_cuda_packages_and_no_gui_opencv(pypi_pins):
    unwanted = [n for n in pypi_pins if n.startswith(("nvidia-", "cuda-")) or n == "triton"]
    assert not unwanted, f"CUDA packages in the CPU image: {unwanted}"
    assert "opencv-python" not in pypi_pins, "use opencv-python-headless (no GUI libraries in the slim image)"
