"""Microsoft Entra ID through Microsoft Graph (users, managers, groups).

Signs in as an app registration with application permissions (client
credentials): User.Read.All and GroupMember.Read.All for the read actions,
GroupMember.ReadWrite.All only if admins turn on the write actions.

The AI estate scan (collect_ai_signals) also reads enterprise apps and consent
grants (Application.Read.All, DelegatedPermissionGrant.Read.All) and, where the
tenant has Entra ID P1 or P2, sign-in logs (AuditLog.Read.All). Turning off an
AI app's sign-in needs Application.ReadWrite.All.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from ..estate import catalog as ai_catalog
from .base import Action, ActionContext, Connector, ConnectorError, Setting, param, schema

USER_FIELDS = "id,displayName,userPrincipalName,mail,jobTitle,department,officeLocation,mobilePhone,accountEnabled"
GROUP_FIELDS = "id,displayName,description,mail,securityEnabled,groupTypes"


def _graph(ctx: ActionContext) -> str:
    """The Microsoft Graph v1.0 base address (graph_url can point at a test server)."""
    return ctx.get("graph_url", "https://graph.microsoft.com").rstrip("/") + "/v1.0"


async def _headers(ctx: ActionContext) -> dict[str, str]:
    """Headers for Graph: an app-only token for the tenant (client credentials), cached
    by the hub, and ConsistencyLevel: eventual so $search and $count work.
    """
    ctx.require("tenant_id", "client_id", "client_secret")
    login = ctx.get("login_url", "https://login.microsoftonline.com").rstrip("/")
    token = await ctx.oauth_token(
        f"{login}/{ctx.get('tenant_id')}/oauth2/v2.0/token",
        {
            "grant_type": "client_credentials",
            "client_id": ctx.get("client_id"),
            "client_secret": ctx.secret("client_secret"),
            "scope": "https://graph.microsoft.com/.default",
        },
        cache_key="graph",
    )
    return {"Authorization": f"Bearer {token['access_token']}", "ConsistencyLevel": "eventual"}


async def _get(ctx: ActionContext, path: str, params: dict[str, Any] | None = None) -> Any:
    """GET from Graph, signing in again once if the token was refused."""

    async def again() -> dict[str, str]:
        """Fresh headers after a refused token."""
        return await _headers(ctx)

    return await ctx.request("GET", _graph(ctx) + path, headers=await _headers(ctx), params=params, retry_auth=again)


def _ref(value: str) -> str:
    """A user or group reference (id, sign-in name or email) made safe for a URL path."""
    value = (value or "").strip()
    if not value:
        raise ConnectorError("Give a user's id, sign-in name or email.")
    return quote(value, safe="@.")


def _clean(body: Any) -> Any:
    """Drop Graph's @odata noise so results read well in a prompt."""
    if isinstance(body, dict):
        return {k: _clean(v) for k, v in body.items() if not k.startswith("@odata") or k == "@odata.type"}
    if isinstance(body, list):
        return [_clean(v) for v in body]
    return body


def _search_term(q: str) -> str:
    """A search text without quotes, which would break Graph's $search syntax."""
    return (q or "").replace('"', "").strip()


