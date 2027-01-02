"""Build the real dependencies of the server and the CLI from settings (plan 3.1, 3.2, 3.10)."""

from __future__ import annotations

import asyncio
import logging

import httpx

from knowledge_hub.auth.bearer import BearerResolver
from knowledge_hub.blobs.s3 import S3BlobStore
from knowledge_hub.config import KhConfig
from knowledge_hub.db.pool import make_app_pool, make_indexer_pool, make_review_pool
from knowledge_hub.directory.store import MembershipCache
from knowledge_hub.embed.factory import make_embedder, read_applied_local_groups
from knowledge_hub.enhancement.route import RouteContext, load_route
from knowledge_hub.enhancement.worker import EnhancementLane
from knowledge_hub.indexer.worker import Worker
from knowledge_hub.mcp.server import Deps
from knowledge_hub.oauth.flow import AuthorizationFlow
from knowledge_hub.oauth.provider import HubAuthProvider
from knowledge_hub.oauth.store import OAuthStore
from knowledge_hub.oauth.upstream import UpstreamClient, UpstreamConfig
from knowledge_hub.processing.client import ConverterClient
from knowledge_hub.processing.config import ProcessingConfig
from knowledge_hub.processing.stage_client import StageClient
from knowledge_hub.ratelimit import RateLimiter
from knowledge_hub.read.app import ReadContext
from knowledge_hub.settings import Settings
from knowledge_hub.web.session import WebContext
from knowledge_hub.websession import Signer

log = logging.getLogger("knowledge_hub.deps")


def make_blob_store(settings: Settings) -> S3BlobStore | None:
    if not settings.s3_endpoint:
        return None
    if not (settings.s3_bucket and settings.s3_access_key_file and settings.s3_secret_key_file):
        raise ValueError(
            "KH_S3_BUCKET, KH_S3_ACCESS_KEY_FILE and KH_S3_SECRET_KEY_FILE "
            "are required when KH_S3_ENDPOINT is set"
        )
    return S3BlobStore(
        settings.s3_endpoint,
        settings.s3_bucket,
        settings.s3_access_key_file.read_text().strip(),
        settings.s3_secret_key_file.read_text().strip(),
        settings.s3_region,
    )


MIN_CONVERTER_TOKEN_BYTES = 32


def make_converter_client(settings: Settings) -> ConverterClient | None:
    """The converter client, or None when processing is off; the token file must hold 32 bytes or more."""
    if not settings.processing_enabled:
        return None
    path = settings.converter_token_file
    try:
        token = path.read_text().strip()  # type: ignore[union-attr]
    except OSError as exc:
        raise ValueError(f"KH_CONVERTER_TOKEN_FILE {path} cannot be read: {exc.strerror}") from exc
    if len(token.encode()) < MIN_CONVERTER_TOKEN_BYTES:
        raise ValueError(
            f"KH_CONVERTER_TOKEN_FILE {path} must hold a token of at least {MIN_CONVERTER_TOKEN_BYTES} bytes"
        )
    return ConverterClient(
        settings.converter_url,  # type: ignore[arg-type]
        token,
        timeout_s=settings.converter_timeout_seconds,
        max_response_bytes=settings.converter_max_response_bytes,
    )


def make_stage_client(settings: Settings) -> StageClient | None:
    """The client of the converter's stage contract v2, or None when processing is off.

    It reads the token from the same file as the v1 client, on every call, so a rotated token needs no
    restart. A converter without v2 is found by the job (``converter_too_old``), not here.
    """
    if not settings.processing_enabled:
        return None
    return StageClient(
        settings.converter_url,  # type: ignore[arg-type]
        settings.converter_token_file,  # type: ignore[arg-type]
        timeout_s=settings.converter_timeout_seconds,
    )


def make_enhancement_context(settings: Settings) -> RouteContext:
    """The enhancement converter's client and the route conditions (plan 163, 3.10).

    Only a public process with workers and processing gets a client, and only when
    ``KH_CONVERTER_ENHANCE_URL`` is set; the route file is read once here, and a missing or wrong file leaves
    ``route`` None, so every enhancement is refused. The token is read from its file on every call.
    """
    client = None
    if (
        settings.processing_enabled
        and settings.workers
        and settings.trust_zone == "public"
        and settings.converter_enhance_url
        and settings.converter_enhance_token_file is not None
    ):
        client = StageClient(
            settings.converter_enhance_url,
            settings.converter_enhance_token_file,
            timeout_s=settings.converter_timeout_seconds,
        )
    return RouteContext(
        client=client,
        route=load_route(settings.enhancement_route_file) if client is not None else None,
        trust_zone=settings.trust_zone,
        max_queued=settings.enhancement_max_queued,
    )


