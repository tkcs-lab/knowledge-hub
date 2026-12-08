"""POST /ingest/upload and sync_document with an upload (plan 111, 3.6)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import timedelta

import httpx
import psycopg
import pytest

from knowledge_hub.app import build_app
from knowledge_hub.auth.claims import Caller
from knowledge_hub.auth.keys import create_key
from knowledge_hub.ingest.upload import UploadEndpoint
from knowledge_hub.mcp.errors import UNKNOWN_UPLOAD
from knowledge_hub.policy.engine import DENIED
from knowledge_hub.processing.formats import DOCX
from tests.support.mcp_client import BASE_URL, HOST
from tests.support.pg import FRESH_DB
from tests.support.processed import make_upload
from tests.support.seed import add_policy

pytestmark = pytest.mark.integration

PDF = "application/pdf"
DATA = b"%PDF-1.7\n" + b"0123456789" * 50
SOURCE = "drive"
CONVERTER = "http://convert.test:8090"


@pytest.fixture
def app_settings(db_settings):
    """The app settings of the tests, with document processing on."""
    return db_settings.model_copy(update={"env": "test", "allowed_hosts": HOST, "converter_url": CONVERTER})


@pytest.fixture
def admin(seeded_db, fresh_db):
    """Superuser connection with two document policies of group all: pdfs (PDF and DOCX) and md."""
    with psycopg.connect(fresh_db.admin_dsn(FRESH_DB), autocommit=True) as conn:
        common = dict(kind="document", sources=[SOURCE], authority="unverified", max_authority="reference",
                      publish="auto", on_update="publish")
        add_policy(conn, "pdfs", "all", content_types=["text/markdown", PDF, DOCX], **common)
        add_policy(conn, "md", "all", content_types=["text/markdown"], **common)
        yield conn


@pytest.fixture
def make_key(admin, fresh_db):
    async def make(policy: str = "pdfs", tools=("upload", "sync_document")) -> tuple[str, Caller]:
        async with await psycopg.AsyncConnection.connect(fresh_db.dsn("kh_migrator", FRESH_DB)) as conn:
            full = await create_key(conn, group="all", tools=list(tools), name="n8n", created_by="test",
                                    policy=policy)
            await conn.commit()
        key_id = full.split(".")[0].removeprefix("khk_")
        caller = Caller(sub=f"key:{key_id}", principal_type="n8n_workflow", email=None,
                        audiences=frozenset({"all"}), token_id=key_id, tools=frozenset(tools), policy=policy)
        return full, caller

    return make


def _client(settings, deps) -> httpx.AsyncClient:
    app = build_app(settings, deps)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE_URL)


@pytest.fixture
async def http(app_settings, deps):
    async with _client(app_settings, deps) as client:
        yield client


async def _post(
    http, key: str | None, data: bytes = DATA, content_type: str = PDF, **headers
) -> httpx.Response:
    sent = {"content-type": content_type, "x-kh-source": SOURCE}
    if key is not None:
        sent["authorization"] = f"Bearer {key}"
    sent.update({k.replace("_", "-"): v for k, v in headers.items()})
    return await http.post("/ingest/upload", content=data, headers=sent)


def _error(resp: httpx.Response) -> str:
    assert resp.headers["content-type"] == "application/json"
    return resp.json()["error"]


async def _direct(endpoint: UploadEndpoint, headers: list[tuple[bytes, bytes]], chunks: list[bytes]):
    """Call the endpoint as ASGI with the body in ``chunks``; return ``(status, body)``."""
    pending = list(chunks)
    sent: list[dict] = []

    async def receive():
        if not pending:
            return {"type": "http.disconnect"}
        chunk = pending.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(pending)}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/ingest/upload", "headers": headers}
    await endpoint(scope, receive, send)
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:])


def _sync_args(upload: str, ref: str = "manuals/a.pdf", **over) -> dict:
    return {"source": SOURCE, "source_ref": ref, "title": "Manual A", "body": "", "content_type": PDF,
            "upload": upload, **over}


async def test_upload_of_a_pdf_under_a_policy_that_lists_it(http, mcp_client, admin, make_key, deps):
    key, caller = await make_key()
    resp = await _post(http, key)
    assert resp.status_code == 200, resp.text
    out = resp.json()
    upload_id = out["upload"].removeprefix("upl:")
    assert out["upload"].startswith("upl:") and str(uuid.UUID(upload_id)) == upload_id
    assert out["sha256"] == hashlib.sha256(DATA).hexdigest() and out["size"] == len(DATA)
    row = admin.execute(
        "SELECT key_sub, policy, audience, blob_key, sha256, size, content_type, consumed_at,"
        " expires_at - created_at FROM kh.uploads WHERE id = %s", (upload_id,)
    ).fetchone()
    blob = f"docs/_in/{upload_id}/{out['sha256']}"
    assert row[:8] == (caller.sub, "pdfs", "all", blob, out["sha256"], len(DATA), PDF, None)
    assert row[8] == timedelta(hours=24)
    assert deps.blobs.objects[blob] == (DATA, PDF)

    res = await mcp_client.call(caller, "sync_document", _sync_args(out["upload"]))
    assert not res.is_error, res.text
    assert res.data["state"] == "pending" and res.data["processing"] is True
    rev = admin.execute(
        "SELECT blob_key, sha256, size, content_type FROM kh.document_revisions WHERE id = %s",
        (res.data["revision"],),
    ).fetchone()
    assert rev == (blob, out["sha256"], len(DATA), PDF)
    consumed = admin.execute(
        "SELECT revision_id::text FROM kh.uploads WHERE id = %s", (upload_id,)
    ).fetchone()
    assert consumed == (res.data["revision"],)
    assert admin.execute(
        "SELECT count(*) FROM kh.index_jobs"
        " WHERE kind = 'process_revision' AND payload ->> 'revision_id' = %s",
        (res.data["revision"],),
    ).fetchone() == (1,)
    assert list(deps.blobs.objects) == [blob]  # the revision uses the upload's blob, no copy

    again = await mcp_client.call(caller, "sync_document", _sync_args(out["upload"], ref="manuals/b.pdf"))
    assert again.is_error and again.text.endswith(f": {UNKNOWN_UPLOAD}")  # single use


async def test_unchanged_upload_is_not_processing(http, mcp_client, make_key):
    key, caller = await make_key()
    upload = (await _post(http, key)).json()["upload"]
    first = await mcp_client.call(caller, "sync_document", _sync_args(upload))
    assert not first.is_error and first.data["processing"] is True, first.text
    upload = (await _post(http, key)).json()["upload"]  # the same bytes again
    again = await mcp_client.call(caller, "sync_document", _sync_args(upload))
    assert not again.is_error, again.text
    assert again.data["unchanged"] is True and again.data["processing"] is False


async def test_upload_of_another_key_is_refused(http, mcp_client, admin, make_key):
    key, _ = await make_key()
    _, other = await make_key()
    resp = await _post(http, key)
    assert resp.status_code == 200, resp.text
    res = await mcp_client.call(other, "sync_document", _sync_args(resp.json()["upload"]))
    assert res.is_error and res.text.endswith(f": {UNKNOWN_UPLOAD}")
    assert admin.execute("SELECT count(*) FROM kh.uploads WHERE consumed_at IS NOT NULL").fetchone() == (0,)


async def test_upload_with_a_type_the_policy_does_not_list_is_refused(http, admin, make_key, deps):
    key, caller = await make_key(policy="md")
    resp = await _post(http, key)
    assert resp.status_code == 403 and _error(resp) == DENIED
    event = admin.execute(
        "SELECT policy, detail FROM kh.audit_events WHERE action = 'policy_denied'"
    ).fetchall()
    assert event == [("md", {"tool": "upload", "reason": "upload"})]
    # a source outside the policy, and no source at all, are refused the same way
    pdf_key, _ = await make_key()
    for source in ("wiki", ""):
        resp = await _post(http, pdf_key, x_kh_source=source)
        assert resp.status_code == 403 and _error(resp) == DENIED
    assert admin.execute("SELECT count(*) FROM kh.uploads").fetchone() == (0,)
    assert deps.blobs.objects == {}


async def test_declared_type_that_does_not_match_the_bytes_is_refused(http, admin, make_key, deps):
    key, _ = await make_key()
    resp = await _post(http, key, data=b"\x89PNG\r\n\x1a\n" + b"0" * 100)
    assert resp.status_code == 400 and _error(resp) == "the file does not match its content type"
    resp = await _post(http, key, data=b"not a zip", content_type=DOCX)
    assert resp.status_code == 400 and _error(resp) == "the file does not match its content type"
    assert admin.execute("SELECT count(*) FROM kh.uploads").fetchone() == (0,)
    assert deps.blobs.objects == {}


async def test_upload_without_a_converter_is_refused(app_settings, deps, admin, make_key):
    key, _ = await make_key()
    async with _client(app_settings.model_copy(update={"converter_url": None}), deps) as http:
        resp = await _post(http, key)
        assert resp.status_code == 503 and _error(resp) == "document processing is not configured"
        # before the policy: a key bound to a policy without PDFs gets the same answer
        md_key, _ = await make_key(policy="md")
        resp = await _post(http, md_key)
        assert resp.status_code == 503
        # after the key check
        resp = await _post(http, None)
        assert resp.status_code == 401 and resp.content == b""
    denied = "SELECT count(*) FROM kh.audit_events WHERE action = 'policy_denied'"
    assert admin.execute(denied).fetchone() == (0,)


async def test_upload_needs_a_key_with_upload(http, make_key):
    for key in (None, "khk_aaaaaaaaaa." + "A" * 43, "not-a-key"):
        resp = await _post(http, key)
        assert resp.status_code == 401 and resp.content == b""
    no_upload, _ = await make_key(tools=("sync_document",))
    resp = await _post(http, no_upload)
    assert resp.status_code == 401 and resp.content == b""


async def test_upload_needs_content_length(http, make_key, deps):
    key, _ = await make_key()

    async def chunks():
        yield DATA[:100]
        yield DATA[100:]

    resp = await http.post(
        "/ingest/upload", content=chunks(),
        headers={"authorization": f"Bearer {key}", "content-type": PDF, "x-kh-source": SOURCE},
    )
    assert "content-length" not in resp.request.headers
    assert resp.status_code == 411
    assert deps.blobs.objects == {}


async def test_upload_too_large(app_settings, deps, admin, make_key):
    key, _ = await make_key()
    settings = app_settings.model_copy(update={"max_original_bytes": 100})
    async with _client(settings, deps) as http:
        resp = await _post(http, key)
        assert resp.status_code == 413 and _error(resp) == "the file is too large"
    # a body longer than its Content-Length stops at the first byte past it
    endpoint = UploadEndpoint(app_settings, deps)
    headers = [(b"host", HOST.encode()), (b"authorization", f"Bearer {key}".encode()),
               (b"content-type", PDF.encode()), (b"x-kh-source", SOURCE.encode()), (b"content-length", b"20")]
    status, body = await _direct(endpoint, headers, [DATA[:15], DATA[15:30], DATA[30:]])
    assert status == 413 and json.loads(body) == {"error": "the file is too large"}
    # a Content-Length of thousands of digits is too large, not an error
    huge = [*headers[:-1], (b"content-length", b"9" * 5000)]
    status, body = await _direct(endpoint, huge, [DATA])
    assert status == 413 and json.loads(body) == {"error": "the file is too large"}
    assert admin.execute("SELECT count(*) FROM kh.uploads").fetchone() == (0,)
    assert deps.blobs.objects == {}


async def test_upload_refuses_ole_file(http, make_key, deps):
    key, _ = await make_key()
    resp = await _post(http, key, data=b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 100, content_type=DOCX)
    assert resp.status_code == 415 and _error(resp) == "the content type is not supported"
    resp = await _post(http, key, content_type="application/msword")
    assert resp.status_code == 415 and _error(resp) == "the content type is not supported"
    assert deps.blobs.objects == {}


async def test_upload_not_on_public_host(app_settings, deps, admin, make_key):
    key, _ = await make_key()
    settings = app_settings.model_copy(
        update={"public_url": "https://hub.example.com", "allowed_hosts": f"{HOST},hub.example.com"}
    )
    async with _client(settings, deps) as http:
        resp = await _post(http, key, host="hub.example.com")
        assert resp.status_code == 404 and resp.content == b""
        ok = await _post(http, key)  # the internal host still works
        assert ok.status_code == 200, ok.text
    # the endpoint refuses the public host by itself too, without the guard in front of it
    endpoint = UploadEndpoint(settings, deps)
    headers = [(b"host", b"hub.example.com:443"), (b"authorization", f"Bearer {key}".encode()),
               (b"content-type", PDF.encode()), (b"x-kh-source", SOURCE.encode()),
               (b"content-length", str(len(DATA)).encode())]
    status, body = await _direct(endpoint, headers, [DATA])
    assert status == 404 and body == b""
    assert admin.execute("SELECT count(*) FROM kh.uploads").fetchone() == (1,)


async def test_upload_needs_allowed_host(app_settings, deps, make_key):
    key, _ = await make_key()
    assert app_settings.public_url is None
    async with _client(app_settings, deps) as http:
        for host in ("evil.example", "evil.example:8080", ""):
            resp = await _post(http, key, host=host)
            assert resp.status_code == 404 and resp.content == b""
    async with _client(app_settings.model_copy(update={"allowed_hosts": ""}), deps) as http:
        resp = await _post(http, key)
        assert resp.status_code == 404 and resp.content == b""
    assert deps.blobs.objects == {}


async def test_get_on_a_wrong_host_is_404_before_the_method_check(app_settings, deps):
    assert app_settings.public_url is None
    async with _client(app_settings, deps) as http:
        resp = await http.get("/ingest/upload", headers={"host": "evil.example"})
        assert resp.status_code == 404 and resp.content == b""
        resp = await http.get("/ingest/upload")  # the internal host: the endpoint's own 405
        assert resp.status_code == 405 and resp.headers["allow"] == "POST"


async def test_open_upload_cap_per_key(app_settings, deps, admin, make_key):
    key, caller = await make_key()
    other, _ = await make_key()
    settings = app_settings.model_copy(update={"uploads_per_key": 2})
    async with _client(settings, deps) as http:
        for n in range(2):
            resp = await _post(http, key, data=DATA + str(n).encode())
            assert resp.status_code == 200, resp.text
        resp = await _post(http, key, data=DATA + b"2")
        assert resp.status_code == 429 and _error(resp) == "too many open uploads"
        assert (await _post(http, other)).status_code == 200  # the cap is per key
        # expired and consumed uploads no longer count
        admin.execute("UPDATE kh.uploads SET expires_at = now() - interval '1 second' WHERE key_sub = %s",
                      (caller.sub,))
        assert (await _post(http, key, data=DATA + b"3")).status_code == 200
    assert admin.execute("SELECT count(*) FROM kh.uploads").fetchone() == (4,)
    assert len(deps.blobs.objects) == 4


async def test_sync_with_unknown_upload_answers_unknown_upload(mcp_client, admin, make_key):
    _, caller = await make_key()
    for upload in (f"upl:{uuid.uuid4()}", "upl:nonsense", str(uuid.uuid4())):
        res = await mcp_client.call(caller, "sync_document", _sync_args(upload))
        assert res.is_error and res.text.endswith(f": {UNKNOWN_UPLOAD}"), upload
    expired = make_upload(admin, key_sub=caller.sub, policy="pdfs", audience="all", content_type=PDF,
                          data=DATA, expires_in=timedelta(hours=-1))
    res = await mcp_client.call(caller, "sync_document", _sync_args(f"upl:{expired}"))
    assert res.is_error and res.text.endswith(f": {UNKNOWN_UPLOAD}")
    # the key's own upload under another policy passes the read and is refused by the definer
    foreign = make_upload(admin, key_sub=caller.sub, policy="md", audience="all", content_type=PDF, data=DATA)
    res = await mcp_client.call(caller, "sync_document", _sync_args(f"upl:{foreign}"))
    assert res.is_error and res.text.endswith(f": {UNKNOWN_UPLOAD}")
    assert admin.execute("SELECT count(*) FROM kh.document_revisions r JOIN kh.documents d"
                         " ON d.id = r.document_id WHERE d.policy = 'pdfs'").fetchone() == (0,)
