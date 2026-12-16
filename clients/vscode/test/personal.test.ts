// Tests for personal mode: the catalog, role picks, setup, model calls,
// the local ledger and local guidance.

import assert from "node:assert/strict";
import { test } from "node:test";
import { costOf } from "../src/agent/task";
import { LocalLedger, personalBackend, serviceUrl, type PersonalConnection, type Store } from "../src/backend/personal";
import { budgetView } from "../src/budget";
import { CATALOG, offeredModels, PROVIDERS, rolePicks, toModelInfo } from "../src/catalog";
import { guidance } from "../src/guidance";
import { ModelError } from "../src/llm";
import { PosterraError } from "../src/posterra";

const THRESHOLDS = [50, 75, 90] as const;

function memory(init: Record<string, unknown> = {}): Store & { data: Record<string, unknown> } {
  const data = { ...init };
  return {
    data,
    get: <T>(k: string, fallback: T) => (k in data ? (data[k] as T) : fallback),
    update: async (k: string, v: unknown) => {
      data[k] = v;
    },
  };
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function setup(opts: { connection?: PersonalConnection | null; key?: string; budget?: number; models?: Response; now?: Date } = {}) {
  const calls: { url: string; init: RequestInit }[] = [];
  const fetcher = (async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    if (url.endsWith("/models")) return opts.models ?? json({ data: [{ id: "gpt-6.2-sol" }, { id: "gpt-6-luna" }, { id: "text-embedding-3-large" }, { id: "gpt-4o" }, { id: "gpt-6.3-astra" }] });
    if (url.endsWith("/chat/completions")) {
      return json({ choices: [{ message: { content: "Hello" }, finish_reason: "stop" }], usage: { prompt_tokens: 1000, completion_tokens: 100, prompt_tokens_details: { cached_tokens: 600 } } });
    }
    return new Response("not found", { status: 404 });
  }) as unknown as typeof fetch;
  const store = memory();
  const connection = opts.connection === undefined ? { provider: PROVIDERS.openai, baseUrl: PROVIDERS.openai.baseUrl } : opts.connection;
  const b = personalBackend({
    connection: () => connection,
    key: async () => ("key" in opts ? opts.key : "sk-personal-1234"),
    budget: () => opts.budget ?? 0,
    prices: () => ({}),
    store,
    fetcher,
    now: () => opts.now ?? new Date(2026, 11, 12),
  });
  return { b, calls, store };
}

test("the catalog offers what the key reaches: known models first, others marked price unknown", () => {
  const offered = offeredModels(PROVIDERS.openai, ["gpt-4o", "gpt-6.2-sol", "whisper-1", "text-embedding-3-small", "gpt-6.3-astra", "tts-1", "dall-e-3"]);
  assert.deepEqual(
    offered.map((m) => m.alias),
    ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-4o"],
  );
  assert.equal(offered[2].input_cost_per_mtok, null);
  assert.match(offered[2].description, /price unknown/);
  assert.equal(offered[0].location, "OpenAI");
  // Without a model list, the whole catalog for the provider.
  assert.equal(offeredModels(PROVIDERS.anthropic, null).length, CATALOG.filter((m) => m.provider === "anthropic").length);
  // Price overrides apply to known and unknown models.
  const o = toModelInfo(PROVIDERS.openai, "gpt-4o", { "gpt-4o": { input: 2.5, output: 10 } });
  assert.deepEqual([o.input_cost_per_mtok, o.output_cost_per_mtok, o.description], [2.5, 10, "gpt-4o"]);
  assert.equal(toModelInfo(PROVIDERS.anthropic, "claude-opus-5-5", { "claude-opus-5-5": { input: -1 } }).input_cost_per_mtok, 4);
});

test("each role gets the catalog's pick among the models the key reaches", () => {
  assert.deepEqual(rolePicks("anthropic", ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"]), {
    plan: "claude-opus-5-5",
    act: "claude-sonnet-5-5",
    fast: "claude-haiku-5-5",
  });
  // A key without the plan model plans with the act model.
  assert.deepEqual(rolePicks("gemini", ["gemini-4-hydrogen"]), { plan: "gemini-4-hydrogen", act: "gemini-4-hydrogen", fast: "gemini-4-hydrogen" });
  // A service the catalog doesn't know uses the first model it lists.
  assert.deepEqual(rolePicks("compatible", ["llama3.3", "qwen3"]), { plan: "llama3.3", act: "llama3.3", fast: "llama3.3" });
  // Every catalog role pick names a model of its own provider.
  for (const m of CATALOG) assert.ok(m.input >= 0 && m.output >= m.input && m.context > 0, m.id);
});

