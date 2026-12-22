"""OpenTelemetry GenAI spans (OTLP/HTTP, protobuf or JSON) to usage rows.

Reads the GenAI semantic conventions: gen_ai.provider.name (or the older
gen_ai.system), gen_ai.response.model or gen_ai.request.model, and
gen_ai.usage.input_tokens / output_tokens (or the older prompt_tokens /
completion_tokens). Who used it comes from enduser.id or user.id, else the resource's
service.name.
Spans without a GenAI model are ignored. Prompt and response content in a
span is never read or kept.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

PROVIDER_KEYS = ("gen_ai.provider.name", "gen_ai.system")
MODEL_KEYS = ("gen_ai.response.model", "gen_ai.request.model")
INPUT_KEYS = ("gen_ai.usage.input_tokens", "gen_ai.usage.prompt_tokens")
OUTPUT_KEYS = ("gen_ai.usage.output_tokens", "gen_ai.usage.completion_tokens")
# Not in the conventions; some gateways add a cost attribute (in USD).
COST_KEYS = ("gen_ai.usage.cost", "gen_ai.usage.cost_usd", "llm.usage.cost")
PRINCIPAL_KEYS = ("enduser.id", "user.id", "gen_ai.user.id", "posterra.principal")


class OtlpError(ValueError):
    """An OTLP payload Posterra can't read."""


def _value(v: dict[str, Any]) -> Any:
    """The value of an OTLP AnyValue: string, integer, double or boolean."""
    for k in ("stringValue", "intValue", "doubleValue", "boolValue"):
        if k in v:
            return v[k]
    return None


def _attrs(items: list[dict[str, Any]] | None) -> dict[str, Any]:
    """OTLP attributes as a plain dict."""
    return {a.get("key", ""): _value(a.get("value") or {}) for a in items or []}


def _first(attrs: dict[str, Any], keys: tuple[str, ...]) -> Any:
    """The first of these attributes that has a value, or None."""
    for k in keys:
        if attrs.get(k) not in (None, ""):
            return attrs[k]
    return None


def _int(v: Any) -> int:
    """A count from any value, never below 0."""
    try:
        return max(0, int(float(v)))
    except (TypeError, ValueError):
        return 0


def decode(body: bytes, content_type: str) -> dict[str, Any]:
    """An ExportTraceServiceRequest as a dict, from protobuf or JSON."""
    if "json" in (content_type or ""):
        try:
            return json.loads(body or b"{}")
        except ValueError as exc:
            raise OtlpError(f"Not valid OTLP JSON: {exc}") from exc
    from google.protobuf import json_format
    from google.protobuf.message import DecodeError
    from opentelemetry.proto.collector.trace.v1 import trace_service_pb2

    msg = trace_service_pb2.ExportTraceServiceRequest()
    try:
        msg.ParseFromString(body or b"")
    except DecodeError as exc:
        raise OtlpError("Not a valid OTLP protobuf trace export.") from exc
    return json_format.MessageToDict(msg)


def rows(request: dict[str, Any], default_provider: str = "") -> tuple[list[dict[str, Any]], int]:
    """Daily usage rows from an export, and the number of GenAI spans in it."""
    agg: dict[tuple[str, str, str, str], dict[str, Any]] = defaultdict(
        lambda: {"requests": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "cost_known": False}
    )
    spans = 0
    for rs in request.get("resourceSpans") or []:
        resource = _attrs((rs.get("resource") or {}).get("attributes"))
        service = str(resource.get("service.name") or "")
        for ss in rs.get("scopeSpans") or []:
            for span in ss.get("spans") or []:
                attrs = _attrs(span.get("attributes"))
                model = _first(attrs, MODEL_KEYS)
                if not model:
                    continue
                spans += 1
                provider = str(_first(attrs, PROVIDER_KEYS) or default_provider or "unknown")
                principal = str(_first(attrs, PRINCIPAL_KEYS) or service)
                nanos = _int(span.get("startTimeUnixNano"))
                at = datetime.fromtimestamp(nanos / 1e9, UTC) if nanos else datetime.now(UTC)
                key = (at.strftime("%Y-%m-%d"), provider[:100], str(model)[:300], principal[:300])
                row = agg[key]
                row["requests"] += 1
                row["input_tokens"] += _int(_first(attrs, INPUT_KEYS))
                row["output_tokens"] += _int(_first(attrs, OUTPUT_KEYS))
                cost = _first(attrs, COST_KEYS)
                if cost is not None:
                    try:
                        row["cost_usd"] += float(cost)
                        row["cost_known"] = True
                    except (TypeError, ValueError):
                        pass
    out = [
        {"day": d, "provider": p, "model": m, "principal": u, "kind": "usage", **v} for (d, p, m, u), v in agg.items()
    ]
    return out, spans


