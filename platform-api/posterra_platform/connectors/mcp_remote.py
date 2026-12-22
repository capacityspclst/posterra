"""An external MCP server (for example a vendor's hosted MCP server).

Posterra connects to it as an MCP client over Streamable HTTP, discovers its tools
when the admin tests the connection, and proxies calls through the Hub, so the
same approval, workspace and audit rules apply as for built-in connectors.
Tools the server marks read-only (annotations.readOnlyHint) count as reads;
everything else counts as a write until the admin says otherwise.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from .. import __version__
from .auth import auth_settings, sign
from .base import Action, ActionContext, Connector, ConnectorError, Setting, schema

PROTOCOL = "2025-06-18"
_SESSIONS: dict[str, str] = {}


def _parse(r: httpx.Response) -> dict[str, Any]:
    """The JSON-RPC message in a response, whether it came as JSON or as a server-sent
    event stream (the last message wins).
    """
    ctype = r.headers.get("content-type", "")
    if "text/event-stream" in ctype:
        last: dict[str, Any] = {}
        for line in r.text.splitlines():
            if line.startswith("data:"):
                try:
                    msg = json.loads(line[5:].strip())
                except ValueError:
                    continue
                if isinstance(msg, dict) and ("result" in msg or "error" in msg):
                    last = msg
        return last
    try:
        return r.json() if r.content else {}
    except ValueError as exc:
        raise ConnectorError("The MCP server sent something that isn't JSON.", 502) from exc


async def _post(ctx: ActionContext, body: dict[str, Any], session: str = "") -> httpx.Response:
    """POST a JSON-RPC message to the MCP server, with the session id if there is one."""
    ctx.require("url")
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "MCP-Protocol-Version": PROTOCOL,
        **ctx.extra.get("trace_headers", {}),
        **await sign(ctx),
    }
    if session:
        headers["Mcp-Session-Id"] = session
    try:
        return await ctx.client.post(ctx.get("url"), json=body, headers=headers, timeout=60)
    except httpx.HTTPError as exc:
        raise ConnectorError(f"Couldn't reach the MCP server ({exc.__class__.__name__}).", 502) from exc


async def _session(ctx: ActionContext, fresh: bool = False) -> str:
    """The MCP session for this connection, starting one (initialize, then initialized)
    when there is none or a fresh one is asked for.
    """
    key = ctx.connection_id
    if not fresh and key in _SESSIONS:
        return _SESSIONS[key]
    r = await _post(
        ctx,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "posterra-connector-hub", "version": __version__},
            },
        },
    )
    if r.status_code >= 400:
        raise ConnectorError(f"The MCP server refused to start a session ({r.status_code}).", r.status_code)
    msg = _parse(r)
    if "error" in msg:
        raise ConnectorError(f"The MCP server refused to start a session: {msg['error'].get('message')}", 502)
    session = r.headers.get("mcp-session-id", "")
    await _post(ctx, {"jsonrpc": "2.0", "method": "notifications/initialized"}, session)
    _SESSIONS[key] = session
    return session


async def _rpc(ctx: ActionContext, method: str, params: dict[str, Any]) -> dict[str, Any]:
    """Call an MCP method and return its result. Starts a new session once if the
    server has dropped the old one.
    """
    for attempt in (1, 2):
        session = await _session(ctx, fresh=attempt == 2)
        r = await _post(ctx, {"jsonrpc": "2.0", "id": 2, "method": method, "params": params}, session)
        if r.status_code in (400, 404) and session and attempt == 1:
            continue  # session expired on the server: start a new one
        if r.status_code >= 400:
            raise ConnectorError(f"The MCP server answered {r.status_code}.", r.status_code)
        msg = _parse(r)
        if "error" in msg:
            raise ConnectorError(f"The MCP server returned an error: {msg['error'].get('message')}", 502)
        return msg.get("result") or {}
    raise ConnectorError("The MCP server kept dropping the session.", 502)


async def discover(ctx: ActionContext) -> list[dict[str, Any]]:
    """Every tool the MCP server lists, following pages up to 20. Tools without a
    read-only hint count as writes.
    """
    tools: list[dict[str, Any]] = []
    cursor = None
    for _ in range(20):
        result = await _rpc(ctx, "tools/list", {"cursor": cursor} if cursor else {})
        for t in result.get("tools") or []:
            ann = t.get("annotations") or {}
            tools.append(
                {
                    "name": t["name"],
                    "title": t.get("title") or ann.get("title") or t["name"],
                    "description": (t.get("description") or "")[:1000],
                    "params": t.get("inputSchema") or schema(),
                    "write": not bool(ann.get("readOnlyHint")),
                }
            )
        cursor = result.get("nextCursor")
        if not cursor:
            break
    return tools


def _content(result: dict[str, Any]) -> Any:
    """A tool's result: its structured content, or its text parts parsed as JSON where
    they can be. Raises ConnectorError when the tool reports an error.
    """
    if result.get("structuredContent") is not None:
        out: Any = result["structuredContent"]
    else:
        parts = []
        for c in result.get("content") or []:
            if c.get("type") == "text":
                try:
                    parts.append(json.loads(c["text"]))
                except (ValueError, TypeError):
                    parts.append(c.get("text"))
            else:
                parts.append({"type": c.get("type"), "note": "non-text content left out"})
        out = parts[0] if len(parts) == 1 else parts
    if result.get("isError"):
        raise ConnectorError(f"The tool failed: {json.dumps(out)[:300]}", 502)
    return out


def actions_from(tools: list[dict[str, Any]]) -> list[Action]:
    """Connector actions for the tools found, each calling the tool on the MCP server."""

    def runner(name: str):  # noqa: ANN202
        """The function that runs the tool with this name."""

        async def run(ctx: ActionContext, a: dict[str, Any]) -> Any:
            """Call the tool with the action's arguments."""
            return _content(await _rpc(ctx, "tools/call", {"name": name, "arguments": a}))

        return run

    return [
        Action(
            t["name"],
            t.get("title") or t["name"],
            t.get("description", ""),
            t.get("params") or schema(),
            write=bool(t.get("write", True)),
            run=runner(t["name"]),
        )
        for t in tools
    ]


async def test(ctx: ActionContext) -> str:
    """List the server's tools, keep them on the connection, and say how many there
    are.
    """
    tools = await discover(ctx)
    ctx.extra["tools"] = tools
    return f"Connected and found {len(tools)} tools."


CONNECTOR = Connector(
    type="mcp",
    name="External MCP server",
    vendor="Any",
    description="Bring in tools from any MCP server, such as the ServiceNow, Salesforce or Microsoft MCP servers, "
    "under Posterra's approvals and audit.",
    icon="plug",
    docs="docs/connectors/rest-and-mcp.md",
    dynamic=True,
    settings=[
        Setting(
            "url",
            "MCP server URL",
            kind="url",
            placeholder="https://mcp.example.com/mcp",
            help="Streamable HTTP endpoint.",
        ),
        *auth_settings(("bearer", "oauth2_client_credentials", "api_key", "none")),
    ],
    actions=[],
    test=test,
)
