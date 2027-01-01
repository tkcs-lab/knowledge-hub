from __future__ import annotations

import io
from datetime import UTC, datetime

import pytest
from botocore.exceptions import ClientError
from botocore.response import StreamingBody

from knowledge_hub.blobs import BlobExistsError, BlobNotFound
from tests.support.blobs import TEST_BUCKET, TEST_ENDPOINT, MemoryBlobStore, make_s3_store_with_stubber


async def test_memory_round_trip_and_delete() -> None:
    store = MemoryBlobStore()
    await store.put("a/b", b"hello", "text/plain")
    assert await store.get("a/b") == b"hello"
    await store.delete("a/b")
    with pytest.raises(BlobNotFound):
        await store.get("a/b")
    await store.delete("a/b")  # deleting a missing key is not an error


async def test_memory_not_found() -> None:
    with pytest.raises(BlobNotFound):
        await MemoryBlobStore().get("nope")


def test_s3_client_uses_path_style_and_endpoint() -> None:
    store, _ = make_s3_store_with_stubber()
    assert store._client.meta.config.s3["addressing_style"] == "path"
    assert store._client.meta.config.signature_version == "s3v4"
    assert store._client.meta.endpoint_url == TEST_ENDPOINT


async def test_s3_put_builds_request() -> None:
    store, stubber = make_s3_store_with_stubber()
    stubber.add_response(
        "put_object",
        {},
        {"Bucket": TEST_BUCKET, "Key": "raw/1", "Body": b"data", "ContentType": "text/markdown"},
    )
    await store.put("raw/1", b"data", "text/markdown")
    stubber.assert_no_pending_responses()


async def test_s3_get_returns_bytes() -> None:
    store, stubber = make_s3_store_with_stubber()
    body = StreamingBody(io.BytesIO(b"payload"), len(b"payload"))
    stubber.add_response("get_object", {"Body": body}, {"Bucket": TEST_BUCKET, "Key": "raw/1"})
    assert await store.get("raw/1") == b"payload"
    stubber.assert_no_pending_responses()


async def test_s3_delete_builds_request() -> None:
    store, stubber = make_s3_store_with_stubber()
    stubber.add_response("delete_object", {}, {"Bucket": TEST_BUCKET, "Key": "raw/1"})
    await store.delete("raw/1")
    stubber.assert_no_pending_responses()


async def test_s3_missing_key_maps_to_blob_not_found() -> None:
    store, stubber = make_s3_store_with_stubber()
    stubber.add_client_error(
        "get_object",
        service_error_code="NoSuchKey",
        http_status_code=404,
        expected_params={"Bucket": TEST_BUCKET, "Key": "x"},
    )
    with pytest.raises(BlobNotFound):
        await store.get("x")


async def test_s3_other_errors_propagate() -> None:
    from botocore.exceptions import ClientError

    store, stubber = make_s3_store_with_stubber()
    stubber.add_client_error("get_object", service_error_code="AccessDenied", http_status_code=403)
    with pytest.raises(ClientError):
        await store.get("x")


async def test_memory_put_new_refuses_an_existing_key_and_tamper_replaces_bytes() -> None:
    store = MemoryBlobStore()
    await store.put_new("k", b"one", "text/plain")
    with pytest.raises(BlobExistsError):
        await store.put_new("k", b"two", "text/plain")
    store.tamper("k", b"forged")
    assert await store.get("k") == b"forged"


async def test_s3_put_new_sends_if_none_match() -> None:
    store, stubber = make_s3_store_with_stubber()
    stubber.add_response(
        "put_object",
        {},
        {"Bucket": TEST_BUCKET, "Key": "docs/1", "Body": b"data", "ContentType": "text/markdown",
         "IfNoneMatch": "*"},
    )
    await store.put_new("docs/1", b"data", "text/markdown")
    stubber.assert_no_pending_responses()


