"""Evaluate Posterra's Rego policies.

Each policy is a Rego (v1) module that Posterra places in its own package,
`posterra.policies.<name>` when live and `posterra.drafts.<name>` while it's tried
out, and that defines any of:

    deny contains reason if { ... }    # block the call, with a reason
    redact contains entity if { ... }  # replace these detected types in the text

In a cluster, policies run on an Open Policy Agent server (a sidecar of the
Platform API, POSTERRA_OPA_URL); Posterra pushes the modules to it through OPA's REST
API. Without one (development and tests), the same modules run in-process on
rego-cpp, in a worker process so a crash there can't take the API down.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import multiprocessing
import re
import secrets
from typing import Any

import httpx

PREFIX = "posterra/"
MAIN = """package posterra.main

import rego.v1

result[id] := {"deny": object.get(p, "deny", set()), "redact": object.get(p, "redact", set())} if {
\tsome id, p in data.posterra.policies
}
"""


class PolicyError(RuntimeError):
    """A policy that doesn't compile, or an evaluator that can't be reached."""


class NotLoaded(PolicyError):
    """The evaluator lost the live policies (an OPA restart) and needs them again."""


def package_name(policy_id: str) -> str:
    """A Rego package name from a policy id."""
    return re.sub(r"[^a-z0-9_]", "_", policy_id.lower())


def module(policy_id: str, body: str, live: bool = True, suffix: str = "") -> str:
    """The full module for a policy body: Posterra owns the package line."""
    lines = [
        ln
        for ln in body.replace("\r\n", "\n").split("\n")
        if not re.match(r"^\s*package\s", ln) and not re.match(r"^\s*import\s+rego\.v1\s*$", ln)
    ]
    pkg = f"posterra.{'policies' if live else 'drafts'}.{package_name(policy_id)}{suffix}"
    return f"package {pkg}\n\nimport rego.v1\n\n" + "\n".join(lines).strip() + "\n"


def _result(raw: Any) -> dict[str, dict[str, list[str]]]:
    """Decisions by policy id (deny, redact and flag reasons, sorted) from raw
    evaluation output.
    """
    out: dict[str, dict[str, list[str]]] = {}
    for pid, v in (raw or {}).items():
        v = v if isinstance(v, dict) else {}
        out[pid] = {
            "deny": sorted(str(x) for x in v.get("deny") or []),
            "redact": sorted(str(x) for x in v.get("redact") or []),
        }
    return out


# --------------------------------------------------------------- rego-cpp
def _rc_eval(modules: dict[str, str], query: str, inputs: list[Any]) -> list[Any]:
    """Runs in the worker process."""
    from regopy import Interpreter

    rego = Interpreter()
    for name, text in modules.items():
        rego.add_module(name, text)
    out = []
    for inp in inputs:
        rego.set_input_term(json.dumps(inp))
        res = rego.query(f"x = {query}")
        if res.results:
            out.append(res.results[0].bindings.get("x"))
        elif "error" in str(res).lower():
            raise RuntimeError(str(res)[:2000])
        else:
            out.append(None)
    return out


def _rc_check(name: str, text: str) -> str:
    """Compile one module with rego-cpp (regopy): the error text, or an empty string
    when it compiles. Runs in the worker process.
    """
    from regopy import Interpreter

    rego = Interpreter()
    try:
        rego.add_module(name, text)
        res = rego.query("x = data")
    except Exception as exc:  # regopy raises its own RegoError
        return str(exc)
    s = str(res)
    return s if not res.results and "rror" in s else ""


class RegoCpp:
    """In-process evaluator for development and tests."""

    def __init__(self) -> None:
        self.modules: dict[str, str] = {"main": MAIN}
        self._pool: concurrent.futures.ProcessPoolExecutor | None = None

    def _executor(self) -> concurrent.futures.ProcessPoolExecutor:
        """The single worker process the embedded evaluator runs in, started with
        forkserver because forking a threaded server isn't safe.
        """
        if self._pool is None:
            # forkserver: forking a multi-threaded server process isn't safe.
            ctx = multiprocessing.get_context("forkserver")
            self._pool = concurrent.futures.ProcessPoolExecutor(max_workers=1, mp_context=ctx)
        return self._pool

    async def _run(self, fn: Any, *args: Any) -> Any:
        """Run an evaluator function in the worker process. A crashed worker is
        replaced on the next call and reported as PolicyError.
        """
        try:
            return await asyncio.get_running_loop().run_in_executor(self._executor(), fn, *args)
        except concurrent.futures.process.BrokenProcessPool as exc:
            self._pool = None
            raise PolicyError("The policy evaluator stopped while running these policies.") from exc
        except RuntimeError as exc:
            raise PolicyError(str(exc)) from exc

    async def load(self, live: dict[str, str]) -> None:
        """Hold the live policies (and the main module that combines them) for
        evaluation.
        """
        self.modules = {"main": MAIN, **{f"policy-{k}": module(k, v) for k, v in live.items()}}

    async def check(self, policy_id: str, body: str) -> str:
        """Whether a draft compiles; the error text, or an empty string."""
        return await self._run(_rc_check, policy_id, module(policy_id, body, live=False))

    async def evaluate(self, inp: dict[str, Any]) -> dict[str, dict[str, list[str]]]:
        """Decisions of every live policy on one input; nothing when no policy is live."""
        if len(self.modules) == 1:
            return {}
        [raw] = await self._run(_rc_eval, self.modules, "data.posterra.main.result", [inp])
        return _result(raw)

    async def try_draft(self, policy_id: str, body: str, inputs: list[dict[str, Any]]) -> list[dict[str, list[str]]]:
        """A draft's decisions on each input, without making it live (try and replay)."""
        mods = {"draft": module(policy_id, body, live=False)}
        raws = await self._run(_rc_eval, mods, f"data.posterra.drafts.{package_name(policy_id)}", inputs)
        return [_result({"d": r or {}})["d"] for r in raws]

    async def close(self) -> None:
        """Stop the worker process."""
        if self._pool:
            self._pool.shutdown(cancel_futures=True)
            self._pool = None


