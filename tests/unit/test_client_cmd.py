"""``kh client``: argument checks, the secret file and the stored shape (plan 128, 3.5)."""

from __future__ import annotations

import hashlib
import os
import stat

import pytest

from knowledge_hub.admin import client_cmd
from knowledge_hub.admin.client_cmd import client_info, new_secret, open_secret_file, redirect_problem

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "uri",
    [
        "https://chat.example.internal/cb",
        "https://chat.example.internal:8443/a/b?x=1",
    ],
)
def test_good_redirect_uris(uri):
    assert redirect_problem(uri) is None


@pytest.mark.parametrize(
    "uri",
    [
        "http://chat.example.internal/cb",
        "https://user@chat.example.internal/cb",
        "https://user:pw@chat.example.internal/cb",
        "https://chat.example.internal/cb#frag",
        "https://chat.example.internal/cb#",
        "https:///cb",
        "javascript:alert(1)",
        "chat.example.internal/cb",
        "",
    ],
)
def test_bad_redirect_uris(uri):
    assert redirect_problem(uri)


def test_secret_is_256_bits_and_digest_matches():
    secret, digest = new_secret()
    assert len(secret) == 43
    assert digest == hashlib.sha256(secret.encode()).hexdigest()
    assert new_secret()[0] != secret


def test_info_shape():
    info = client_info("khc_ab", "webui", "https://x.example/cb")
    assert info["scope"] == "kh:read"
    assert info["token_endpoint_auth_method"] == "client_secret_post"
    assert info["redirect_uris"] == ["https://x.example/cb"]
    assert info["client_name"] == "webui"
    assert "client_secret" not in info


def test_secret_file_is_mode_0600_and_never_overwritten(tmp_path):
    path = tmp_path / "s"
    old = os.umask(0)
    try:
        fd = open_secret_file(path)
    finally:
        os.umask(old)
    assert fd is not None
    os.close(fd)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert open_secret_file(path) is None


def test_create_refuses_an_existing_file_before_any_database_call(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(client_cmd, "load_settings", lambda: pytest.fail("no settings needed"))
    out = tmp_path / "s"
    out.write_text("keep")
    args = client_cmd._parser().parse_args(
        ["create", "--name", "n", "--redirect-uri", "https://x.example/cb", "--out", str(out)]
    )
    import asyncio

    assert asyncio.run(client_cmd._create(args, None)) == 1
    assert capsys.readouterr().out.strip() == f"client: {out} exists"
    assert out.read_text() == "keep"


def test_create_refuses_a_bad_uri_and_writes_no_file(tmp_path, capsys):
    import asyncio

    out = tmp_path / "s"
    args = client_cmd._parser().parse_args(
        ["create", "--name", "n", "--redirect-uri", "http://x.example/cb", "--out", str(out)]
    )
    assert asyncio.run(client_cmd._create(args, None)) == 1
    assert "https" in capsys.readouterr().out
    assert not out.exists()


def test_out_is_required():
    with pytest.raises(SystemExit):
        client_cmd._parser().parse_args(["create", "--name", "n", "--redirect-uri", "https://x.example/cb"])
    with pytest.raises(SystemExit):
        client_cmd._parser().parse_args(["rotate", "khc_1"])
