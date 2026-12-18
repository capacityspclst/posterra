"""The Connector Hub: the only place where connector actions run.

Every call, whether from a Studio flow, an MCP client or the admin console,
goes through invoke(), which:

1. checks the connection is on and the action is approved,
2. checks writes are allowed and the caller's workspace may use it,
3. applies the connection's rate limit and validates the arguments,
4. runs the action with the connection's credentials,
5. records the call (who, what, outcome, timing; never the data).
"""

from __future__ import annotations

import json
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from .. import telemetry
from ..config import get_settings
from ..crypto import decrypt, encrypt
from ..db import Connection, ConnectorCall, InventoryAgent
from ..telemetry import pseudo_id
from . import catalog, mcp_remote
from .base import Action, ActionContext, Connector, ConnectorError, forget_tokens, resolve_secret, trim

_client: httpx.AsyncClient | None = None
_transport: httpx.AsyncBaseTransport | None = None
_windows: dict[str, deque[float]] = {}


class Denied(ConnectorError):
    """The call is not allowed by the connection's rules."""


@dataclass(frozen=True)
class Caller:
    # flow | mcp | console | platform (Posterra itself, for example the ITSM
    # hand-off of key requests that an admin pointed at this connection)
    """Who is running a connector action, which decides what they may do: by what route
    (a Studio flow, MCP, the console or Posterra itself), their name and workspaces,
    the agent and whether it is published, whether they are an admin, and the trace
    context to continue.
    """

    via: str
    name: str
    workspaces: frozenset[str] = field(default_factory=frozenset)
    agent: str = ""
    # Studio flow id (published or draft)
    agent_id: str = ""
    # False for a draft (unpublished) Studio flow
    published: bool = True
    # Admins trying an action from the console
    admin: bool = False
    # Incoming W3C trace context (traceparent, tracestate, baggage)
    trace: dict[str, str] = field(default_factory=dict)

    @property
    def trace_id(self) -> str:
        """The trace id from the incoming traceparent, or an empty string."""
        parts = self.trace.get("traceparent", "").split("-")
        return parts[1] if len(parts) == 4 and len(parts[1]) == 32 else ""

    @property
    def workspace(self) -> str:
        """The caller's workspaces as one comma-separated value, for records."""
        return ",".join(sorted(self.workspaces))


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Tests route outgoing calls to the mock systems."""
    global _client, _transport
    _transport, _client = transport, None


def client() -> httpx.AsyncClient:
    """The shared HTTP client connectors use (no redirects; tests can swap its
    transport).
    """
    global _client
    if _client is None:
        _client = httpx.AsyncClient(transport=_transport, follow_redirects=False)
    return _client


# ------------------------------------------------------------- connections
def connector_of(conn: Connection) -> Connector:
    """The connector type of a connection, or ConnectorError."""
    c = catalog.get(conn.type)
    if c is None:
        raise ConnectorError(f"Posterra has no {conn.type} connector.")
    return c


def actions_of(conn: Connection) -> list[Action]:
    """A connection's actions: the connector's own, or for an MCP server the tools
    discovered when it was last tested.
    """
    c = connector_of(conn)
    if c.dynamic:
        return mcp_remote.actions_from(conn.discovered or [])
    return list(c.actions)


def secrets_of(conn: Connection, key: str) -> dict[str, str]:
    """A connection's decrypted secrets."""
    if not conn.secrets_encrypted:
        return {}
    return json.loads(decrypt(key, conn.secrets_encrypted))


def store_secrets(conn: Connection, key: str, values: dict[str, str]) -> None:
    """Merge secrets into a connection and encrypt them: None leaves a secret alone, an
    empty string removes it. Cached tokens are dropped, so the next call signs in
    with the new secrets.
    """
    current = secrets_of(conn, key)
    for k, v in values.items():
        if v is None:
            continue
        if v == "":
            current.pop(k, None)
        else:
            current[k] = v
    conn.secrets_encrypted = encrypt(key, json.dumps(current)) if current else ""
    forget_tokens(conn.id)


