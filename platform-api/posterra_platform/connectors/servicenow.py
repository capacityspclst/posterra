"""ServiceNow through the Table and Service Catalog APIs: incidents, catalog
requests, knowledge and governed table reads.

Use a dedicated integration user with only the roles the enabled actions need
(for example itil for incidents, knowledge for articles). OAuth client
credentials needs an OAuth application in System OAuth > Application Registry
(Washington DC release or later); basic auth works on every release.
"""

from __future__ import annotations

import re
from typing import Any

from .auth import auth_settings, sign, signer
from .base import Action, ActionContext, Connector, ConnectorError, Setting, param, schema

INCIDENT_FIELDS = (
    "number,sys_id,short_description,description,state,urgency,impact,priority,assigned_to,assignment_group,"
    "caller_id,opened_at,sys_updated_on"
)
RITM_FIELDS = (
    "number,sys_id,short_description,description,state,approval,stage,request,requested_for,cat_item,"
    "opened_at,sys_updated_on"
)
# sc_req_item states
RITM_STATES = {
    "open": "1",
    "work in progress": "2",
    "closed complete": "3",
    "closed incomplete": "4",
    "closed skipped": "7",
}
STATES = {"new": "1", "in progress": "2", "on hold": "3", "resolved": "6", "closed": "7", "canceled": "8"}
SAFE = re.compile(r"[\^\n\r]")
TABLE = re.compile(r"^[a-z0-9_]{1,80}$")


def _base(ctx: ActionContext) -> str:
    """The instance address without a trailing slash; the connection must have one."""
    ctx.require("instance_url")
    return ctx.get("instance_url").rstrip("/")


async def _call(ctx: ActionContext, method: str, path: str, **kw: Any) -> Any:
    """Call the instance's REST API, signed in with the connection's method (basic or
    OAuth) and signing in again once if refused.
    """
    token_url = f"{_base(ctx)}/oauth_token.do"
    headers = await sign(ctx, token_url)
    return await ctx.request(method, _base(ctx) + path, headers=headers, retry_auth=signer(ctx, token_url), **kw)


def _q(text: str) -> str:
    """Values go into an encoded query; strip the operators' separators."""
    return SAFE.sub(" ", (text or "").strip())


def _limit(a: dict[str, Any], default: int = 10) -> str:
    """A row limit from the action's arguments, between 1 and 100."""
    return str(max(1, min(int(a.get("limit") or default), 100)))


async def _incident_by_number(ctx: ActionContext, number: str) -> dict[str, Any]:
    """An incident by number, or ConnectorError (404 when there is none)."""
    number = _q(number).upper()
    if not number:
        raise ConnectorError("Give the incident number, for example INC0010001.")
    body = await _call(
        ctx,
        "GET",
        "/api/now/table/incident",
        params={
            "sysparm_query": f"number={number}",
            "sysparm_limit": "1",
            "sysparm_fields": INCIDENT_FIELDS,
            "sysparm_display_value": "true",
        },
    )
    rows = body.get("result") or []
    if not rows:
        raise ConnectorError(f"No incident {number} was found.", 404)
    return rows[0]


