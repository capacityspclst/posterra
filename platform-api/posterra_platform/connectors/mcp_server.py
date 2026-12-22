"""Connections as MCP servers (Streamable HTTP, stateless, JSON responses).

Each connection is served at /mcp/<connection id> with only the actions the
caller may use. /mcp serves every connection the caller may use, with tool
names prefixed by the connection id. Any MCP client works: Langflow's MCP
Tools component, LangGraph, Claude, an IDE.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from .. import __version__
from .base import Action, ConnectorError

SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")

# (tool name, connection id, action, connection name)
Tool = tuple[str, str, Action, str]


def tool_name(conn_id: str, action: str, prefixed: bool) -> str:
    """The MCP tool name for an action: prefixed with the connection id when several
    connections are served together, and at most 64 characters.
    """
    return f"{conn_id}__{action}"[:64] if prefixed else action


def describe(tool: Tool) -> dict[str, Any]:
    """A tool as MCP's tools/list shows it, with hints saying whether it makes changes."""
    name, _, action, conn_name = tool
    return {
        "name": name,
        "title": f"{action.title} ({conn_name})",
        "description": f"{action.description} [{conn_name}{', makes changes' if action.write else ''}]",
        "inputSchema": action.params,
        "annotations": {"readOnlyHint": not action.write, "destructiveHint": action.write, "openWorldHint": True},
    }


def _error(mid: Any, code: int, message: str) -> dict[str, Any]:
    """A JSON-RPC error response."""
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


async def handle(
    message: Any,
    tools: Callable[[], Awaitable[list[Tool]]],
    call: Callable[[Tool, dict[str, Any]], Awaitable[Any]],
    server_name: str,
) -> dict[str, Any] | None:
    """Answer one JSON-RPC message. Returns None for notifications."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid request")
    method, mid, params = message.get("method"), message.get("id"), message.get("params") or {}
    if mid is None:
        return None  # notification (for example notifications/initialized)
    if method == "initialize":
        wanted = params.get("protocolVersion")
        return {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": wanted if wanted in SUPPORTED else SUPPORTED[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": server_name, "title": server_name, "version": __version__},
                "instructions": "Tools from business systems connected to Posterra. Calls are checked against the "
                "admin's rules and recorded.",
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [describe(t) for t in await tools()]}}
    if method == "tools/call":
        name = params.get("name")
        tool = next((t for t in await tools() if t[0] == name), None)
        if tool is None:
            return _error(mid, -32602, f"Unknown tool: {name}")
        try:
            result = await call(tool, params.get("arguments") or {})
        except ConnectorError as exc:
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "result": {"content": [{"type": "text", "text": str(exc)}], "isError": True},
            }
        out: dict[str, Any] = {"content": [{"type": "text", "text": json.dumps(result, default=str)}]}
        if isinstance(result, dict):
            out["structuredContent"] = result
        return {"jsonrpc": "2.0", "id": mid, "result": out}
    return _error(mid, -32601, f"Method not found: {method}")
