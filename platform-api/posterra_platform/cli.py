"""One-off setup run by a Helm hook on every install and upgrade.

  posterra-platform bootstrap

1. Creates the Platform API database and user in PostgreSQL if missing
   (installs from Phase 0 created their databases before this service existed).
2. Brings the Keycloak realm up to date. Keycloak only imports the realm file
   on first start, so additions are applied here, idempotently, with the
   Keycloak bootstrap admin:
   - the posterra-platform-api client and its service account, limited to user
     and group management in the Posterra realm,
   - the console's sign-in callback on the posterra-oauth2-proxy client,
   - the 'basic' client scope (access tokens carry 'sub'),
   - the /workspaces parent group,
   - the posterra-compliance role and the posterra-compliance-officers group for
     legal discovery (granted to named people, not to platform admins),
   - realm-management roles for the groups that use the Posterra realm's own
     admin console with their Posterra sign-in (KC_ADMIN_CONSOLE_GROUPS/ROLES),
     limited to the roles the service account holds, so platform admins can
     add people to those groups from the console,
   - the product name on the sign-in pages (KC_REALM_DISPLAY_NAME).
3. Adds pgvector to the Platform API database (legal discovery topic search).
The long-running API never holds the Keycloak bootstrap admin password.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from typing import Any

import httpx

from .adapters.keycloak import ROLE_GROUPS

REALM_MGMT_ROLES = [
    "manage-users",
    "view-users",
    "query-users",
    "query-groups",
    "view-realm",
    # Entra ID sign-in set up from the console (Connections page)
    "manage-identity-providers",
]

# The groups Posterra hands out from its console: the role groups (legal
# discovery's group is added at run time, its name is configurable). None may
# carry a realm-management role outside REALM_MGMT_ROLES, or Keycloak refuses to
# add people to it.
POSTERRA_GROUPS = list(ROLE_GROUPS)


def env(name: str, default: str | None = None) -> str:
    """An environment variable, or its default. Exits with a message when a required
    one is missing.
    """
    value = os.environ.get(name, default)
    if value is None:
        sys.exit(f"{name} is required")
    return value


async def ensure_database() -> None:
    """Create or update the Platform API's database role and database, and add pgvector
    when the server allows it. Safe to run on every install and upgrade.
    """
    import asyncpg

    host, port = env("PGHOST"), int(env("PGPORT", "5432"))
    admin_user, admin_pw = env("PGADMIN_USER", "postgres"), env("PGADMIN_PASSWORD")
    db, user, pw = (
        env("POSTERRA_DB_NAME", "posterra_platform"),
        env("POSTERRA_DB_USER", "posterra_platform"),
        env("POSTERRA_DB_PASSWORD"),
    )
    ssl = os.environ.get("PGSSLMODE", "disable")
    for _ in range(60):
        try:
            conn = await asyncpg.connect(
                host=host,
                port=port,
                user=admin_user,
                password=admin_pw,
                database="postgres",
                ssl=None if ssl == "disable" else ssl,
            )
            break
        except Exception as exc:  # noqa: BLE001
            print(f"waiting for PostgreSQL ({exc.__class__.__name__})", flush=True)
            await asyncio.sleep(5)
    else:
        sys.exit("PostgreSQL did not become reachable")
    try:
        if not await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", user):
            await conn.execute(f"CREATE ROLE \"{user}\" LOGIN PASSWORD '{pw.replace(chr(39), chr(39) * 2)}'")
            print(f"created role {user}")
        else:
            await conn.execute(f"ALTER ROLE \"{user}\" WITH LOGIN PASSWORD '{pw.replace(chr(39), chr(39) * 2)}'")
        if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", db):
            await conn.execute(f'CREATE DATABASE "{db}" OWNER "{user}"')
            print(f"created database {db}")
    finally:
        await conn.close()
    # pgvector for legal discovery topic search. Needs a superuser (or, on a
    # managed server, the extension allow-listed); without it topic search
    # still works, more slowly.
    try:
        conn = await asyncpg.connect(
            host=host,
            port=port,
            user=admin_user,
            password=admin_pw,
            database=db,
            ssl=None if ssl == "disable" else ssl,
        )
        try:
            await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        finally:
            await conn.close()
    except Exception as exc:  # noqa: BLE001
        print(f"could not add pgvector to {db} ({exc}); topic search will use the slow path", flush=True)


class KC:
    """A small Keycloak admin client for the bootstrap: signs in to the master realm
    and calls the admin API for one realm.
    """

    def __init__(self, url: str, user: str, password: str, realm: str):
        self.c = httpx.Client(base_url=url.rstrip("/"), timeout=30)
        self.realm = realm
        self.user, self.password = user, password
        self.token = ""

    def login(self) -> None:
        """Sign in as the Keycloak admin, retrying every 5 seconds for up to about 7
        minutes while Keycloak starts.
        """
        for _ in range(90):
            try:
                r = self.c.post(
                    "/realms/master/protocol/openid-connect/token",
                    data={
                        "grant_type": "password",
                        "client_id": "admin-cli",
                        "username": self.user,
                        "password": self.password,
                    },
                )
                if r.status_code == 200:
                    self.token = r.json()["access_token"]
                    return
                print(f"waiting for Keycloak admin sign-in ({r.status_code})", flush=True)
            except httpx.HTTPError as exc:
                print(f"waiting for Keycloak ({exc.__class__.__name__})", flush=True)
            time.sleep(5)
        sys.exit("Keycloak did not become reachable")

    def call(self, method: str, path: str, **kw: Any) -> Any:
        """Call the realm's admin API. 409 (it already exists) returns None; other
        errors raise RuntimeError.
        """
        r = self.c.request(
            method, f"/admin/realms/{self.realm}{path}", headers={"Authorization": f"Bearer {self.token}"}, **kw
        )
        if r.status_code == 409:
            return None
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.content else None

    def client(self, client_id: str) -> dict[str, Any] | None:
        """The Keycloak client with this client id, or None."""
        found = self.call("GET", "/clients", params={"clientId": client_id}) or []
        return found[0] if found else None


def ensure_keycloak() -> None:
    """Set up the Keycloak realm for Posterra: the Platform API's service account, the
    sign-in proxy's redirects and scopes, the workspaces group, the legal discovery
    role and group, Keycloak's own admin console sign-in, and the product name on
    the sign-in pages. Safe to run again.
    """
    kc = KC(env("KC_URL"), env("KC_ADMIN_USER", "kcadmin"), env("KC_ADMIN_PASSWORD"), env("KC_REALM", "posterra"))
    kc.login()
    scopes = {s["name"]: s["id"] for s in kc.call("GET", "/client-scopes") or []}

    # 1. Platform API client with a service account
    secret = env("PLATFORM_CLIENT_SECRET")
    existing = kc.client("posterra-platform-api")
    body = {
        "clientId": "posterra-platform-api",
        "name": "Posterra Platform API",
        "enabled": True,
        "protocol": "openid-connect",
        "publicClient": False,
        "clientAuthenticatorType": "client-secret",
        "secret": secret,
        "standardFlowEnabled": False,
        "directAccessGrantsEnabled": False,
        "serviceAccountsEnabled": True,
    }
    if existing:
        kc.call("PUT", f"/clients/{existing['id']}", json={**existing, **body})
        cid = existing["id"]
    else:
        kc.call("POST", "/clients", json=body)
        cid = kc.client("posterra-platform-api")["id"]
        print("created client posterra-platform-api")
    # Keycloak 26.8+ only accepts admin API tokens that carry the admin API
    # audience, which the kc-admin-api scope adds. 'basic' adds 'sub'.
    have_scopes = {x["name"] for x in kc.call("GET", f"/clients/{cid}/default-client-scopes") or []}
    for scope in ("kc-admin-api", "basic"):
        if scope in scopes and scope not in have_scopes:
            kc.call("PUT", f"/clients/{cid}/default-client-scopes/{scopes[scope]}")
            print(f"added the {scope} scope to posterra-platform-api")
    sa = kc.call("GET", f"/clients/{cid}/service-account-user")
    rm = kc.client("realm-management")
    if rm:
        available = {r["name"]: r for r in kc.call("GET", f"/clients/{rm['id']}/roles") or []}
        have = {r["name"] for r in kc.call("GET", f"/users/{sa['id']}/role-mappings/clients/{rm['id']}") or []}
        missing = [available[n] for n in REALM_MGMT_ROLES if n in available and n not in have]
        if missing:
            kc.call("POST", f"/users/{sa['id']}/role-mappings/clients/{rm['id']}", json=missing)
            print("granted", ", ".join(r["name"] for r in missing))

    # 2. Sign-in proxy: console (and Grafana) callbacks and the 'basic' scope
    app_urls = [u.rstrip("/") for u in (env("CONSOLE_URL"), os.environ.get("GRAFANA_URL", "")) if u]
    proxy = kc.client("posterra-oauth2-proxy")
    if proxy:
        redirects = set(proxy.get("redirectUris") or [])
        origins = set(proxy.get("webOrigins") or [])
        want_redirects = {f"{u}/oauth2/callback" for u in app_urls}
        if grafana_url := os.environ.get("GRAFANA_URL", "").rstrip("/"):
            want_redirects.add(f"{grafana_url}/login/generic_oauth")  # Grafana's own Keycloak sign-in
        if not want_redirects <= redirects or not set(app_urls) <= origins:
            proxy["redirectUris"] = sorted(redirects | want_redirects)
            proxy["webOrigins"] = sorted(origins | set(app_urls))
            kc.call("PUT", f"/clients/{proxy['id']}", json=proxy)
            print("added sign-in callbacks for", ", ".join(app_urls))
    for client_id in ("posterra-oauth2-proxy", "posterra-langfuse"):
        c = kc.client(client_id)
        if c and "basic" in scopes:
            defaults = {s["name"] for s in kc.call("GET", f"/clients/{c['id']}/default-client-scopes") or []}
            if "basic" not in defaults:
                kc.call("PUT", f"/clients/{c['id']}/default-client-scopes/{scopes['basic']}")
                print(f"added the basic scope to {client_id}")

    # 3. Workspaces parent group
    groups = {g["name"]: g for g in kc.call("GET", "/groups") or []}
    if "workspaces" not in groups:
        kc.call("POST", "/groups", json={"name": "workspaces"})
        print("created the workspaces group")

    # 4. Legal discovery: a dedicated role and group, empty to begin with.
    role = env("DISCOVERY_ROLE", "posterra-compliance")
    group = env("DISCOVERY_GROUP", "posterra-compliance-officers")
    if role:
        realm_roles = {r["name"]: r for r in kc.call("GET", "/roles") or []}
        if role not in realm_roles:
            kc.call(
                "POST",
                "/roles",
                json={"name": role, "description": "Search, hold and export prompt records (legal discovery)"},
            )
            print(f"created the {role} role")
        role_rep = kc.call("GET", f"/roles/{role}")
        if group not in groups:
            kc.call("POST", "/groups", json={"name": group})
            print(f"created the {group} group")
            groups = {g["name"]: g for g in kc.call("GET", "/groups") or []}
        gid = groups[group]["id"]
        have = {r["name"] for r in kc.call("GET", f"/groups/{gid}/role-mappings/realm") or []}
        if role not in have:
            kc.call("POST", f"/groups/{gid}/role-mappings/realm", json=[role_rep])
            print(f"gave the {group} group the {role} role")

    # 5. Keycloak's admin console with the Posterra sign-in: the Posterra realm's own
    #    console (/admin/<realm>/console/) admits users holding realm-management
    #    roles. Platform admins add people to these groups from the Posterra
    #    console, through the Platform API's service account, and Keycloak refuses
    #    a group join that would give a role that account doesn't hold. So the
    #    console roles are limited to REALM_MGMT_ROLES, and any other
    #    realm-management role (realm-admin, given by 0.4.0-0.7.1) is taken off
    #    every Posterra group. kcadmin stays the break-glass for full control.
    console_groups = [g.strip() for g in os.environ.get("KC_ADMIN_CONSOLE_GROUPS", "").split(",") if g.strip()]
    console_roles = [r.strip() for r in os.environ.get("KC_ADMIN_CONSOLE_ROLES", "").split(",") if r.strip()]
    for r in console_roles:
        if r not in REALM_MGMT_ROLES:
            print(
                f"not giving {r} to the Keycloak admin console groups: Posterra's service account "
                f"doesn't hold it, so platform admins could no longer add people to those groups "
                f"(allowed: {', '.join(REALM_MGMT_ROLES)})"
            )
    wanted = [r for r in console_roles if r in REALM_MGMT_ROLES]
    if rm:
        available = {r["name"]: r for r in kc.call("GET", f"/clients/{rm['id']}/roles") or []}
        groups = {g["name"]: g for g in kc.call("GET", "/groups") or []}
        posterra_groups = [*POSTERRA_GROUPS, group]
        for name in console_groups:
            if name not in groups:
                print(f"group {name} not found; it cannot open the Keycloak admin console")
        for name in dict.fromkeys([*posterra_groups, *console_groups]):
            if name not in groups:
                continue
            gid = groups[name]["id"]
            have = {r["name"]: r for r in kc.call("GET", f"/groups/{gid}/role-mappings/clients/{rm['id']}") or []}
            extra = [r for n, r in have.items() if n not in REALM_MGMT_ROLES]
            if extra:
                kc.call("DELETE", f"/groups/{gid}/role-mappings/clients/{rm['id']}", json=extra)
                print(
                    f"took {', '.join(r['name'] for r in extra)} off the {name} group "
                    "(Posterra could not add people to it; kcadmin keeps full control)"
                )
            if name in console_groups:
                missing = [available[r] for r in wanted if r in available and r not in have]
                if missing:
                    kc.call("POST", f"/groups/{gid}/role-mappings/clients/{rm['id']}", json=missing)
                    print(f"gave the {name} group", ", ".join(r["name"] for r in missing), "(Keycloak admin console)")

    # 6. The sign-in pages' product name. Keycloak imports the realm only once,
    #    so an existing install keeps the name it was created with until now.
    display = os.environ.get("KC_REALM_DISPLAY_NAME", "").strip()
    if display:
        realm = kc.call("GET", "") or {}
        if realm.get("displayName") != display:
            kc.call("PUT", "", json={"displayName": display})
            print(f"set the sign-in pages' product name to {display}")
    print("Keycloak realm is up to date")


def main() -> None:
    """The posterra-platform command: bootstrap (database and Keycloak), serve (the
    Platform API), connectors (the Connector Hub) or mock-saas (stand-in business
    systems for demos and CI).
    """
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "bootstrap":
        if os.environ.get("PGADMIN_PASSWORD"):
            asyncio.run(ensure_database())
        if os.environ.get("KC_ADMIN_PASSWORD"):
            ensure_keycloak()
        return
    if cmd == "serve":
        import uvicorn

        uvicorn.run(
            "posterra_platform.main:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), proxy_headers=True
        )
        return
    if cmd == "connectors":
        # The Connector Hub: the only Posterra service that reaches business systems.
        import uvicorn

        uvicorn.run(
            "posterra_platform.main:hub_app",
            host="0.0.0.0",
            port=int(os.environ.get("PORT", "8080")),
            proxy_headers=True,
        )
        return
    if cmd == "mock-saas":
        # Stand-ins for Entra ID / Graph, ServiceNow, Workday and Salesforce (demos, CI).
        import uvicorn

        uvicorn.run("posterra_platform.mock_saas:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
        return
    sys.exit("usage: posterra-platform bootstrap | serve | connectors | mock-saas")


if __name__ == "__main__":
    main()