async def search_incidents(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: find incidents by text in the short description or description, open
    ones by default, optionally for one caller.
    """
    parts = []
    if a.get("query"):
        q = _q(a["query"])
        parts.append(f"short_descriptionLIKE{q}^ORdescriptionLIKE{q}")
    if a.get("active_only", True):
        parts.append("active=true")
    if a.get("caller"):
        parts.append(f"caller_id.email={_q(a['caller'])}^ORcaller_id.user_name={_q(a['caller'])}")
    parts.append("ORDERBYDESCsys_updated_on")
    return await _call(
        ctx,
        "GET",
        "/api/now/table/incident",
        params={
            "sysparm_query": "^".join(parts),
            "sysparm_limit": _limit(a),
            "sysparm_fields": INCIDENT_FIELDS,
            "sysparm_display_value": "true",
        },
    )


async def get_incident(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: one incident by number."""
    return {"result": await _incident_by_number(ctx, a.get("number", ""))}


async def create_incident(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action (write): open an incident with a short description, description, urgency,
    impact and caller. Returns it with a link.
    """
    if not (a.get("short_description") or "").strip():
        raise ConnectorError("Give the incident a short description.")
    body: dict[str, Any] = {
        "short_description": a["short_description"].strip()[:160],
        "description": (a.get("description") or "").strip(),
        "urgency": str(a.get("urgency") or "3"),
        "impact": str(a.get("impact") or "3"),
    }
    if a.get("caller"):
        body["caller_id"] = a["caller"]
    if ctx.get("assignment_group"):
        body["assignment_group"] = ctx.get("assignment_group")
    out = await _call(ctx, "POST", "/api/now/table/incident", json=body, params={"sysparm_fields": INCIDENT_FIELDS})
    row = out.get("result") or {}
    return {"result": row, "link": f"{_base(ctx)}/nav_to.do?uri=incident.do?sys_id={row.get('sys_id', '')}"}


async def update_incident(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action (write): add work notes or comments to an incident, or change its state."""
    row = await _incident_by_number(ctx, a.get("number", ""))
    body: dict[str, Any] = {}
    if a.get("work_notes"):
        body["work_notes"] = a["work_notes"]
    if a.get("comments"):
        body["comments"] = a["comments"]
    if a.get("state"):
        state = STATES.get(str(a["state"]).strip().lower(), str(a["state"]))
        body["state"] = state
        if state == "6":
            body.setdefault("close_code", "Solution provided")
            body.setdefault("close_notes", a.get("work_notes") or a.get("comments") or "Resolved by a Posterra agent.")
    if not body:
        raise ConnectorError("Say what to change: work notes, comments or state.")
    out = await _call(
        ctx, "PATCH", f"/api/now/table/incident/{row['sys_id']}", json=body, params={"sysparm_fields": INCIDENT_FIELDS}
    )
    return out


async def _user_id(ctx: ActionContext, who: str) -> str:
    """sys_id of a ServiceNow user from a user name or email ("" if none)."""
    who = _q(who)
    if not who:
        return ""
    body = await _call(
        ctx,
        "GET",
        "/api/now/table/sys_user",
        params={"sysparm_query": f"user_name={who}^ORemail={who}", "sysparm_limit": "1", "sysparm_fields": "sys_id"},
    )
    rows = body.get("result") or []
    return rows[0].get("sys_id", "") if rows else ""


async def _item_by_number(ctx: ActionContext, number: str) -> dict[str, Any]:
    """A requested item (RITM) by number, or ConnectorError (404 when there is none)."""
    number = _q(number).upper()
    if not number:
        raise ConnectorError("Give the requested item number, for example RITM0010001.")
    body = await _call(
        ctx,
        "GET",
        "/api/now/table/sc_req_item",
        params={"sysparm_query": f"number={number}", "sysparm_limit": "1", "sysparm_fields": RITM_FIELDS},
    )
    rows = body.get("result") or []
    if not rows:
        raise ConnectorError(f"No requested item {number} was found.", 404)
    return rows[0]


def _ritm_link(ctx: ActionContext, sys_id: str) -> str:
    """A link that opens a requested item in ServiceNow."""
    return f"{_base(ctx)}/nav_to.do?uri=sc_req_item.do?sys_id={sys_id}"


async def order_item(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Order a Service Catalog item for someone, so the catalog item's own
    approvals and fulfilment run. Returns the requested item (RITM)."""
    item = re.sub(r"[^A-Za-z0-9_.-]", "", str(a.get("item") or ""))
    if not item:
        raise ConnectorError("Give the catalog item's sys_id.")
    body: dict[str, Any] = {"sysparm_quantity": "1", "variables": a.get("variables") or {}}
    if a.get("requested_for"):
        user = await _user_id(ctx, a["requested_for"])
        if not user:
            raise ConnectorError(f"There is no ServiceNow user {a['requested_for']}.", 404)
        body["sysparm_requested_for"] = user
    out = await _call(ctx, "POST", f"/api/sn_sc/servicecatalog/items/{item}/order_now", json=body)
    req = out.get("result") or {}
    found = await _call(
        ctx,
        "GET",
        "/api/now/table/sc_req_item",
        params={
            "sysparm_query": f"request={req.get('sys_id', '')}",
            "sysparm_limit": "1",
            "sysparm_fields": RITM_FIELDS,
        },
    )
    rows = found.get("result") or []
    if not rows:
        raise ConnectorError(f"ServiceNow created {req.get('number', 'the request')} but returned no requested item.")
    ritm = rows[0]
    if a.get("description"):
        # The catalog item sets the summary; the details help the approvers.
        # Best effort: some instances don't let the integration user write it.
        try:
            await _call(
                ctx,
                "PATCH",
                f"/api/now/table/sc_req_item/{ritm['sys_id']}",
                json={"description": a["description"]},
                params={"sysparm_fields": "sys_id"},
            )
        except ConnectorError:
            pass
    return {"result": ritm, "request": req.get("number", ""), "link": _ritm_link(ctx, ritm.get("sys_id", ""))}


async def get_requested_item(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: one requested item by number, with a link."""
    row = await _item_by_number(ctx, a.get("number", ""))
    return {"result": row, "link": _ritm_link(ctx, row.get("sys_id", ""))}


async def update_requested_item(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action (write): add work notes or comments to a requested item, or change its
    state.
    """
    row = await _item_by_number(ctx, a.get("number", ""))
    body: dict[str, Any] = {}
    if a.get("work_notes"):
        body["work_notes"] = a["work_notes"]
    if a.get("comments"):
        body["comments"] = a["comments"]
    if a.get("state"):
        body["state"] = RITM_STATES.get(str(a["state"]).strip().lower(), str(a["state"]))
    if not body:
        raise ConnectorError("Say what to change: work notes, comments or state.")
    return await _call(
        ctx, "PATCH", f"/api/now/table/sc_req_item/{row['sys_id']}", json=body, params={"sysparm_fields": RITM_FIELDS}
    )


async def search_knowledge(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: find published knowledge articles by text."""
    q = _q(a.get("query", ""))
    if not q:
        raise ConnectorError("Say what to look for in the knowledge base.")
    return await _call(
        ctx,
        "GET",
        "/api/now/table/kb_knowledge",
        params={
            "sysparm_query": f"workflow_state=published^short_descriptionLIKE{q}^ORtextLIKE{q}",
            "sysparm_limit": _limit(a, 5),
            "sysparm_fields": "number,short_description,text,kb_category,sys_updated_on",
        },
    )


async def query_table(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Action: read rows from a table the admin allowed (allowed_tables), with an
    encoded query.
    """
    table = (a.get("table") or "").strip().lower()
    allowed = [t.strip().lower() for t in ctx.get("allowed_tables").replace("\n", ",").split(",") if t.strip()]
    if not TABLE.match(table):
        raise ConnectorError("Give a table name, for example sc_req_item.")
    if table not in allowed:
        raise ConnectorError(
            f"The {table} table isn't allowed on this connection. Allowed: {', '.join(allowed) or 'none'}.",
            403,
        )
    params = {"sysparm_limit": _limit(a), "sysparm_display_value": "true"}
    if a.get("query"):
        params["sysparm_query"] = str(a["query"]).replace("\n", " ")
    if a.get("fields"):
        params["sysparm_fields"] = re.sub(r"[^a-zA-Z0-9_,.]", "", str(a["fields"]))
    return await _call(ctx, "GET", f"/api/now/table/{table}", params=params)


async def test(ctx: ActionContext) -> str:
    """Connection test: sign in and read one user."""
    await _call(ctx, "GET", "/api/now/table/sys_user", params={"sysparm_limit": "1", "sysparm_fields": "sys_id"})
    return f"Signed in to {_base(ctx)} and read the user table."


CONNECTOR = Connector(
    type="servicenow",
    name="ServiceNow",
    vendor="ServiceNow",
    description="IT service management: search, open and update incidents, order catalog items and follow their "
    "approval, search the knowledge base and read other tables an admin allows.",
    icon="ticket",
    docs="docs/connectors/servicenow.md",
    settings=[
        Setting("instance_url", "Instance URL", kind="url", placeholder="https://yourcompany.service-now.com"),
        *auth_settings(
            ("oauth2_client_credentials", "basic"),
            token_url_help="Leave empty to use <instance>/oauth_token.do.",
        ),
        Setting(
            "assignment_group",
            "Assignment group for new incidents",
            required=False,
            help="sys_id or name of the group new incidents go to. Leave empty for ServiceNow's own rules.",
        ),
        Setting(
            "allowed_tables",
            "Tables the generic query may read",
            kind="list",
            required=False,
            default="sc_req_item,change_request,problem,cmdb_ci",
            help="Comma-separated. The generic query refuses every other table.",
        ),
    ],
    actions=[
        Action(
            "search_incidents",
            "Search incidents",
            "Find incidents by text, optionally only open ones or only those a person raised.",
            schema(
                query=param("string", "Words to look for in the incident."),
                caller=param("string", "Email or user name of the person who raised it."),
                active_only=param("boolean", "Only open incidents (default true)."),
                limit=param("integer", "Max results (default 10)."),
            ),
            run=search_incidents,
        ),
        Action(
            "get_incident",
            "Get an incident",
            "Details of one incident by number.",
            schema(["number"], number=param("string", "Incident number, for example INC0010001.")),
            run=get_incident,
        ),
        Action(
            "create_incident",
            "Open an incident",
            "Open a new incident.",
            schema(
                ["short_description"],
                short_description=param("string", "One line summary."),
                description=param("string", "Full description."),
                urgency=param("string", "1 (high), 2 (medium) or 3 (low).", enum=["1", "2", "3"]),
                impact=param("string", "1 (high), 2 (medium) or 3 (low).", enum=["1", "2", "3"]),
                caller=param("string", "sys_id, user name or email of the affected person."),
            ),
            write=True,
            run=create_incident,
        ),
        Action(
            "update_incident",
            "Update an incident",
            "Add work notes or comments to an incident, or change its state (for example resolve it).",
            schema(
                ["number"],
                number=param("string", "Incident number."),
                work_notes=param("string", "Internal note."),
                comments=param("string", "Comment the caller can see."),
                state=param("string", "New state.", enum=list(STATES)),
            ),
            write=True,
            run=update_incident,
        ),
        Action(
            "order_item",
            "Order a catalog item",
            "Order a Service Catalog item for someone. The item's own approvals and fulfilment then run in ServiceNow.",
            schema(
                ["item"],
                item=param("string", "sys_id of the catalog item."),
                requested_for=param("string", "User name or email of the person it is for."),
                description=param("string", "Details for the approvers."),
                variables=param("object", "Values for the catalog item's variables, by variable name."),
            ),
            write=True,
            run=order_item,
        ),
        Action(
            "get_requested_item",
            "Get a requested item",
            "State and approval of one requested item (RITM) by number.",
            schema(["number"], number=param("string", "Requested item number, for example RITM0010001.")),
            run=get_requested_item,
        ),
        Action(
            "update_requested_item",
            "Update a requested item",
            "Add work notes or comments to a requested item, or close it.",
            schema(
                ["number"],
                number=param("string", "Requested item number."),
                work_notes=param("string", "Internal note."),
                comments=param("string", "Comment the requester can see."),
                state=param("string", "New state.", enum=list(RITM_STATES)),
            ),
            write=True,
            run=update_requested_item,
        ),
        Action(
            "search_knowledge",
            "Search knowledge articles",
            "Find published knowledge articles.",
            schema(
                ["query"],
                query=param("string", "What to look for."),
                limit=param("integer", "Max results (default 5)."),
            ),
            run=search_knowledge,
        ),
        Action(
            "query_table",
            "Query a table",
            "Read records from a table the admin allowed, using a ServiceNow encoded query.",
            schema(
                ["table"],
                table=param("string", "Table name, for example sc_req_item."),
                query=param("string", "Encoded query, for example active=true^priority=1."),
                fields=param("string", "Comma-separated fields to return."),
                limit=param("integer", "Max results (default 10)."),
            ),
            run=query_table,
        ),
    ],
    test=test,
)
