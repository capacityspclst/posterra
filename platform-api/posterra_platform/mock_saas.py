"""Stand-ins for Entra ID / Microsoft Graph, ServiceNow, Workday and Salesforce.

For demos, tests and CI before real tenants exist. Each mock implements the
small slice of the real API that Posterra's connectors use, including the OAuth
token endpoints, with one fictional company's data shared across systems.
Everything is in memory and resets on restart.

  posterra-platform mock-saas        (port 8080)

Base URLs to put in a connection (replace HOST):
  Microsoft Entra ID  graph_url  http://HOST/graph   login_url http://HOST/entra
  ServiceNow          instance   http://HOST/servicenow
  Workday             host       http://HOST/workday   tenant acme
  Salesforce          My Domain  http://HOST/salesforce
  MCP server          url        http://HOST/mcp
ServiceNow's catalog has one item, sys_id "posterra-ai-key" (Posterra AI key);
the mock approves its requests by itself after 30 seconds.
Demo credentials: client id "posterra-demo", client secret "posterra-demo-secret";
basic auth "posterra.integration" / "demo-password"; Workday refresh token
"demo-refresh-token"; MCP bearer token "demo-mcp-token".
"""

from __future__ import annotations

import base64
import copy
import json
import re
import secrets
import time
from typing import Any

from fastapi import FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response

CLIENT_ID, CLIENT_SECRET = "posterra-demo", "posterra-demo-secret"
BASIC_USER, BASIC_PASSWORD = "posterra.integration", "demo-password"
REFRESH_TOKEN = "demo-refresh-token"
MCP_TOKEN = "demo-mcp-token"

app = FastAPI(title="Posterra mock SaaS", docs_url="/docs")
_tokens: dict[str, tuple[str, float]] = {}

# ------------------------------------------------------------------ data
PEOPLE = [
    # id, name, upn, title, dept, manager, workday id
    ("u-1001", "Avery Chen", "avery.chen", "Chief Operating Officer", "Operations", None, "21001"),
    ("u-1002", "Jordan Patel", "jordan.patel", "IT Director", "IT", "u-1001", "21002"),
    ("u-1003", "Sam Rivera", "sam.rivera", "Service Desk Lead", "IT", "u-1002", "21003"),
    ("u-1004", "Morgan Lee", "morgan.lee", "Sales Manager", "Sales", "u-1001", "21004"),
    ("u-1005", "Riley Novak", "riley.novak", "Account Executive", "Sales", "u-1004", "21005"),
    ("u-1006", "Casey Okafor", "casey.okafor", "HR Business Partner", "People", "u-1001", "21006"),
    ("u-1007", "Drew Kim", "drew.kim", "Sales Operations Analyst", "Sales", "u-1004", "21007"),
]
# People who have left: their Entra ID account is disabled and Workday has a
# termination date. The agent inventory finds the agents they still own.
LEFT = {"u-1007": "2026-10-31"}
DOMAIN = "acme.example"


def _graph_users() -> dict[str, dict[str, Any]]:
    """The sample people as Microsoft Graph user objects, keyed by id, with each
    manager kept in a private _manager field.
    """
    out = {}
    for uid, name, upn, title, dept, mgr, _ in PEOPLE:
        out[uid] = {
            "id": uid,
            "displayName": name,
            "userPrincipalName": f"{upn}@{DOMAIN}",
            "mail": f"{upn}@{DOMAIN}",
            "jobTitle": title,
            "department": dept,
            "officeLocation": "Building 2" if dept == "IT" else "Building 1",
            "mobilePhone": None,
            "accountEnabled": uid not in LEFT,
            "_manager": mgr,
        }
    return out


# Enterprise apps in the tenant: a few AI apps (some unsanctioned) among ordinary SaaS.
SERVICE_PRINCIPALS = [
    # id, appId, name, publisher
    ("sp-3001", "a-chatgpt", "ChatGPT", "OpenAI"),
    ("sp-3002", "a-otter", "Otter.ai", "Otter.ai"),
    ("sp-3003", "a-cursor", "Cursor", "Anysphere"),
    ("sp-3004", "a-notetaker", "Acme Notetaker AI", "Acme Labs"),
    ("sp-3005", "a-zoom", "Zoom", "Zoom Video Communications"),
    ("sp-3006", "a-slack", "Slack", "Slack Technologies"),
    ("sp-3007", "a-grammarly", "Grammarly", "Grammarly"),
]
# clientId, consentType, principal (user id), scope
GRANTS = [
    ("sp-3002", "Principal", "u-1004", "openid profile User.Read Calendars.Read OnlineMeetings.Read offline_access"),
    ("sp-3002", "Principal", "u-1005", "openid profile User.Read Calendars.Read offline_access"),
    ("sp-3001", "Principal", "u-1005", "openid profile email"),
    ("sp-3003", "Principal", "u-1003", "openid profile email"),
    ("sp-3004", "AllPrincipals", None, "openid profile Mail.Read Files.Read.All"),
    ("sp-3005", "AllPrincipals", None, "openid profile User.Read"),
]
# Sign-ins over the last week: (appId, upn, days ago, count)
SIGN_INS = [
    ("a-chatgpt", "riley.novak", 1, 6),
    ("a-chatgpt", "morgan.lee", 2, 3),
    ("a-chatgpt", "casey.okafor", 4, 2),
    ("a-otter", "morgan.lee", 1, 4),
    ("a-otter", "riley.novak", 3, 2),
    ("a-cursor", "sam.rivera", 0, 9),
    ("a-zoom", "avery.chen", 1, 5),
    ("a-slack", "jordan.patel", 0, 12),
    ("a-grammarly", "casey.okafor", 2, 1),
]


