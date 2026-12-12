// A stand-in for Posterra's coding agents API, for local end-to-end tests only.
// /api/ide/config and /api/ide/actions/check behave like docs/ide-api.md;
// /v1/chat/completions forwards to the local LiteLLM (gpt-oss-120b); /mcp is a
// tiny MCP server with one read tool and one write tool.
// The upstream key comes from the environment and never reaches the client.
import http from "node:http";

const PORT = Number(process.env.PORT || 8787);
const KEY = "sk-test-posterra-e2e";
const UPSTREAM = process.env.UPSTREAM || "http://127.0.0.1:4000";
const UPSTREAM_KEY = process.env.UPSTREAM_KEY || "";
const state = { spent: 4.25, limit: 40, switchedOff: false, checks: [], calls: 0 };

const send = (res, status, body, headers = {}) => {
  res.writeHead(status, { "content-type": "application/json", ...headers });
  res.end(JSON.stringify(body));
};
const read = (req) => new Promise((r) => { let b = ""; req.on("data", (c) => (b += c)); req.on("end", () => r(b)); });

function config(host) {
  const base = `http://${host}`;
  const m = (alias, extra) => ({ alias, type: "chat", description: "", location: "local", context_window: 131072, max_output_tokens: null, tool_calling: true, vision: null, reasoning: true, input_cost_per_mtok: 3, output_cost_per_mtok: 15, agent_check: { ok: true, at: "2026-12-11T20:00:00Z" }, ...extra });
  return {
    version: 1, user: "dana",
    gateway: { url: base, openai_base_url: `${base}/v1`, mcp_url: `${base}/mcp` },
    models: [m("agent-default", {}), m("agent-reasoning", {}), m("agent-fast", { tool_calling: false, agent_check: { ok: false, at: null }, input_cost_per_mtok: 0, output_cost_per_mtok: 0 })],
    defaults: { plan: "agent-reasoning", act: "agent-default", fast: "agent-fast" },
    rules: "Write Python with type hints. Never commit or push from the agent.",
    actions: { check: true, url: `${base}/api/ide/actions/check`, fail: "open" },
    budget: { limit_usd: state.limit, period: "30d", spent_usd: Math.round(state.spent * 100) / 100, resets_at: "2027-01-01T00:00:00Z" },
    key: { hint: "sk-...-e2e", expires_at: null }, refresh_seconds: 15,
  };
}

const TOOLS = [
  { name: "tickets__find_ticket", title: "Find ticket (Jira)", description: "Look up a ticket by key [Jira]", inputSchema: { type: "object", properties: { key: { type: "string" } }, required: ["key"] }, annotations: { readOnlyHint: true } },
  { name: "tickets__add_comment", title: "Add comment (Jira)", description: "Comment on a ticket [Jira, makes changes]", inputSchema: { type: "object", properties: { key: { type: "string" }, text: { type: "string" } }, required: ["key", "text"] }, annotations: { readOnlyHint: false } },
];

http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://${req.headers.host}`);
  if (url.pathname === "/_state") {
    if (req.method === "POST") Object.assign(state, JSON.parse((await read(req)) || "{}"));
    return send(res, 200, state);
  }
  if ((req.headers.authorization || "") !== `Bearer ${KEY}`) return send(res, 401, { detail: "That isn't a Posterra coding-tools key." });
  if (state.switchedOff) return send(res, 403, { detail: "This key is switched off in Posterra's agent inventory." });
  if (url.pathname === "/api/ide/config") return send(res, 200, config(req.headers.host));
  if (url.pathname === "/api/ide/actions/check") {
    const a = JSON.parse(await read(req));
    const deny = a.kind === "command" && /git\s+push\s+.*--force|rm\s+-rf\s+\/(\s|$)|\b(pip3?|uv\s+pip|npm|yarn|pnpm)\s+(install|add)\b/.test(a.command || "");
    state.checks.push({ ...a, decision: deny ? "deny" : "allow", client: req.headers["x-posterra-client"] });
    return send(res, 200, { decision: deny ? "deny" : "allow", reasons: deny ? ["ide-risky-commands: install packages through the internal mirror request, and never force push or delete the root folder."] : [], id: state.checks.length });
  }
  if (url.pathname === "/mcp") {
    const msg = JSON.parse(await read(req));
    if (msg.id === undefined) { res.writeHead(202); return res.end(); }
    if (msg.method === "initialize") return send(res, 200, { jsonrpc: "2.0", id: msg.id, result: { protocolVersion: "2025-06-18", capabilities: { tools: {} }, serverInfo: { name: "hub", version: "1" } } });
    if (msg.method === "tools/list") return send(res, 200, { jsonrpc: "2.0", id: msg.id, result: { tools: TOOLS } });
    if (msg.method === "tools/call") {
      const text = msg.params.name === "tickets__find_ticket" ? `PAY-142: "Totals are wrong when a discount is applied". Reporter: lee. Status: In progress. Notes: apply the discount before tax, not after.` : "Comment added.";
      return send(res, 200, { jsonrpc: "2.0", id: msg.id, result: { content: [{ type: "text", text }] } });
    }
    return send(res, 200, { jsonrpc: "2.0", id: msg.id, error: { code: -32601, message: "Method not found" } });
  }
  if (url.pathname === "/v1/chat/completions") {
    const body = JSON.parse(await read(req));
    state.calls++;
    body.model = "gpt-oss-120b";
    const up = await fetch(`${UPSTREAM}/v1/chat/completions`, { method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${UPSTREAM_KEY}` }, body: JSON.stringify(body) });
    res.writeHead(up.status, { "content-type": up.headers.get("content-type") || "application/json" });
    const reader = up.body.getReader();
    for (;;) { const { value, done } = await reader.read(); if (done) break; res.write(value); }
    // Spend moves the way the gateway would report it.
    state.spent += 0.05;
    return res.end();
  }
  send(res, 404, { detail: "Not found" });
}).listen(PORT, "127.0.0.1", () => console.log(`fake Posterra on http://127.0.0.1:${PORT}`));
