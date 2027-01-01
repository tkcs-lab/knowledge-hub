"""Blob store test doubles."""

from __future__ import annotations

from datetime import UTC, datetime

from botocore.stub import Stubber

from knowledge_hub.blobs.s3 import BlobExistsError, BlobNotFound, S3BlobStore

TEST_ENDPOINT = "http://blobs.test.example:9000"
TEST_BUCKET = "kh-test"


# Bodies of the documents tests.support.seed.add_doc creates, by blob key; every MemoryBlobStore serves them.
SEEDED_BODIES: dict[str, bytes] = {}


class MemoryBlobStore:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.times: dict[str, datetime] = {}  # the time of the last change; tests can set it

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = (data, content_type)
        self.times[key] = datetime.now(UTC)

    async def put_new(self, key: str, data: bytes, content_type: str) -> None:
        if key in self.objects:
            raise BlobExistsError(key)
        self.objects[key] = (data, content_type)
        self.times[key] = datetime.now(UTC)

    def set_time(self, key: str, when: datetime) -> None:
        """Set the time of the last change of a stored object."""
        if key not in self.objects:
            raise KeyError(key)
        self.times[key] = when

    def tamper(self, key: str, data: bytes) -> None:
        """Replace the bytes of a stored object, keeping its content type."""
        self.objects[key] = (data, self.objects[key][1])

    async def get(self, key: str) -> bytes:
        try:
            return self.objects[key][0]
        except KeyError:
            if key in SEEDED_BODIES:
                return SEEDED_BODIES[key]
            raise BlobNotFound(key) from None

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)
        self.times.pop(key, None)

    async def list_keys(self, prefix: str) -> list[str]:
        return sorted(k for k in self.objects if k.startswith(prefix))

    async def list_objects(self, prefix: str) -> list[tuple[str, datetime]]:
        return [
            (k, self.times.get(k, datetime.now(UTC))) for k in sorted(self.objects) if k.startswith(prefix)
        ]


def make_s3_store_with_stubber() -> tuple[S3BlobStore, Stubber]:
    """An `S3BlobStore` whose boto3 client is wrapped by an activated `Stubber`."""
    store = S3BlobStore(TEST_ENDPOINT, TEST_BUCKET, "test-access", "test-secret", "us-east-1")
    stubber = Stubber(store._client)
    stubber.activate()
    return store, stubber