def split_settings(conn_type: str, values: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Separate a form's values into plain settings and secrets."""
    c = catalog.get(conn_type)
    if c is None:
        raise ConnectorError(f"Posterra has no {conn_type} connector.")
    secret_names = {s.name for s in c.settings if s.secret}
    known = {s.name for s in c.settings}
    config, secrets = {}, {}
    for k, v in values.items():
        if k not in known:
            continue
        if k in secret_names:
            secrets[k] = "" if v is None else str(v)
        else:
            config[k] = v
    return config, secrets


TRACE_HEADERS = ("traceparent", "tracestate", "baggage")
# Only trace ids go to outside systems; baggage can carry internal values.
FORWARDED_TRACE_HEADERS = ("traceparent", "tracestate")


def trace_headers(headers: Any) -> dict[str, str]:
    """The W3C trace headers present in a request."""
    return {h: headers[h] for h in TRACE_HEADERS if headers.get(h)}


def context(conn: Connection, key: str, secret_dir: str, trace: dict[str, str] | None = None) -> ActionContext:
    """Everything an action needs to run: the connection's settings with defaults, its
    secrets (with file references read), the HTTP client and the trace headers it
    may forward.
    """
    c = connector_of(conn)
    config = {s.name: s.default for s in c.settings if s.default and not s.secret} | (conn.config or {})
    secrets = {k: resolve_secret(v, secret_dir) for k, v in secrets_of(conn, key).items()}
    ctx = ActionContext(connection_id=conn.id, config=config, secrets=secrets, client=client())
    ctx.extra["trace"] = dict(trace or {})
    ctx.extra["trace_headers"] = {k: v for k, v in (trace or {}).items() if k in FORWARDED_TRACE_HEADERS}
    return ctx


# ------------------------------------------------------------------- rules
def _workspace_ok(conn: Connection, caller: Caller) -> bool:
    """True when the connection is shared with everyone or with one of the caller's
    workspaces.
    """
    return not conn.workspaces or bool(set(conn.workspaces) & set(caller.workspaces))


def check(conn: Connection, action: Action | None, caller: Caller) -> Action:
    """The action if this caller may run it, else Denied with a reason they can act on:
    the action must exist and be on, the connection on and shared with them, writes
    allowed for writing actions, and draft agents limited to what draft access
    allows. Posterra itself and admins in the console skip the sharing rules.
    """
    if action is None:
        raise Denied("That action doesn't exist on this connection.", 404)
    if not conn.enabled:
        raise Denied(f"The {conn.name} connection is switched off.", 403)
    if caller.via == "platform":
        # An admin chose this connection for one of Posterra's own workflows,
        # so it doesn't need the action turned on for agents and MCP clients.
        return action
    if action.name not in (conn.enabled_actions or []):
        raise Denied(f"{action.title} isn't approved on {conn.name}. Ask your admin to turn it on.", 403)
    if action.write and not conn.allow_write:
        raise Denied(f"{conn.name} is read-only. Ask your admin to allow changes.", 403)
    if caller.admin:
        return action
    if not caller.published:
        if conn.draft_access == "none":
            raise Denied(f"Draft agents can't use {conn.name}. Publish the agent first.", 403)
        if action.write and conn.draft_access != "full":
            raise Denied(f"Draft agents can only read from {conn.name}. Publish the agent to make changes.", 403)
        return action
    if not _workspace_ok(conn, caller):
        raise Denied(f"Your workspace can't use {conn.name}. Ask your admin to share it.", 403)
    return action


def usable(conn: Connection, caller: Caller) -> list[Action]:
    """The actions this caller may use on this connection."""
    out = []
    for a in actions_of(conn):
        try:
            check(conn, a, caller)
        except Denied:
            continue
        out.append(a)
    return out


log = logging.getLogger("posterra.connectors")


def policy_request(conn: Connection, action: Action, caller: Caller, args: dict[str, Any]) -> dict[str, Any]:
    """What the policies see of a connector action (POST /internal/policy/check)."""
    return {
        "point": "connector",
        "user": caller.name if caller.via != "flow" else "",
        "workspace": caller.workspace,
        "agent": caller.agent if caller.via == "flow" else "",
        "connection": conn.id,
        "connector": conn.type,
        "action": action.name,
        "access": "write" if action.write else "read",
        "via": caller.via,
        "agent_stage": ("published" if caller.published else "draft") if caller.via == "flow" else "",
        # The arguments, for the built-in detectors and input.text. Never stored.
        "text": json.dumps(args, ensure_ascii=False, default=str) if args else "",
    }


async def _decide_remote(url: str, body: dict[str, Any], trace: dict[str, str]) -> dict[str, Any]:
    """Ask the Platform API's policy check about a connector action (from the Connector
    Hub's own pod).
    """
    settings = get_settings()
    headers = {"X-Posterra-Internal-Token": settings.internal_token, **trace_headers(trace)}
    async with httpx.AsyncClient(timeout=5) as client:
        r = await client.post(f"{url.rstrip('/')}/internal/policy/check", json=body, headers=headers)
    r.raise_for_status()
    return r.json()


async def _decide_here(session: AsyncSession, body: dict[str, Any]) -> dict[str, Any]:
    """Check a connector action against the live connector policies in this process."""
    from ..policy import service

    live = await service.sync(session)
    if not service.applies(live, "connector"):
        return {"action": "allow"}
    inp = service.build_input(**body)
    d = await service.decide(session, inp)
    await service.log_decision(session, inp, d)
    return {"action": d.action, "reasons": d.reasons}


async def enforce_policies(
    session: AsyncSession, conn: Connection, action: Action, caller: Caller, args: dict[str, Any]
) -> None:
    """Ask Posterra's policies about this action; raise Denied if an enforced one says no.
    The Hub in its own pod asks the Platform API (where OPA runs); otherwise it
    decides in-process."""
    settings = get_settings()
    body = policy_request(conn, action, caller, args)
    try:
        if settings.policy_check_url:
            verdict = await _decide_remote(settings.policy_check_url, body, caller.trace)
        else:
            verdict = await _decide_here(session, body)
    except Exception as exc:  # noqa: BLE001 - any failure is "the check is unavailable"
        if settings.policy_fail_open:
            log.warning("policy check unavailable (%s); running the action", exc.__class__.__name__)
            return
        raise Denied("Posterra's policy check is unavailable. Try again shortly.", 503) from exc
    if verdict.get("action") == "deny":
        reasons = "; ".join(verdict.get("reasons") or []) or "a Posterra policy"
        raise Denied(f"Blocked by Posterra policy: {reasons}", 403)


def inventory_ids(caller: Caller) -> list[str]:
    """The agent inventory entries a caller acts as (see inventory/)."""
    if caller.via == "flow" and caller.agent_id:
        return [f"studio:{caller.agent_id}"]
    if caller.via == "mcp" and caller.name:
        return [f"mcp:{caller.name}"]
    return []


async def switched_off(session: AsyncSession, caller: Caller) -> None:
    """Refuse callers whose inventory entry is killed, or frozen because its owner left."""
    ids = inventory_ids(caller)
    if not ids:
        return
    from sqlalchemy import or_, select

    row = (
        await session.execute(
            select(InventoryAgent.name, InventoryAgent.killed)
            .where(InventoryAgent.id.in_(ids), or_(InventoryAgent.killed, InventoryAgent.frozen))
            .limit(1)
        )
    ).first()
    if row is not None:
        why = "switched off" if row.killed else "frozen because its owner has left"
        raise Denied(f"{row.name} is {why} in Posterra's agent inventory. Ask your admin.", 403)


def _rate(conn: Connection) -> None:
    """Count a call against the connection's limit per minute; Denied (429) when it is
    reached.
    """
    if not conn.rate_limit:
        return
    window = _windows.setdefault(conn.id, deque())
    now = time.monotonic()
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= conn.rate_limit:
        raise Denied(f"{conn.name} is busy (limit {conn.rate_limit} calls a minute). Try again shortly.", 429)
    window.append(now)


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


def validate(action: Action, args: dict[str, Any]) -> dict[str, Any]:
    """Light JSON Schema check: required fields, known fields, basic types."""
    if not isinstance(args, dict):
        raise ConnectorError("Arguments must be a JSON object.", 400)
    props: dict[str, Any] = action.params.get("properties") or {}
    clean: dict[str, Any] = {}
    for k, v in args.items():
        if v is None or (v == "" and k not in action.params.get("required", [])):
            continue
        spec = props.get(k)
        if spec is None:
            if action.params.get("additionalProperties") is False:
                continue  # models sometimes add extras; ignore them
            clean[k] = v
            continue
        kind = spec.get("type")
        if kind == "integer" and isinstance(v, str) and v.strip().lstrip("-").isdigit():
            v = int(v)
        if kind == "boolean" and isinstance(v, str):
            v = v.strip().lower() in ("true", "yes", "1")
        if kind in ("object", "array") and isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError as exc:
                raise ConnectorError(f"{k} must be JSON.", 400) from exc
        expected = _TYPES.get(kind or "")
        if expected and not isinstance(v, expected):
            raise ConnectorError(f"{k} must be a {kind}.", 400)
        if spec.get("enum") and v not in spec["enum"]:
            raise ConnectorError(f"{k} must be one of {', '.join(map(str, spec['enum']))}.", 400)
        clean[k] = v
    missing = [r for r in action.params.get("required", []) if r not in clean]
    if missing:
        raise ConnectorError(f"Missing: {', '.join(missing)}.", 400)
    return clean


# ------------------------------------------------------------------ calls
async def invoke(
    session: AsyncSession,
    conn: Connection,
    action_name: str,
    args: dict[str, Any],
    caller: Caller,
    key: str,
    secret_dir: str,
) -> Any:
    """Run a connector action for a caller: check access, the rate limit and policies,
    run it with the connection's credentials, record the call and trace it as an
    OpenTelemetry execute_tool span (never with arguments or results). Connector
    errors pass through; anything else becomes a generic 502.
    """
    started = time.monotonic()
    action = next((a for a in actions_of(conn) if a.name == action_name), None)
    # OTel GenAI execute_tool span (docs/observability.md §3). The SaaS calls
    # the action makes are its children (httpx instrumentation). Never the
    # arguments or the result: those can hold business data.
    attrs = {
        "gen_ai.operation.name": "execute_tool",
        "gen_ai.tool.name": f"{conn.id}.{action_name}"[:200],
        "gen_ai.tool.type": "extension",
        "posterra.connector.id": conn.type,
        "posterra.connection.id": conn.id,
        "posterra.connector.action": action_name[:100],
        "posterra.connector.access": "write" if action and action.write else "read",
        "posterra.connector.via": caller.via,
        "posterra.agent.id": caller.agent[:200] if caller.via == "flow" else "",
        "posterra.agent.stage": ("published" if caller.published else "draft") if caller.via == "flow" else "",
        "posterra.workspace.id": caller.workspace[:200],
        "posterra.user.pseudo_id": pseudo_id(caller.name) if caller.via in ("mcp", "console") else "",
    }
    with telemetry.span(f"execute_tool {conn.id}.{action_name}", attrs, carrier=caller.trace) as span:
        record = ConnectorCall(
            connection_id=conn.id,
            action=action_name[:100],
            write=bool(action and action.write),
            via=caller.via,
            caller=caller.name[:200],
            agent=caller.agent[:300],
            workspace=caller.workspace[:200],
            # The span's trace when tracing is on, else the caller's traceparent
            trace_id=telemetry.current_trace_id() or caller.trace_id,
            agent_stage=("published" if caller.published else "draft") if caller.via == "flow" else "",
        )
        try:
            await switched_off(session, caller)
            check(conn, action, caller)
            assert action is not None and action.run is not None
            clean = validate(action, args or {})
            await enforce_policies(session, conn, action, caller, clean)
            _rate(conn)
            result = trim(await action.run(context(conn, key, secret_dir, caller.trace), clean))
            record.outcome = "ok"
            return result
        except Denied as exc:
            record.outcome, record.status_code, record.error = "denied", exc.status, str(exc)[:500]
            telemetry.set_error(span, "denied")
            raise
        except ConnectorError as exc:
            record.outcome, record.status_code, record.error = "failed", exc.status, str(exc)[:500]
            telemetry.set_error(span, f"failed ({exc.status})")
            raise
        except Exception as exc:  # noqa: BLE001
            record.outcome, record.error = "failed", f"{exc.__class__.__name__}: {exc}"[:500]
            telemetry.set_error(span, exc.__class__.__name__)
            raise ConnectorError("The connector failed unexpectedly. Your admin can see the details.", 502) from exc
        finally:
            record.duration_ms = int((time.monotonic() - started) * 1000)
            span.set_attribute("posterra.connector.outcome", record.outcome or "")
            session.add(record)
            await session.commit()


async def test(conn: Connection, key: str, secret_dir: str) -> tuple[bool, str, list[dict[str, Any]] | None]:
    """Sign in and make one harmless read. For MCP servers, also discover tools."""
    c = connector_of(conn)
    forget_tokens(conn.id)
    try:
        ctx = context(conn, key, secret_dir)
        assert c.test is not None
        message = await c.test(ctx)
        return True, message, ctx.extra.get("tools")
    except ConnectorError as exc:
        return False, str(exc), None
    except Exception as exc:  # noqa: BLE001
        return False, f"Unexpected error: {exc.__class__.__name__}: {exc}"[:500], None


async def people_status(
    session: AsyncSession, conn: Connection, emails: list[str], caller: Caller, key: str, secret_dir: str
) -> dict[str, dict[str, str]]:
    """Look up whether each person still works here, in Workday or Entra ID,
    for the agent inventory's leaver check. Recorded as one call (never the names)."""
    from datetime import UTC, datetime

    from . import msgraph, workday

    if conn.type not in ("workday", "microsoft-graph"):
        raise Denied("Leaver checks read Workday or Microsoft Entra ID connections.", 400)
    if not conn.enabled:
        raise Denied(f"The {conn.name} connection is switched off.", 403)
    started = time.monotonic()
    record = ConnectorCall(
        connection_id=conn.id,
        action="people_status",
        via=caller.via,
        caller=caller.name[:200],
        trace_id=telemetry.current_trace_id() or caller.trace_id,
    )
    today = datetime.now(UTC).date().isoformat()
    out: dict[str, dict[str, str]] = {}
    attrs = {
        "posterra.connection.id": conn.id,
        "posterra.connector.action": "people_status",
        "posterra.connector.via": caller.via,
    }
    with telemetry.span(f"people_status {conn.id}", attrs, carrier=caller.trace) as span:
        try:
            ctx = context(conn, key, secret_dir, caller.trace)
            for email in emails[:500]:
                try:
                    if conn.type == "workday":
                        status, detail = await workday.person_status(ctx, email, today)
                    else:
                        status, detail = await msgraph.person_status(ctx, email)
                except ConnectorError as exc:
                    status, detail = "error", str(exc)[:200]
                out[email] = {"status": status, "detail": detail}
            errors = [e for e, v in out.items() if v["status"] == "error"]
            record.outcome = "failed" if errors and len(errors) == len(out) else "ok"
            if errors:
                record.error = f"{len(errors)} of {len(out)} lookups failed: {out[errors[0]]['detail']}"[:500]
                telemetry.set_error(span, "lookups failed")
            return out
        finally:
            record.duration_ms = int((time.monotonic() - started) * 1000)
            session.add(record)
            await session.commit()


async def scan_estate(
    session: AsyncSession, conn: Connection, days: int, caller: Caller, key: str, secret_dir: str
) -> dict[str, Any]:
    """Read AI apps, consent grants and sign-ins from an Entra ID connection
    for the AI estate page. Runs here because the Hub is the only service that
    reaches business systems; recorded like any other call (never the data)."""
    from . import msgraph

    if conn.type != "microsoft-graph":
        raise Denied("AI estate scans read Microsoft Entra ID connections only.", 400)
    if not conn.enabled:
        raise Denied(f"The {conn.name} connection is switched off.", 403)
    started = time.monotonic()
    record = ConnectorCall(
        connection_id=conn.id,
        action="ai_estate_scan",
        write=False,
        via=caller.via,
        caller=caller.name[:200],
        trace_id=telemetry.current_trace_id() or caller.trace_id,
    )
    attrs = {
        "posterra.connection.id": conn.id,
        "posterra.connector.action": "ai_estate_scan",
        "posterra.connector.via": caller.via,
    }
    with telemetry.span(f"ai_estate_scan {conn.id}", attrs, carrier=caller.trace) as span:
        try:
            result = await msgraph.collect_ai_signals(context(conn, key, secret_dir, caller.trace), days)
            failed = [s for s in result["steps"] if not s["ok"]]
            record.outcome = "ok" if not failed or len(failed) < len(result["steps"]) else "failed"
            if failed:
                record.error = "; ".join(f"{s['step']}: {s['message']}" for s in failed)[:500]
            return result
        except ConnectorError as exc:
            record.outcome, record.status_code, record.error = "failed", exc.status, str(exc)[:500]
            telemetry.set_error(span, f"failed ({exc.status})")
            raise
        finally:
            record.duration_ms = int((time.monotonic() - started) * 1000)
            session.add(record)
            await session.commit()
