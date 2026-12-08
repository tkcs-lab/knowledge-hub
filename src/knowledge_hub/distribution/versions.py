"""One source for the version of every component the product pins (plan 112, 3.3)."""

from __future__ import annotations

from knowledge_hub import __version__

PRODUCT = __version__
HUB_IMAGE = f"ghcr.io/tkcs-lab/knowledge-hub:{__version__}"
POSTGRES_IMAGE = (
    "pgvector/pgvector:0.8.7-pg16@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f"
)
POSTGRES_MAJOR = 16
GARAGE_IMAGE = "dxflrs/garage:v2.6.0@sha256:4b5a318fc9fe2fbec5d3af590eeafe05d83492e6411266fa0b9e215c20264013"
OLLAMA_IMAGE = "ollama/ollama:0.40.16@sha256:910d0d8107b538fb0894e63163eb195de0cc7aefcbc666dc62d3b18f71124592"
EMBED_MODEL = "bge-m3:567m"
EMBED_DIM = 1024
BUCKET = "kh-blobs"
S3_REGION = "garage"


def as_dict() -> dict[str, object]:
    return {
        "product": PRODUCT,
        "hub_image": HUB_IMAGE,
        "postgres_image": POSTGRES_IMAGE,
        "postgres_major": POSTGRES_MAJOR,
        "garage_image": GARAGE_IMAGE,
        "ollama_image": OLLAMA_IMAGE,
        "embed_model": EMBED_MODEL,
        "embed_dim": EMBED_DIM,
        "bucket": BUCKET,
        "s3_region": S3_REGION,
    }
