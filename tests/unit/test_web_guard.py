"""The REST guard logs one info line per request: route template, status, duration (plan 115, 3.19)."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from knowledge_hub.web import guard
from knowledge_hub.web.people import WebUser

pytestmark = pytest.mark.unit

ROUTE = "/api/v1/documents/{doc}"
USER = WebUser(
    email="ann@example.test", groups=frozenset({"eng"}), approver_groups=frozenset(), admin=False, iat=0
)
WEB = SimpleNamespace(app_pool=None)
DEPS = SimpleNamespace(ratelimiter=None)


def _request(path: str) -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": b"q=secret-query",
        "headers": [],
    }
    return Request(scope)


def _records(caplog):
    return [r for r in caplog.records if r.name == guard.__name__ and r.getMessage().startswith("rest ")]


@pytest.fixture
def patched(monkeypatch):
    @asynccontextmanager
    async def fake_tx(pool, caller):
        yield object()

    async def no_events(deps, caller, events):
        return None

    monkeypatch.setattr(guard, "caller_tx", fake_tx)
    monkeypatch.setattr(guard, "write_events", no_events)
    return monkeypatch


async def test_success_logs_template_status_duration(patched, caplog):
    async def resolve(request, web):
        return USER

    patched.setattr(guard, "resolve_user", resolve)

    async def handler(call, request, user):
        return {"ok": True}

    endpoint = guard.rest_guard(WEB, DEPS, ROUTE, handler)
    with caplog.at_level(logging.INFO, logger=guard.__name__):
        response = await endpoint(_request("/api/v1/documents/doc-1234"))
    assert response.status_code == 200
    [rec] = _records(caplog)
    assert rec.levelno == logging.INFO
    text = rec.getMessage()
    assert text.startswith(f"rest {ROUTE} 200 ") and text.endswith("s")
    assert "doc-1234" not in text and "secret-query" not in text and "ann@example.test" not in text


async def test_unauthorized_is_logged_too(patched, caplog):
    async def resolve(request, web):
        return None

    patched.setattr(guard, "resolve_user", resolve)

    async def handler(call, request, user):
        raise AssertionError("not reached")

    endpoint = guard.rest_guard(WEB, DEPS, ROUTE, handler)
    with caplog.at_level(logging.INFO, logger=guard.__name__):
        response = await endpoint(_request("/api/v1/documents/doc-1234"))
    assert response.status_code == 401
    [rec] = _records(caplog)
    assert rec.getMessage().startswith(f"rest {ROUTE} 401 ")
    assert "doc-1234" not in rec.getMessage()


async def test_rate_limited_is_logged_too(patched, caplog):
    async def resolve(request, web):
        return USER

    patched.setattr(guard, "resolve_user", resolve)

    class Refusing:
        def allow(self, key, now):
            return False, 7

    async def handler(call, request, user):
        raise AssertionError("not reached")

    endpoint = guard.rest_guard(WEB, SimpleNamespace(ratelimiter=Refusing()), ROUTE, handler)
    with caplog.at_level(logging.INFO, logger=guard.__name__):
        response = await endpoint(_request("/api/v1/documents/doc-1234"))
    assert response.status_code == 429
    [rec] = _records(caplog)
    assert rec.getMessage().startswith(f"rest {ROUTE} 429 ")
    assert "doc-1234" not in rec.getMessage()


async def test_a_failing_handler_logs_a_500_line(patched, caplog):
    async def resolve(request, web):
        return USER

    patched.setattr(guard, "resolve_user", resolve)

    async def handler(call, request, user):
        raise RuntimeError("boom doc-1234")

    endpoint = guard.rest_guard(WEB, DEPS, ROUTE, handler)
    with caplog.at_level(logging.INFO, logger=guard.__name__):
        response = await endpoint(_request("/api/v1/documents/doc-1234"))
    assert response.status_code == 500
    lines = [r.getMessage() for r in _records(caplog) if r.levelno == logging.INFO]
    assert len(lines) == 1 and lines[0].startswith(f"rest {ROUTE} 500 ")
    assert "doc-1234" not in lines[0] and "secret-query" not in lines[0]
