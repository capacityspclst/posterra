"""Workday through its REST API and Reports-as-a-Service (RaaS).

Register an "API Client for Integrations" in Workday (task: Register API Client
for Integrations) bound to an Integration System User whose security groups
cover only the data the enabled actions need. Workday issues a non-expiring
refresh token for that client; Posterra exchanges it for short-lived access tokens.
Custom reports must be enabled as web services and listed by the admin.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from .auth import auth_settings, sign, signer
from .base import Action, ActionContext, Connector, ConnectorError, Setting, param, schema

WID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
PARAM_NAME = re.compile(r"^[A-Za-z0-9_]{1,64}$")


def _host(ctx: ActionContext) -> str:
    """The Workday host without a trailing slash. Host and tenant must be set."""
    ctx.require("host", "tenant")
    return ctx.get("host").rstrip("/")


def _tenant(ctx: ActionContext) -> str:
    """The tenant name, made safe for a URL path."""
    return quote(ctx.get("tenant"), safe="")


async def _call(ctx: ActionContext, path: str, params: dict[str, Any] | None = None) -> Any:
    """GET a Workday API path, signed with an OAuth token from the tenant's token
    endpoint.
    """
    token_url = f"{_host(ctx)}/ccx/oauth2/{_tenant(ctx)}/token"
    headers = await sign(ctx, token_url)
    return await ctx.request(
        "GET", _host(ctx) + path, headers=headers, params=params, retry_auth=signer(ctx, token_url)
    )


def _worker_id(a: dict[str, Any]) -> str:
    """The worker ID from the action's arguments, checked so it can go in a URL."""
    wid = (a.get("worker_id") or "").strip()
    if not WID.match(wid):
        raise ConnectorError("Give the worker's Workday ID (find it with Find workers).")
    return wid


async def find_workers(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Search workers by name or other text: 10 results by default, at most 50."""
    q = (a.get("query") or "").strip()
    if not q:
        raise ConnectorError("Say who to look for.")
    limit = str(max(1, min(int(a.get("limit") or 10), 50)))
    return await _call(ctx, f"/ccx/api/v1/{_tenant(ctx)}/workers", {"search": q, "limit": limit})


async def get_worker(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """One worker's record."""
    return await _call(ctx, f"/ccx/api/v1/{_tenant(ctx)}/workers/{_worker_id(a)}")


async def time_off_balances(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """A worker's time-off balances."""
    return await _call(ctx, f"/ccx/api/absenceManagement/v1/{_tenant(ctx)}/balances", {"worker": _worker_id(a)})


def _reports(ctx: ActionContext) -> list[str]:
    """The custom reports this connection may run, as owner/name."""
    return [r.strip() for r in ctx.get("allowed_reports").replace("\n", ",").split(",") if r.strip()]


async def run_report(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Run one of the allowed custom reports as JSON, with any prompts given. Report
    prompt names are checked before they go in the URL.
    """
    report = (a.get("report") or "").strip()
    allowed = _reports(ctx)
    if report not in allowed:
        raise ConnectorError(
            f"The report {report or '(none)'} isn't allowed here. Allowed: {', '.join(allowed) or 'none'}.",
            403,
        )
    owner, _, name = report.partition("/")
    params: dict[str, Any] = {"format": "json"}
    for k, v in (a.get("parameters") or {}).items():
        if not PARAM_NAME.match(str(k)):
            raise ConnectorError(f"{k} is not a valid report prompt name.")
        params[str(k)] = str(v)
    path = f"/ccx/service/customreport2/{_tenant(ctx)}/{quote(owner, safe='')}/{quote(name, safe='')}"
    return await _call(ctx, path, params)


async def person_status(ctx: ActionContext, email: str, today: str) -> tuple[str, str]:
    """Whether someone still works here, for the agent inventory: ("active" |
    "left" | "not_found", detail). A termination date on or before `today`
    (YYYY-MM-DD) counts as left."""
    body = await _call(ctx, f"/ccx/api/v1/{_tenant(ctx)}/workers", {"search": email, "limit": "20"})
    rows = body.get("data") if isinstance(body, dict) else None
    match = next(
        (w for w in rows or [] if str(w.get("primaryWorkEmail") or "").lower() == email.lower()),
        None,
    )
    if match is None:
        return "not_found", "No Workday worker with that work email"
    ended = str(match.get("terminationDate") or "")[:10]
    if (ended and ended <= today) or match.get("active") is False:
        return "left", f"Workday termination date {ended}" if ended else "Inactive in Workday"
    return "active", "Active in Workday"


async def test(ctx: ActionContext) -> str:
    """Sign in and read one worker to prove the connection works."""
    await _call(ctx, f"/ccx/api/v1/{_tenant(ctx)}/workers", {"limit": "1"})
    return f"Signed in to tenant {ctx.get('tenant')} and read the worker directory."


CONNECTOR = Connector(
    type="workday",
    name="Workday",
    vendor="Workday",
    description="HR data from Workday: find workers, read a worker's profile and time off balances, and run "
    "custom reports an admin allows.",
    icon="briefcase",
    docs="docs/connectors/workday.md",
    settings=[
        Setting(
            "host",
            "REST API host",
            kind="url",
            placeholder="https://wd2-impl-services1.workday.com",
            help="The host part of the REST API endpoint shown on the API client.",
        ),
        Setting("tenant", "Tenant", placeholder="acme_preview"),
        *auth_settings(
            ("oauth2_refresh_token", "basic"),
            token_url_help="Leave empty to use <host>/ccx/oauth2/<tenant>/token.",
        ),
        Setting(
            "allowed_reports",
            "Custom reports agents may run",
            kind="list",
            required=False,
            help="Comma-separated owner/ReportName pairs, for example lmcneil/Headcount_by_Org.",
        ),
    ],
    actions=[
        Action(
            "find_workers",
            "Find workers",
            "Search workers by name or ID.",
            schema(
                ["query"],
                query=param("string", "Name or worker ID."),
                limit=param("integer", "Max results (default 10)."),
            ),
            run=find_workers,
        ),
        Action(
            "get_worker",
            "Get a worker",
            "A worker's profile: job, organization, manager, location.",
            schema(["worker_id"], worker_id=param("string", "The worker's Workday ID.")),
            run=get_worker,
        ),
        Action(
            "time_off_balances",
            "Get time off balances",
            "A worker's time off plan balances.",
            schema(["worker_id"], worker_id=param("string", "The worker's Workday ID.")),
            run=time_off_balances,
        ),
        Action(
            "run_report",
            "Run a custom report",
            "Run a Workday custom report (RaaS) the admin allowed.",
            schema(
                ["report"],
                report=param("string", "owner/ReportName, one of the allowed reports."),
                parameters=param("object", 'Report prompts, for example {"Organization": "Sales"}.'),
            ),
            run=run_report,
        ),
    ],
    test=test,
)
