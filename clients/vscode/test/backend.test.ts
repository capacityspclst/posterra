// Tests for organisation mode's backend: setup, model calls, policy checks,
// spend and Connector Hub tools.

import assert from "node:assert/strict";
import { test } from "node:test";
import { organisationBackend, ReportedSpend } from "../src/backend/organisation";
import type { Setup } from "../src/backend/types";
import type { McpTool } from "../src/mcp";

const THRESHOLDS = [50, 75, 90] as const;

const SETUP: Setup = {
  version: 1,
  user: "dana",
  gateway: { url: "https://gw.example", openai_base_url: "https://gw.example/v1", mcp_url: "https://hub.example/mcp" },
  models: [],
  defaults: { plan: "agent-default", act: "agent-default", fast: "agent-default" },
  rules: "",
  actions: { check: true, url: "", fail: "open" },
  budget: { limit_usd: 40, period: "30d", spent_usd: 10, resets_at: null },
  key: { hint: "sk-...6789", expires_at: null },
  refresh_seconds: 60,
};

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function backend(opts: { key?: string; connectors?: boolean; mcp?: Parameters<typeof organisationBackend>[0]["mcp"] } = {}) {
  const calls: { url: string; init: RequestInit }[] = [];
  const fetcher = (async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    if (url.endsWith("/api/ide/config")) return json(SETUP);
    if (url.endsWith("/api/ide/actions/check")) return json({ decision: "deny", reasons: ["No force pushes"] });
    if (url.endsWith("/chat/completions")) {
      return json({ choices: [{ message: { content: "Hello" }, finish_reason: "stop" }], usage: { prompt_tokens: 3, completion_tokens: 1 } });
    }
    return new Response("not found", { status: 404 });
  }) as unknown as typeof fetch;
  const b = organisationBackend({
    url: () => "gw.example/v1",
    key: async () => ("key" in opts ? opts.key : "sk-dev"),
    version: "0.1.1",
    connectors: () => opts.connectors ?? true,
    fetcher,
    mcp: opts.mcp,
  });
  return { b, calls };
}

test("the spend badge adds this window's estimate to Posterra's figure until Posterra reports again", () => {
  const spend = new ReportedSpend();
  assert.equal(spend.view(null, THRESHOLDS).level, "unknown");
  spend.update(SETUP);
  spend.add(2);
  assert.equal(spend.view(SETUP, THRESHOLDS).spent, 12);
  // the same report again: Posterra hasn't caught up, keep the estimate
  spend.update(SETUP);
  assert.equal(spend.view(SETUP, THRESHOLDS).spent, 12);
  // a new report includes the calls, so the estimate starts again
  const later = { ...SETUP, budget: { ...SETUP.budget, spent_usd: 12.5 } };
  spend.update(later);
  assert.equal(spend.view(later, THRESHOLDS).spent, 12.5);
});

test("organisation mode reads its setup from Posterra and calls models through the gateway", async () => {
  const { b, calls } = backend();
  assert.equal(b.kind, "organisation");
  // no model calls before the setup says where the gateway is
  await assert.rejects(b.models.chat({ model: "agent-default", messages: [], tools: [] }), { kind: "auth" });
  const setup = await b.setup.load();
  assert.equal(setup.user, "dana");
  // the /v1 the developer typed is dropped from the setup address (PR #66)
  assert.equal(calls[0].url, "https://gw.example/api/ide/config");
  const turn = await b.models.chat({ model: "agent-default", messages: [{ role: "user", content: "hi" }], tools: [] });
  assert.equal(turn.content, "Hello");
  const call = calls[calls.length - 1];
  assert.equal(call.url, "https://gw.example/v1/chat/completions");
  const headers = call.init.headers as Record<string, string>;
  assert.equal(headers.Authorization, "Bearer sk-dev");
  assert.equal(headers["X-Posterra-Client"], "posterra-vscode/0.1.1");
});

test("organisation mode needs a key for model calls", async () => {
  const { b } = backend({ key: undefined });
  await assert.rejects(b.setup.load(), { kind: "signed-out" });
  await assert.rejects(b.models.chat({ model: "agent-default", messages: [], tools: [] }), { kind: "auth" });
});

test("organisation mode asks Posterra's policies before acting", async () => {
  const { b, calls } = backend();
  const r = await b.checks.check({ kind: "command", command: "git push --force" }, "open");
  assert.deepEqual(r, { decision: "deny", reasons: ["No force pushes"] });
  assert.equal(calls[0].url, "https://gw.example/api/ide/actions/check");
  assert.equal(JSON.parse(String(calls[0].init.body)).command, "git push --force");
});

test("Connector Hub tools load when wanted, and their absence never stops coding", async () => {
  const tool: McpTool = { name: "jira__search", description: "Search Jira", inputSchema: { type: "object" } };
  const seen: string[] = [];
  const mcp = (url: string, key: string, client: string) => {
    seen.push(`${url} ${key} ${client}`);
    return { listTools: async () => [tool], callTool: async (name: string) => ({ text: `ran ${name}`, isError: false }) };
  };
  const on = await backend({ mcp }).b.tools.load(SETUP);
  assert.equal(on?.tools[0].name, "jira__search");
  assert.deepEqual(await on?.call("jira__search", {}), { text: "ran jira__search", isError: false });
  assert.deepEqual(seen, ["https://hub.example/mcp sk-dev posterra-vscode/0.1.1"]);

  assert.equal(await backend({ connectors: false, mcp }).b.tools.load(SETUP), null);
  assert.equal(await backend({ mcp }).b.tools.load({ ...SETUP, gateway: { ...SETUP.gateway, mcp_url: "" } }), null);
  const broken = () => ({ listTools: async () => Promise.reject(new Error("down")), callTool: async () => ({ text: "", isError: true }) });
  assert.equal(await backend({ mcp: broken }).b.tools.load(SETUP), null);
  const empty = () => ({ listTools: async () => [], callTool: async () => ({ text: "", isError: true }) });
  assert.equal(await backend({ mcp: empty }).b.tools.load(SETUP), null);
});
