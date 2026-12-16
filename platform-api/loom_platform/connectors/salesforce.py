"""Salesforce through its REST API: SOQL, search and record changes.

Create an External Client App (or Connected App) with the client credentials
flow enabled and a "Run As" integration user. That user's profile and
permission sets decide what the agent can see and change, on top of Posterra's
own rules here.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from .base import Action, ActionContext, Connector, ConnectorError, Setting, param, schema

SOBJECT = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
RECORD_ID = re.compile(r"^[A-Za-z0-9]{15,18}$")
FROM = re.compile(r"\bFROM\s+([A-Za-z0-9_]+)", re.IGNORECASE)


async def _session(ctx: ActionContext) -> tuple[str, dict[str, str]]:
    """The org's REST base address and a bearer token from the client credentials flow,
    cached by the hub.
    """
    ctx.require("login_url", "client_id", "client_secret")
    login = ctx.get("login_url").rstrip("/")
    token = await ctx.oauth_token(
        f"{login}/services/oauth2/token",
        {
            "grant_type": "client_credentials",
            "client_id": ctx.get("client_id"),
            "client_secret": ctx.secret("client_secret"),
        },
        cache_key="salesforce",
    )
    instance = str(token.get("instance_url") or login).rstrip("/")
    version = ctx.get("api_version", "v62.0")
    return f"{instance}/services/data/{version}", {"Authorization": f"Bearer {token['access_token']}"}


async def _call(ctx: ActionContext, method: str, path: str, **kw: Any) -> Any:
    """Call the org's REST API, signing in again once if the token was refused."""
    base, headers = await _session(ctx)

    async def again() -> dict[str, str]:
        """Fresh headers after a refused token."""
        return (await _session(ctx))[1]

    return await ctx.request(method, base + path, headers=headers, retry_auth=again, **kw)


def _objects(ctx: ActionContext) -> list[str]:
    """The objects the admin allowed on this connection; empty allows all."""
    return [o.strip() for o in ctx.get("allowed_objects").replace("\n", ",").split(",") if o.strip()]


def _check_object(ctx: ActionContext, name: str) -> str:
    """An object name if it is valid and allowed on this connection, else
    ConnectorError.
    """
    name = (name or "").strip()
    if not SOBJECT.match(name):
        raise ConnectorError("Give an object name, for example Account, Contact, Opportunity or Case.")
    allowed = _objects(ctx)
    if allowed and name.lower() not in {o.lower() for o in allowed}:
        raise ConnectorError(f"{name} isn't allowed on this connection. Allowed: {', '.join(allowed)}.", 403)
    return name


def _clean(body: Any) -> Any:
    """A response without Salesforce's attributes blocks."""
    if isinstance(body, dict):
        return {k: _clean(v) for k, v in body.items() if k != "attributes"}
    if isinstance(body, list):
        return [_clean(v) for v in body]
    return body


