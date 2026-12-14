from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support.fake_ollama import serve

pytestmark = pytest.mark.unit


@pytest.fixture
def fake(tmp_path: Path) -> Iterator[tuple[str, Path]]:
    down = tmp_path / "down"
    server = serve(0, str(down))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", down
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def _embed(base: str, inputs: object) -> dict:
    req = urllib.request.Request(
        f"{base}/api/embed", data=json.dumps({"model": "bge-m3", "input": inputs}).encode(), method="POST"
    )
    with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
        return json.load(resp)


def test_tags(fake: tuple[str, Path]) -> None:
    with urllib.request.urlopen(f"{fake[0]}/api/tags", timeout=5) as resp:  # noqa: S310
        assert json.load(resp) == {"models": [{"name": "bge-m3:latest"}]}


def test_embed_length_and_determinism(fake: tuple[str, Path]) -> None:
    out = _embed(fake[0], ["a", "b"])["embeddings"]
    assert len(out) == 2 and all(len(v) == 1024 for v in out)
    assert out[0] != out[1]
    assert _embed(fake[0], "a")["embeddings"][0] == out[0]


def test_down_file_answers_503(fake: tuple[str, Path]) -> None:
    base, down = fake
    down.touch()
    with pytest.raises(urllib.error.HTTPError) as exc:
        _embed(base, "a")
    assert exc.value.code == 503
    down.unlink()
    assert len(_embed(base, "a")["embeddings"][0]) == 1024


def test_pull(fake: tuple[str, Path]) -> None:
    req = urllib.request.Request(f"{fake[0]}/api/pull", data=b"{}", method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
        assert json.load(resp) == {"status": "success"}