async def test_s3_put_new_maps_412_to_blob_exists() -> None:
    store, stubber = make_s3_store_with_stubber()
    stubber.add_client_error("put_object", service_error_code="PreconditionFailed", http_status_code=412)
    with pytest.raises(BlobExistsError):
        await store.put_new("docs/1", b"data", "text/markdown")


async def test_s3_put_new_passes_other_errors_through() -> None:
    store, stubber = make_s3_store_with_stubber()
    stubber.add_client_error("put_object", service_error_code="AccessDenied", http_status_code=403)
    with pytest.raises(ClientError):
        await store.put_new("docs/1", b"data", "text/markdown")


async def test_s3_list_keys_follows_pagination() -> None:
    store, stubber = make_s3_store_with_stubber()
    stubber.add_response(
        "list_objects_v2",
        {"IsTruncated": True, "NextContinuationToken": "t1", "Contents": [{"Key": "derived/d/a"}]},
        {"Bucket": TEST_BUCKET, "Prefix": "derived/d/"},
    )
    stubber.add_response(
        "list_objects_v2",
        {"IsTruncated": False, "Contents": [{"Key": "derived/d/b"}, {"Key": "derived/d/c"}]},
        {"Bucket": TEST_BUCKET, "Prefix": "derived/d/", "ContinuationToken": "t1"},
    )
    assert await store.list_keys("derived/d/") == ["derived/d/a", "derived/d/b", "derived/d/c"]
    stubber.assert_no_pending_responses()
    expected = {"Bucket": TEST_BUCKET, "Prefix": "none/"}
    stubber.add_response("list_objects_v2", {"IsTruncated": False}, expected)
    assert await store.list_keys("none/") == []


async def test_s3_list_objects_returns_the_time_of_the_last_change_of_every_page() -> None:
    store, stubber = make_s3_store_with_stubber()
    t1, t2, t3 = (datetime(2027, 1, d, 12, 0, tzinfo=UTC) for d in (1, 2, 3))
    stubber.add_response(
        "list_objects_v2",
        {
            "IsTruncated": True,
            "NextContinuationToken": "t1",
            "Contents": [{"Key": "derived/d/a", "LastModified": t1}],
        },
        {"Bucket": TEST_BUCKET, "Prefix": "derived/"},
    )
    stubber.add_response(
        "list_objects_v2",
        {
            "IsTruncated": False,
            "Contents": [
                {"Key": "derived/d/b", "LastModified": t2},
                {"Key": "derived/e/c", "LastModified": t3},
            ],
        },
        {"Bucket": TEST_BUCKET, "Prefix": "derived/", "ContinuationToken": "t1"},
    )
    assert await store.list_objects("derived/") == [
        ("derived/d/a", t1),
        ("derived/d/b", t2),
        ("derived/e/c", t3),
    ]
    stubber.assert_no_pending_responses()
    stubber.add_response(
        "list_objects_v2", {"IsTruncated": False}, {"Bucket": TEST_BUCKET, "Prefix": "none/"}
    )
    assert await store.list_objects("none/") == []


async def test_memory_list_objects_uses_the_time_a_test_sets() -> None:
    store = MemoryBlobStore()
    await store.put("derived/d/a", b"1", "text/plain")
    await store.put_new("derived/d/b", b"2", "text/plain")
    await store.put("other/x", b"3", "text/plain")
    before = datetime.now(UTC)
    old = datetime(2020, 1, 1, tzinfo=UTC)
    store.set_time("derived/d/a", old)
    listed = dict(await store.list_objects("derived/"))
    assert sorted(listed) == ["derived/d/a", "derived/d/b"]
    assert listed["derived/d/a"] == old
    assert abs((listed["derived/d/b"] - before).total_seconds()) < 60
    await store.delete("derived/d/a")
    assert [k for k, _ in await store.list_objects("derived/")] == ["derived/d/b"]
    with pytest.raises(KeyError):
        store.set_time("missing", old)
