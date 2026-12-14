"""Ollama embedding provider: ``POST <url>/api/embed`` (plan 3.10)."""

from __future__ import annotations

import math

import httpx

BATCH_SIZE = 32
# A sleeping host black-holes TCP: fail the connect fast, allow the model time to answer.
DEFAULT_TIMEOUT = httpx.Timeout(120, connect=5)
UNAVAILABLE_STATUSES = frozenset({401, 403, 404, 429})


class EmbeddingError(RuntimeError):
    """An embedding endpoint answered badly (status, shape or dimension)."""


class EmbeddingUnavailable(EmbeddingError):  # noqa: N818
    """The embedding service cannot be reached or refuses service; a retry may succeed."""


def is_unavailable_status(code: int) -> bool:
    return code in UNAVAILABLE_STATUSES or code >= 500


def check_vectors(vectors: object, expected: int, dim: int) -> list[list[float]]:
    """Validate that ``vectors`` holds ``expected`` vectors of length ``dim``."""
    if not isinstance(vectors, list) or len(vectors) != expected:
        raise EmbeddingError(
            f"expected {expected} embeddings, got {len(vectors) if isinstance(vectors, list) else 'none'}"
        )
    for v in vectors:
        if not isinstance(v, list) or len(v) != dim:
            got = len(v) if isinstance(v, list) else "invalid"
            raise EmbeddingError(f"embedding dimension {got} does not match KH_EMBED_DIM {dim}")
        if not all(isinstance(x, int | float) and math.isfinite(x) for x in v):
            raise EmbeddingError("embedding holds a value that is not a finite number")
    return vectors


class OllamaEmbedder:
    def __init__(
        self,
        url: str,
        model: str,
        dim: int,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float | httpx.Timeout = DEFAULT_TIMEOUT,
        allowed_audiences: set[str] | frozenset[str] | list[str] | None = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.model = model
        self.dim = dim
        self.allowed_audiences = None if allowed_audiences is None else frozenset(allowed_audiences)
        self._client = httpx.AsyncClient(transport=transport, timeout=timeout)

    def may_embed(self, audience: str) -> bool:
        return self.allowed_audiences is None or audience in self.allowed_audiences

    async def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH_SIZE):
            batch = texts[i : i + BATCH_SIZE]
            try:
                resp = await self._client.post(
                    f"{self.url}/api/embed", json={"model": self.model, "input": batch}
                )
            except httpx.TransportError as exc:
                raise EmbeddingUnavailable(f"ollama unreachable: {type(exc).__name__}") from exc
            if resp.status_code != 200:
                if is_unavailable_status(resp.status_code):
                    raise EmbeddingUnavailable(f"ollama returned status {resp.status_code}")
                raise EmbeddingError(f"ollama returned status {resp.status_code}")
            try:
                vectors = resp.json().get("embeddings")
            except (ValueError, AttributeError) as exc:
                raise EmbeddingError("ollama returned an unexpected body") from exc
            out.extend(check_vectors(vectors, len(batch), self.dim))
        return out

    async def aclose(self) -> None:
        await self._client.aclose()