def _initial() -> dict[str, Any]:
    """The mock's starting data for every system: Entra ID (users, groups, apps,
    grants, sign-ins), ServiceNow tables, Workday and Salesforce records, and the
    MCP status board. /_reset puts it back.
    """
    return {
        "service_principals": {
            sid: {
                "id": sid,
                "appId": app,
                "displayName": name,
                "publisherName": pub,
                "accountEnabled": True,
                "servicePrincipalType": "Application",
            }
            for sid, app, name, pub in SERVICE_PRINCIPALS
        },
        "grants": [
            {
                "id": f"grant-{n}",
                "clientId": c,
                "consentType": t,
                "principalId": p,
                "resourceId": "sp-graph",
                "scope": scope,
            }
            for n, (c, t, p, scope) in enumerate(GRANTS, 1)
        ],
        "users": _graph_users(),
        "groups": {
            "g-2001": {
                "id": "g-2001",
                "displayName": "IT Staff",
                "description": "Everyone in IT",
                "mail": f"it@{DOMAIN}",
                "securityEnabled": True,
                "groupTypes": [],
                "_members": ["u-1002", "u-1003"],
            },
            "g-2002": {
                "id": "g-2002",
                "displayName": "Sales Team",
                "description": "Sales",
                "mail": f"sales@{DOMAIN}",
                "securityEnabled": True,
                "groupTypes": [],
                "_members": ["u-1004", "u-1005"],
            },
            "g-2003": {
                "id": "g-2003",
                "displayName": "VPN Users",
                "description": "May use the VPN",
                "mail": None,
                "securityEnabled": True,
                "groupTypes": [],
                "_members": ["u-1002"],
            },
            "g-2004": {
                "id": "g-2004",
                "displayName": "Posterra Builders",
                "description": "Build agents in Posterra",
                "mail": None,
                "securityEnabled": True,
                "groupTypes": [],
                "_members": ["u-1003", "u-1006"],
            },
        },
        "incident": [
            _inc(
                10001,
                "VPN disconnects every few minutes",
                "Riley's VPN drops when on hotel wifi.",
                "2",
                "riley.novak",
                "1",
            ),
            _inc(
                10002, "Laptop battery swelling", "Battery is bulging, laptop lid won't close.", "1", "morgan.lee", "2"
            ),
            _inc(10003, "Need access to the sales dashboard", "Requesting viewer access.", "3", "riley.novak", "6"),
        ],
        "kb_knowledge": [
            {
                "sys_id": "kb1",
                "number": "KB0010001",
                "short_description": "Fix VPN drops on public wifi",
                "text": "Switch the VPN client to TCP mode under Settings > Connection, then reconnect. If drops "
                "continue, collect logs and open an incident.",
                "kb_category": "Network",
                "workflow_state": "published",
                "sys_updated_on": "2026-10-02 09:00:00",
            },
            {
                "sys_id": "kb2",
                "number": "KB0010002",
                "short_description": "Request access to a dashboard",
                "text": "Open the service catalog, choose Access request, pick the dashboard and your manager "
                "approves it.",
                "kb_category": "Access",
                "workflow_state": "published",
                "sys_updated_on": "2026-09-14 12:00:00",
            },
            {
                "sys_id": "kb3",
                "number": "KB0010003",
                "short_description": "Damaged laptop batteries",
                "text": "Stop using the laptop, unplug it and bring it to the service desk. Do not charge a "
                "swollen battery.",
                "kb_category": "Hardware",
                "workflow_state": "published",
                "sys_updated_on": "2026-08-01 08:00:00",
            },
        ],
        "sys_user": [
            {"sys_id": f"su-{p[0]}", "user_name": p[2], "email": f"{p[2]}@{DOMAIN}", "name": p[1]} for p in PEOPLE
        ],
        "sc_request": [],
        "sc_req_item": [
            {
                "sys_id": "ri1",
                "number": "RITM0010001",
                "short_description": "New monitor",
                "state": "Open",
                "requested_for": "sam.rivera",
            },
        ],
        "sf": {
            "Account": [
                {
                    "Id": "001A000001AcmeAA",
                    "Name": "Globex Manufacturing",
                    "Industry": "Manufacturing",
                    "AnnualRevenue": 52000000,
                    "OwnerName": "Morgan Lee",
                },
                {
                    "Id": "001A000001AcmeAB",
                    "Name": "Initech Logistics",
                    "Industry": "Transportation",
                    "AnnualRevenue": 8700000,
                    "OwnerName": "Riley Novak",
                },
            ],
            "Contact": [
                {
                    "Id": "003A000001AcmeCA",
                    "FirstName": "Dana",
                    "LastName": "Whitfield",
                    "Email": "dana.whitfield@globex.example",
                    "AccountId": "001A000001AcmeAA",
                    "Title": "CIO",
                },
            ],
            "Opportunity": [
                {
                    "Id": "006A000001AcmeOA",
                    "Name": "Globex fleet renewal",
                    "StageName": "Negotiation",
                    "Amount": 340000,
                    "CloseDate": "2026-12-20",
                    "AccountId": "001A000001AcmeAA",
                },
                {
                    "Id": "006A000001AcmeOB",
                    "Name": "Initech pilot",
                    "StageName": "Prospecting",
                    "Amount": 45000,
                    "CloseDate": "2027-02-01",
                    "AccountId": "001A000001AcmeAB",
                },
            ],
            "Case": [
                {
                    "Id": "500A000001AcmeKA",
                    "Subject": "Invoice shows wrong tax rate",
                    "Status": "New",
                    "Priority": "Medium",
                    "AccountId": "001A000001AcmeAB",
                },
            ],
            "Lead": [],
        },
        "status": {"email": "operational", "vpn": "degraded", "crm": "operational"},
    }


