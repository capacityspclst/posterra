"""Shared helpers for the Posterra Studio components (studio/components/*.py).

The components never hold a gateway key. At run time they ask the Platform
API which key the running flow should use: the agent's own key once it is
published, the shared builder key while it is a draft.

Environment (set by the Helm chart):
  POSTERRA_GATEWAY_URL      OpenAI-compatible gateway base URL, ending in /v1
  POSTERRA_PLATFORM_URL     Platform API base URL
  POSTERRA_INTERNAL_TOKEN   shared secret for the Platform API's /internal routes
  POSTERRA_CONNECTOR_HUB_URL  Connector Hub base URL (defaults to the Platform API)
"""

from __future__ import annotations

import os
import time
from typing import Any

import httpx

_ALIAS_CACHE: dict[str, Any] = {"at": 0.0, "items": []}
_KEY_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_TTL = 30.0


class PosterraError(RuntimeError):
    """A problem a builder can act on, phrased for them."""


def gateway_url() -> str:
    """The model gateway's URL. Raises PosterraError when it isn't set."""
    url = os.environ.get("POSTERRA_GATEWAY_URL", "").rstrip("/")
    if not url:
        raise PosterraError(
            "Posterra isn't connected to the model gateway (POSTERRA_GATEWAY_URL is not set). Ask your admin."
        )
    return url


def trace_headers(flow_id: str | None = None) -> dict[str, str]:
    """W3C trace context of the running step, so the gateway's and the Connector
    Hub's spans join this agent run's trace (docs/observability.md §4).
    Only the trace ids and the agent id travel; nothing about the user."""
    headers: dict[str, str] = {}
    try:
        from opentelemetry import baggage, context, propagate

        ctx = context.get_current()
        if flow_id:
            ctx = baggage.set_baggage("posterra.agent.id", str(flow_id), context=ctx)
        propagate.inject(headers, context=ctx)
    except Exception:  # noqa: BLE001 - tracing is best effort, never break a run
        return {}
    return {k: v for k, v in headers.items() if k in ("traceparent", "tracestate", "baggage")}


def _platform(path: str, method: str = "GET", json: Any = None, timeout: float = 15.0, base: str | None = None) -> Any:
    """Call the Platform API's internal endpoints with the internal token and trace
    headers. Errors come back as PosterraError with the platform's message.
    """
    base = (base or os.environ.get("POSTERRA_PLATFORM_URL", "")).rstrip("/")
    token = os.environ.get("POSTERRA_INTERNAL_TOKEN", "")
    if not base or not token:
        raise PosterraError("Posterra Studio isn't connected to the Posterra platform. Ask your admin.")
    flow_id = json.get("flow_id") if isinstance(json, dict) else None
    headers = {"X-Posterra-Internal-Token": token, **trace_headers(flow_id)}
    try:
        r = httpx.request(method, f"{base}{path}", headers=headers, json=json, timeout=timeout)
    except httpx.HTTPError as exc:
        raise PosterraError(
            f"The Posterra platform didn't answer ({exc.__class__.__name__}). Try again in a minute."
        ) from exc
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail") or r.text
        except ValueError:
            detail = r.text
        raise PosterraError(str(detail)[:500])
    return r.json()


def aliases(kind: str | None = None) -> list[dict[str, Any]]:
    """Model aliases the gateway serves, optionally only 'chat' or 'embedding'."""
    now = time.monotonic()
    if now - _ALIAS_CACHE["at"] > _TTL or not _ALIAS_CACHE["items"]:
        try:
            _ALIAS_CACHE["items"] = _platform("/internal/aliases")
            _ALIAS_CACHE["at"] = now
        except PosterraError:
            if not _ALIAS_CACHE["items"]:
                raise
    items = _ALIAS_CACHE["items"]
    return [a for a in items if kind is None or a.get("type") == kind]


def alias_names(kind: str, fallback: list[str]) -> list[str]:
    """The names of the aliases of this kind, or the fallback list when the platform
    can't be asked.
    """
    try:
        names = [a["name"] for a in aliases(kind)]
    except PosterraError:
        names = []
    return names or fallback


def flow_key(flow_id: str | None) -> dict[str, Any]:
    """The gateway key this flow runs with (cached briefly)."""
    fid = str(flow_id or "draft")
    hit = _KEY_CACHE.get(fid)
    if hit and time.monotonic() - hit[0] < _TTL:
        return hit[1]
    info = _platform(f"/internal/agents/{fid}/gateway")
    if not info.get("key"):
        raise PosterraError("This agent has no gateway key yet. Ask your admin to check the gateway.")
    _KEY_CACHE[fid] = (time.monotonic(), info)
    return info


def check_alias(info: dict[str, Any], alias: str) -> None:
    """Raise PosterraError if a published agent asks for a model alias it hasn't been
    allowed.
    """
    allowed = info.get("models") or []
    if info.get("published") and allowed and alias not in allowed:
        raise PosterraError(
            f"This published agent may use {', '.join(allowed)}, not {alias}. "
            "Pick one of those, or ask your admin to allow it."
        )


def run_agent(target_flow_id: str, text: str, caller_flow_id: str | None, session_id: str | None) -> str:
    """Run another published agent with this text and return its answer. The platform
    refuses unpublished agents and an agent calling itself.
    """
    body = {"input": text, "caller_flow_id": str(caller_flow_id or ""), "session_id": session_id or ""}
    out = _platform(f"/internal/agents/{target_flow_id}/run", method="POST", json=body, timeout=600.0)
    return out.get("text", "")


def published_agents() -> list[dict[str, Any]]:
    """Every published agent, for the components that pick one to call."""
    return _platform("/internal/agents")


def flow_id_of(component: Any) -> str | None:
    """The id of the flow a component runs in, or None."""
    graph = getattr(component, "graph", None)
    fid = getattr(graph, "flow_id", None) if graph is not None else None
    return str(fid) if fid else None


def session_id_of(component: Any) -> str | None:
    """The chat session a component runs in, or None."""
    graph = getattr(component, "graph", None)
    sid = getattr(graph, "session_id", None) if graph is not None else None
    return str(sid) if sid else None


# ------------------------------------------------------------ connections
def _hub() -> str:
    """The Connector Hub's URL, or the platform's when there is no separate hub."""
    return os.environ.get("POSTERRA_CONNECTOR_HUB_URL") or os.environ.get("POSTERRA_PLATFORM_URL", "")


def connections(flow_id: str | None) -> list[dict[str, Any]]:
    """Connections and actions this flow may use (the Hub applies the admin's rules)."""
    fid = str(flow_id or "")
    return _platform(f"/internal/connectors/tools?flow_id={fid}", base=_hub())


def run_connector(conn_id: str, action: str, args: dict[str, Any], flow_id: str | None) -> Any:
    """Run a connection's action through the Connector Hub and return its result."""
    body = {"action": action, "args": args, "flow_id": str(flow_id or "")}
    return _platform(f"/internal/connectors/{conn_id}/run", method="POST", json=body, timeout=120.0, base=_hub())[
        "result"
    ]