async def soql_query(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: run a SOQL SELECT query on allowed objects."""
    soql = (a.get("soql") or "").strip()
    if not soql.lower().startswith("select "):
        raise ConnectorError("Write a SOQL SELECT query, for example SELECT Id, Name FROM Account LIMIT 10.")
    for obj in FROM.findall(soql):
        _check_object(ctx, obj)
    if " limit " not in soql.lower():
        soql += " LIMIT 50"
    return _clean(await _call(ctx, "GET", "/query", params={"q": soql}))


async def search_records(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: search allowed objects for text (Account, Contact, Opportunity and Case
    when none are set).
    """
    text = (a.get("text") or "").strip()
    if len(text) < 2:
        raise ConnectorError("Give at least two characters to search for.")
    objects = a.get("objects") or _objects(ctx) or ["Account", "Contact", "Opportunity", "Case"]
    params: list[tuple[str, str]] = [("q", text)]
    for o in objects:
        params.append(("sobject", _check_object(ctx, o)))
    params.append(("overallLimit", str(max(1, min(int(a.get("limit") or 20), 100)))))
    return _clean(await _call(ctx, "GET", "/parameterizedSearch", params=params))


async def get_record(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: one record by object and Id, optionally only some fields."""
    obj = _check_object(ctx, a.get("object", ""))
    rid = (a.get("id") or "").strip()
    if not RECORD_ID.match(rid):
        raise ConnectorError("Give the record's 15 or 18 character Id.")
    params = {}
    if a.get("fields"):
        params["fields"] = re.sub(r"[^A-Za-z0-9_,.]", "", str(a["fields"]))
    return _clean(await _call(ctx, "GET", f"/sobjects/{obj}/{rid}", params=params))


def _fields(a: dict[str, Any]) -> dict[str, Any]:
    """The fields to set from the arguments, or ConnectorError."""
    fields = a.get("fields")
    if not isinstance(fields, dict) or not fields:
        raise ConnectorError('Give the fields to set, for example {"Subject": "..."}.')
    return fields


async def create_record(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action (write): create a record."""
    obj = _check_object(ctx, a.get("object", ""))
    return await _call(ctx, "POST", f"/sobjects/{obj}", json=_fields(a))


async def update_record(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action (write): change a record's fields."""
    obj = _check_object(ctx, a.get("object", ""))
    rid = (a.get("id") or "").strip()
    if not RECORD_ID.match(rid):
        raise ConnectorError("Give the record's 15 or 18 character Id.")
    await _call(ctx, "PATCH", f"/sobjects/{obj}/{quote(rid)}", json=_fields(a))
    return {"ok": True, "id": rid}


async def test(ctx: ActionContext) -> str:
    """Connection test: sign in and read the org's API limits."""
    await _call(ctx, "GET", "/limits")
    return "Signed in to Salesforce and read the org's API limits."


OBJ = param("string", "Object API name, for example Account, Contact, Opportunity or Case.")

CONNECTOR = Connector(
    type="salesforce",
    name="Salesforce",
    vendor="Salesforce",
    description="CRM data from Salesforce: SOQL queries, search across objects, and creating or updating records.",
    icon="cloud",
    docs="docs/connectors/salesforce.md",
    settings=[
        Setting(
            "login_url",
            "My Domain URL",
            kind="url",
            placeholder="https://yourcompany.my.salesforce.com",
            help="Client credentials needs your My Domain URL, not login.salesforce.com.",
        ),
        Setting("client_id", "Consumer key"),
        Setting("client_secret", "Consumer secret", secret=True),
        Setting("api_version", "API version", required=False, default="v62.0"),
        Setting(
            "allowed_objects",
            "Objects agents may use",
            kind="list",
            required=False,
            default="Account,Contact,Opportunity,Case,Lead",
            help="Comma-separated. Leave empty to allow every object the integration user can see.",
        ),
    ],
    actions=[
        Action(
            "soql_query",
            "Run a SOQL query",
            "Read records with a SOQL SELECT query.",
            schema(["soql"], soql=param("string", "SOQL, for example SELECT Id, Name FROM Account LIMIT 10.")),
            run=soql_query,
        ),
        Action(
            "search_records",
            "Search records",
            "Search text across objects (accounts, contacts, opportunities, cases).",
            schema(
                ["text"],
                text=param("string", "What to look for."),
                objects=param("array", "Objects to search.", items={"type": "string"}),
                limit=param("integer", "Max results (default 20)."),
            ),
            run=search_records,
        ),
        Action(
            "get_record",
            "Get a record",
            "One record by Id.",
            schema(
                ["object", "id"],
                object=OBJ,
                id=param("string", "Record Id."),
                fields=param("string", "Comma-separated fields to return."),
            ),
            run=get_record,
        ),
        Action(
            "create_record",
            "Create a record",
            "Create a record, for example a Case or a Lead.",
            schema(["object", "fields"], object=OBJ, fields=param("object", "Field values.")),
            write=True,
            run=create_record,
        ),
        Action(
            "update_record",
            "Update a record",
            "Change fields on a record.",
            schema(
                ["object", "id", "fields"],
                object=OBJ,
                id=param("string", "Record Id."),
                fields=param("object", "Field values to change."),
            ),
            write=True,
            run=update_record,
        ),
    ],
    test=test,
)
