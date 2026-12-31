"""convert/models.json and convert/fetch_models.py (plan 163, 3.6 Models, 3.13).

The manifest pins every model by a 40 character commit and by file hashes; the fetcher downloads exactly those
files and fails on any difference. The private names of Docling that legacy-v1 reads must still exist.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "convert" / "models.json"
COMMIT = re.compile(r"[0-9a-f]{40}")

_spec = importlib.util.spec_from_file_location("fetch_models", ROOT / "convert" / "fetch_models.py")
fm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fm)  # type: ignore[union-attr]


def _entries() -> list[dict]:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_manifest_lists_every_model_by_a_commit():
    entries = _entries()
    repos = {e["repo_id"]: e for e in entries}
    assert set(repos) == {
        "docling-project/docling-layout-heron",
        "docling-project/docling-layout-egret-large",
        "docling-project/docling-models",
        "docling-project/TableFormerV2",
        "docling-project/docling-form-field-classifier",
        "BAAI/bge-m3",
        "github.com/tesseract-ocr/tessdata_best",
        "github.com/tesseract-ocr/tesseract",
        "ibm-granite/granite-docling-v2-2b",
    }
    for entry in entries:
        assert COMMIT.fullmatch(entry["revision"]), (
            f"{entry['repo_id']}: {entry['revision']!r} is not a commit"
        )
    assert repos["docling-project/docling-form-field-classifier"]["revision"] == (
        "4f29a8a99a3fe1a549078e354df2dc5ef3c67466"
    )
    granite = repos["ibm-granite/granite-docling-v2-2b"]
    assert granite["use"] == "external" and granite["files"] == []
    assert granite["revision"] == "1188de9c73d1944d15bbd03ea8691fffe9d1ac09"
    fm.load(MANIFEST)  # the manifest passes its own validation


def test_every_file_has_a_hash_and_a_size():
    for entry in _entries():
        for item in entry["files"]:
            assert re.fullmatch(r"[0-9a-f]{64}", item["sha256"]), (entry["repo_id"], item["path"])
            assert item["size"] > 0
    tess = next(e for e in _entries() if e["repo_id"].endswith("tessdata_best"))
    assert {f["path"] for f in tess["files"]} == {"eng.traineddata", "hun.traineddata"}


def _manifest(tmp_path: Path, files: dict[str, bytes], revision: str = "a" * 40) -> Path:
    entry = {
        "repo_id": "acme/model",
        "revision": revision,
        "files": [
            {"path": p, "sha256": hashlib.sha256(b).hexdigest(), "size": len(b)}
            for p, b in sorted(files.items())
        ],
        "use": "test",
    }
    path = tmp_path / "models.json"
    path.write_text(json.dumps([entry]), encoding="utf-8")
    return path


def _downloader(content: dict[str, bytes], extra: dict[str, bytes] | None = None):
    def download(repo_id: str, revision: str, path: str, target: Path) -> None:
        assert revision != "main" and COMMIT.fullmatch(revision)
        target.write_bytes(content[path])
        for name, data in (extra or {}).items():
            (target.parent / name).write_bytes(data)

    return download


FILES = {"model.bin": b"weights", "sub/config.json": b"{}"}


def test_fetch_accepts_exactly_the_listed_files(tmp_path):
    manifest = _manifest(tmp_path, FILES)
    models, tess = tmp_path / "models", tmp_path / "tess"
    inventory = fm.fetch(manifest, models, tess, _downloader(FILES))
    assert (models / "acme--model" / "sub" / "config.json").read_bytes() == b"{}"
    assert json.loads((models / "inventory.json").read_text()) == inventory
    assert inventory["models"][0]["files"][0]["path"] == "model.bin"


def test_fetch_fails_on_a_wrong_hash(tmp_path):
    manifest = _manifest(tmp_path, FILES)
    tampered = {**FILES, "model.bin": b"weighTs"}  # same size, other content
    with pytest.raises(fm.FetchError, match="sha256"):
        fm.fetch(manifest, tmp_path / "m", tmp_path / "t", _downloader(tampered))


def test_fetch_fails_on_a_wrong_size(tmp_path):
    manifest = _manifest(tmp_path, FILES)
    with pytest.raises(fm.FetchError, match="size"):
        fm.fetch(manifest, tmp_path / "m", tmp_path / "t", _downloader({**FILES, "model.bin": b"weights!"}))


def test_fetch_fails_on_an_extra_file(tmp_path):
    manifest = _manifest(tmp_path, FILES)
    with pytest.raises(fm.FetchError, match="extra file"):
        fm.fetch(manifest, tmp_path / "m", tmp_path / "t", _downloader(FILES, extra={"surprise.bin": b"x"}))


def test_fetch_fails_on_a_file_that_is_not_downloaded(tmp_path):
    manifest = _manifest(tmp_path, FILES)
    with pytest.raises(fm.FetchError, match="not downloaded"):
        fm.fetch(manifest, tmp_path / "m", tmp_path / "t", lambda *a: None)


@pytest.mark.parametrize("revision", ["main", "v2.3.0", "8f39ad3", "A" * 40, "a" * 39, "a" * 41])
def test_a_branch_or_tag_name_instead_of_a_commit_is_refused(tmp_path, revision):
    manifest = _manifest(tmp_path, FILES, revision=revision)
    called = []
    with pytest.raises(fm.FetchError, match="40 character commit"):
        fm.fetch(manifest, tmp_path / "m", tmp_path / "t", lambda *a: called.append(a))
    assert not called, "nothing is downloaded for an invalid manifest"


@pytest.mark.parametrize("path", ["../escape", "/abs", "a/../b", ""])
def test_an_unsafe_path_is_refused(tmp_path, path):
    manifest = _manifest(tmp_path, {path: b"x"})
    with pytest.raises(fm.FetchError, match="unsafe path"):
        fm.fetch(manifest, tmp_path / "m", tmp_path / "t", _downloader({path: b"x"}))


def test_github_files_go_to_the_tessdata_folder_without_the_tessdata_prefix(tmp_path):
    data = {"tessdata/configs/tsv": b"tessedit_create_tsv 1\n"}
    entry = {
        "repo_id": "github.com/o/r",
        "revision": "b" * 40,
        "files": [
            {
                "path": "tessdata/configs/tsv",
                "sha256": hashlib.sha256(data["tessdata/configs/tsv"]).hexdigest(),
                "size": len(data["tessdata/configs/tsv"]),
            }
        ],
        "use": "test",
    }
    path = tmp_path / "models.json"
    path.write_text(json.dumps([entry]), encoding="utf-8")
    fm.fetch(path, tmp_path / "m", tmp_path / "t", _downloader(data))
    assert (tmp_path / "t" / "configs" / "tsv").is_file()


def test_the_private_names_of_docling_that_legacy_v1_reads_exist():
    """pdf_backend.py and table_chunks.py reach into Docling; this test fails when a name is gone."""
    from docling.backend import docling_parse_backend as backend
    from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
    from docling_parse import pdf_parser

    assert callable(backend._visible_text_cells)
    assert hasattr(backend.ThreadedDoclingParsePageBackend, "get_visible_text_cells")
    assert hasattr(pdf_parser.PageParseResult, "_require_page_decoder")
    assert "get_char_cells" in inspect.getsource(pdf_parser)  # a method of the native page decoder
    assert "self._result" in inspect.getsource(backend.ThreadedDoclingParsePageBackend)
    for name in (
        "_split_by_doc_items",
        "_split_using_plain_text",
        "_merge_chunks_with_matching_metadata",
        "_doc_chunk_length",
    ):
        assert hasattr(HybridChunker, name), f"HybridChunker.{name} is gone"