# --------------------------------------------------------------- OPA server
class Opa:
    """An Open Policy Agent server, managed through its REST API."""

    def __init__(self, url: str, transport: httpx.AsyncBaseTransport | None = None):
        self.url = url.rstrip("/")
        self.client = httpx.AsyncClient(base_url=self.url, timeout=10, transport=transport)

    async def _put(self, pid: str, text: str) -> str:
        """Upload a module to OPA. An empty string when OPA took it, else OPA's compile
        error.
        """
        try:
            r = await self.client.put(f"/v1/policies/{pid}", content=text, headers={"Content-Type": "text/plain"})
        except httpx.HTTPError as exc:
            raise PolicyError(f"Couldn't reach the policy engine (OPA) at {self.url}.") from exc
        if r.status_code == 200:
            return ""
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        errs = body.get("errors") or []
        detail = (
            "; ".join(f"line {(e.get('location') or {}).get('row', '?')}: {e.get('message', '')}" for e in errs)
            or body.get("message")
            or r.text[:500]
        )
        return detail or f"OPA answered {r.status_code}."

    async def _delete(self, pid: str) -> None:
        """Remove a module from OPA, ignoring errors."""
        try:
            await self.client.delete(f"/v1/policies/{pid}")
        except httpx.HTTPError:
            pass

    async def load(self, live: dict[str, str]) -> None:
        """Make OPA's Posterra modules match the live policies: upload new and changed
        ones, delete the rest.
        """
        want = {PREFIX + "main": MAIN, **{f"{PREFIX}policies/{k}": module(k, v) for k, v in live.items()}}
        try:
            have = {p["id"] for p in (await self.client.get("/v1/policies")).json().get("result", [])}
        except (httpx.HTTPError, ValueError) as exc:
            raise PolicyError(f"Couldn't reach the policy engine (OPA) at {self.url}.") from exc
        for pid in sorted(have):
            if pid.startswith(PREFIX + "policies/") and pid not in want:
                await self._delete(pid)
        for pid, text in want.items():
            err = await self._put(pid, text)
            if err:
                raise PolicyError(f"OPA refused {pid}: {err}")

    async def check(self, policy_id: str, body: str) -> str:
        """Whether a draft compiles: upload it under a check id, then remove it."""
        pid = f"{PREFIX}check/{package_name(policy_id)}"
        err = await self._put(pid, module(policy_id, body, live=False))
        await self._delete(pid)
        return err

    async def _query(self, path: str, inp: Any) -> Any:
        """Query a data path in OPA with an input."""
        try:
            r = await self.client.post(f"/v1/data/{path}", json={"input": inp})
        except httpx.HTTPError as exc:
            raise PolicyError(f"Couldn't reach the policy engine (OPA) at {self.url}.") from exc
        if r.status_code != 200:
            raise PolicyError(f"OPA answered {r.status_code}: {r.text[:500]}")
        return r.json().get("result")

    async def evaluate(self, inp: dict[str, Any]) -> dict[str, dict[str, list[str]]]:
        """Decisions of every live policy on one input. NotLoaded when OPA restarted
        and lost Posterra's modules, so the caller can load them again.
        """
        raw = await self._query("posterra/main/result", inp)
        if raw is None:
            # Posterra's modules aren't there: OPA restarted and lost them.
            raise NotLoaded("The policy engine (OPA) has no policies loaded.")
        return _result(raw)

    async def try_draft(self, policy_id: str, body: str, inputs: list[dict[str, Any]]) -> list[dict[str, list[str]]]:
        # A package of its own per run, so a try and a replay of the same policy can't collide.
        """A draft's decisions on each input in one OPA query, under a package of its
        own per run so a try and a replay never collide. The draft is removed
        afterwards.
        """
        tag = "_" + secrets.token_hex(4)
        pkg = package_name(policy_id) + tag
        pid = f"{PREFIX}drafts/{pkg}"
        # One query for a whole batch: OPA evaluates the draft against each record.
        batch = (
            f"package posterra.replay.{pkg}\n\nimport rego.v1\n\n"
            f"results := [r |\n\tsome rec in input.records\n"
            f'\td := object.get(data.posterra.drafts.{pkg}, "deny", set()) with input as rec\n'
            f'\tx := object.get(data.posterra.drafts.{pkg}, "redact", set()) with input as rec\n'
            f'\tr := {{"deny": d, "redact": x}}\n]\n'
        )
        for p, text in ((pid, module(policy_id, body, live=False, suffix=tag)), (f"{PREFIX}replay/{pkg}", batch)):
            err = await self._put(p, text)
            if err:
                raise PolicyError(err)
        try:
            out: list[dict[str, list[str]]] = []
            for i in range(0, len(inputs), 500):
                chunk = inputs[i : i + 500]
                res = await self._query(f"posterra/replay/{pkg}/results", {"records": chunk}) or []
                if len(res) != len(chunk):
                    raise PolicyError("OPA didn't return a decision for every record.")
                out += [_result({"d": r})["d"] for r in res]
            return out
        finally:
            await self._delete(f"{PREFIX}replay/{pkg}")
            await self._delete(pid)

    async def close(self) -> None:
        """Close the HTTP client."""
        await self.client.aclose()


