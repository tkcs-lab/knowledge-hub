"""Choose the deployment's embedding provider from settings (plan 3.10)."""

from __future__ import annotations

from collections.abc import Iterable

import psycopg

from knowledge_hub.config import KhConfig
from knowledge_hub.embed.base import EmbeddingProvider, FakeEmbedder
from knowledge_hub.embed.http import HttpEmbedder
from knowledge_hub.embed.ollama import OllamaEmbedder
from knowledge_hub.settings import Settings


def read_applied_local_groups(settings: Settings) -> frozenset[str]:
    """The groups with ``kh.groups.local_only`` set in the database; read once at start."""
    with psycopg.connect(settings.dsn("indexer"), connect_timeout=5) as conn:
        return frozenset(r[0] for r in conn.execute("SELECT name FROM kh.groups WHERE local_only"))


def make_embedder(
    settings: Settings, config: KhConfig | None = None, applied_local: Iterable[str] = ()
) -> EmbeddingProvider:
    """One provider serves documents and queries.

    With ``config`` the HTTP provider never embeds a group marked ``local_only`` in kh.yaml, nor one of
    ``applied_local`` (the marks applied to the database, which outlive a mark taken out of kh.yaml until
    ``--declassify``) (plan 128, 3.3): search falls back to full text for it.
    """
    provider = settings.embed_provider
    if provider == "fake":
        return FakeEmbedder(settings.embed_dim)
    if provider == "ollama":
        if not settings.ollama_url:
            raise ValueError("KH_OLLAMA_URL is required when KH_EMBED_PROVIDER=ollama")
        allowed = (
            None
            if settings.embed_allowed_audiences is None
            else {a.strip() for a in settings.embed_allowed_audiences.split(",") if a.strip()}
        )
        return OllamaEmbedder(
            settings.ollama_url, settings.embed_model, settings.embed_dim, allowed_audiences=allowed
        )
    if provider == "http":
        if not settings.embed_http_url or settings.embed_http_token_file is None:
            raise ValueError(
                "KH_EMBED_HTTP_URL and KH_EMBED_HTTP_TOKEN_FILE are required when KH_EMBED_PROVIDER=http"
            )
        token = settings.embed_http_token_file.read_text().strip()
        audiences = {a.strip() for a in settings.embed_http_allowed_audiences.split(",") if a.strip()}
        if config is not None:
            audiences = {a for a in audiences if not (a in config.groups and config.groups[a].local_only)}
        audiences -= set(applied_local)
        if settings.trust_zone == "local":
            # the local instance serves chats that can carry confidential text, and it has no workers: its
            # queries and similar-item lookups must not leave for a remote endpoint (plan 128, 3.3)
            audiences = set()
        return HttpEmbedder(
            settings.embed_http_url, token, settings.embed_model, settings.embed_dim, audiences
        )
    raise ValueError(f"unknown embed provider {provider!r}")
