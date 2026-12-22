"""``kh client`` against Postgres: registration, rotation, revocation and the audit events (plan 128, 3.5)."""

from __future__ import annotations

import hashlib
import json
import stat
import uuid

import psycopg
import pytest

from knowledge_hub.admin import client_cmd
from knowledge_hub.config import KhConfig
from tests.support.pg import FRESH_DB

REDIRECT = "https://chat.example.internal/oauth/callback"


@pytest.fixture
def cli(db_settings, monkeypatch, capsys):
    monkeypatch.setattr(client_cmd, "load_settings", lambda: db_settings)
    monkeypatch.setattr(client_cmd, "load_config", lambda _path: KhConfig())

    def run(*argv):
        code = client_cmd.main(list(argv))
        return code, capsys.readouterr().out

    return run


@pytest.fixture
def admin(fresh_db):
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        yield conn


def _create(cli, tmp_path, name="webui", by="ops@example.test"):
    out = tmp_path / f"{name}.secret"
    code, text = cli("create", "--name", name, "--redirect-uri", REDIRECT, "--out", str(out), "--by", by)
    assert code == 0, text
    client_id = next(w for w in text.split() if w.startswith("khc_"))
    secret = dict(line.split(": ", 1) for line in out.read_text().splitlines())["client_secret"]
    return client_id, secret, out, text


def _add_tokens(admin, client_id, n=2):
    for _ in range(n):
        admin.execute(
            "INSERT INTO kh.oauth_tokens (token_sha256, kind, family_id, family_started_at, client_id, email,"
            " scopes, resource, expires_at) VALUES (%s, 'access', %s, now(), %s, 'a@example.test',"
            " ARRAY['kh:read'], 'r', now() + interval '1 hour')",
            (uuid.uuid4().bytes, uuid.uuid4(), client_id),
        )


def _audit(admin, action):
    return admin.execute(
        "SELECT target, detail FROM kh.audit_events WHERE action = %s ORDER BY id", (action,)
    ).fetchall()


def test_create_stores_only_the_digest(cli, admin, tmp_path):
    client_id, secret, out, text = _create(cli, tmp_path)
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert "shown once: store it as a secret" in text
    assert secret not in text
    zone, by, digest, info = admin.execute(
        "SELECT zone, registered_by, secret_sha256, info FROM kh.oauth_clients WHERE client_id = %s",
        (client_id,),
    ).fetchone()
    assert (zone, by) == ("local", "ops@example.test")
    assert digest == hashlib.sha256(secret.encode()).hexdigest()
    assert info["scope"] == "kh:read"
    assert info["token_endpoint_auth_method"] == "client_secret_post"
    assert info["redirect_uris"] == [REDIRECT]
    assert secret not in json.dumps(info)
    assert _audit(admin, "client_create") == [(f"client:{client_id}", {"by": "ops@example.test"})]


def test_create_refuses_an_existing_file(cli, admin, tmp_path):
    out = tmp_path / "s"
    out.write_text("keep")
    code, text = cli("create", "--name", "n", "--redirect-uri", REDIRECT, "--out", str(out))
    assert code == 1
    assert text.strip() == f"client: {out} exists"
    assert out.read_text() == "keep"
    assert admin.execute("SELECT count(*) FROM kh.oauth_clients").fetchone()[0] == 0


def test_list_shows_no_secret_or_digest(cli, tmp_path):
    client_id, secret, _out, _ = _create(cli, tmp_path)
    digest = hashlib.sha256(secret.encode()).hexdigest()
    code, text = cli("list", "--json")
    assert code == 0
    assert secret not in text and digest not in text and "secret" not in text
    (item,) = json.loads(text)
    assert item["id"] == client_id and item["registered_by"] == "ops@example.test"
    code, text = cli("list")
    assert client_id in text and digest not in text and secret not in text


def test_rotate_replaces_the_digest_and_ends_tokens(cli, admin, tmp_path):
    client_id, old, _out, _ = _create(cli, tmp_path)
    _add_tokens(admin, client_id)
    other, *_ = _create(cli, tmp_path, name="other")
    _add_tokens(admin, other, 1)
    out = tmp_path / "new.secret"
    code, text = cli("rotate", client_id, "--out", str(out), "--by", "ops@example.test")
    assert code == 0, text
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    new = dict(line.split(": ", 1) for line in out.read_text().splitlines())["client_secret"]
    assert new != old
    digest = admin.execute(
        "SELECT secret_sha256 FROM kh.oauth_clients WHERE client_id = %s", (client_id,)
    ).fetchone()[0]
    assert digest == hashlib.sha256(new.encode()).hexdigest()
    counts = dict(admin.execute("SELECT client_id, count(*) FROM kh.oauth_tokens GROUP BY 1").fetchall())
    assert counts == {other: 1}
    assert _audit(admin, "client_rotate") == [(f"client:{client_id}", {"by": "ops@example.test"})]


def test_revoke_ends_tokens_and_the_client(cli, admin, tmp_path):
    client_id, *_ = _create(cli, tmp_path)
    _add_tokens(admin, client_id)
    code, text = cli("revoke", client_id, "--config", "kh.yaml")
    assert code == 0, text
    assert admin.execute("SELECT count(*) FROM kh.oauth_tokens").fetchone()[0] == 0
    assert admin.execute("SELECT count(*) FROM kh.oauth_clients").fetchone()[0] == 0
    ((target, detail),) = _audit(admin, "client_revoke")
    assert target == f"client:{client_id}" and "by" in detail


def test_unknown_client_is_refused(cli, admin, tmp_path):
    before = admin.execute("SELECT count(*) FROM kh.audit_events").fetchone()[0]
    out = tmp_path / "x"
    assert cli("rotate", "khc_nope", "--out", str(out)) == (1, "client: khc_nope not found\n")
    assert not out.exists()
    assert cli("revoke", "khc_nope") == (1, "client: khc_nope not found\n")
    assert admin.execute("SELECT count(*) FROM kh.audit_events").fetchone()[0] == before


def test_dynamic_clients_are_not_touched(cli, admin, tmp_path):
    admin.execute("INSERT INTO kh.oauth_clients (client_id, info) VALUES ('dyn', '{}')")
    assert cli("revoke", "dyn") == (1, "client: dyn not found\n")
    assert json.loads(cli("list", "--json")[1]) == []
