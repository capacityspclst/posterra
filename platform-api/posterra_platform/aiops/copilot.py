"""The AIOps copilot: a tool-calling loop over Posterra's own records.

The model (any chat alias on Posterra's gateway, a local one by default if the
admin picks it) gets the question and read-only tools. It calls tools until it
can answer, at most MAX_STEPS rounds. Every tool call and a short result are
returned with the answer, so the admin sees the evidence. The copilot can
propose a ServiceNow incident; an admin opens it.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.litellm import GatewayError
from ..db import now
from . import tools

log = logging.getLogger("posterra.copilot")
MAX_STEPS = 6
MAX_RESULT_CHARS = 12000

SYSTEM = """You are Posterra's AIOps copilot. Posterra is the control plane for an organisation's AI use: \
a model gateway, \
keys and budgets, policies, a Connector Hub to business systems, an agent inventory and a legal record of calls.

Answer the admin's question from Posterra's own records, using the tools. Rules:
- Call tools for facts. Never guess numbers; quote the numbers the tools return, in US dollars where it is money.
- For "why did spend or errors change" questions, use explain_spend_change or failures first, then recent_changes.
- Be brief: lead with the answer in one or two sentences, then up to five bullet points of evidence, \
then what to do next.
- You can't change anything. If the admin asks for an incident, or you find an ongoing problem that needs one, call \
propose_incident with a clear description and the trace ids you found. The admin reviews and opens it.
- You don't see prompt or response text, only metadata. Say so if asked about content.
Today is {today} (UTC)."""


def _short(result: dict[str, Any]) -> str:
    """A tool result as compact JSON for the model, cut at MAX_RESULT_CHARS."""
    text = json.dumps(result, default=str, separators=(",", ":"))
    return text if len(text) <= MAX_RESULT_CHARS else text[:MAX_RESULT_CHARS] + '..."(cut)"'


def _summary(name: str, result: dict[str, Any]) -> str:
    """A short line saying what a tool returned, for the steps shown under the answer."""
    for key in (
        "days",
        "top",
        "contributors",
        "failed_model_calls",
        "alerts",
        "changes",
        "decisions",
        "agents",
        "keys",
    ):
        v = result.get(key)
        if isinstance(v, list):
            return f"{len(v)} row{'s' if len(v) != 1 else ''}"
    if name == "explain_spend_change":
        return f"{result.get('day')}: ${result.get('spend_usd')} vs ${result.get('baseline_spend_usd')} a day before"
    return "done"


async def ask(
    session: AsyncSession,
    gateway: Any,
    question: str,
    history: list[dict[str, str]],
    alias: str,
    who: str,
    today: datetime | None = None,
) -> dict[str, Any]:
    """Answer an operations question with the chosen model and the copilot's read-only
    tools, for up to 6 rounds of tool calls. Returns the answer, the steps taken,
    and an incident if the model proposed one. Raises GatewayError if it doesn't
    finish.
    """
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM.format(today=(today or now()).date().isoformat())}
    ]
    for h in history[-10:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            messages.append({"role": h["role"], "content": str(h["content"])[:4000]})
    messages.append({"role": "user", "content": question})
    steps: list[dict[str, Any]] = []
    incident: dict[str, Any] | None = None
    defs = tools.definitions()
    for _ in range(MAX_STEPS):
        body = {
            "model": alias,
            "messages": messages,
            "tools": defs,
            "tool_choice": "auto",
            "temperature": 0,
            "user": who,
            "metadata": {"tags": ["posterra-copilot"], "posterra_copilot": True},
        }
        data, _headers = await gateway.chat(body, timeout=120)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        calls = msg.get("tool_calls") or []
        if not calls:
            return {"answer": (msg.get("content") or "").strip(), "steps": steps, "incident": incident, "alias": alias}
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for call in calls:
            fn = call.get("function") or {}
            name = fn.get("name") or ""
            try:
                args = json.loads(fn.get("arguments") or "{}")
                if not isinstance(args, dict):
                    args = {}
            except ValueError:
                args = {}
            if name == "propose_incident":
                incident = {
                    "short_description": str(args.get("short_description") or "")[:160],
                    "description": str(args.get("description") or "")[:8000],
                    "urgency": str(args.get("urgency") or "3")
                    if str(args.get("urgency") or "3") in ("1", "2", "3")
                    else "3",
                }
                result: dict[str, Any] = {"ok": True, "note": "Shown to the admin to review and open."}
            elif name in tools.TOOLS:
                try:
                    result = await tools.TOOLS[name][0](session, args)
                except Exception as exc:  # noqa: BLE001 - the model sees the failure and can try something else
                    log.warning("copilot tool %s failed: %s", name, exc)
                    await session.rollback()
                    result = {"error": f"{exc.__class__.__name__}: {str(exc)[:200]}"}
            else:
                result = {"error": f"There is no tool called {name}."}
            steps.append(
                {
                    "tool": name,
                    "args": args,
                    "summary": _summary(name, result) if "error" not in result else result["error"],
                }
            )
            messages.append({"role": "tool", "tool_call_id": call.get("id") or name, "content": _short(result)})
    raise GatewayError(f"The copilot didn't finish in {MAX_STEPS} steps. Try a narrower question.")