def _inc(n: int, short: str, desc: str, urgency: str, caller: str, state: str) -> dict[str, Any]:
    """A sample ServiceNow incident row."""
    return {
        "sys_id": f"inc{n}",
        "number": f"INC00{n}",
        "short_description": short,
        "description": desc,
        "state": state,
        "urgency": urgency,
        "impact": "2",
        "priority": urgency,
        "assigned_to": "",
        "assignment_group": "Service Desk",
        "caller_id": caller,
        "active": state not in ("6", "7", "8"),
        "opened_at": "2026-11-28 10:00:00",
        "sys_updated_on": "2026-11-29 15:30:00",
        "work_notes": [],
    }


DB: dict[str, Any] = _initial()


@app.post("/_reset")
async def reset() -> dict[str, str]:
    """Put every mock system back to its starting data (tests call this between runs)."""
    global DB
    DB = _initial()
    return {"status": "reset"}


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness check for the mock's pod."""
    return {"status": "ok"}


# ------------------------------------------------------------------ auth
def _issue(service: str) -> dict[str, Any]:
    """Issue a one-hour bearer token for one mock service."""
    token = f"mock-{service}-{secrets.token_hex(12)}"
    _tokens[token] = (service, time.time() + 3600)
    return {"access_token": token, "token_type": "Bearer", "expires_in": 3600}


def _client_ok(client_id: str, client_secret: str, authorization: str) -> bool:
    """Whether the OAuth client id and secret are the mock's, given in the form or as
    HTTP Basic.
    """
    if authorization.lower().startswith("basic "):
        try:
            cid, _, sec = base64.b64decode(authorization[6:]).decode().partition(":")
        except ValueError:
            return False
        client_id, client_secret = client_id or cid, client_secret or sec
    return client_id == CLIENT_ID and client_secret == CLIENT_SECRET


def _require(service: str, authorization: str, allow_basic: bool = False) -> None:
    """Refuse the call (401) unless it carries a live token for this service, or, where
    the real service allows it, the mock's Basic user and password.
    """
    if allow_basic and authorization.lower().startswith("basic "):
        try:
            user, _, pw = base64.b64decode(authorization[6:]).decode().partition(":")
        except ValueError:
            user = pw = ""
        if user.split("@")[0] == BASIC_USER and pw == BASIC_PASSWORD:
            return
        raise HTTPException(401, "Invalid username or password")
    token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
    hit = _tokens.get(token)
    if not hit or hit[0] != service or hit[1] < time.time():
        raise HTTPException(401, "Invalid or expired token")


@app.exception_handler(HTTPException)
async def errors(request: Request, exc: HTTPException) -> JSONResponse:
    """Shape errors the way each real system does (Graph, ServiceNow, Workday,
    Salesforce), so connector error handling is tested against realistic bodies.
    """
    path = request.url.path
    if path.startswith("/graph"):
        body: Any = {"error": {"code": "Request_Failed", "message": exc.detail}}
    elif path.startswith("/servicenow"):
        body = {"error": {"message": exc.detail, "detail": ""}, "status": "failure"}
    elif path.startswith("/salesforce"):
        body = [{"message": exc.detail, "errorCode": "INVALID_SESSION_ID" if exc.status_code == 401 else "ERROR"}]
    else:
        body = {"error": exc.detail}
    return JSONResponse(body, status_code=exc.status_code)


def _token_endpoint(
    service: str,
    grant: str,
    client_id: str,
    client_secret: str,
    authorization: str,
    refresh_token: str = "",
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    """An OAuth token endpoint: client credentials, or a refresh token where the
    service supports it, for the named mock service.
    """
    if not _client_ok(client_id, client_secret, authorization):
        return JSONResponse(
            {"error": "invalid_client", "error_description": "Unknown client or wrong secret."}, status_code=401
        )
    if grant == "refresh_token" and refresh_token != REFRESH_TOKEN:
        return JSONResponse(
            {"error": "invalid_grant", "error_description": "Refresh token is not valid."}, status_code=400
        )
    if grant not in ("client_credentials", "refresh_token"):
        return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)
    return JSONResponse({**_issue(service), **(extra or {})})


# ------------------------------------------------------- Entra ID / Graph
@app.post("/entra/{tenant}/oauth2/v2.0/token")
async def entra_token(
    tenant: str,
    grant_type: str = Form(""),
    client_id: str = Form(""),
    client_secret: str = Form(""),
    scope: str = Form(""),
    authorization: str = Header(default=""),
) -> JSONResponse:
    """Entra ID's token endpoint. Only the Microsoft Graph .default scope is accepted."""
    if scope != "https://graph.microsoft.com/.default":
        return JSONResponse({"error": "invalid_scope"}, status_code=400)
    return _token_endpoint("graph", grant_type, client_id, client_secret, authorization)


