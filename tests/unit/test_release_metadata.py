from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from knowledge_hub.distribution import versions

REPO = Path(__file__).resolve().parents[2]
DIGEST = "sha256:" + "a" * 64
COMMIT = "b" * 40

spec = importlib.util.spec_from_file_location("release_metadata", REPO / "scripts" / "release_metadata.py")
assert spec is not None and spec.loader is not None
rm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rm)

pytestmark = pytest.mark.unit

COMPONENTS = {
    "schema": 1,
    "converter": {
        "repository": "ghcr.io/tkcs-lab/convert",
        "dockerfile": "Dockerfile.convert",
        "docling": "2.1.0",
        "platforms": ["linux/amd64", "linux/arm64"],
        "build_epoch": 1,
        "inputs": ["Dockerfile.convert", "convert/requirements.txt", "src/kh_convert/**/*"],
    },
}


def _tree(tmp_path: Path, **conv_over: object) -> Path:
    (tmp_path / "convert").mkdir()
    (tmp_path / "convert" / "requirements.txt").write_text("docling-slim==2.1.0\nother==1\n")
    (tmp_path / "Dockerfile.convert").write_text(
        "FROM x\nCOPY convert/requirements.txt /tmp/\nCOPY src/kh_convert /app/kh_convert\n"
        "COPY --from=build /out /out\n"
    )
    (tmp_path / "src" / "kh_convert").mkdir(parents=True)
    (tmp_path / "src" / "kh_convert" / "__init__.py").write_text('__version__ = "1.2.3"\n')
    (tmp_path / "src" / "knowledge_hub").mkdir()
    (tmp_path / "src" / "knowledge_hub" / "__init__.py").write_text('__version__ = "4.5.6"\n')
    _components(tmp_path, **conv_over)
    return tmp_path


def _components(root: Path, **conv_over: object) -> None:
    doc = json.loads(json.dumps(COMPONENTS))
    doc["converter"].update(conv_over)
    path = root / rm.COMPONENTS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))


def _set(root: Path, doc: dict) -> None:
    (root / rm.COMPONENTS).write_text(json.dumps(doc))


def test_fingerprint_is_stable(tmp_path):
    root = _tree(tmp_path)
    first = rm.fingerprint(root)
    assert first == rm.fingerprint(root)
    assert len(first) == 64 and first == first.lower()


def test_fingerprint_changes_with_an_input_file(tmp_path):
    root = _tree(tmp_path)
    before = rm.fingerprint(root)
    (root / "src" / "kh_convert" / "__init__.py").write_text('__version__ = "9"\n')
    assert rm.fingerprint(root) != before


@pytest.mark.parametrize("over", [{"build_epoch": 2}, {"platforms": ["linux/amd64"]}])
def test_fingerprint_changes_with_the_definition(tmp_path, over):
    root = _tree(tmp_path)
    before = rm.fingerprint(root)
    _components(root, **over)
    assert rm.fingerprint(root) != before


def test_fingerprint_ignores_bytecode(tmp_path):
    root = _tree(tmp_path)
    before = rm.fingerprint(root)
    cache = root / "src" / "kh_convert" / "__pycache__"
    cache.mkdir()
    (cache / "x.cpython-312.pyc").write_bytes(b"1")
    (root / "src" / "kh_convert" / "stray.pyc").write_bytes(b"2")
    assert rm.fingerprint(root) == before


def test_clean_tree_has_no_problems(tmp_path):
    assert rm.problems(_tree(tmp_path)) == []


def test_stray_release_json(tmp_path):
    root = _tree(tmp_path)
    (root / rm.RELEASE).write_text("{}")
    assert rm.problems(root) == [
        "release.json exists in the source tree: delete src/knowledge_hub/distribution/release.json"
    ]


def test_schema(tmp_path):
    root = _tree(tmp_path)
    doc = json.loads((root / rm.COMPONENTS).read_text())
    doc["schema"] = 2
    _set(root, doc)
    assert rm.problems(root) == ["components.json: schema must be 1"]


def test_converter_keys(tmp_path):
    root = _tree(tmp_path)
    doc = json.loads((root / rm.COMPONENTS).read_text())
    doc["converter"]["extra"] = 1
    _set(root, doc)
    assert rm.problems(root) == [
        "components.json: converter keys must be "
        "build_epoch, dockerfile, docling, inputs, platforms, repository"
    ]


