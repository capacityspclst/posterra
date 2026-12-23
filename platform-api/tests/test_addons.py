"""Add-ons (docs/install/add-ons.md): Essentials without Studio, traces or dashboards."""

from __future__ import annotations

import httpx
import jwt
import pytest

from posterra_platform import db
from posterra_platform.config import Settings, get_settings
from posterra_platform.deps import Adapters, set_adapters
from posterra_platform.main import create_app

ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "ann", "preferred_username": "ann", "roles": ["posterra-platform-admin"]}, "x", algorithm="HS256"
    )
}


class NoStudio:
    """Fails the test if anything calls Studio."""

    def __getattr__(self, name: str):
        raise AssertionError(f"Studio was called ({name}) although it isn't installed")


async def _app(tmp_path, **overrides):
    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/api.db", auth_insecure_dev=True, **overrides)
    db.init_engine(settings.database_url)
    await db.create_schema()
    set_adapters(Adapters(gateway=None, identity=None, kube=None, builder=NoStudio()))  # type: ignore[arg-type]
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    return app


async def _call(app, method: str, path: str, **kw) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://console.example") as c:
        return await c.request(method, path, headers=ADMIN, **kw)


async def test_essentials_reports_no_addons_and_no_studio_links(tmp_path):
    app = await _app(tmp_path, studio_enabled=False)
    me = (await _call(app, "GET", "/api/me")).json()
    assert me["addons"] == {"studio": False, "traces": False, "dashboards": False}
    assert me["studio_url"] == ""
    assert "studio" not in {t["id"] for t in me["tools"]}


async def test_full_set_reports_every_addon(tmp_path):
    app = await _app(
        tmp_path,
        langfuse_host="http://posterra-langfuse-web:3000",
        grafana_public_url="https://grafana.example",
        studio_public_url="https://studio.example",
    )
    me = (await _call(app, "GET", "/api/me")).json()
    assert me["addons"] == {"studio": True, "traces": True, "dashboards": True}
    assert me["studio_url"] == "https://studio.example"
    assert {"studio", "grafana"} <= {t["id"] for t in me["tools"]}


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/api/studio/catalog", None),
        ("PUT", "/api/studio/catalog", {"components": [], "templates": [], "providers": [], "reason": "x"}),
        ("POST", "/api/agents/0b6f1d2e-1c2a-4f5e-9a7b-3c4d5e6f7a8b/publish", {}),
    ],
)
async def test_studio_routes_say_how_to_turn_it_on(tmp_path, method, path, body):
    app = await _app(tmp_path, studio_enabled=False)
    r = await _call(app, method, path, json=body)
    assert r.status_code == 409
    assert "Studio" in r.json()["detail"] and "add-ons" in r.json()["detail"]


async def test_no_catalog_retries_without_studio(monkeypatch):
    from posterra_platform.routers import studio

    monkeypatch.setattr(studio, "get_settings", lambda: Settings(studio_enabled=False))
    await studio.startup_apply()  # returns at once instead of retrying forever
