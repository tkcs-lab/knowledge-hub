"""Migration 0020: the processing gate and the content type in the digest (plan 111, 3.3, 3.4)."""

from __future__ import annotations

import hashlib
import uuid
from datetime import timedelta

import pytest

from tests.integration import test_submit_definer as base
from tests.integration.test_submit_definer import KEY_SUB, add_policy, error_of, key_conn, one, submit
from tests.support.processed import make_upload

pytestmark = pytest.mark.integration
admin = base.admin  # the superuser connection fixture of the submit tests

PDF = "application/pdf"
DATA = b"%PDF-1.7 a small original"
UNKNOWN = ("P0K11", "unknown upload")


def sha_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def upload_fields(upload, data: bytes = DATA, content_type: str = PDF, **over) -> dict:
    fields = dict(
        upload=str(upload), blob_key="", sha256=sha_of(data), size=len(data), content_type=content_type
    )
    fields.update(over)
    return fields


@pytest.fixture
def pdf_policy(admin):
    add_policy(admin, "pdfs", content_types=["application/pdf", "text/markdown"])
    return "pdfs"


def mk(admin, **over) -> uuid.UUID:
    args = dict(key_sub=KEY_SUB, policy="pdfs", audience="all", content_type=PDF, data=DATA)
    args.update(over)
    return make_upload(admin, **args)


def submit_pdf(key, upload, ref="drive:specs/p", **over) -> dict:
    return submit(key, ref=ref, policy="pdfs", **upload_fields(upload, **over))


def test_processed_revision_stays_pending_under_auto_policy(admin, fresh_db, pdf_policy):
    up = mk(admin)
    with key_conn(fresh_db, policy="pdfs") as key:
        got = submit_pdf(key, up)
    assert got["state"] == "pending" and got["processing"] is True and got["unchanged"] is False
    assert got["restore_revision_id"] is None
    assert one(
        admin, "SELECT state, blob_key FROM kh.document_revisions WHERE id = %s", (got["revision_id"],)
    ) == ("pending", f"docs/_in/{up}/{sha_of(DATA)}")
    assert one(
        admin,
        "SELECT state, published_revision IS NULL FROM kh.documents WHERE id = %s",
        (got["document_id"],),
    ) == ("draft", True)
    assert one(
        admin,
        "SELECT count(*) FROM kh.index_jobs WHERE kind = 'index_document' AND payload ->> 'revision_id' = %s",
        (got["revision_id"],),
    ) == (0,)


def test_processed_revision_stores_publish_rule_now(admin, fresh_db, pdf_policy):
    with key_conn(fresh_db, policy="pdfs") as key:
        first = submit_pdf(key, mk(admin))
    assert one(
        admin,
        "SELECT publish_rule, publish_authority FROM kh.document_revisions WHERE id = %s",
        (first["revision_id"],),
    ) == ("now", "unverified")
    # a manual policy waits for an approver; the reduced rule stores the reduced authority
    add_policy(admin, "manual", content_types=[PDF], publish="approval")
    up = mk(admin, policy="manual")
    with key_conn(fresh_db, policy="manual") as key:
        pending = submit(key, ref="drive:m", policy="manual", **upload_fields(up))
    assert one(
        admin,
        "SELECT publish_rule, publish_authority FROM kh.document_revisions WHERE id = %s",
        (pending["revision_id"],),
    ) == ("pending", None)
    # an update under publish_reduced stores the reduced authority
    add_policy(
        admin,
        "reduce",
        content_types=["application/pdf", "text/markdown"],
        on_update="publish_reduced",
        reduced_authority="unverified",
        authority="reference",
    )
    with key_conn(fresh_db, policy="reduce") as key:
        submit(key, ref="drive:r", policy="reduce")  # native creation, published
        upd = submit(key, ref="drive:r", policy="reduce", **upload_fields(mk(admin, policy="reduce")))
    assert one(
        admin,
        "SELECT publish_rule, publish_authority, state FROM kh.document_revisions WHERE id = %s",
        (upd["revision_id"],),
    ) == ("reduced", "unverified", "pending")
    assert upd["restore_revision_id"] is None
    # a native revision keeps rule none
    with key_conn(fresh_db, policy="pdfs") as key:
        native = submit(key, ref="drive:n", policy="pdfs")
    assert one(
        admin,
        "SELECT publish_rule, publish_authority, state FROM kh.document_revisions WHERE id = %s",
        (native["revision_id"],),
    ) == ("none", None, "published")


def test_processed_revision_queues_process_job(admin, fresh_db, pdf_policy):
    up = mk(admin)
    with key_conn(fresh_db, policy="pdfs") as key:
        got = submit_pdf(key, up)
    rows = admin.execute(
        "SELECT kind, payload ->> 'revision_id', state FROM kh.index_jobs WHERE kind = 'process_revision'"
    ).fetchall()
    assert rows == [("process_revision", got["revision_id"], "queued")]
    assert one(
        admin, "SELECT consumed_at IS NOT NULL, revision_id::text FROM kh.uploads WHERE id = %s", (up,)
    ) == (True, got["revision_id"])


def test_upload_is_single_use(admin, fresh_db, pdf_policy):
    up = mk(admin)
    with key_conn(fresh_db, policy="pdfs") as key:
        submit_pdf(key, up)
        assert error_of(lambda: submit_pdf(key, up, ref="drive:specs/other")) == UNKNOWN
    assert one(admin, "SELECT count(*) FROM kh.document_revisions WHERE content_type = %s", (PDF,)) == (1,)


