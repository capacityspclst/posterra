// Tests for the Posterra client: addresses, config, errors, action checks
// and their fail mode, and Connector Hub tools.

import assert from "node:assert/strict";
import { test } from "node:test";
import { McpClient, hubToolName } from "../src/mcp";
import { exchangeSignInCode, normalizeUrl, parseSignInLink, Posterra } from "../src/posterra";

type Handler = (url: string, init: RequestInit) => Response | Promise<Response>;

function client(handler: Handler, key: string | undefined = "sk-dev", url = "https://gw.example") {
  const calls: { url: string; init: RequestInit }[] = [];
  const fetcher = (async (u: string, init: RequestInit) => {
    calls.push({ url: u, init });
    return handler(u, init);
  }) as unknown as typeof fetch;
  return { api: new Posterra(() => url, () => Promise.resolve(key), "0.1.0", fetcher), calls };
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const CONFIG = {
  version: 1,
  user: "dana",
  gateway: { url: "https://gw.example", openai_base_url: "https://gw.example/v1", mcp_url: "https://hub.example/mcp" },
  models: [],
  defaults: { plan: "agent-default", act: "agent-default", fast: "agent-default" },
  rules: "",
  actions: { check: true, url: "", fail: "open" },
  budget: { limit_usd: 40, period: "30d", spent_usd: 4.25, resets_at: null },
  key: { hint: "sk-...6789", expires_at: null },
  refresh_seconds: 60,
};

test("gateway addresses are cleaned up", () => {
  assert.equal(normalizeUrl("gw.example.com/"), "https://gw.example.com");
  assert.equal(normalizeUrl(" http://10.0.0.5:4000// "), "http://10.0.0.5:4000");
  assert.equal(normalizeUrl("https://user:pw@gw.example"), "");
  assert.equal(normalizeUrl(""), "");
  // the OpenAI base URL other tools use, or the config URL, still find the gateway
  assert.equal(normalizeUrl("http://gateway.example/v1"), "http://gateway.example");
  assert.equal(normalizeUrl("https://gw.example/v1/"), "https://gw.example");
  assert.equal(normalizeUrl("https://gw.example/api/ide/config"), "https://gw.example");
  assert.equal(normalizeUrl("https://example.com/posterra/v1"), "https://example.com/posterra");
  assert.equal(normalizeUrl("not a url at all"), "");
});

test("config is read with the key and the client name", async () => {
  const { api, calls } = client(() => json(CONFIG));
  const cfg = await api.config();
  assert.equal(cfg.user, "dana");
  assert.equal(calls[0].url, "https://gw.example/api/ide/config");
  const h = calls[0].init.headers as Record<string, string>;
  assert.equal(h.Authorization, "Bearer sk-dev");
  assert.equal(h["X-Posterra-Client"], "posterra-vscode/0.1.0");
});

test("a switched-off key, a bad key and an old Posterra each say what to do", async () => {
  await assert.rejects(client(() => json({ detail: "This key is switched off." }, 403)).api.config(), (e: Error & { kind?: string }) => e.kind === "switched-off" && /switched off/.test(e.message));
  await assert.rejects(client(() => json({ detail: "That isn't a Posterra coding-tools key" }, 401)).api.config(), (e: Error & { kind?: string }) => e.kind === "unauthorized");
  await assert.rejects(client(() => new Response("nope", { status: 404 })).api.config(), /upgrade Posterra/);
  await assert.rejects(client(() => json({ hello: 1 })).api.config(), /wasn't a coding agent setup/);
  await assert.rejects(client(() => json(CONFIG), "").api.config(), (e: Error & { kind?: string }) => e.kind === "signed-out");
  await assert.rejects(
    client(() => {
      throw new TypeError("fetch failed");
    }).api.config(),
    (e: Error & { kind?: string }) => e.kind === "offline" && /couldn't be reached/.test(e.message),
  );
});

test("action checks pass Posterra's decision through", async () => {
  const { api, calls } = client(() => json({ decision: "deny", reasons: ["No force pushes"], id: 7 }));
  const r = await api.check({ kind: "command", command: "git push --force", workspace: "ws" }, "open");
  assert.deepEqual(r, { decision: "deny", reasons: ["No force pushes"] });
  assert.equal(calls[0].url, "https://gw.example/api/ide/actions/check");
  assert.deepEqual(JSON.parse(String(calls[0].init.body)), { kind: "command", command: "git push --force", workspace: "ws" });
});

test("when Posterra can't answer a check, the fail mode decides", async () => {
  const down = () => json({ detail: "Posterra couldn't check this action: engine down" }, 503);
  const open = await client(down).api.check({ kind: "command", command: "ls" }, "open");
  assert.equal(open.decision, "allow");
  assert.equal(open.unavailable, true);
  const closed = await client(down).api.check({ kind: "command", command: "ls" }, "closed");
  assert.equal(closed.decision, "deny");
  assert.match(closed.reasons[0], /stops agents/);
  const offline = await client(() => {
    throw new TypeError("fetch failed");
  }).api.check({ kind: "read", path: "a" }, "closed");
  assert.equal(offline.decision, "deny");
});

test("a switched-off key during a check stops the agent rather than following the fail mode", async () => {
  await assert.rejects(client(() => json({ detail: "switched off" }, 403)).api.check({ kind: "command", command: "ls" }, "open"), (e: Error & { kind?: string }) => e.kind === "switched-off");
});

test("the Connector Hub client lists and calls tools, with JSON or SSE answers", async () => {
  const methods: string[] = [];
  const fetcher = (async (_u: string, init: RequestInit) => {
    const msg = JSON.parse(String(init.body));
    methods.push(msg.method);
    assert.equal((init.headers as Record<string, string>).Authorization, "Bearer sk-dev");
    if (msg.method === "initialize") return json({ jsonrpc: "2.0", id: msg.id, result: { protocolVersion: "2025-06-18" } });
    if (msg.method === "notifications/initialized") return new Response(null, { status: 202 });
    if (msg.method === "tools/list") {
      return json({ jsonrpc: "2.0", id: msg.id, result: { tools: [{ name: "crm__find_account", annotations: { readOnlyHint: true } }] } });
    }
    const body = `event: message\ndata: ${JSON.stringify({ jsonrpc: "2.0", id: msg.id, result: { content: [{ type: "text", text: "Acme Ltd" }] } })}\n\n`;
    return new Response(body, { headers: { "content-type": "text/event-stream" } });
  }) as unknown as typeof fetch;
  const hub = new McpClient("https://hub.example/mcp", "sk-dev", "posterra-vscode/0.1.0", fetcher);
  const tools = await hub.listTools();
  assert.equal(tools[0].name, "crm__find_account");
  const r = await hub.callTool("crm__find_account", { name: "Acme" });
  assert.deepEqual(r, { text: "Acme Ltd", isError: false });
  assert.deepEqual(methods, ["initialize", "notifications/initialized", "tools/list", "tools/call"]);
  assert.equal(hubToolName("crm.find account"), "hub__crm_find_account");
  assert.equal(hubToolName("x".repeat(100)).length, 64);
});

// ------------------------------------------------------------ Open in VS Code

const CODE = "Abc_def-0123456789xyzABCDEFGHIJKLMNOPQRSTU";

test("an Open in VS Code link gives the gateway, the account and the one-time code", () => {
  const q = `gateway=${encodeURIComponent("https://gateway.example.com/")}&user=dana&code=${CODE}`;
  const want = { gateway: "https://gateway.example.com", user: "dana", code: CODE };
  assert.deepEqual(parseSignInLink("/sign-in", q), want);
  assert.deepEqual(parseSignInLink("/sign-in/", q), want);
});

test("links that aren't a whole sign-in link are refused", () => {
  const bad = (path: string, query: string) => "problem" in parseSignInLink(path, query);
  assert.ok(bad("/other", `gateway=https://gw.example&user=dana&code=${CODE}`));
  assert.ok(bad("/sign-in", `user=dana&code=${CODE}`));
  assert.ok(bad("/sign-in", "gateway=https://gw.example&user=dana"));
  assert.ok(bad("/sign-in", `gateway=https://gw.example&code=${CODE}`));
  assert.ok(bad("/sign-in", `gateway=https://gw.example&user=da%0Ana&code=${CODE}`));
  assert.ok(bad("/sign-in", "gateway=https://gw.example&user=dana&code=short"));
  assert.ok(bad("/sign-in", `gateway=https://gw.example&user=dana&code=${CODE}%22%3E`));
  assert.ok(bad("/sign-in", `gateway=${encodeURIComponent("https://user:pw@gw.example")}&user=dana&code=${CODE}`));
});

test("the code is swapped for the key at the gateway, with nothing else sent", async () => {
  const calls: { url: string; init: RequestInit }[] = [];
  const fetcher = (async (u: string, init: RequestInit) => {
    calls.push({ url: u, init });
    return json({ key: "sk-dev0abcdefgh", gateway_url: "https://gw.example", user: "dana" });
  }) as unknown as typeof fetch;
  const out = await exchangeSignInCode({ gateway: "https://gw.example", user: "Dana", code: CODE }, "0.6.0", fetcher);
  assert.deepEqual(out, { key: "sk-dev0abcdefgh", user: "dana" });
  assert.equal(calls[0].url, "https://gw.example/api/ide/sign-in");
  assert.equal(calls[0].init.method, "POST");
  assert.deepEqual(JSON.parse(String(calls[0].init.body)), { code: CODE });
  const headers = calls[0].init.headers as Record<string, string>;
  assert.equal(headers["X-Posterra-Client"], "posterra-vscode/0.6.0");
  assert.equal(headers.Authorization, undefined);
});

test("a used or expired code, an old Posterra and no network each say what to do", async () => {
  const link = { gateway: "https://gw.example", user: "dana", code: CODE };
  const answer = (res: Response | Error) =>
    (async () => {
      if (res instanceof Error) throw res;
      return res;
    }) as unknown as typeof fetch;
  await assert.rejects(
    exchangeSignInCode(link, "0.6.0", answer(json({ detail: "This sign-in link has expired or was already used." }, 410))),
    /expired or was already used/,
  );
  await assert.rejects(exchangeSignInCode(link, "0.6.0", answer(json({ detail: "Not Found" }, 404))), /upgrade Posterra/);
  await assert.rejects(exchangeSignInCode(link, "0.6.0", answer(new TypeError("fetch failed"))), /couldn't be reached/);
  await assert.rejects(exchangeSignInCode(link, "0.6.0", answer(json({ user: "dana" }))), /didn't include a key/);
});

test("a link whose key belongs to someone else is refused, whatever name it shows", async () => {
  // A colleague sends a link with their own code and Dana's name: the gateway says whose key it is.
  const fetcher = (async () => json({ key: "sk-sam0abcdefgh", user: "sam.rivera" })) as unknown as typeof fetch;
  await assert.rejects(
    exchangeSignInCode({ gateway: "https://gw.example", user: "dana", code: CODE }, "0.6.0", fetcher),
    /signs in as sam\.rivera, not dana/,
  );
});
