"""One Posterra sign-in for the gateway admin UI and Keycloak's admin console."""

from __future__ import annotations

import httpx
import jwt
import pytest

from posterra_platform import db
from posterra_platform.adapters.litellm import LiteLLM
from posterra_platform.config import Settings, get_settings
from posterra_platform.deps import Adapters, set_adapters
from posterra_platform.main import create_app

GATEWAY = "https://gateway.posterra.example"


def _token(roles: list[str]) -> str:
    return jwt.encode({"sub": "ann", "preferred_username": "ann", "roles": roles}, "x", algorithm="HS256")


@pytest.fixture
async def setup(tmp_path):
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/api.db",
        auth_insecure_dev=True,
        gateway_public_url=GATEWAY,
        auth_public_url="https://auth.posterra.example",
    )
    db.init_engine(settings.database_url)
    await db.create_schema()
    logins: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/login"
        import json

        logins.append(json.loads(request.content))
        return httpx.Response(200, json={"redirect_url": "x", "token": "ui-session-jwt"})

    gw = LiteLLM("http://litellm:4000", "sk-master", transport=httpx.MockTransport(handler))
    set_adapters(Adapters(gateway=gw, identity=None, kube=None, builder=None))  # type: ignore[arg-type]
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    yield app, logins


async def _get(app, host: str, roles: list[str] | None):
    headers = {"X-Forwarded-Access-Token": _token(roles)} if roles is not None else {}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"https://{host}") as c:
        return await c.get("/posterra-sso/gateway-ui", headers=headers)


async def test_admin_opens_gateway_ui_without_master_key(setup):
    app, logins = setup
    r = await _get(app, "gateway.posterra.example", ["posterra-platform-admin"])
    assert r.status_code == 303
    assert r.headers["location"] == f"{GATEWAY}/ui/"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("token=ui-session-jwt;") and "Secure" in cookie and "HttpOnly" not in cookie
    assert "sk-master" not in cookie and "sk-master" not in r.text
    assert logins == [{"username": "admin", "password": "sk-master"}]
    rows = [e for e in (await db_events()) if e.action == "gateway.ui_sign_in"]
    assert rows and rows[0].actor == "ann" and rows[0].outcome == "ok"


async def test_only_admins_on_the_gateway_host(setup):
    app, logins = setup
    assert (await _get(app, "gateway.posterra.example", None)).status_code == 401
    assert (await _get(app, "gateway.posterra.example", ["posterra-builder"])).status_code == 403
    # Never sets the UI session on another Posterra address (the console).
    assert (await _get(app, "console.posterra.example", ["posterra-platform-admin"])).status_code == 404
    assert logins == []


async def test_tools_links_use_the_posterra_sign_in(setup):
    app, _ = setup
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://console.posterra.example"
    ) as c:
        me = (await c.get("/api/me", headers={"Authorization": f"Bearer {_token(['posterra-platform-admin'])}"})).json()
    urls = {t["id"]: t["url"] for t in me["tools"]}
    assert urls["gateway"] == f"{GATEWAY}/posterra-sso/gateway-ui"
    assert urls["keycloak"] == "https://auth.posterra.example/admin/posterra/console/"


async def db_events():
    from sqlalchemy import select

    async with db.sessions()() as s:
        return (await s.scalars(select(db.AuditEvent))).all()