@pytest.mark.parametrize(
    "bad", [[], "linux/amd64", ["amd64"], ["linux/amd64", "linux/amd64"], ["linux/amd64", 1]]
)
def test_platforms(tmp_path, bad):
    root = _tree(tmp_path, platforms=bad)
    assert rm.problems(root) == ["components.json: platforms must be a non-empty list of linux/<arch>"]


@pytest.mark.parametrize(
    "bad",
    [
        "ghcr.io/other/convert",
        "ghcr.io/tkcs-lab/",
        "ghcr.io/tkcs-lab/Convert",
        "ghcr.io/tkcs-lab/c,push=true",
        "ghcr.io/tkcs-lab/c\nx=1",
        "ghcr.io/tkcs-lab/c d",
        7,
    ],
)
def test_repository(tmp_path, bad):
    root = _tree(tmp_path, repository=bad)
    assert rm.problems(root) == ["components.json: repository must be ghcr.io/tkcs-lab/<name>"]


@pytest.mark.parametrize("bad", ["ghcr.io/tkcs-lab/a,b", "ghcr.io/tkcs-lab/a\nb=1"])
def test_plan_refuses_a_comma_or_newline(monkeypatch, capsys, bad):
    monkeypatch.setattr(
        rm, "release_plan", lambda root: {"version": "1", "fingerprint": "f", "converter_repository": bad}
    )
    assert rm.main(["plan"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.count("\n") == 1


@pytest.mark.parametrize("bad", [0, -1, True, "1", 1.5])
def test_build_epoch(tmp_path, bad):
    root = _tree(tmp_path, build_epoch=bad)
    assert rm.problems(root) == ["components.json: build_epoch must be a positive integer"]


def test_input_matches_no_file(tmp_path):
    root = _tree(tmp_path)
    _components(root, inputs=[*COMPONENTS["converter"]["inputs"], "convert/missing.txt"])
    assert rm.problems(root) == ["components.json: input convert/missing.txt matches no file"]


def test_dockerfile_is_not_an_input(tmp_path):
    root = _tree(tmp_path, inputs=["convert/requirements.txt", "src/kh_convert/**/*"])
    assert rm.problems(root) == ["components.json: the dockerfile Dockerfile.convert is not an input"]


def test_copy_source_not_covered(tmp_path):
    root = _tree(tmp_path)
    (root / "Dockerfile.convert").write_text(
        "FROM x\nCOPY convert/requirements.txt /tmp/\nCOPY src/kh_convert /app/kh_convert\n"
        "COPY extra.txt /e\n"
    )
    assert rm.problems(root) == [
        "components.json: Dockerfile.convert COPY source extra.txt is not covered by an input"
    ]


def test_missing_requirements_is_a_problem_not_a_traceback(tmp_path):
    root = _tree(tmp_path)
    (root / "convert" / "requirements.txt").unlink()
    found = rm.problems(root)
    assert "convert/requirements.txt is missing" in found
    assert any("matches no file" in p for p in found)


def test_docling_differs_and_unpinned(tmp_path):
    root = _tree(tmp_path, docling="2.0.0")
    assert rm.problems(root) == ["components.json: docling 2.0.0 differs from convert/requirements.txt 2.1.0"]
    (root / "convert" / "requirements.txt").write_text("other==1\n")
    assert rm.problems(root) == [
        "components.json: docling 2.0.0 differs from convert/requirements.txt unpinned"
    ]


def test_release_plan(tmp_path, capsys):
    root = _tree(tmp_path)
    plan = rm.release_plan(root)
    assert list(plan) == ["version", "fingerprint", "converter_repository"]
    assert plan == {
        "version": "4.5.6",
        "fingerprint": rm.fingerprint(root),
        "converter_repository": "ghcr.io/tkcs-lab/convert",
    }
    assert rm.main(["plan"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line.split("=")[0] for line in lines] == ["version", "fingerprint", "converter_repository"]


def test_release_document_without_a_digest(tmp_path):
    root = _tree(tmp_path)
    assert rm.release_document(root, COMMIT, None) == {
        "schema": 1,
        "product": "4.5.6",
        "source_commit": COMMIT,
        "converter": None,
    }


def test_release_document_with_a_digest(tmp_path):
    root = _tree(tmp_path)
    assert rm.release_document(root, COMMIT, DIGEST)["converter"] == {
        "image": f"ghcr.io/tkcs-lab/convert@{DIGEST}",
        "digest": DIGEST,
        "fingerprint": rm.fingerprint(root),
        "version": "1.2.3",
        "docling": "2.1.0",
        "platforms": ["linux/amd64", "linux/arm64"],
    }


@pytest.mark.parametrize("commit", ["abc", "B" * 40, "b" * 41])
def test_release_document_bad_commit(tmp_path, commit):
    with pytest.raises(ValueError, match="--commit must be 40 lowercase hex characters"):
        rm.release_document(_tree(tmp_path), commit, None)


@pytest.mark.parametrize("digest", ["sha256:abc", "a" * 64, "sha256:" + "A" * 64])
def test_release_document_bad_digest(tmp_path, digest):
    with pytest.raises(ValueError, match=r"--converter-digest must be sha256:<64 hex>"):
        rm.release_document(_tree(tmp_path), COMMIT, digest)


def test_main_check_on_the_real_repository(capsys):
    assert rm.main(["check"]) == 0
    assert capsys.readouterr().out == "release metadata: ok\n"


def test_main_fingerprint_on_the_real_repository(capsys):
    assert rm.main(["fingerprint"]) == 0
    assert capsys.readouterr().out.strip() == rm.fingerprint(REPO)


def test_main_write_loads_with_the_runtime(tmp_path):
    out = tmp_path / "release.json"
    assert rm.main(["write", "--commit", COMMIT, "--converter-digest", DIGEST, "--out", str(out)]) == 0
    text = out.read_text()
    assert text == json.dumps(json.loads(text), indent=1, sort_keys=True) + "\n"
    doc = versions.load_release(text)
    assert doc is not None and doc["converter"]["digest"] == DIGEST
    no_converter = tmp_path / "none.json"
    assert rm.main(["write", "--commit", COMMIT, "--out", str(no_converter)]) == 0
    assert versions.load_release(no_converter.read_text())["converter"] is None


def test_main_write_refuses_bad_values(tmp_path, capsys):
    out = tmp_path / "release.json"
    assert rm.main(["write", "--commit", "x", "--out", str(out)]) == 2
    assert "--commit must be 40 lowercase hex characters" in capsys.readouterr().err
    assert rm.main(["write", "--commit", COMMIT, "--converter-digest", "x", "--out", str(out)]) == 2
    assert not out.exists()


def test_main_check_reports_problems(tmp_path, monkeypatch, capsys):
    root = _tree(tmp_path, build_epoch=0)
    monkeypatch.setattr(rm, "ROOT", root)
    assert rm.main(["check"]) == 1
    assert capsys.readouterr().err == "components.json: build_epoch must be a positive integer\n"


# --- verify_index, check_versions, product_versions, notes (plan 121, p2) ---

PLATS = ["linux/amd64", "linux/arm64"]
D_AMD = "sha256:" + "1" * 64
D_ARM = "sha256:" + "2" * 64
INDEX_TYPE = "application/vnd.oci.image.index.v1+json"
LIST_TYPE = "application/vnd.docker.distribution.manifest.list.v2+json"


def _index(media: str = INDEX_TYPE, plats: tuple[str, ...] = ("amd64", "arm64")) -> dict:
    digests = {"amd64": D_AMD, "arm64": D_ARM}
    return {
        "mediaType": media,
        "manifests": [{"digest": digests[a], "platform": {"os": "linux", "architecture": a}} for a in plats],
    }


@pytest.mark.parametrize("media", [INDEX_TYPE, LIST_TYPE])
def test_verify_index_ok(media):
    got = rm.verify_index(_index(media), {"digest": DIGEST}, PLATS, {"linux/amd64": D_AMD})
    assert got == DIGEST


def test_verify_index_not_an_index():
    with pytest.raises(ValueError, match="^not an image index$"):
        rm.verify_index(
            {"mediaType": "application/vnd.oci.image.manifest.v1+json"}, {"digest": DIGEST}, PLATS, {}
        )


def test_verify_index_missing_platforms():
    with pytest.raises(ValueError, match="^missing platforms: linux/arm64$"):
        rm.verify_index(_index(plats=("amd64",)), {"digest": DIGEST}, PLATS, {})


def test_verify_index_expect_mismatch():
    with pytest.raises(ValueError, match=f"^linux/arm64 is {D_ARM}, expected {DIGEST}$"):
        rm.verify_index(_index(), {"digest": DIGEST}, PLATS, {"linux/arm64": DIGEST})


def test_verify_index_bad_digest():
    with pytest.raises(ValueError, match="^unexpected digest: sha256:zz$"):
        rm.verify_index(_index(), {"digest": "sha256:zz"}, PLATS, {})


def test_verify_index_checks_the_raw_bytes_against_the_digest():
    raw = b'{"mediaType": "x"}'
    good = "sha256:" + __import__("hashlib").sha256(raw).hexdigest()
    assert rm.verify_index(_index(), {"digest": good}, PLATS, {}, raw) == good
    with pytest.raises(ValueError, match=f"^index bytes are {good}, expected {DIGEST}$"):
        rm.verify_index(_index(), {"digest": DIGEST}, PLATS, {}, raw)


def test_verify_index_main_fails_when_the_bytes_do_not_match_the_digest(tmp_path, capsys):
    index = tmp_path / "i.json"
    manifest = tmp_path / "m.json"
    index.write_text(json.dumps(_index()))
    manifest.write_text(json.dumps({"digest": DIGEST}))
    assert rm.main(["verify-index", str(index), str(manifest), "--platforms", "linux/amd64"]) == 1
    assert "index bytes are sha256:" in capsys.readouterr().err


def test_verify_index_main_defaults_to_component_platforms(tmp_path, monkeypatch, capsys):
    index = tmp_path / "i.json"
    manifest = tmp_path / "m.json"
    index.write_text(json.dumps(_index(plats=("amd64",))))
    digest = "sha256:" + __import__("hashlib").sha256(index.read_bytes()).hexdigest()
    manifest.write_text(json.dumps({"digest": digest}))
    assert rm.main(["verify-index", str(index), str(manifest), "--platforms", "linux/amd64"]) == 0
    assert capsys.readouterr().out.strip() == f"digest={digest}"
    assert rm.main(["verify-index", str(index), str(manifest), "--platforms", "linux/arm64"]) == 1


def _listing(root: Path, **over: object) -> dict:
    doc = {
        "source_commit": COMMIT,
        "product": "4.5.6",
        "converter_digest": DIGEST,
        "converter_fingerprint": rm.fingerprint(root),
    }
    doc.update(over)
    return doc


def test_check_versions_ok(tmp_path):
    root = _tree(tmp_path)
    assert rm.check_versions(_listing(root), root, COMMIT, DIGEST) == []


def test_check_versions_each_mismatch(tmp_path):
    root = _tree(tmp_path)
    fp = rm.fingerprint(root)
    got = rm.check_versions(
        _listing(
            root, source_commit="c" * 40, product="1.0.0", converter_digest="x", converter_fingerprint="y"
        ),
        root,
        COMMIT,
        DIGEST,
    )
    assert got == [
        f"source_commit is {'c' * 40}, expected {COMMIT}",
        "product is 1.0.0, expected 4.5.6",
        f"converter_digest is x, expected {DIGEST}",
        f"converter_fingerprint is y, expected {fp}",
    ]


def test_check_versions_null_converter(tmp_path):
    root = _tree(tmp_path)
    listing = _listing(root, converter_digest=None, converter_fingerprint=None)
    assert rm.check_versions(listing, root, COMMIT, None) == []
    got = rm.check_versions(_listing(root), root, COMMIT, None)
    assert got == [
        f"converter_digest is {DIGEST}, expected None",
        f"converter_fingerprint is {rm.fingerprint(root)}, expected None",
    ]


def test_product_versions_adds_keys_and_refuses_bad_digest():
    listing = {"hub_image": "ghcr.io/x/hub:4.5.6", "product": "4.5.6"}
    doc = rm.product_versions(listing, DIGEST)
    assert doc["hub_image_digest"] == DIGEST
    assert doc["hub_image_pinned"] == f"ghcr.io/x/hub:4.5.6@{DIGEST}"
    assert doc["product"] == "4.5.6"
    with pytest.raises(ValueError):
        rm.product_versions(listing, "sha256:short")


def test_notes_with_and_without_a_converter():
    base = {"hub_image_pinned": f"hub@{DIGEST}", "source_commit": COMMIT}
    with_conv = rm.notes({**base, "converter_image": f"conv@{DIGEST}", "converter_fingerprint": "f" * 64})
    assert with_conv == (
        f"\n## Images\n\n- Hub: `hub@{DIGEST}`\n- Converter: `conv@{DIGEST}` (fingerprint `{'f' * 64}`)\n"
        f"- Source commit: `{COMMIT}`\n"
    )
    without = rm.notes({**base, "converter_image": None})
    assert "- Converter: none\n" in without