# ------------------------------------------------------------------ agent runs
AGENT_KEYS = ("gen_ai.agent.name",)
AGENT_ID_KEYS = ("gen_ai.agent.id",)
OPERATION_KEY = "gen_ai.operation.name"
TOOL_OPERATIONS = {"execute_tool"}
AGENT_OPERATIONS = {"invoke_agent", "create_agent"}
MAX_MODELS_PER_RUN = 20


def _trace_id(v: Any) -> str:
    """Hex trace id. OTLP JSON sends hex; protobuf decoded to a dict gives base64."""
    s = str(v or "")
    if len(s) == 32 and all(c in "0123456789abcdefABCDEF" for c in s):
        return s.lower()
    try:
        import base64

        return base64.b64decode(s).hex()
    except ValueError:
        return s[:64]


def _failed(span: dict[str, Any]) -> tuple[bool, str]:
    """Whether a span ended in error, and its status message."""
    st = span.get("status") or {}
    code = st.get("code")
    return code in (2, "2", "STATUS_CODE_ERROR"), str(st.get("message") or "")


def runs(request: dict[str, Any]) -> list[dict[str, Any]]:
    """Agent runs in an export: one per trace that has a GenAI span (a model
    call, a tool call or an agent invocation). A trace's spans may be split
    across batches, so each is a partial run to merge into what is stored."""
    by_trace: dict[str, dict[str, Any]] = {}
    for rs in request.get("resourceSpans") or []:
        resource = _attrs((rs.get("resource") or {}).get("attributes"))
        service = str(resource.get("service.name") or "")
        for ss in rs.get("scopeSpans") or []:
            for span in ss.get("spans") or []:
                attrs = _attrs(span.get("attributes"))
                op = str(attrs.get(OPERATION_KEY) or "")
                model = _first(attrs, MODEL_KEYS)
                agent = _first(attrs, AGENT_KEYS)
                if not (model or agent or op):
                    continue
                tid = _trace_id(span.get("traceId"))
                if not tid:
                    continue
                r = by_trace.setdefault(
                    tid,
                    {
                        "trace_id": tid,
                        "agent": "",
                        "agent_id": "",
                        "service": service,
                        "start": 0,
                        "end": 0,
                        "status": "ok",
                        "error": "",
                        "spans": 0,
                        "model_calls": 0,
                        "tool_calls": 0,
                        "failed_calls": 0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cost_usd": 0.0,
                        "models": [],
                    },
                )
                r["spans"] += 1
                if agent and not r["agent"]:
                    r["agent"] = str(agent)[:300]
                aid = _first(attrs, AGENT_ID_KEYS)
                if aid and not r["agent_id"]:
                    r["agent_id"] = str(aid)[:300]
                start, end = _int(span.get("startTimeUnixNano")), _int(span.get("endTimeUnixNano"))
                if start and (not r["start"] or start < r["start"]):
                    r["start"] = start
                if end > r["end"]:
                    r["end"] = end
                failed, message = _failed(span)
                root = not span.get("parentSpanId")
                if op in TOOL_OPERATIONS:
                    r["tool_calls"] += 1
                    r["failed_calls"] += failed
                elif model:
                    r["model_calls"] += 1
                    r["failed_calls"] += failed
                    if str(model) not in r["models"] and len(r["models"]) < MAX_MODELS_PER_RUN:
                        r["models"].append(str(model)[:200])
                    r["input_tokens"] += _int(_first(attrs, INPUT_KEYS))
                    r["output_tokens"] += _int(_first(attrs, OUTPUT_KEYS))
                    cost = _first(attrs, COST_KEYS)
                    try:
                        r["cost_usd"] += float(cost) if cost is not None else 0.0
                    except (TypeError, ValueError):
                        pass
                # The run failed when the agent invocation or the trace's root span did;
                # a failed model or tool call the agent recovered from doesn't fail it.
                if failed and (root or op in AGENT_OPERATIONS):
                    r["status"] = "error"
                    r["error"] = r["error"] or (message or "The agent run ended with an error.")[:2000]
    out = []
    for r in by_trace.values():
        r["named"] = bool(r["agent"])
        r["agent"] = r["agent"] or r["service"][:300]
        r.pop("service")
        out.append(r)
    return out
