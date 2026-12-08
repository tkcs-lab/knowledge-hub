"""Blob store test doubles."""

from __future__ import annotations

from botocore.stub import Stubber

from knowledge_hub.blobs.s3 import BlobExistsError, BlobNotFound, S3BlobStore

TEST_ENDPOINT = "http://blobs.test.example:9000"
TEST_BUCKET = "kh-test"


# Bodies of the documents tests.support.seed.add_doc creates, by blob key; every MemoryBlobStore serves them.
SEEDED_BODIES: dict[str, bytes] = {}


class MemoryBlobStore:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    async def put_new(self, key: str, data: bytes, content_type: str) -> None:
        if key in self.objects:
            raise BlobExistsError(key)
        self.objects[key] = (data, content_type)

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

    async def list_keys(self, prefix: str) -> list[str]:
        return sorted(k for k in self.objects if k.startswith(prefix))


def make_s3_store_with_stubber() -> tuple[S3BlobStore, Stubber]:
    """An `S3BlobStore` whose boto3 client is wrapped by an activated `Stubber`."""
    store = S3BlobStore(TEST_ENDPOINT, TEST_BUCKET, "test-access", "test-secret", "us-east-1")
    stubber = Stubber(store._client)
    stubber.activate()
    return store, stubber