def _public(obj: dict[str, Any], select: str = "") -> dict[str, Any]:
    """An object without its private _fields, cut down to the $select fields (plus id)
    when asked.
    """
    out = {k: v for k, v in obj.items() if not k.startswith("_")}
    if select:
        fields = set(select.split(",")) | {"id"}
        out = {k: v for k, v in out.items() if k in fields}
    return out


def _find_user(ref: str) -> dict[str, Any]:
    """A Graph user by id, user principal name or mail, or Graph's 404."""
    for u in DB["users"].values():
        if ref in (u["id"], u["userPrincipalName"], u["mail"]):
            return u
    raise HTTPException(
        404, f"Resource '{ref}' does not exist or one of its queried reference-property objects are not present."
    )


def _graph_search(items: list[dict[str, Any]], search: str) -> list[dict[str, Any]]:
    """Filter by Graph $search terms ("field:text"); with no terms, everything."""
    terms = [t.split(":", 1)[1].lower() for t in re.findall(r'"([^"]+)"', search) if ":" in t]
    if not terms:
        return items
    return [i for i in items if any(t in str(v).lower() for t in terms for v in i.values() if isinstance(v, str))]


def _page(items: list[dict[str, Any]], request: Request) -> dict[str, Any]:
    """A Graph list response with $search, $top, $select and $count. Like real Graph,
    $search needs the ConsistencyLevel: eventual header.
    """
    q = request.query_params
    if q.get("$search") and request.headers.get("consistencylevel", "").lower() != "eventual":
        raise HTTPException(400, "Request with $search query parameter only works with ConsistencyLevel eventual.")
    items = _graph_search(items, q.get("$search", ""))
    top = int(q.get("$top") or 100)
    body = {
        "@odata.context": "https://graph.microsoft.com/v1.0/$metadata",
        "value": [_public(i, q.get("$select", "")) for i in items[:top]],
    }
    if q.get("$count") == "true":
        body["@odata.count"] = len(items)
    return body