async def build_deps(
    settings: Settings, config: KhConfig, *, upstream_http: httpx.AsyncClient | None = None
) -> Deps:
    """Create every dependency; the pools (and the review pool, when the page is on) are open on return."""
    applied_local = (
        await asyncio.to_thread(read_applied_local_groups, settings)
        if settings.embed_provider == "http"
        else frozenset()
    )
    embedder = make_embedder(settings, config, applied_local)
    blobs = make_blob_store(settings)
    app_pool = make_app_pool(settings)
    indexer_pool = make_indexer_pool(settings)
    converter = make_converter_client(settings)
    review_pool = make_review_pool(settings)
    try:
        await app_pool.open(wait=True)
        await indexer_pool.open(wait=True)
        if review_pool is not None:
            await review_pool.open(wait=True)
    except BaseException:
        await app_pool.close()
        await indexer_pool.close()
        if review_pool is not None:
            await review_pool.close()
        raise
    # The workers run whenever the database is configured, unless KH_WORKERS is false.
    worker = None
    if settings.workers:
        worker = Worker(
            indexer_pool,
            None,
            embedder,
            config,
            blobs,
            chunker_version=settings.chunker_version,
            exclude=("process_revision", "validate_profiles"),
            embed_provider=settings.embed_provider,
        )
    processing_worker = enhancement_worker = None
    if converter is not None and settings.workers:
        enhancement = make_enhancement_context(settings)
        processing_worker = Worker(
            indexer_pool,
            None,
            embedder,
            config,
            blobs,
            chunker_version=settings.chunker_version,
            kinds=("process_revision", "validate_profiles"),
            lease_seconds=settings.processing_lease_seconds,
            converter=converter,
            processing_config=ProcessingConfig.from_settings(settings),
            describe_groups=settings.converter_describe_groups_set,
            embed_provider=settings.embed_provider,
            stage_client=make_stage_client(settings),
            profiles=config.processing,
            enhancement=enhancement,
            config_file=settings.config_file,
        )
        if enhancement.client is not None:
            # the second recognition: its own lane and converter, so native conversion never waits for it
            enhancement_worker = EnhancementLane(
                indexer_pool,
                blobs,
                embedder,
                config,
                enhancement,
                profiles=config.processing,
                max_attempts=settings.enhancement_max_attempts,
            )
    membership = MembershipCache(app_pool, config, settings)
    provider = flow = upstream = web = read = None
    own_http: httpx.AsyncClient | None = None
    if settings.oauth_enabled:
        http = upstream_http
        if http is None:
            http = own_http = httpx.AsyncClient()
        secret = settings.oidc_client_secret_file.read_text().strip()  # type: ignore[union-attr]

        def upstream_for(path: str) -> UpstreamClient:
            return UpstreamClient(
                UpstreamConfig(
                    issuer=settings.oidc_issuer,  # type: ignore[arg-type]
                    client_id=settings.oidc_client_id,  # type: ignore[arg-type]
                    client_secret=secret,
                    allowed_domains=settings.allowed_domains_tuple,
                    hosted_domains=settings.hosted_domains_tuple,
                    redirect_uri=f"{settings.public_url}{path}",
                    allow_http=settings.env in ("dev", "test"),
                ),
                http,
            )

        upstream = upstream_for("/oauth/callback")
        store = OAuthStore(app_pool)
        provider = HubAuthProvider(store, upstream, settings, config, membership)
        flow = AuthorizationFlow(store, upstream, settings, config, membership)
        if settings.web_enabled:
            # The browser application: its own redirect URI, the session key and the same pools.
            web_key = settings.read_session_key()
            web = WebContext(
                settings=settings,
                config=config,
                signer=Signer(web_key),
                key=web_key,
                upstream=upstream_for("/auth/callback"),
                app_pool=app_pool,
                review_pool=review_pool,
                membership=membership,
                blobs=blobs,
            )
        if settings.read_enabled:
            # The read page behind citation links: its own redirect URI and cookies, the same key.
            read_key = settings.read_session_key()
            read = ReadContext(
                settings=settings,
                config=config,
                signer=Signer(read_key),
                upstream=upstream_for("/read/callback"),
                membership=membership,
            )
    resource_url = settings.resource_url if provider is not None else None
    bearer = BearerResolver(
        app_pool, config, provider, membership, resource_url, settings.oauth_scopes_tuple,
        settings.trust_zone,
    )
    log.info(
        "auth paths: oauth=%s review=%s keys=on dev_identity=%s",
        "on" if provider is not None else "off",
        "on" if review_pool is not None else "off",
        "on" if settings.dev_identity is not None else "off",
    )
    return Deps(
        settings=settings,
        config=config,
        app_pool=app_pool,
        indexer_pool=indexer_pool,
        embedder=embedder,
        blobs=blobs,
        ratelimiter=RateLimiter(settings.rate_limit_per_min),
        opens_limiter=(
            RateLimiter(settings.mcp_opens_per_hour, 3600) if settings.mcp_opens_per_hour > 0 else None
        ),
        worker=worker,
        processing_worker=processing_worker,
        enhancement_worker=enhancement_worker,
        bearer=bearer,
        membership=membership,
        web=web,
        read=read,
        oauth={"provider": provider, "flow": flow, "upstream": upstream, "http": own_http}
        if provider is not None
        else None,
    )


async def close_deps(deps: Deps) -> None:
    if deps.worker is not None:
        deps.worker.stop()
    if deps.processing_worker is not None:
        deps.processing_worker.stop()
    if deps.enhancement_worker is not None:
        deps.enhancement_worker.stop()
    if deps.web is not None and deps.web.review_pool is not None:
        await deps.web.review_pool.close()
    if deps.oauth and deps.oauth.get("http") is not None:
        await deps.oauth["http"].aclose()
    if deps.indexer_pool is not None:
        await deps.indexer_pool.close()
    await deps.app_pool.close()