# --------------------------------------------------------------- templates
TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "block-secrets",
        "name": "Block secrets",
        "description": (
            "Stop any model call, connector action or coding-agent action that contains an API key, "
            "token, private key or password."
        ),
        "points": ["connector", "gateway", "ide"],
        "rego": """# input.detections.secrets counts each kind of secret found in the request.
deny contains sprintf("contains a secret (%s)", [kind]) if {
\tsome kind, n in input.detections.secrets
\tn > 0
}
""",
    },
    {
        "id": "no-personal-data-to-cloud",
        "name": "No personal data to cloud models",
        "description": (
            "Replace email addresses, phone numbers, card numbers and other personal data before a call "
            "leaves for a cloud model. Local models get the text as it is."
        ),
        "points": ["gateway"],
        "rego": """# Types: EMAIL_ADDRESS, PHONE_NUMBER, CREDIT_CARD, IBAN_CODE, US_SSN, IP_ADDRESS
redact contains kind if {
\tinput.model_location == "cloud"
\tsome kind, n in input.detections.pii
\tn > 0
}
""",
    },
    {
        "id": "block-jailbreaks",
        "name": "Block jailbreak attempts",
        "description": "Stop calls that look like attempts to override the model's instructions.",
        "points": ["gateway"],
        "rego": """# input.detections.jailbreak.score is 0 to 1; signals lists what matched.
deny contains sprintf("looks like a jailbreak attempt (%s)", [concat(", ", input.detections.jailbreak.signals)]) if {
\tinput.detections.jailbreak.score >= 0.7
}
""",
    },
    {
        "id": "card-numbers-never",
        "name": "Never send card numbers",
        "description": "Stop calls with payment card numbers, to any model.",
        "points": ["gateway"],
        "rego": """deny contains "contains a payment card number" if {
\tinput.detections.pii.CREDIT_CARD > 0
}
""",
    },
    {
        "id": "models-by-workspace",
        "name": "Models allowed per workspace",
        "description": "Only let listed workspaces use listed model aliases. Edit the list.",
        "points": ["gateway"],
        "rego": """allowed := {
\t"interns": {"agent-fast"},
}

deny contains sprintf("%s can't use %s", [input.workspace, input.model]) if {
\tsome workspace, models in allowed
\tworkspace == input.workspace
\tnot input.model in models
}
""",
    },
    {
        "id": "mcp-read-only",
        "name": "MCP clients can only read",
        "description": (
            "Let Claude Desktop, Cursor and other MCP clients look things up through Posterra's connections, "
            "but not change anything. Studio agents are not affected."
        ),
        "points": ["connector"],
        "rego": """# input.via: flow (Studio agent), mcp (an MCP client) or console
deny contains sprintf("MCP clients can't run %s on %s", [input.action, input.connection]) if {
	input.via == "mcp"
	input.access == "write"
}
""",
    },
    {
        "id": "no-writes-from-draft-agents",
        "name": "Draft agents can't make changes",
        "description": "Only published Studio agents may run actions that change data, on every connection.",
        "points": ["connector"],
        "rego": """deny contains sprintf("publish the agent before it runs %s", [input.action]) if {
	input.via == "flow"
	input.agent_stage == "draft"
	input.access == "write"
}
""",
    },
    {
        "id": "connections-by-workspace",
        "name": "Connector writes allowed per workspace",
        "description": "Only let listed workspaces make changes through listed connector types. Edit the list.",
        "points": ["connector"],
        "rego": """# Connector types: salesforce, servicenow, workday, microsoft-graph, rest, mcp
allowed := {
	"sales": {"salesforce"},
	"it": {"servicenow", "microsoft-graph"},
}

deny contains sprintf("%s can't make changes in %s", [input.workspace, input.connector]) if {
	input.access == "write"
	some workspace, connectors in allowed
	workspace == input.workspace
	not input.connector in connectors
}
""",
    },
    {
        "id": "ide-risky-commands",
        "name": "Coding agents: no risky commands",
        "description": (
            "Stop coding agents from force-pushing, deleting from the root or home folder, piping downloads "
            "into a shell, or changing cloud resources. Edit the list."
        ),
        "points": ["ide"],
        "rego": """# input.kind: command, read, write, mcp, fetch or browser. input.command is the full command line.
risky := {
	"force-pushes to git": `git\\s+push\\s+.*(--force|-f\\b)`,
	"deletes from the root or home folder": `rm\\s+-[a-zA-Z]*r[a-zA-Z]*f?\\s+(/|~|\\$HOME)(\\s|$)`,
	"runs a downloaded script": `(curl|wget)[^|]*\\|\\s*(sudo\\s+)?(ba|z)?sh`,
	"changes cloud resources": `\\b(terraform\\s+(apply|destroy)|kubectl\\s+delete|aws\\s+\\S+\\s+delete)`,
}

deny contains sprintf("this command %s", [what]) if {
	input.kind == "command"
	some what, pattern in risky
	regex.match(pattern, input.command)
}
""",
    },
    {
        "id": "ide-stay-in-workspace",
        "name": "Coding agents: stay in the workspace",
        "description": "Coding agents may only write files inside the folder the developer opened.",
        "points": ["ide"],
        "rego": """deny contains sprintf("writes outside the workspace (%s)", [input.path]) if {
	input.kind == "write"
	input.outside_workspace
}
""",
    },
    {
        "id": "ide-mcp-allowed-tools",
        "name": "Coding agents: approved MCP servers only",
        "description": "Coding agents may only call tools on the listed MCP servers. Edit the list.",
        "points": ["ide"],
        "rego": """# input.tool is server/tool, for example posterra/servicenow.search_incidents
allowed := {"posterra", "github"}

deny contains sprintf("%s isn't an approved MCP server", [server]) if {
	input.kind == "mcp"
	server := split(input.tool, "/")[0]
	not server in allowed
}
""",
    },
    {
        "id": "blank",
        "name": "Blank policy",
        "description": "Start from nothing.",
        "points": ["gateway"],
        "rego": """# input: point (gateway|connector|ide), user, workspace, key, agent, text,
# detections {pii, secrets, jailbreak {score, signals}}
# gateway: model, model_location (local|cloud), providers, call_type
# connector: connection, connector, action, access (read|write),
#   via (flow|mcp|console), agent_stage (published|draft)
# ide: kind (command|read|write|mcp|fetch|browser), command, path,
#   outside_workspace, tool (server/tool), url, client
deny contains "reason" if {
\tfalse
}
""",
    },
]

