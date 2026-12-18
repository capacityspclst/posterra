"""Coding agents and IDE clients: what they need to know, from one Posterra key.

The Posterra VS Code extension, the Claude Code hook, Posterra's own agent
harness and any other coding agent read their setup from Posterra with the
developer's coding-tools key, whatever model provider is behind the gateway.
They see model aliases (roles such as agent-default), never vendor model
names, with what each alias can do so a client can adapt to it: context
window, tool calling, vision, reasoning and price (docs/ide-api.md).
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .adapters.litellm import GatewayError
from .coding_keys import KEY_NAME, aware, key_token
from .db import Alias, ApiKey, IdeClient, Model, Setting, now
from .deps import adapters

SETTINGS_KEY = "ide.settings"
CLIENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]{0,39}$")
FAIL_MODES = ("open", "closed")
ROLES = ("plan", "act", "fast")
LEVELS = ("guided", "standard", "expert")
SKILL_SOURCES = ("built_in", "repository", "user")
# Conventional role aliases, used when an admin hasn't picked defaults.
ROLE_ALIASES = {"plan": "agent-reasoning", "act": "agent-default", "fast": "agent-fast"}
CAPABILITIES = (
    "context_window",
    "max_output_tokens",
    "tool_calling",
    "vision",
    "reasoning",
    "input_cost_per_mtok",
    "output_cost_per_mtok",
)
NUMBERS = ("context_window", "max_output_tokens")
FLAGS = ("tool_calling", "vision", "reasoning")
PRICES = ("input_cost_per_mtok", "output_cost_per_mtok")
DEPLOYMENTS_TTL = 60.0
_deployments: dict[str, Any] = {"at": 0.0, "rows": []}


# ------------------------------------------------------------------ settings
def default_settings() -> dict[str, Any]:
    """Coding agents settings before an admin changes anything: no rules, no alias
    chosen for any role (the conventional ones apply), fail open, no guidance level,
    and every skill source allowed.
    """
    return {
        "rules": "",
        "defaults": {r: "" for r in ROLES},
        "fail": "open",
        # Guidance levels: "" leaves the level to the developer.
        "levels": {"default": "", "groups": {}},
        # Where Posterra Code may take skills from besides the organisation's library.
        "skill_sources": dict.fromkeys(SKILL_SOURCES, True),
    }


async def get_settings_row(session: AsyncSession) -> dict[str, Any]:
    """The saved coding agents settings over the defaults; unreadable or unknown values
    fall back to the defaults.
    """
    out = default_settings()
    row = await session.get(Setting, SETTINGS_KEY)
    if row and row.value:
        try:
            saved = json.loads(row.value)
        except ValueError:
            saved = {}
        out["rules"] = str(saved.get("rules") or "")
        out["defaults"].update({r: str(v) for r, v in (saved.get("defaults") or {}).items() if r in ROLES})
        if saved.get("fail") in FAIL_MODES:
            out["fail"] = saved["fail"]
        levels = saved.get("levels") or {}
        if levels.get("default") in LEVELS:
            out["levels"]["default"] = levels["default"]
        out["levels"]["groups"] = {
            str(g): v for g, v in (levels.get("groups") or {}).items() if v in LEVELS and str(g).strip()
        }
        sources = saved.get("skill_sources") or {}
        out["skill_sources"].update({k: bool(v) for k, v in sources.items() if k in SKILL_SOURCES})
    return out


# ------------------------------------------------------------------ guidance levels
def level_for(levels: dict[str, Any], groups: frozenset[str] | set[str] | list[str]) -> str | None:
    """The most a developer's agent may do alone: the highest level any of
    their groups has, else the default, else None (the developer chooses).
    Groups grant, so a developer in a Guided group and an Expert group gets
    Expert."""
    mine = {str(g).lstrip("/") for g in groups}
    found = [lv for g, lv in (levels.get("groups") or {}).items() if g.lstrip("/") in mine and lv in LEVELS]
    if found:
        return max(found, key=LEVELS.index)
    return levels.get("default") or None


async def key_level(session: AsyncSession, k: ApiKey) -> str | None:
    """The guidance level for a coding-tools key, from its groups."""
    return level_for((await get_settings_row(session))["levels"], k.groups or [])


# Commands that only read, or run the project's tests, with no chaining,
# redirection or substitution: Standard lets them run without asking. The
# same list as clients/vscode/src/skills/levels.ts.
SAFE_COMMANDS = [
    re.compile(p)
    for p in (
        r"^git\s+(status|diff|log|show|branch|rev-parse|ls-files|blame)(\s|$)",
        r"^(python3?\s+-m\s+)?pytest(\s|$)",
        r"^python3?\s+-m\s+unittest(\s|$)",
        r"^(npm|pnpm|yarn|bun)\s+(test|run\s+test(:[\w-]+)?|run\s+lint|run\s+typecheck)(\s|$)",
        r"^npx\s+(--no-install\s+)?(jest|vitest|mocha|tsc\s+--noEmit|eslint)(\s|$)",
        r"^go\s+(test|vet)(\s|$)",
        r"^cargo\s+(test|check|clippy)(\s|$)",
        r"^(mvn|\./mvnw)\s+(-q\s+)?test(\s|$)",
        r"^(gradle|\./gradlew)\s+test(\s|$)",
        r"^dotnet\s+test(\s|$)",
        r"^make\s+(test|check|lint)(\s|$)",
        r"^(ruff\s+check|mypy|flake8|rspec|phpunit|bundle\s+exec\s+rspec)(\s|$)",
        r"^(ls|pwd|tree|which)(\s|$)",
    )
]
_UNSAFE = re.compile(r"[;&|<>`\n\r]|\$\(|\$\{")


def is_safe_command(command: str) -> bool:
    """True for a command on the safe list (git status, diff, log and other read-only
    commands) with no shell operators in it: no ; & | < > backticks, $( or ${, and
    no line breaks.
    """
    c = command.strip()
    if not c or _UNSAFE.search(c):
        return False
    return any(r.search(c) for r in SAFE_COMMANDS)


def level_denies(level: str | None, kind: str, command: str, auto: bool | None) -> str | None:
    """Why the organisation's level doesn't let the agent do this without
    asking, or None. A client that doesn't say whether it asks counts as not
    asking. Guided: every command and every change is approved by the
    developer. Standard: every change, and every command but the safe ones.
    Expert: the policies alone decide."""
    if not level or level == "expert" or auto is False:
        return None
    name = level.capitalize()
    if kind == "write":
        return (
            f"Your organisation's guidance level for you is {name}: the developer reviews every change "
            "before it is made."
        )
    if kind == "command" and (level == "guided" or not is_safe_command(command)):
        return (
            f"Your organisation's guidance level for you is {name}: the developer approves "
            + ("every command" if level == "guided" else "commands other than tests and read-only ones")
            + " before it runs."
        )
    return None


async def save_settings(session: AsyncSession, value: dict[str, Any]) -> None:
    """Save the coding agents settings."""
    row = await session.get(Setting, SETTINGS_KEY) or Setting(key=SETTINGS_KEY)
    row.value = json.dumps(value)
    session.add(row)


def role_defaults(chat_aliases: list[str], chosen: dict[str, str]) -> dict[str, str]:
    """The alias for each role among those the key can use: the admin's
    choice, else the conventional alias, else the act alias."""
    out: dict[str, str] = {}
    for role in ("act", "plan", "fast"):
        for pick in (chosen.get(role), ROLE_ALIASES[role], out.get("act"), chat_aliases[0] if chat_aliases else ""):
            if pick and pick in chat_aliases:
                out[role] = pick
                break
        else:
            out[role] = ""
    return {r: out[r] for r in ROLES}


# ------------------------------------------------------------------ capabilities
def reset_cache() -> None:
    """Forget the cached gateway deployments (tests, and after model changes)."""
    _deployments.update(at=0.0, rows=[])


async def gateway_deployments() -> list[dict[str, Any]]:
    """The gateway's deployments with what it knows about each model
    (context window, tool calling, prices), cached for a minute."""
    if time.monotonic() - _deployments["at"] < DEPLOYMENTS_TTL:
        return _deployments["rows"]
    try:
        rows = await adapters().gateway.list_deployments()
    except (GatewayError, AttributeError):
        rows = _deployments["rows"]
    _deployments.update(at=time.monotonic(), rows=rows)
    return rows


def _per_mtok(v: Any) -> float | None:
    """A price per token as a price per million tokens."""
    try:
        return None if v is None else round(float(v) * 1e6, 4)
    except (TypeError, ValueError):
        return None


def _int(v: Any) -> int | None:
    """A positive int, or None."""
    try:
        return int(v) if v not in (None, "") and int(v) > 0 else None
    except (TypeError, ValueError):
        return None


def _flag(v: Any) -> bool | None:
    """A bool, or None when it isn't one."""
    return v if isinstance(v, bool) else None


def from_deployment(d: dict[str, Any]) -> dict[str, Any]:
    """What the gateway knows about a deployment's model: context window, output limit,
    tool calling, vision and prices.
    """
    info = d.get("model_info") or {}
    params = d.get("litellm_params") or {}
    return {
        "context_window": _int(info.get("max_input_tokens")) or _int(info.get("max_tokens")),
        "max_output_tokens": _int(info.get("max_output_tokens")),
        "tool_calling": _flag(info.get("supports_function_calling")),
        "vision": _flag(info.get("supports_vision")),
        "reasoning": _flag(info.get("supports_reasoning")),
        "input_cost_per_mtok": _per_mtok(params.get("input_cost_per_token", info.get("input_cost_per_token"))),
        "output_cost_per_mtok": _per_mtok(params.get("output_cost_per_token", info.get("output_cost_per_token"))),
    }


def from_model(m: Model) -> dict[str, Any]:
    """What Posterra set up itself: a vLLM model's context length, and tool
    calling when it runs with a tool-call parser."""
    s = m.settings or {}
    return {
        "context_window": _int(s.get("max_model_len")),
        "tool_calling": True if s.get("tool_parser") else None,
    }


def merge(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """What an alias can do across all its models: a call can land on any of
    them, so take the smallest window, a capability only if all have it, and
    the highest price."""
    out: dict[str, Any] = {}
    for f in NUMBERS:
        known = [p[f] for p in parts if p.get(f) is not None]
        out[f] = min(known) if known else None
    for f in FLAGS:
        known = [p.get(f) for p in parts]
        out[f] = False if False in known else True if known and all(v is True for v in known) else None
    for f in PRICES:
        known = [p[f] for p in parts if p.get(f) is not None]
        out[f] = max(known) if known else None
    return out


def alias_extras(a: Alias) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """An alias's capability overrides and its last agent check."""
    caps = a.capabilities or {}
    return dict(caps.get("set") or {}), caps.get("agent_check")


async def capabilities(session: AsyncSession, names: list[str]) -> dict[str, dict[str, Any]]:
    """Each alias's capabilities: an admin's settings first, then the last
    agent check (for tool calling), then what the gateway and the model
    servers know. None means unknown."""
    aliases = {a.name: a for a in (await session.scalars(select(Alias).where(Alias.name.in_(names)))).all()}
    models = {m.id: m for m in (await session.scalars(select(Model).options(selectinload(Model.server)))).all()}
    by_alias: dict[str, list[dict[str, Any]]] = {}
    for d in await gateway_deployments():
        by_alias.setdefault(str(d.get("model_name") or ""), []).append(d)
    out: dict[str, dict[str, Any]] = {}
    for name in names:
        a = aliases.get(name)
        if a is None:
            continue
        deployments = {
            str((d.get("model_info") or {}).get("posterra_model_id") or ""): d for d in by_alias.get(name, [])
        }
        parts = []
        for mid in a.model_ids or []:
            m = models.get(mid)
            if m is None or m.status != "ready":
                continue
            part = from_deployment(deployments[mid]) if mid in deployments else {}
            for k, v in from_model(m).items():
                if part.get(k) is None:
                    part[k] = v
            parts.append(part)
        caps = merge(parts)
        chosen, check = alias_extras(a)
        if check and "tool_calling" not in chosen and check.get("ok") is not None:
            caps["tool_calling"] = bool(check["ok"])
        for k, v in chosen.items():
            if k in CAPABILITIES:
                caps[k] = v
        out[name] = caps
    return out


# ------------------------------------------------------------------ callers
@dataclass(frozen=True)
class Client:
    """The coding agent calling the API, from its User-Agent: name and version."""

    name: str
    version: str


def parse_client(header: str) -> Client:
    """X-Posterra-Client: name/version, for example posterra-vscode/0.1.0."""
    name, _, version = (header or "").strip().partition("/")
    return Client(
        name=name if CLIENT_RE.match(name) else "unknown",
        version=version if VERSION_RE.match(version) else "",
    )


async def coding_key(session: AsyncSession, key: str) -> ApiKey | None:
    """The coding-tools key with this secret, in any state."""
    if not key.startswith("sk-"):
        return None
    return (
        await session.scalars(
            select(ApiKey).where(
                ApiKey.key_token == key_token(key), ApiKey.owner_type == "user", ApiKey.name == KEY_NAME
            )
        )
    ).first()


def key_problem(k: ApiKey | None) -> tuple[int, str] | None:
    """Why this key can't be used, as (HTTP status, message), or None."""
    if k is None:
        return 401, (
            "That isn't a Posterra coding-tools key. Request one in Posterra under My workspace, Access & requests."
        )
    if k.status == "blocked":
        return 403, "Your coding-tools key is switched off. Ask a platform admin about it."
    exp = aware(k.expires_at)
    if k.status != "active" or (exp and exp <= now()):
        return 401, (
            "Your coding-tools key has expired or was revoked. "
            "Request a new one in Posterra under My workspace, Access & requests."
        )
    return None


def lineage(k: ApiKey) -> str:
    """The id that stays the same across a key's rotations."""
    return k.lineage_id or k.id


async def check_in(session: AsyncSession, k: ApiKey, client: Client, *, checks: int = 0, denied: int = 0) -> None:
    """Note that this client is in use (for the agent inventory)."""
    rid = f"{lineage(k)}:{client.name}"[:200]
    row = await session.get(IdeClient, rid)
    if row is None:
        row = IdeClient(id=rid, key_lineage=lineage(k), user=k.owner, client=client.name, checks=0, denied=0)
        session.add(row)
    row.version = client.version or row.version
    row.user = k.owner
    row.last_seen = now()
    row.checks = (row.checks or 0) + checks
    row.denied = (row.denied or 0) + denied


# ------------------------------------------------------------------ agent check
PROBE_TOOL = {
    "type": "function",
    "function": {
        "name": "get_time",
        "description": "The current time in a time zone.",
        "parameters": {
            "type": "object",
            "properties": {"timezone": {"type": "string", "description": "An IANA time zone, like UTC"}},
            "required": ["timezone"],
        },
    },
}
PROBE_TIME = "14:05"


def _message(body: dict[str, Any]) -> dict[str, Any]:
    """The first choice's message from a chat completion."""
    return ((body.get("choices") or [{}])[0] or {}).get("message") or {}


async def agent_check(alias: str) -> dict[str, Any]:
    """Can this alias drive a coding agent? Two turns through the gateway, as
    a harness would make them: the model must call a tool with valid
    arguments, then use the tool's result in its answer."""
    gw = adapters().gateway
    meta = {"posterra_test": True, "tags": ["posterra-ide-agent-check"]}
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "You are checking tool use. Use the tools you are given."},
        {"role": "user", "content": "What time is it in UTC? Use the get_time tool."},
    ]
    steps: list[dict[str, Any]] = []
    started = time.monotonic()

    def done(ok: bool) -> dict[str, Any]:
        """The check's result with its steps and how long it took."""
        return {
            "ok": ok,
            "at": now().isoformat(),
            "latency_ms": round((time.monotonic() - started) * 1000),
            "steps": steps,
        }

    try:
        first, _ = await gw.chat(
            {"model": alias, "messages": messages, "tools": [PROBE_TOOL], "max_tokens": 1024, "metadata": meta}
        )
    except GatewayError as exc:
        steps.append({"name": "tool call", "ok": False, "detail": str(exc)[:300]})
        return done(False)
    msg = _message(first)
    calls = msg.get("tool_calls") or []
    call = next((c for c in calls if (c.get("function") or {}).get("name") == "get_time"), None)
    if call is None:
        said = str(msg.get("content") or "")[:200]
        steps.append(
            {
                "name": "tool call",
                "ok": False,
                "detail": f"No tool call. It answered: {said}" if said else "No tool call.",
            }
        )
        return done(False)
    try:
        args = json.loads((call.get("function") or {}).get("arguments") or "")
        valid = isinstance(args, dict) and isinstance(args.get("timezone"), str) and args["timezone"].strip() != ""
    except ValueError:
        valid = False
    if not valid:
        steps.append(
            {
                "name": "tool call",
                "ok": False,
                "detail": "It called the tool, but the arguments weren't valid JSON with a timezone.",
            }
        )
        return done(False)
    steps.append({"name": "tool call", "ok": True, "detail": "Called get_time with valid arguments."})
    messages += [
        {"role": "assistant", "content": msg.get("content") or None, "tool_calls": [call]},
        {
            "role": "tool",
            "tool_call_id": call.get("id") or "call_0",
            "content": json.dumps({"time": f"{PROBE_TIME} UTC"}),
        },
    ]
    try:
        second, _ = await gw.chat(
            {"model": alias, "messages": messages, "tools": [PROBE_TOOL], "max_tokens": 1024, "metadata": meta}
        )
    except GatewayError as exc:
        steps.append({"name": "tool result", "ok": False, "detail": str(exc)[:300]})
        return done(False)
    answer = str(_message(second).get("content") or "")
    used = PROBE_TIME in answer or "2:05" in answer
    steps.append(
        {
            "name": "tool result",
            "ok": used,
            "detail": "Used the tool's result in its answer."
            if used
            else f"Didn't use the tool's result: {answer[:200]}",
        }
    )
    return done(used)
