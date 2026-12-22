"""Users page API: adding people to groups through Keycloak, against a fake Keycloak.

Keycloak 26 answers 403 when the Platform API's service account adds a user to a
group carrying a role it doesn't hold itself (0.4.0-0.7.1 gave Platform admins
realm-admin, which it doesn't hold). The API must say so plainly and must not
leave a half-made user behind.
"""

import json
import os

import httpx
import jwt
import pytest

from posterra_platform import db
from posterra_platform.adapters.keycloak import Keycloak
from posterra_platform.config import get_settings
from posterra_platform.deps import Adapters, set_adapters

GROUPS = {
    "posterra-viewers": "g-view",
    "posterra-builders": "g-build",
    "posterra-workspace-owners": "g-own",
    "posterra-reviewers": "g-rev",
    "posterra-platform-admins": "g-admin",
    "posterra-compliance-officers": "g-comp",
    "workspaces": "g-ws",
}


class FakeKeycloakAdmin:
    """Just enough of Keycloak's admin REST API. Groups in ``refuse`` answer 403
    on join, like a group carrying realm-admin does for the service account."""

    def __init__(self, refuse=()):
        self.refuse = set(refuse)
        self.users: dict[str, dict] = {}
        self.members: dict[str, set[str]] = {}
        self.n = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path.endswith("/openid-connect/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 300})
        p = path.removeprefix("/admin/realms/posterra")
        if p == "/groups" and method == "GET":
            return httpx.Response(200, json=[{"id": i, "name": n, "path": f"/{n}"} for n, i in GROUPS.items()])
        if p == "/groups/g-ws/children":
            return httpx.Response(200, json=[{"id": "w-fin", "name": "finance", "path": "/workspaces/finance"}])
        if p == "/users" and method == "POST":
            self.n += 1
            uid = f"u{self.n}"
            self.users[uid] = json.loads(request.content)
            return httpx.Response(201, headers={"location": f"http://kc{path}/{uid}"})
        parts = p.strip("/").split("/")
        if parts[0] == "users" and len(parts) >= 2:
            uid = parts[1]
            if uid not in self.users:
                return httpx.Response(404, json={"error": "User not found"})
            if len(parts) == 2 and method == "GET":
                return httpx.Response(200, json={"id": uid, **self.users[uid]})
            if len(parts) == 2 and method == "DELETE":
                del self.users[uid]
                return httpx.Response(204)
            if len(parts) == 2 and method == "PUT":
                self.users[uid].update(json.loads(request.content))
                return httpx.Response(204)
            if parts[2:] == ["groups"]:
                names = {i: n for n, i in GROUPS.items()} | {"w-fin": "finance"}
                mine = [g for g, m in self.members.items() if uid in m]
                return httpx.Response(200, json=[{"id": g, "name": names[g], "path": f"/{names[g]}"} for g in mine])
            if parts[2] == "groups" and len(parts) == 4:
                gid = parts[3]
                if method == "PUT":
                    if gid in self.refuse:
                        return httpx.Response(403, json={"error": "HTTP 403 Forbidden"})
                    self.members.setdefault(gid, set()).add(uid)
                    return httpx.Response(204)
                self.members.get(gid, set()).discard(uid)
                return httpx.Response(204)
        return httpx.Response(404, json={"error": f"fake has no {method} {p}"})


class Dummy:
    available = False

    async def close(self):
        pass


ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "a1", "preferred_username": "admin", "realm_access": {"roles": ["posterra-platform-admin"]}}, "x"
    )
}


@pytest.fixture
async def make(tmp_path, monkeypatch):
    monkeypatch.setenv("POSTERRA_AUTH_INSECURE_DEV", "true")
    monkeypatch.setenv("POSTERRA_ENCRYPTION_KEY", "test-secret")
    monkeypatch.setenv("POSTERRA_CONSOLE_DIR", str(tmp_path / "none"))
    get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    await db.create_schema()
    clients = []

    async def build(refuse=()):
        fake = FakeKeycloakAdmin(refuse)
        kc = Keycloak(
            "http://kc", "posterra", "posterra-platform-api", "s", transport=httpx.MockTransport(fake.handler)
        )
        set_adapters(Adapters(gateway=Dummy(), identity=kc, kube=Dummy(), builder=Dummy()))  # type: ignore[arg-type]
        from posterra_platform.main import create_app

        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://t", headers=ADMIN)
        clients.append(client)
        return client, fake

    yield build
    for c in clients:
        await c.aclose()
    get_settings.cache_clear()
    os.environ.pop("POSTERRA_AUTH_INSECURE_DEV", None)


async def test_create_platform_admin(make):
    client, fake = await make()
    r = await client.post(
        "/api/users", json={"username": "dana", "roles": ["posterra-platform-admins"], "workspaces": ["finance"]}
    )
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    assert r.json()["temporary_password"]
    assert uid in fake.members["g-admin"] and uid in fake.members["w-fin"]


async def test_create_refused_group_leaves_no_user(make):
    client, fake = await make(refuse={"g-admin"})
    r = await client.post(
        "/api/users", json={"username": "dana", "roles": ["posterra-builders", "posterra-platform-admins"]}
    )
    assert r.status_code == 502
    detail = r.json()["detail"]
    assert "Platform admin" in detail and "service account" in detail
    assert "HTTP 403 Forbidden" not in detail
    assert fake.users == {}  # deleted again, so the admin can simply try again


async def test_create_unknown_workspace_leaves_no_user(make):
    client, fake = await make()
    r = await client.post("/api/users", json={"username": "dana", "workspaces": ["nope"]})
    assert r.status_code == 400
    assert fake.users == {}


async def test_update_refused_group_says_why(make):
    client, fake = await make(refuse={"g-admin"})
    uid = (await client.post("/api/users", json={"username": "dana"})).json()["id"]
    r = await client.patch(f"/api/users/{uid}", json={"roles": ["posterra-builders", "posterra-platform-admins"]})
    assert r.status_code == 502
    assert "Platform admin" in r.json()["detail"]
    assert uid in fake.users  # an existing user is never deleted
