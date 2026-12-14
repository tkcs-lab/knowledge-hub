from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DIGEST = "sha256:" + "a" * 64

spec = importlib.util.spec_from_file_location(
    "check_release_pins", REPO / "scripts" / "check_release_pins.py"
)
assert spec is not None and spec.loader is not None
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

pytestmark = pytest.mark.unit


def _tree(tmp_path: Path, **lock_over: object) -> Path:
    (tmp_path / "scripts").mkdir()
    shutil.copy(REPO / "scripts" / "convert_inputs_hash.py", tmp_path / "scripts")
    (tmp_path / "convert").mkdir()
    (tmp_path / "convert" / "requirements.txt").write_text("docling-slim==2.1.0\nother==1\n")
    (tmp_path / "convert" / "requirements-torch.txt").write_text("torch\n")
    (tmp_path / "Dockerfile.convert").write_text("FROM x\n")
    (tmp_path / "src" / "kh_convert").mkdir(parents=True)
    (tmp_path / "src" / "kh_convert" / "__init__.py").write_text('__version__ = "1.2.3"\n')
    lock_dir = tmp_path / "src" / "knowledge_hub" / "distribution"
    lock_dir.mkdir(parents=True)
    lock = {"version": "1.2.3", "digest": DIGEST, "docling": "2.1.0", "inputs_sha256": ""}
    lock_path = lock_dir / "converter.lock.json"
    lock_path.write_text(json.dumps(lock))
    lock["inputs_sha256"] = check._inputs_hash(tmp_path)
    lock.update(lock_over)
    lock_path.write_text(json.dumps(lock))
    return tmp_path


def test_ok(tmp_path):
    assert check.problems(_tree(tmp_path)) == []


def test_null_digest(tmp_path):
    assert check.problems(_tree(tmp_path, digest=None)) == [
        "converter digest is null: publish the converter and pin it"
    ]


@pytest.mark.parametrize("bad", ["sha256:abc", "a" * 64, "sha256:" + "G" * 64])
def test_malformed_digest(tmp_path, bad):
    assert check.problems(_tree(tmp_path, digest=bad)) == ["converter digest is not sha256:<64 hex>"]


def test_version_differs(tmp_path):
    assert check.problems(_tree(tmp_path, version="9.9.9")) == [
        "converter lock version 9.9.9 differs from kh_convert.__version__ 1.2.3"
    ]


def test_inputs_changed(tmp_path):
    root = _tree(tmp_path)
    (root / "Dockerfile.convert").write_text("FROM y\n")
    assert check.problems(root) == ["converter inputs changed: bump kh_convert.__version__ and the lock file"]


def test_docling_differs(tmp_path):
    assert check.problems(_tree(tmp_path, docling="2.0.0")) == [
        "converter lock docling 2.0.0 differs from convert/requirements.txt 2.1.0"
    ]


def test_real_repository_reports_null_digest(capsys):
    assert check.problems(REPO)[0] == "converter digest is null: publish the converter and pin it"
    assert check.main() == 1
    assert "converter digest is null" in capsys.readouterr().out
