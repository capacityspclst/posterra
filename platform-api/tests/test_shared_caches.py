"""Concurrency regressions for the shared administrative and signing-key caches."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from posterra_platform import auth
from posterra_platform.config import Settings
from posterra_platform.routers import health as health_router


@pytest.mark.parametrize("status", [200, 503])
async def test_concurrent_jwks_refresh(monkeypatch, status):
    calls = 0

    async def get(url):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        return httpx.Response(status, json={"keys": [{"kid": "fixture"}]}, request=httpx.Request("GET", url))

    client = MagicMock()
    client.__aenter__.return_value.get = get
    monkeypatch.setattr(auth.httpx, "AsyncClient", MagicMock(return_value=client))
    monkeypatch.setattr(auth, "_jwks_cache", {"keys": [], "at": 0})
    monkeypatch.setattr(auth, "_jwks_lock", asyncio.Lock())
    settings = Settings()
    results = await asyncio.gather(*(auth._jwks(settings) for _ in range(20)), return_exceptions=True)
    assert calls == 1
    if status == 200:
        assert all(result == [{"kid": "fixture"}] for result in results)
    else:
        assert all(isinstance(result, Exception) for result in results)


async def test_health_refresh_is_shared_and_keeps_last_success(monkeypatch):
    state = SimpleNamespace()
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    collect = AsyncMock(
        side_effect=[{"components": [{"name": "gateway", "status": status}]} for status in ("up", "down")]
    )
    monkeypatch.setattr(health_router, "_collect_health", collect)
    monkeypatch.setattr(health_router, "_recent_actions", AsyncMock(return_value=[]))
    calls = [health_router.health(request, Settings(), None, None) for _ in range(20)]
    snapshots = await asyncio.gather(*calls)
    assert collect.await_count == 1
    state.health_expires = 0
    latest = await health_router.health(request, Settings(), None, None)
    assert latest["components"][0]["status"] == "down"
    assert latest["components"][0]["last_success_at"] == snapshots[0]["collected_at"]