INPUT_EXAMPLE = {
    "point": "gateway",
    "user": "dana",
    "workspace": "sales",
    "key": "sales-assistant",
    "agent": "Quote helper",
    "model": "agent-default",
    "model_location": "cloud",
    "providers": ["anthropic"],
    "call_type": "acompletion",
    "text": "Draft a reply to jane@example.com about her order.",
    "detections": {"pii": {"EMAIL_ADDRESS": 1}, "secrets": {}, "jailbreak": {"score": 0.0, "signals": []}},
}

CONNECTOR_EXAMPLE = {
    "point": "connector",
    "user": "",
    "workspace": "sales",
    "key": "",
    "agent": "Quote helper",
    "model": "",
    "model_location": "",
    "providers": [],
    "call_type": "",
    "connection": "salesforce-prod",
    "connector": "salesforce",
    "action": "update_record",
    "access": "write",
    "via": "flow",
    "agent_stage": "published",
    "text": '{"object": "Opportunity", "id": "006xx0000001", "fields": {"StageName": "Closed Won"}}',
    "detections": {"pii": {}, "secrets": {}, "jailbreak": {"score": 0.0, "signals": []}},
}

IDE_EXAMPLE = {
    "point": "ide",
    "user": "dana",
    "workspace": "payments-service",
    "key": "",
    "agent": "",
    "model": "",
    "model_location": "",
    "providers": [],
    "call_type": "",
    "kind": "command",
    "command": "git push --force origin main",
    "path": "",
    "outside_workspace": False,
    "tool": "",
    "url": "",
    "client": "claude-code-hook",
    "level": "standard",
    "auto": False,
    "text": "git push --force origin main",
    "detections": {"pii": {}, "secrets": {}, "jailbreak": {"score": 0.0, "signals": []}},
}