async def find_users(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: find people by name, email or sign-in name (10 by default, at most 50)."""
    q = _search_term(a.get("query", ""))
    if not q:
        raise ConnectorError("Say who to look for.")
    params = {
        "$search": f'"displayName:{q}" OR "mail:{q}" OR "userPrincipalName:{q}"',
        "$select": USER_FIELDS,
        "$top": str(min(int(a.get("top") or 10), 50)),
        "$count": "true",
    }
    return _clean(await _get(ctx, "/users", params))


async def get_user(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: one person's directory profile."""
    return _clean(await _get(ctx, f"/users/{_ref(a.get('user', ''))}", {"$select": USER_FIELDS}))


async def get_manager(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: a person's manager."""
    return _clean(await _get(ctx, f"/users/{_ref(a.get('user', ''))}/manager", {"$select": USER_FIELDS}))


async def list_direct_reports(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: the people who report to a person."""
    return _clean(await _get(ctx, f"/users/{_ref(a.get('user', ''))}/directReports", {"$select": USER_FIELDS}))


async def list_user_groups(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: the groups a person is a member of."""
    return _clean(await _get(ctx, f"/users/{_ref(a.get('user', ''))}/memberOf", {"$select": GROUP_FIELDS}))


async def find_groups(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: find groups by name (up to 25)."""
    q = _search_term(a.get("query", ""))
    if not q:
        raise ConnectorError("Say which group to look for.")
    params = {"$search": f'"displayName:{q}"', "$select": GROUP_FIELDS, "$top": "25", "$count": "true"}
    return _clean(await _get(ctx, "/groups", params))


async def list_group_members(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: a group's members (up to 100)."""
    gid = _ref(a.get("group_id", ""))
    return _clean(await _get(ctx, f"/groups/{gid}/members", {"$select": USER_FIELDS, "$top": "100"}))


async def _resolve_user_id(ctx: ActionContext, user: str) -> str:
    """A user's object id from any reference Graph accepts."""
    found = await _get(ctx, f"/users/{_ref(user)}", {"$select": "id"})
    return str(found["id"])


async def add_group_member(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action (write): add a person to a group."""
    gid = _ref(a.get("group_id", ""))
    uid = await _resolve_user_id(ctx, a.get("user", ""))
    body = {"@odata.id": f"{_graph(ctx)}/directoryObjects/{uid}"}
    await ctx.request("POST", f"{_graph(ctx)}/groups/{gid}/members/$ref", headers=await _headers(ctx), json=body)
    return {"ok": True, "group_id": a.get("group_id"), "user_id": uid}


async def remove_group_member(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action (write): remove a person from a group."""
    gid = _ref(a.get("group_id", ""))
    uid = await _resolve_user_id(ctx, a.get("user", ""))
    await ctx.request("DELETE", f"{_graph(ctx)}/groups/{gid}/members/{uid}/$ref", headers=await _headers(ctx))
    return {"ok": True, "group_id": a.get("group_id"), "user_id": uid}


async def disable_enterprise_app(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Stop everyone signing in to an enterprise app (its service principal)."""
    sp = _ref(a.get("service_principal_id", ""))
    enabled = bool(a.get("enabled", False))
    await ctx.request(
        "PATCH",
        f"{_graph(ctx)}/servicePrincipals/{sp}",
        headers=await _headers(ctx),
        json={"accountEnabled": enabled},
    )
    return {"ok": True, "service_principal_id": a.get("service_principal_id"), "sign_in_enabled": enabled}


# ------------------------------------------------------------ AI estate scan
MAX_PAGES = 20
MAX_USER_LOOKUPS = 500


async def _pages(ctx: ActionContext, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """Every page of a Graph list (follows @odata.nextLink, up to MAX_PAGES)."""
    headers = await _headers(ctx)

    async def again() -> dict[str, str]:
        """Fresh headers after a refused token."""
        return await _headers(ctx)

    body = await ctx.request("GET", _graph(ctx) + path, headers=headers, params=params, retry_auth=again)
    items = []
    for page in range(MAX_PAGES):
        if not isinstance(body, dict) or not isinstance(body.get("value"), list):
            raise ConnectorError("Graph returned an invalid list response.", 502)
        items.extend(body["value"])
        nxt = body.get("@odata.nextLink")
        if not nxt:
            return items
        if page + 1 < MAX_PAGES:
            body = await ctx.request("GET", nxt, headers=headers, retry_auth=again)
    raise ConnectorError(f"Graph returned more than {MAX_PAGES} pages. This read was incomplete.", 502)


def _iso(value: Any) -> str:
    """A Graph timestamp as text, cut to 32 characters."""
    return str(value or "")[:32]


async def collect_ai_signals(ctx: ActionContext, days: int = 30) -> dict[str, Any]:
    """Find AI apps in the tenant: enterprise apps, who consented to them, and
    (with Entra ID P1/P2) who signed in to them in the last `days` days.

    Returns {"observations": [...], "steps": [...]}. Only AI apps are kept;
    everything else the tenant uses stays in Graph.
    """
    steps: list[dict[str, Any]] = []
    obs: list[dict[str, Any]] = []
    now = datetime.now(UTC)

    # 1. Enterprise apps whose name matches the AI catalog (or looks like AI)
    apps: dict[str, dict[str, Any]] = {}  # service principal id -> info
    by_app_id: dict[str, dict[str, Any]] = {}
    try:
        sps = await _pages(
            ctx,
            "/servicePrincipals",
            {"$select": "id,appId,displayName,publisherName,accountEnabled,servicePrincipalType", "$top": "999"},
        )
    except ConnectorError as exc:
        steps.append({"step": "Enterprise apps", "ok": False, "count": 0, "message": _why(exc, "Application.Read.All")})
        return {"observations": obs, "steps": steps}
    for sp in sps:
        name = str(sp.get("displayName") or "")
        hit = ai_catalog.match_name(name)
        if hit is None and not ai_catalog.looks_like_ai(name):
            continue
        info = {
            "app_id": hit.id if hit else f"entra-{sp.get('appId') or sp.get('id')}",
            "app_name": hit.name if hit else name,
            "entra_sp_id": sp.get("id"),
            "entra_app_id": sp.get("appId") or "",
            "entra_name": name,
            "enabled": sp.get("accountEnabled") is not False,
            "publisher": sp.get("publisherName") or "",
        }
        apps[str(sp.get("id"))] = info
        if info["entra_app_id"]:
            by_app_id[info["entra_app_id"]] = info
        obs.append({**info, "source": "entra-app", "user": "", "events": 0, "scopes": []})
    steps.append(
        {"step": "Enterprise apps", "ok": True, "count": len(apps), "message": f"{len(sps)} apps read, {len(apps)} AI."}
    )

    # 2. Consent grants: who let each AI app act for them, and with what scopes
    users: dict[str, str] = {}

    async def upn(uid: str) -> str:
        """A user's sign-in name from their id, looked up once and cached; past
        MAX_USER_LOOKUPS the id is used as is.
        """
        if uid in users:
            return users[uid]
        if len(users) >= MAX_USER_LOOKUPS:
            return uid
        try:
            u = await _get(ctx, f"/users/{_ref(uid)}", {"$select": "userPrincipalName"})
            users[uid] = str(u.get("userPrincipalName") or uid).lower()
        except ConnectorError:
            users[uid] = uid
        return users[uid]

    try:
        grants = await _pages(ctx, "/oauth2PermissionGrants", {"$top": "999"}) if apps else []
        n = 0
        for g in grants:
            info = apps.get(str(g.get("clientId")))
            if info is None:
                continue
            n += 1
            scopes = sorted({s for s in str(g.get("scope") or "").split() if s})
            org_wide = g.get("consentType") == "AllPrincipals"
            user = "" if org_wide else await upn(str(g.get("principalId") or ""))
            obs.append(
                {**info, "source": "entra-consent", "user": user, "events": 1, "scopes": scopes, "org_wide": org_wide}
            )
        steps.append({"step": "Consent grants", "ok": True, "count": n, "message": f"{n} grants to AI apps."})
    except ConnectorError as exc:
        why = _why(exc, "DelegatedPermissionGrant.Read.All")
        steps.append({"step": "Consent grants", "ok": False, "count": 0, "message": why})

    # 3. Sign-ins (Entra ID P1/P2 only): who actually uses each AI app
    since = (now - timedelta(days=max(1, min(days, 30)))).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        rows = await _pages(ctx, "/auditLogs/signIns", {"$filter": f"createdDateTime ge {since}", "$top": "999"})
        seen: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            info = by_app_id.get(str(row.get("appId") or ""))
            if info is None:
                hit = ai_catalog.match_name(str(row.get("appDisplayName") or ""))
                if hit is None:
                    continue
                info = {"app_id": hit.id, "app_name": hit.name, "entra_app_id": row.get("appId") or "", "enabled": True}
            user = str(row.get("userPrincipalName") or row.get("userId") or "").lower()
            at = _iso(row.get("createdDateTime"))
            key = (info["app_id"], user)
            cur = seen.get(key)
            if cur is None:
                seen[key] = {
                    **info,
                    "source": "entra-signin",
                    "user": user,
                    "events": 1,
                    "first_seen": at,
                    "last_seen": at,
                    "scopes": [],
                }
            else:
                cur["events"] += 1
                cur["first_seen"] = min(cur["first_seen"], at) if at else cur["first_seen"]
                cur["last_seen"] = max(cur["last_seen"], at)
        obs += list(seen.values())
        steps.append(
            {
                "step": "Sign-ins",
                "ok": True,
                "count": len(seen),
                "message": f"{len(rows)} sign-ins in {days} days read; {len(seen)} people-app pairs on AI apps.",
            }
        )
    except ConnectorError as exc:
        steps.append(
            {
                "step": "Sign-ins",
                "ok": False,
                "count": 0,
                "message": _why(exc, "AuditLog.Read.All") + " Sign-in logs also need Entra ID P1 or P2.",
            }
        )
    return {"observations": obs, "steps": steps}


def _why(exc: ConnectorError, permission: str) -> str:
    """A Graph error for the admin, naming the permission to grant when Graph refused
    for lack of it.
    """
    if exc.status in (401, 403):
        return f"Graph refused ({exc.status}). Give the app registration {permission} and grant admin consent."
    return str(exc)


async def person_status(ctx: ActionContext, email: str) -> tuple[str, str]:
    """Whether someone still works here, for the agent inventory: ("active" |
    "left" | "not_found", detail). A disabled account counts as left."""
    try:
        user = await _get(ctx, f"/users/{_ref(email)}", {"$select": "id,accountEnabled"})
    except ConnectorError as exc:
        if exc.status == 404:
            return "not_found", "No Entra ID account with that email"
        raise
    if user.get("accountEnabled") is False:
        return "left", "Entra ID account disabled"
    return "active", "Entra ID account enabled"


async def test(ctx: ActionContext) -> str:
    """Connection test: sign in to the tenant and read one user."""
    body = await _get(ctx, "/users", {"$top": "1", "$select": "id"})
    return f"Signed in to tenant {ctx.get('tenant_id')} and read the directory ({len(body.get('value', []))} user)."


USER = param("string", "The user's id, sign-in name (UPN) or email.")

CONNECTOR = Connector(
    type="microsoft-graph",
    name="Microsoft Entra ID",
    vendor="Microsoft",
    description="People and groups from Entra ID through Microsoft Graph: look up users, managers, reports and "
    "group membership, and optionally manage group members.",
    icon="users",
    docs="docs/connectors/microsoft-graph.md",
    settings=[
        Setting("tenant_id", "Directory (tenant) ID", placeholder="00000000-0000-0000-0000-000000000000"),
        Setting("client_id", "Application (client) ID", help="App registration with Graph application permissions."),
        Setting("client_secret", "Client secret", secret=True),
        Setting(
            "graph_url",
            "Graph URL",
            kind="url",
            required=False,
            default="https://graph.microsoft.com",
            help="Change only for national clouds (for example https://graph.microsoft.us) or a test server.",
        ),
        Setting(
            "login_url",
            "Sign-in URL",
            kind="url",
            required=False,
            default="https://login.microsoftonline.com",
            help="Change only for national clouds or a test server.",
        ),
    ],
    actions=[
        Action(
            "find_users",
            "Find people",
            "Search the directory for people by name, email or sign-in name.",
            schema(
                ["query"], query=param("string", "Name, email or part of it."), top=param("integer", "Max results.")
            ),
            run=find_users,
        ),
        Action(
            "get_user",
            "Get a person",
            "Profile of one person: title, department, office, email.",
            schema(["user"], user=USER),
            run=get_user,
        ),
        Action(
            "get_manager",
            "Get a person's manager",
            "Who the person reports to.",
            schema(["user"], user=USER),
            run=get_manager,
        ),
        Action(
            "list_direct_reports",
            "List direct reports",
            "People who report to this person.",
            schema(["user"], user=USER),
            run=list_direct_reports,
        ),
        Action(
            "list_user_groups",
            "List a person's groups",
            "Groups and roles the person is a member of.",
            schema(["user"], user=USER),
            run=list_user_groups,
        ),
        Action(
            "find_groups",
            "Find groups",
            "Search groups by name.",
            schema(["query"], query=param("string", "Group name or part of it.")),
            run=find_groups,
        ),
        Action(
            "list_group_members",
            "List group members",
            "Members of a group.",
            schema(["group_id"], group_id=param("string", "The group's object id.")),
            run=list_group_members,
        ),
        Action(
            "add_group_member",
            "Add a person to a group",
            "Add a person to a group. Needs GroupMember.ReadWrite.All.",
            schema(["group_id", "user"], group_id=param("string", "The group's object id."), user=USER),
            write=True,
            run=add_group_member,
        ),
        Action(
            "remove_group_member",
            "Remove a person from a group",
            "Remove a person from a group. Needs GroupMember.ReadWrite.All.",
            schema(["group_id", "user"], group_id=param("string", "The group's object id."), user=USER),
            write=True,
            run=remove_group_member,
        ),
        Action(
            "disable_enterprise_app",
            "Turn off an enterprise app's sign-in",
            "Stop (or allow again) everyone signing in to an enterprise app. Used by the AI estate page to block "
            "an AI app. Needs Application.ReadWrite.All.",
            schema(
                ["service_principal_id"],
                service_principal_id=param("string", "The enterprise app's (service principal's) object id."),
                enabled=param("boolean", "True to allow sign-in again. Default false."),
            ),
            write=True,
            run=disable_enterprise_app,
        ),
    ],
    test=test,
)