@app.get("/graph/v1.0/users")
async def g_users(request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Graph: list users."""
    _require("graph", authorization)
    return _page(list(DB["users"].values()), request)


@app.get("/graph/v1.0/users/{ref}")
async def g_user(ref: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Graph: one user by id, UPN or mail."""
    _require("graph", authorization)
    return _public(_find_user(ref), request.query_params.get("$select", ""))


@app.get("/graph/v1.0/users/{ref}/manager")
async def g_manager(ref: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Graph: a user's manager, or 404 when they have none."""
    _require("graph", authorization)
    mgr = _find_user(ref).get("_manager")
    if not mgr:
        raise HTTPException(404, "Resource 'manager' does not exist.")
    return _public(DB["users"][mgr], request.query_params.get("$select", ""))


@app.get("/graph/v1.0/users/{ref}/directReports")
async def g_reports(ref: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Graph: a user's direct reports."""
    _require("graph", authorization)
    uid = _find_user(ref)["id"]
    return _page([u for u in DB["users"].values() if u.get("_manager") == uid], request)


@app.get("/graph/v1.0/users/{ref}/memberOf")
async def g_member_of(ref: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Graph: the groups a user is a member of."""
    _require("graph", authorization)
    uid = _find_user(ref)["id"]
    groups = [{"@odata.type": "#microsoft.graph.group", **g} for g in DB["groups"].values() if uid in g["_members"]]
    return _page(groups, request)


@app.get("/graph/v1.0/groups")
async def g_groups(request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Graph: list groups."""
    _require("graph", authorization)
    return _page(list(DB["groups"].values()), request)


def _group(gid: str) -> dict[str, Any]:
    """A Graph group by id, or Graph's 404."""
    g = DB["groups"].get(gid)
    if not g:
        raise HTTPException(404, f"Resource '{gid}' does not exist.")
    return g


@app.get("/graph/v1.0/groups/{gid}/members")
async def g_members(gid: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Graph: a group's members."""
    _require("graph", authorization)
    return _page([DB["users"][m] for m in _group(gid)["_members"]], request)


@app.post("/graph/v1.0/groups/{gid}/members/$ref", status_code=204)
async def g_add_member(gid: str, request: Request, authorization: str = Header(default="")) -> Response:
    """Graph: add a user to a group (the user is named by an @odata.id reference)."""
    _require("graph", authorization)
    ref = (await request.json()).get("@odata.id", "")
    uid = ref.rstrip("/").rsplit("/", 1)[-1]
    _find_user(uid)
    g = _group(gid)
    if uid in g["_members"]:
        raise HTTPException(
            400, "One or more added object references already exist for the following modified properties: 'members'."
        )
    g["_members"].append(uid)
    return Response(status_code=204)


@app.delete("/graph/v1.0/groups/{gid}/members/{uid}/$ref", status_code=204)
async def g_remove_member(gid: str, uid: str, authorization: str = Header(default="")) -> Response:
    """Graph: remove a user from a group."""
    _require("graph", authorization)
    g = _group(gid)
    if uid not in g["_members"]:
        raise HTTPException(404, "The member is not in the group.")
    g["_members"].remove(uid)
    return Response(status_code=204)


def _paged(items: list[dict[str, Any]], request: Request, size: int) -> dict[str, Any]:
    """Graph-style paging with an absolute @odata.nextLink (skiptoken = offset)."""
    start = int(request.query_params.get("$skiptoken") or 0)
    body: dict[str, Any] = {"value": items[start : start + size]}
    if start + size < len(items):
        params = {k: v for k, v in request.query_params.items() if k != "$skiptoken"}
        params["$skiptoken"] = str(start + size)
        body["@odata.nextLink"] = str(request.url.replace_query_params(**params))
    return body


@app.get("/graph/v1.0/servicePrincipals")
async def g_service_principals(request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Graph: enterprise apps (service principals), in pages of four so connector
    paging is exercised.
    """
    _require("graph", authorization)
    items = [_public(sp, request.query_params.get("$select", "")) for sp in DB["service_principals"].values()]
    return _paged(items, request, 4)  # small pages so paging is exercised


@app.patch("/graph/v1.0/servicePrincipals/{sid}", status_code=204)
async def g_update_service_principal(sid: str, request: Request, authorization: str = Header(default="")) -> Response:
    """Graph: change an enterprise app, for example to turn sign-in off when the AI
    estate blocks it.
    """
    _require("graph", authorization)
    sp = DB["service_principals"].get(sid)
    if sp is None:
        raise HTTPException(404, f"Resource '{sid}' does not exist.")
    body = await request.json()
    if "accountEnabled" in body:
        sp["accountEnabled"] = bool(body["accountEnabled"])
    return Response(status_code=204)


@app.get("/graph/v1.0/oauth2PermissionGrants")
async def g_grants(request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Graph: delegated permission grants, which the AI estate reads to find AI apps
    people consented to.
    """
    _require("graph", authorization)
    return _paged(list(DB["grants"]), request, 100)


@app.get("/graph/v1.0/auditLogs/signIns")
async def g_sign_ins(request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Graph: sign-in logs, or 403 when the mock is set to act like a tenant without
    Entra ID P1/P2 or AuditLog.Read.All.
    """
    _require("graph", authorization)
    if DB.get("deny_sign_ins"):  # tenants without Entra ID P1/P2 or AuditLog.Read.All
        raise HTTPException(403, "Insufficient privileges to complete the operation.")
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC).replace(microsecond=0)
    names = {sp["appId"]: sp["displayName"] for sp in DB["service_principals"].values()}
    rows = []
    for app_id, upn, days_ago, count in SIGN_INS:
        for i in range(count):
            at = now - timedelta(days=days_ago, hours=i)
            rows.append(
                {
                    "id": f"si-{app_id}-{upn}-{i}",
                    "createdDateTime": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "userPrincipalName": f"{upn}@{DOMAIN}",
                    "userId": next(
                        (u["id"] for u in DB["users"].values() if u["userPrincipalName"].startswith(upn)), ""
                    ),
                    "appId": app_id,
                    "appDisplayName": names.get(app_id, app_id),
                    "status": {"errorCode": 0},
                }
            )
    m = re.search(r"createdDateTime ge (\S+)", request.query_params.get("$filter", ""))
    if m:
        rows = [r for r in rows if r["createdDateTime"] >= m.group(1)]
    rows.sort(key=lambda r: r["createdDateTime"], reverse=True)
    return _paged(rows, request, 20)


# ------------------------------------------------------------- ServiceNow
@app.post("/servicenow/oauth_token.do")
async def sn_token(
    grant_type: str = Form(""),
    client_id: str = Form(""),
    client_secret: str = Form(""),
    authorization: str = Header(default=""),
) -> JSONResponse:
    """ServiceNow's OAuth token endpoint."""
    return _token_endpoint("servicenow", grant_type, client_id, client_secret, authorization)


def _sn_cond(row: dict[str, Any], cond: str) -> bool:
    """Whether a row matches one ServiceNow encoded-query condition (field=value or
    fieldLIKEtext). caller_id matches on the user name before any @domain.
    """
    if "LIKE" in cond:
        f, v = cond.split("LIKE", 1)
        return v.lower() in str(row.get(f, "")).lower()
    if "=" in cond:
        f, v = cond.split("=", 1)
        f = f.split(".")[0] if f.startswith("caller_id") else f
        actual = row.get(f, "")
        if isinstance(actual, bool):
            return str(actual).lower() == v.lower()
        if f == "caller_id":
            return v.split("@")[0] == str(actual)
        return str(actual) == v
    return True


@app.get("/servicenow/api/now/table/{table}")
async def sn_list(table: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """ServiceNow Table API: list rows of a table with sysparm_query, sysparm_limit and
    sysparm_fields.
    """
    _require("servicenow", authorization, allow_basic=True)
    if table not in DB:
        raise HTTPException(400, f"Invalid table {table}")
    q = request.query_params
    query = q.get("sysparm_query", "")
    rows = [r for r in DB[table] if _sn_match(r, query)]
    limit = int(q.get("sysparm_limit") or 10)
    fields = q.get("sysparm_fields", "")
    out = []
    for r in rows[:limit]:
        _sn_approve(r)
        item = {k: v for k, v in r.items() if k != "work_notes" and not k.startswith("_")}
        if fields:
            item = {k: v for k, v in item.items() if k in fields.split(",")}
        out.append(item)
    return {"result": out}


def _sn_match(row: dict[str, Any], query: str) -> bool:
    """A small subset of encoded queries: a=b, aLIKEb, joined by ^ (and) and ^OR (or)."""
    if not query:
        return True
    groups: list[list[str]] = []
    for part in query.split("^"):
        if not part or part.startswith("ORDERBY"):
            continue
        if part.startswith("OR") and groups:
            groups[-1].append(part[2:])
        else:
            groups.append([part])
    return all(any(_sn_cond(row, c) for c in g) for g in groups)


@app.post("/servicenow/api/now/table/{table}", status_code=201)
async def sn_create(table: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """ServiceNow Table API: create a row. The mock only creates incidents."""
    _require("servicenow", authorization, allow_basic=True)
    if table != "incident":
        raise HTTPException(403, "The mock only creates incidents.")
    body = await request.json()
    n = 10001 + len(DB["incident"])
    row = _inc(
        n,
        body.get("short_description", ""),
        body.get("description", ""),
        str(body.get("urgency", "3")),
        str(body.get("caller_id", "")),
        "1",
    )
    row["impact"] = str(body.get("impact", "3"))
    if body.get("assignment_group"):
        row["assignment_group"] = body["assignment_group"]
    row["opened_at"] = row["sys_updated_on"] = time.strftime("%Y-%m-%d %H:%M:%S")
    DB["incident"].append(row)
    return {"result": {k: v for k, v in row.items() if k != "work_notes"}}


@app.patch("/servicenow/api/now/table/{table}/{sys_id}")
async def sn_update(
    table: str, sys_id: str, request: Request, authorization: str = Header(default="")
) -> dict[str, Any]:
    """ServiceNow Table API: update a row; work notes are appended, as in ServiceNow."""
    _require("servicenow", authorization, allow_basic=True)
    row = next((r for r in DB.get(table, []) if r["sys_id"] == sys_id), None)
    if row is None:
        raise HTTPException(404, "No Record found")
    body = await request.json()
    for k, v in body.items():
        if k in ("work_notes", "comments"):
            row.setdefault("work_notes", []).append({"type": k, "text": v})
        else:
            row[k] = v
    closed = ("3", "4", "7") if table == "sc_req_item" else ("6", "7", "8")
    row["active"] = row.get("state") not in closed
    row["sys_updated_on"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return {
        "result": {k: v for k, v in row.items() if k != "work_notes" and not k.startswith("_")}
        | {"work_notes_count": len(row.get("work_notes", []))}
    }


# Catalog items the mock knows. Ordering one creates a request (REQ) and a
# requested item (RITM) waiting for approval; the mock approves it on its own
# after SN_APPROVE_AFTER seconds, standing in for the approver (0 = never).
CATALOG = {"posterra-ai-key": "Posterra AI key"}
SN_APPROVE_AFTER = 30.0


def _sn_approve(row: dict[str, Any]) -> None:
    """Approve a catalog request item once its simulated approval time has passed
    (SN_APPROVE_AFTER seconds after ordering).
    """
    at = row.get("_approve_at")
    if at and time.time() >= at and row.get("approval") == "requested":
        row["approval"], row["stage"], row["state"] = "approved", "fulfillment", "2"


@app.post("/servicenow/api/sn_sc/servicecatalog/items/{item}/order_now")
async def sn_order(item: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """ServiceNow Service Catalog: order an item. Creates a request and a requested
    item waiting for approval, which approves itself after SN_APPROVE_AFTER seconds
    when that is set, as Posterra's key requests expect.
    """
    _require("servicenow", authorization, allow_basic=True)
    if item not in CATALOG:
        raise HTTPException(404, f"Catalog item {item} not found")
    body = await request.json()
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    n = 10001 + len(DB["sc_request"])
    req = {"sys_id": f"req{n}", "number": f"REQ00{n}", "opened_at": stamp}
    DB["sc_request"].append(req)
    user = next((u for u in DB["sys_user"] if u["sys_id"] == body.get("sysparm_requested_for")), None)
    DB["sc_req_item"].append(
        {
            "sys_id": f"ri{n}",
            "number": f"RITM00{len(DB['sc_req_item']) + 10001}",
            "short_description": CATALOG[item],
            "description": "",
            "cat_item": item,
            "request": req["sys_id"],
            "requested_for": user["user_name"] if user else "",
            "variables": body.get("variables") or {},
            "state": "1",
            "approval": "requested",
            "stage": "waiting_for_approval",
            "active": True,
            "opened_at": stamp,
            "sys_updated_on": stamp,
            "work_notes": [],
            "_approve_at": time.time() + SN_APPROVE_AFTER if SN_APPROVE_AFTER else 0,
        }
    )
    return {
        "result": {
            "sys_id": req["sys_id"],
            "number": req["number"],
            "request_number": req["number"],
            "table": "sc_request",
        }
    }


# ---------------------------------------------------------------- Workday
@app.post("/workday/ccx/oauth2/{tenant}/token")
async def wd_token(
    tenant: str,
    grant_type: str = Form(""),
    client_id: str = Form(""),
    client_secret: str = Form(""),
    refresh_token: str = Form(""),
    authorization: str = Header(default=""),
) -> JSONResponse:
    """Workday's OAuth token endpoint (client credentials or refresh token)."""
    return _token_endpoint("workday", grant_type, client_id, client_secret, authorization, refresh_token)


def _wd_tenant(tenant: str) -> None:
    """404 unless the tenant is the sample tenant, acme."""
    if tenant != "acme":
        raise HTTPException(404, f"Tenant {tenant} not found")


def _worker(p: tuple[Any, ...]) -> dict[str, Any]:
    """A sample person as a Workday worker, with their manager."""
    uid, name, upn, title, dept, mgr, wid = p
    mgr_p = next((x for x in PEOPLE if x[0] == mgr), None)
    return {
        "id": wid,
        "descriptor": name,
        "workerId": wid,
        "businessTitle": title,
        "primaryWorkEmail": f"{upn}@{DOMAIN}",
        "supervisoryOrganization": {"descriptor": dept},
        "location": {"descriptor": "Seattle HQ"},
        "manager": {"id": mgr_p[6], "descriptor": mgr_p[1]} if mgr_p else None,
        "hireDate": "2021-03-15",
        **({"terminationDate": LEFT[uid], "active": False} if uid in LEFT else {"active": True}),
    }


@app.get("/workday/ccx/api/v1/{tenant}/workers")
async def wd_workers(tenant: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Workday: list workers, optionally filtered by a search text."""
    _require("workday", authorization, allow_basic=True)
    _wd_tenant(tenant)
    q = (request.query_params.get("search") or "").lower()
    found = [_worker(p) for p in PEOPLE if not q or q in p[1].lower() or q == p[6] or q == f"{p[2]}@{DOMAIN}"]
    limit = int(request.query_params.get("limit") or 20)
    return {"total": len(found), "data": found[:limit]}


@app.get("/workday/ccx/api/v1/{tenant}/workers/{wid}")
async def wd_worker(tenant: str, wid: str, authorization: str = Header(default="")) -> dict[str, Any]:
    """Workday: one worker by id."""
    _require("workday", authorization, allow_basic=True)
    _wd_tenant(tenant)
    p = next((x for x in PEOPLE if x[6] == wid), None)
    if p is None:
        raise HTTPException(404, "Worker not found")
    return _worker(p)


@app.get("/workday/ccx/api/absenceManagement/v1/{tenant}/balances")
async def wd_balances(tenant: str, worker: str, authorization: str = Header(default="")) -> dict[str, Any]:
    """Workday absence management: a worker's time-off balances."""
    _require("workday", authorization, allow_basic=True)
    _wd_tenant(tenant)
    if not any(x[6] == worker for x in PEOPLE):
        raise HTTPException(404, "Worker not found")
    seed = int(worker) % 7
    return {
        "total": 2,
        "data": [
            {
                "absencePlan": {"descriptor": "Vacation"},
                "quantity": str(12 + seed),
                "unit": {"descriptor": "Days"},
                "effectiveDate": "2026-11-30",
            },
            {
                "absencePlan": {"descriptor": "Sick leave"},
                "quantity": str(5 + seed % 3),
                "unit": {"descriptor": "Days"},
                "effectiveDate": "2026-11-30",
            },
        ],
    }


@app.get("/workday/ccx/service/customreport2/{tenant}/{owner}/{report}")
async def wd_report(
    tenant: str, owner: str, report: str, request: Request, authorization: str = Header(default="")
) -> dict[str, Any]:
    """Workday: a custom report (RaaS). The mock has one, Headcount_by_Org."""
    _require("workday", authorization, allow_basic=True)
    _wd_tenant(tenant)
    if report != "Headcount_by_Org":
        raise HTTPException(404, "Report not found or not web-service enabled")
    org = request.query_params.get("Organization")
    counts: dict[str, int] = {}
    for p in PEOPLE:
        counts[p[4]] = counts.get(p[4], 0) + 1
    rows = [{"Organization": k, "Headcount": v} for k, v in sorted(counts.items()) if not org or k == org]
    return {"Report_Entry": rows}


# ------------------------------------------------------------- Salesforce
@app.post("/salesforce/services/oauth2/token")
async def sf_token(
    request: Request,
    grant_type: str = Form(""),
    client_id: str = Form(""),
    client_secret: str = Form(""),
    authorization: str = Header(default=""),
) -> JSONResponse:
    """Salesforce's OAuth token endpoint; the token response names the mock as the
    instance URL.
    """
    instance = str(request.base_url).rstrip("/") + "/salesforce"
    return _token_endpoint(
        "salesforce",
        grant_type,
        client_id,
        client_secret,
        authorization,
        extra={"instance_url": instance, "id": f"{instance}/id/00D/005"},
    )


SOQL = re.compile(
    r"^\s*SELECT\s+(?P<fields>.+?)\s+FROM\s+(?P<obj>\w+)(?:\s+WHERE\s+(?P<where>.+?))?"
    r"(?:\s+ORDER\s+BY\s+.+?)?(?:\s+LIMIT\s+(?P<limit>\d+))?\s*$",
    re.IGNORECASE,
)
COND = re.compile(r"(\w+)\s*(=|LIKE)\s*'([^']*)'", re.IGNORECASE)


def _sf_obj(name: str) -> list[dict[str, Any]]:
    """The sample records of one Salesforce object type, matched case-insensitively."""
    for k, v in DB["sf"].items():
        if k.lower() == name.lower():
            return v
    raise HTTPException(400, f"sObject type '{name}' is not supported.")


def _sf_attr(obj: str, row: dict[str, Any], request: Request) -> dict[str, Any]:
    """A Salesforce record with its attributes block (type and URL), as the REST API
    returns it.
    """
    v = request.path_params.get("v", "v62.0")
    return {"attributes": {"type": obj, "url": f"/services/data/{v}/sobjects/{obj}/{row['Id']}"}, **row}


@app.get("/salesforce/services/data/{v}/query")
async def sf_query(v: str, q: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Salesforce: a simple SOQL query: SELECT fields FROM object, with an
    optional WHERE and LIMIT; ORDER BY is accepted and ignored.
    """
    _require("salesforce", authorization)
    m = SOQL.match(q)
    if not m:
        raise HTTPException(400, "MALFORMED_QUERY: the mock understands SELECT ... FROM ... [WHERE a = 'x'] [LIMIT n]")
    rows = _sf_obj(m["obj"])
    obj = next(k for k in DB["sf"] if k.lower() == m["obj"].lower())
    for field, op, val in COND.findall(m["where"] or ""):
        if op.upper() == "LIKE":
            pat = val.lower().replace("%", "")
            rows = [r for r in rows if pat in str(r.get(field, "")).lower()]
        else:
            rows = [r for r in rows if str(r.get(field, "")) == val]
    if m["limit"]:
        rows = rows[: int(m["limit"])]
    fields = [f.strip() for f in m["fields"].split(",")]
    records = [_sf_attr(obj, {k: r.get(k) for k in fields if k in r} | {"Id": r["Id"]}, request) for r in rows]
    return {"totalSize": len(records), "done": True, "records": records}


@app.get("/salesforce/services/data/{v}/parameterizedSearch")
async def sf_search(v: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Salesforce: parameterized search across the given objects' text fields."""
    _require("salesforce", authorization)
    text = (request.query_params.get("q") or "").lower()
    objs = request.query_params.getlist("sobject") or list(DB["sf"])
    found = []
    for o in objs:
        for r in _sf_obj(o):
            if any(text in str(val).lower() for val in r.values()):
                found.append(_sf_attr(o, r, request))
    return {"searchRecords": found[: int(request.query_params.get("overallLimit") or 20)]}


@app.get("/salesforce/services/data/{v}/limits")
async def sf_limits(v: str, authorization: str = Header(default="")) -> dict[str, Any]:
    """Salesforce: API limits, which the connector's test uses as a cheap call."""
    _require("salesforce", authorization)
    return {"DailyApiRequests": {"Max": 100000, "Remaining": 99950}}


@app.get("/salesforce/services/data/{v}/sobjects/{obj}/{rid}")
async def sf_get(
    v: str, obj: str, rid: str, request: Request, authorization: str = Header(default="")
) -> dict[str, Any]:
    """Salesforce: one record by id."""
    _require("salesforce", authorization)
    row = next((r for r in _sf_obj(obj) if r["Id"] == rid), None)
    if row is None:
        raise HTTPException(404, "The requested resource does not exist")
    return _sf_attr(obj, row, request)


@app.post("/salesforce/services/data/{v}/sobjects/{obj}", status_code=201)
async def sf_create(v: str, obj: str, request: Request, authorization: str = Header(default="")) -> dict[str, Any]:
    """Salesforce: create a record with an id in the object's usual prefix."""
    _require("salesforce", authorization)
    rows = _sf_obj(obj)
    prefix = {"account": "001", "contact": "003", "opportunity": "006", "case": "500", "lead": "00Q"}.get(
        obj.lower(), "a00"
    )
    rid = f"{prefix}A00000{secrets.token_hex(3).upper()}AA"[:18]
    rows.append({"Id": rid, **(await request.json())})
    return {"id": rid, "success": True, "errors": []}


@app.patch("/salesforce/services/data/{v}/sobjects/{obj}/{rid}", status_code=204)
async def sf_update(v: str, obj: str, rid: str, request: Request, authorization: str = Header(default="")) -> Response:
    """Salesforce: update a record's fields."""
    _require("salesforce", authorization)
    row = next((r for r in _sf_obj(obj) if r["Id"] == rid), None)
    if row is None:
        raise HTTPException(404, "The requested resource does not exist")
    row.update(await request.json())
    return Response(status_code=204)


# ---------------------------------------------------------- MCP server
MCP_TOOLS = [
    {
        "name": "get_service_status",
        "title": "Get service status",
        "description": "Current status of company IT services (email, vpn, crm).",
        "inputSchema": {"type": "object", "properties": {"service": {"type": "string"}}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "post_status_update",
        "title": "Post a status update",
        "description": "Set a service's status on the status page.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "service": {"type": "string"},
                "status": {"type": "string", "enum": ["operational", "degraded", "outage"]},
            },
            "required": ["service", "status"],
        },
        "annotations": {"readOnlyHint": False},
    },
]


@app.post("/mcp")
async def mcp(request: Request, authorization: str = Header(default="")) -> Response:
    """A small MCP server (Streamable HTTP, JSON-RPC) with two status tools. It answers
    initialize as an SSE stream and needs the session id afterwards, as many real
    servers do.
    """
    if authorization != f"Bearer {MCP_TOKEN}":
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    msg = await request.json()
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return Response(status_code=202)
    if method == "initialize":
        result: dict[str, Any] = {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "acme-status", "version": "1"},
        }
        # Answer as an SSE stream, like many real servers do.
        body = f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': result})}\n\n"
        return Response(body, media_type="text/event-stream", headers={"Mcp-Session-Id": "mock-session"})
    if request.headers.get("mcp-session-id") != "mock-session":
        return JSONResponse({"error": "missing session"}, status_code=400)
    if method == "tools/list":
        result = {"tools": copy.deepcopy(MCP_TOOLS)}
    elif method == "tools/call":
        args = params.get("arguments") or {}
        if params.get("name") == "get_service_status":
            s = args.get("service")
            data = {s: DB["status"].get(s, "unknown")} if s else DB["status"]
        elif params.get("name") == "post_status_update":
            DB["status"][args["service"]] = args["status"]
            data = {"ok": True, **args}
        else:
            return JSONResponse({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}})
        result = {"content": [{"type": "text", "text": json.dumps(data)}]}
    else:
        return JSONResponse({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "not found"}})
    return JSONResponse({"jsonrpc": "2.0", "id": mid, "result": result})