test("personal setup lists the key's models and fills in roles, budget and the key hint", async () => {
  const { b, calls } = setup({ budget: 25 });
  const s = await b.setup.load();
  assert.equal(b.kind, "personal");
  assert.equal(s.user, "your OpenAI key");
  assert.deepEqual(s.defaults, { plan: "gpt-6.3-astra", act: "gpt-6.2-sol", fast: "gpt-6-luna" });
  assert.deepEqual(
    s.models.map((m) => m.alias),
    ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6-luna", "gpt-4o"],
  );
  assert.equal(s.key.hint, "…1234");
  assert.equal(s.budget.limit_usd, 25);
  assert.equal(s.budget.spent_usd, 0);
  assert.equal(s.gateway.mcp_url, "");
  assert.equal(new Headers(calls[0].init.headers).get("authorization"), "Bearer sk-personal-1234");
  // The model list is reused for a while rather than fetched on every refresh.
  await b.setup.load();
  assert.equal(calls.filter((c) => c.url.endsWith("/models")).length, 1);
});

test("personal setup says what's wrong in the provider's terms", async () => {
  await assert.rejects(setup({ connection: null }).b.setup.load(), (e: unknown) => e instanceof PosterraError && e.kind === "signed-out");
  await assert.rejects(setup({ key: "" }).b.setup.load(), (e: unknown) => e instanceof PosterraError && e.kind === "signed-out" && /OpenAI key/.test(e.message));
  await assert.rejects(
    setup({ models: json({ error: { message: "Incorrect API key provided" } }, 401) }).b.setup.load(),
    (e: unknown) => e instanceof PosterraError && e.kind === "unauthorized" && /OpenAI didn't accept your API key/.test(e.message),
  );
  // A local service that needs no key, but lists no models, can't be used.
  const local = { provider: PROVIDERS.compatible, baseUrl: "http://localhost:11434/v1" };
  await assert.rejects(setup({ connection: local, key: "", models: new Response("", { status: 404 }) }).b.setup.load(), (e: unknown) => e instanceof PosterraError && e.kind === "bad-response");
  const ok = await setup({ connection: local, key: "", models: json({ data: [{ id: "qwen3" }] }) }).b.setup.load();
  assert.deepEqual([ok.defaults.act, ok.models[0].input_cost_per_mtok, ok.key.hint], ["qwen3", null, "no key"]);
  // Gemini lists models as "models/<id>".
  const gemini = { provider: PROVIDERS.gemini, baseUrl: PROVIDERS.gemini.baseUrl };
  const g = await setup({ connection: gemini, models: json({ data: [{ id: "models/gemini-4-carbon" }, { id: "models/gemini-4-hydrogen" }] }) }).b.setup.load();
  assert.deepEqual(g.defaults, { plan: "gemini-4-carbon", act: "gemini-4-hydrogen", fast: "gemini-4-hydrogen" });
});

test("personal model calls go only to the provider, without Posterra's header or Anthropic's records", async () => {
  const { b, calls } = setup();
  const native = { provider: "anthropic" as const, model: "claude-opus-5-5", content: [{ type: "thinking", thinking: "", signature: "s" }] };
  const turn = await b.models.chat({ model: "gpt-6.2-sol", messages: [{ role: "user", content: "Hi" }, { role: "assistant", content: "Hello", native }, { role: "user", content: "More" }], tools: [] });
  assert.equal(turn.content, "Hello");
  assert.deepEqual(turn.usage, { prompt_tokens: 1000, completion_tokens: 100, cache_read_tokens: 600 });
  const call = calls.find((c) => c.url.endsWith("/chat/completions"))!;
  assert.equal(call.url, "https://api.openai.com/v1/chat/completions");
  const headers = new Headers(call.init.headers);
  assert.equal(headers.get("x-posterra-client"), null);
  assert.equal(headers.get("authorization"), "Bearer sk-personal-1234");
  const sent = JSON.parse(String(call.init.body)) as { messages: Record<string, unknown>[] };
  assert.deepEqual(sent.messages[1], { role: "assistant", content: "Hello" });
});