def test_upload_of_other_key_is_refused(admin, fresh_db, pdf_policy):
    up = mk(admin, key_sub="n8n-token:someone-else")
    with key_conn(fresh_db, policy="pdfs") as key:
        assert error_of(lambda: submit_pdf(key, up)) == UNKNOWN
        # a missing upload and a malformed one answer the same
        assert error_of(lambda: submit_pdf(key, uuid.uuid4())) == UNKNOWN
        assert error_of(lambda: submit_pdf(key, "not-a-uuid")) == UNKNOWN
        assert error_of(lambda: submit_pdf(key, "")) == UNKNOWN
    # another policy or another group of the upload is refused too
    add_policy(admin, "other", content_types=[PDF])
    bad_policy = mk(admin, policy="other")
    with key_conn(fresh_db, policy="pdfs") as key:
        assert error_of(lambda: submit_pdf(key, bad_policy)) == UNKNOWN
    assert one(admin, "SELECT count(*) FROM kh.uploads WHERE consumed_at IS NOT NULL") == (0,)


def test_expired_upload_is_refused(admin, fresh_db, pdf_policy):
    up = mk(admin, expires_in=timedelta(seconds=-1))
    with key_conn(fresh_db, policy="pdfs") as key:
        assert error_of(lambda: submit_pdf(key, up)) == UNKNOWN


def test_upload_hash_mismatch_is_refused(admin, fresh_db, pdf_policy):
    up = mk(admin)
    other = b"%PDF-1.7 different bytes"
    with key_conn(fresh_db, policy="pdfs") as key:
        assert error_of(lambda: submit_pdf(key, up, sha256=sha_of(other))) == UNKNOWN
        assert error_of(lambda: submit_pdf(key, up, size=len(DATA) + 1)) == UNKNOWN
        png = "image/png"
        add_policy(admin, "imgs", content_types=[PDF, png])
        with key_conn(fresh_db, policy="imgs") as imgs:
            assert (
                error_of(
                    lambda: submit(imgs, ref="drive:i", policy="imgs", **upload_fields(up, content_type=png))
                )
                == UNKNOWN
            )
    # the upload stays usable with its own values
    with key_conn(fresh_db, policy="pdfs") as key:
        assert submit_pdf(key, up)["processing"] is True


def test_native_revision_with_upload_is_refused(admin, fresh_db, pdf_policy):
    up = mk(admin)
    with key_conn(fresh_db, policy="pdfs") as key:
        assert error_of(lambda: submit(key, ref="drive:n", policy="pdfs", upload=str(up))) == UNKNOWN
        # a processed type without an upload is refused too
        assert error_of(lambda: submit(key, ref="drive:p", policy="pdfs", content_type=PDF)) == UNKNOWN
    assert one(
        admin, "SELECT count(*) FROM kh.document_revisions WHERE submitted_by_sub = %s", (KEY_SUB,)
    ) == (0,)
    assert one(admin, "SELECT consumed_at FROM kh.uploads WHERE id = %s", (up,)) == (None,)


def test_digest_differs_by_content_type(admin):
    args = ("a" * 64, "document", "T", ["l"], None, [], [], "unverified", None, "docs", uuid.uuid4())

    def digest(content_type):
        return one(
            admin,
            "SELECT kh.revision_digest(%s, %s, %s, %s, %s::text[], %s::date, %s::text[], %s::text[],"
            " %s, %s::uuid, %s, %s::uuid)",
            (args[0], content_type, *args[1:]),
        )[0]

    assert digest("text/markdown") != digest(PDF)
    assert digest(PDF) == digest(PDF)


def test_stored_digest_covers_content_type(admin, fresh_db, pdf_policy):
    with key_conn(fresh_db, policy="pdfs") as key:
        got = submit_pdf(key, mk(admin))
    stored, doc = one(
        admin, "SELECT digest, document_id FROM kh.document_revisions WHERE id = %s", (got["revision_id"],)
    )
    expect = one(
        admin,
        "SELECT kh.revision_digest(%s, %s, 'document', 'Spec', '{}', '2027-01-01', '{}', '{}',"
        " 'unverified', NULL, 'pdfs', %s)",
        (sha_of(DATA), PDF, doc),
    )[0]
    assert stored == expect


def test_unchanged_revision_does_not_consume_upload(admin, fresh_db, pdf_policy):
    with key_conn(fresh_db, policy="pdfs") as key:
        first = submit_pdf(key, mk(admin))
        again = mk(admin)
        # the same content and metadata as the newest pending revision: answered unchanged, upload kept
        same = submit_pdf(key, again)
    assert same["unchanged"] is True and same["revision_id"] == first["revision_id"]
    assert "processing" not in same
    assert one(admin, "SELECT consumed_at, revision_id FROM kh.uploads WHERE id = %s", (again,)) == (
        None,
        None,
    )
    assert one(admin, "SELECT count(*) FROM kh.index_jobs WHERE kind = 'process_revision'") == (1,)


def test_only_one_revision_digest_function(admin):
    rows = admin.execute(
        "SELECT pronargs FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
        " WHERE n.nspname = 'kh' AND p.proname = 'revision_digest'"
    ).fetchall()
    assert rows == [(12,)]