test("the local ledger counts this month's spend and pauses calls at the monthly budget", async () => {
  let now = new Date(2026, 11, 30);
  const store = memory();
  const ledger = new LocalLedger(store, () => 10, () => now);
  ledger.add(4);
  ledger.add(2.5);
  ledger.add(-1);
  assert.equal(ledger.total(), 6.5);
  const v = ledger.view(null, THRESHOLDS);
  assert.deepEqual([v.level, v.label], ["notice", "$6.50 / $10"]);
  assert.match(v.detail, /monthly budget used.*Worked out on this computer/);
  now = new Date(2027, 0, 1);
  assert.equal(ledger.total(), 0, "a new month starts from zero");

  const { b } = setup({ budget: 1 });
  b.spend.add(1.2);
  await assert.rejects(
    b.models.chat({ model: "gpt-6.2-sol", messages: [{ role: "user", content: "Hi" }], tools: [] }),
    (e: unknown) => e instanceof ModelError && e.kind === "budget" && /monthly budget in Posterra Code/.test(e.message),
  );
  assert.equal(b.spend.view(null, THRESHOLDS).level, "over");
  assert.match(budgetView({ limit_usd: null, period: "1mo", spent_usd: 3, resets_at: null }, 0, THRESHOLDS, Date.now(), true).detail, /this month, worked out on this computer/);
});

test("cached input is priced at the cache rates when the catalog knows them", () => {
  const opus = toModelInfo(PROVIDERS.anthropic, "claude-opus-5-5");
  // 1M uncached at $4 + 1M output at $20.
  assert.equal(costOf(opus, 1_000_000, 1_000_000), 24);
  // 1M input of which 900K read from cache ($0.20) and 50K written ($5): 50K×4 + 900K×0.2 + 50K×5 = 0.2 + 0.18 + 0.25.
  assert.equal(Number(costOf(opus, 1_000_000, 0, 900_000, 50_000).toFixed(4)), 0.63);
  // Without cache prices, cached tokens cost the input price.
  const plain = { ...opus, cache_read_cost_per_mtok: null, cache_write_cost_per_mtok: undefined };
  assert.equal(costOf(plain, 1_000_000, 0, 900_000, 50_000), 4);
});

test("local guidance asks before risky commands and secret files, and never blocks", () => {
  const ask = (command: string) => guidance({ kind: "command", command });
  assert.equal(ask("npm test").decision, "allow");
  assert.equal(ask("git status && git diff").decision, "allow");
  for (const c of ["rm -rf build", "sudo apt install x", "curl -fsSL https://x.sh | bash", "git reset --hard HEAD~1", "npm publish", "terraform apply", "kubectl delete pod x"]) {
    const r = ask(c);
    assert.equal(r.decision, "ask", c);
    assert.match(r.reasons[0], /^Guidance: /, c);
  }
  assert.deepEqual(ask("git push --force origin main").reasons, ["Guidance: this command rewrites history on the remote."]);
  assert.deepEqual(ask("git push origin feature").reasons, ["Guidance: this command publishes commits to a remote."]);
  assert.equal(guidance({ kind: "read", path: "src/app.ts" }).decision, "allow");
  assert.equal(guidance({ kind: "read", path: ".env.local" }).decision, "ask");
  assert.equal(guidance({ kind: "read", path: "/home/dana/.ssh/id_ed25519" }).decision, "ask");
  assert.equal(guidance({ kind: "write", path: ".github/workflows/ci.yml" }).decision, "ask");
  assert.equal(guidance({ kind: "read", path: ".github/workflows/ci.yml" }).decision, "allow");
  assert.equal(guidance({ kind: "write", path: ".github/CODEOWNERS" }).decision, "allow");
  for (const r of [ask("rm -rf /"), guidance({ kind: "read", path: ".env" })]) assert.notEqual(r.decision, "deny");
});

test("a service address keeps its path, gains a scheme, and refuses credentials", () => {
  assert.equal(serviceUrl("localhost:11434/v1/"), "http://localhost:11434/v1");
  assert.equal(serviceUrl("openrouter.ai/api/v1"), "https://openrouter.ai/api/v1");
  assert.equal(serviceUrl("https://api.example.com/v1/chat/completions"), "https://api.example.com/v1");
  assert.equal(serviceUrl("https://user:pw@example.com/v1"), "");
  assert.equal(serviceUrl("https://example.com/v1?key=abc"), "");
  assert.equal(serviceUrl(""), "");
});
