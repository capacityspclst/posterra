// Tests for personal mode's Anthropic client: message form, thinking,
// streaming, refusals, errors and the model list.

import assert from "node:assert/strict";
import { test } from "node:test";
import { anthropicChat, anthropicClient, anthropicModels, anthropicParams, safeId, toAnthropic } from "../src/anthropic";
import { findModel } from "../src/catalog";
import { ModelError, type ChatMessage, type ToolSpec } from "../src/llm";

const OPUS = findModel("anthropic", "claude-opus-5-5");
const HAIKU = findModel("anthropic", "claude-haiku-5-5");
const TOOLS: ToolSpec[] = [
  { type: "function", function: { name: "read_file", description: "Read a file", parameters: { type: "object", properties: { path: { type: "string" } }, required: ["path"] } } },
];

const THINKING = { type: "thinking", thinking: "Look first.", signature: "sig-1" };

function sse(events: Record<string, unknown>[]): Response {
  const body = events.map((e) => `event: ${String(e.type)}\ndata: ${JSON.stringify(e)}\n\n`).join("");
  return new Response(body, { status: 200, headers: { "content-type": "text/event-stream", "request-id": "req_test" } });
}

function fake(respond: (body: Record<string, unknown>) => Response) {
  const calls: { url: string; headers: Headers; body: Record<string, unknown> }[] = [];
  const fetcher = (async (url: string | URL, init: RequestInit) => {
    const body = init.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
    calls.push({ url: String(url), headers: new Headers(init.headers), body });
    return respond(body);
  }) as unknown as typeof fetch;
  return { client: anthropicClient({ key: "sk-ant-test-key", fetcher, baseUrl: "https://anthropic.test", maxRetries: 0 }), calls };
}

const message = (extra: Record<string, unknown> = {}) => ({
  id: "msg_1",
  type: "message",
  role: "assistant",
  model: "claude-opus-5-5",
  content: [],
  stop_reason: null,
  stop_sequence: null,
  usage: { input_tokens: 0, output_tokens: 0 },
  ...extra,
});

function toolTurn(stop = "tool_use"): Record<string, unknown>[] {
  return [
    { type: "message_start", message: message({ usage: { input_tokens: 100, output_tokens: 1, cache_read_input_tokens: 900, cache_creation_input_tokens: 50 } }) },
    { type: "content_block_start", index: 0, content_block: { type: "thinking", thinking: "", signature: "" } },
    { type: "content_block_delta", index: 0, delta: { type: "thinking_delta", thinking: "Read it first." } },
    { type: "content_block_delta", index: 0, delta: { type: "signature_delta", signature: "sig-abc" } },
    { type: "content_block_stop", index: 0 },
    { type: "content_block_start", index: 1, content_block: { type: "text", text: "" } },
    { type: "content_block_delta", index: 1, delta: { type: "text_delta", text: "Let me " } },
    { type: "content_block_delta", index: 1, delta: { type: "text_delta", text: "look." } },
    { type: "content_block_stop", index: 1 },
    { type: "content_block_start", index: 2, content_block: { type: "tool_use", id: "toolu_1", name: "read_file", input: {} } },
    { type: "content_block_delta", index: 2, delta: { type: "input_json_delta", partial_json: '{"path":' } },
    { type: "content_block_delta", index: 2, delta: { type: "input_json_delta", partial_json: '"src/a.ts"}' } },
    { type: "content_block_stop", index: 2 },
    { type: "message_delta", delta: { stop_reason: stop, stop_sequence: null }, usage: { output_tokens: 40 } },
    { type: "message_stop" },
  ];
}

test("the conversation becomes Messages API form: system apart, tool results in one user message", () => {
  const messages: ChatMessage[] = [
    { role: "system", content: "Be careful." },
    { role: "user", content: "Fix it" },
    {
      role: "assistant",
      content: "Reading two files.",
      tool_calls: [
        { id: "call:1", type: "function", function: { name: "read_file", arguments: '{"path":"a.ts"}' } },
        { id: "call_2", type: "function", function: { name: "read_file", arguments: "not json" } },
      ],
    },
    { role: "tool", tool_call_id: "call:1", content: "A" },
    { role: "tool", tool_call_id: "call_2", content: "" },
    { role: "user", content: "(Your last reply was empty.)" },
  ];
  const { system, messages: out } = toAnthropic(messages, true);
  assert.equal(system, "Be careful.");
  assert.deepEqual(
    out.map((m) => m.role),
    ["user", "assistant", "user"],
  );
  assert.deepEqual(out[1].content, [
    { type: "text", text: "Reading two files." },
    { type: "tool_use", id: "call_1", name: "read_file", input: { path: "a.ts" } },
    { type: "tool_use", id: "call_2", name: "read_file", input: {} },
  ]);
  assert.deepEqual(out[2].content, [
    { type: "tool_result", tool_use_id: "call_1", content: "A" },
    { type: "tool_result", tool_use_id: "call_2", content: "(no output)" },
    { type: "text", text: "(Your last reply was empty.)" },
  ]);
  assert.equal(safeId("a.b/c"), "a_b_c");
});

test("Anthropic's own turns go back unchanged, with thinking only when the model reads it", () => {
  const native = { provider: "anthropic" as const, model: "claude-opus-5-5", content: [THINKING, { type: "text", text: "Done." }] };
  const messages: ChatMessage[] = [
    { role: "user", content: "Hi" },
    { role: "assistant", content: "Done.", native },
    { role: "user", content: "Thanks" },
    // A turn of thinking alone can't stand as a message.
    { role: "assistant", content: null, native: { ...native, content: [THINKING] } },
    { role: "user", content: "Again" },
  ];
  const kept = toAnthropic(messages, true).messages;
  assert.deepEqual(kept[1].content, native.content);
  assert.equal(kept.length, 3);
  assert.deepEqual(kept[2].content, [
    { type: "text", text: "Thanks" },
    { type: "text", text: "Again" },
  ]);
  assert.deepEqual(toAnthropic(messages, false).messages[1].content, [{ type: "text", text: "Done." }]);
});

test("requests use adaptive thinking that survives history edits, caching and the refusal fallback", () => {
  const req = { model: "claude-opus-5-5", messages: [{ role: "user" as const, content: "Hi" }], tools: TOOLS };
  const p = anthropicParams(req, OPUS);
  assert.deepEqual(p.thinking, { type: "adaptive", display: "summarized", block_binding: { prefix_mismatch_behavior: "drop_block" } });
  assert.deepEqual(p.betas, ["thinking-binding-controls-2026-08-01", "server-side-fallback-2026-07-01"]);
  assert.equal(p.fallbacks, "default");
  assert.deepEqual(p.cache_control, { type: "ephemeral" });
  assert.equal(p.max_tokens, 64_000);
  assert.equal(p.tools?.[0] && "input_schema" in p.tools[0] ? p.tools[0].input_schema.type : "", "object");
  assert.equal("temperature" in p, false);
  // Haiku: no server fallback; a model the catalog doesn't know: no thinking settings at all.
  assert.deepEqual(anthropicParams({ ...req, model: "claude-haiku-5-5" }, HAIKU).betas, ["thinking-binding-controls-2026-08-01"]);
  const unknown = anthropicParams({ ...req, model: "claude-new" }, undefined);
  assert.equal(unknown.thinking, undefined);
  assert.equal(unknown.betas, undefined);
  assert.equal(unknown.max_tokens, 16_000);
});

test("a streamed turn gives text, reasoning, tool calls, cache-aware usage and Anthropic's own record", async () => {
  const { client, calls } = fake(() => sse(toolTurn()));
  const text: string[] = [];
  const reasoning: string[] = [];
  const turn = await anthropicChat(
    client,
    { model: "claude-opus-5-5", messages: [{ role: "system", content: "Sys" }, { role: "user", content: "Read a.ts" }], tools: TOOLS, onText: (d) => text.push(d), onReasoning: (d) => reasoning.push(d) },
    OPUS,
  );
  assert.equal(turn.content, "Let me look.");
  assert.equal(text.join(""), "Let me look.");
  assert.equal(reasoning.join(""), "Read it first.");
  assert.deepEqual(turn.toolCalls, [{ id: "toolu_1", type: "function", function: { name: "read_file", arguments: '{"path":"src/a.ts"}' } }]);
  assert.deepEqual(turn.usage, { prompt_tokens: 1050, completion_tokens: 40, cache_read_tokens: 900, cache_write_tokens: 50 });
  assert.equal(turn.finish, "tool_use");
  assert.equal(turn.native?.provider, "anthropic");
  assert.deepEqual((turn.native?.content[0] as { signature: string }).signature, "sig-abc");
  // The request: the right address, the key, the betas, streaming, and no sampling settings.
  assert.equal(calls.length, 1);
  assert.match(calls[0].url, /^https:\/\/anthropic\.test\/v1\/messages/);
  const auth = calls[0].headers.get("authorization") ?? calls[0].headers.get("x-api-key") ?? "";
  assert.match(auth, /sk-ant-test-key/);
  assert.match(calls[0].headers.get("anthropic-beta") ?? "", /thinking-binding-controls-2026-08-01/);
  assert.equal(calls[0].body.stream, true);
  assert.equal(calls[0].body.system, "Sys");
  assert.equal("betas" in calls[0].body, false);
});

test("a refusal and a tool call cut off at the output limit don't run", async () => {
  const refused = [
    { type: "message_start", message: message() },
    { type: "message_delta", delta: { stop_reason: "refusal", stop_sequence: null, stop_details: { type: "refusal", category: "cyber", explanation: null } }, usage: { output_tokens: 1 } },
    { type: "message_stop" },
  ];
  const req = { model: "claude-opus-5-5", messages: [{ role: "user" as const, content: "x" }], tools: TOOLS };
  await assert.rejects(anthropicChat(fake(() => sse(refused)).client, req, OPUS), (e: unknown) => e instanceof ModelError && e.kind === "refused");
  await assert.rejects(
    anthropicChat(fake(() => sse(toolTurn("max_tokens"))).client, req, OPUS),
    (e: unknown) => e instanceof ModelError && e.kind === "model" && /output limit/.test(e.message),
  );
});

test("Anthropic's errors become ones the developer can act on", async () => {
  const req = { model: "claude-opus-5-5", messages: [{ role: "user" as const, content: "x" }], tools: [] };
  const error = (status: number, type: string, msg: string) =>
    fake(() => new Response(JSON.stringify({ type: "error", error: { type, message: msg } }), { status, headers: { "content-type": "application/json" } })).client;
  const kind = async (status: number, type: string, msg: string) => {
    try {
      await anthropicChat(error(status, type, msg), req, OPUS);
    } catch (e) {
      return e instanceof ModelError ? [e.kind, e.message] : ["other", String(e)];
    }
    return ["none", ""];
  };
  const auth = await kind(401, "authentication_error", "invalid x-api-key");
  assert.equal(auth[0], "auth");
  assert.match(auth[1], /Anthropic didn't accept your API key/);
  assert.equal((await kind(400, "invalid_request_error", "Your credit balance is too low to access the Anthropic API."))[0], "budget");
  assert.equal((await kind(429, "rate_limit_error", "Number of requests has exceeded your rate limit"))[0], "rate");
  assert.equal((await kind(529, "overloaded_error", "Overloaded"))[0], "rate");
  assert.equal((await kind(400, "invalid_request_error", "prompt is too long: 1200000 tokens > 1000000 maximum"))[0], "context");
  // A stop before the request goes is "cancelled", not an error.
  const ac = new AbortController();
  ac.abort();
  await assert.rejects(anthropicChat(fake(() => sse(toolTurn())).client, { ...req, signal: ac.signal }, OPUS), (e: unknown) => e instanceof ModelError && e.kind === "cancelled");
});

test("the model list follows Anthropic's pages", async () => {
  const pages = [
    { data: [{ id: "claude-opus-5-5", type: "model" }], has_more: true, first_id: "claude-opus-5-5", last_id: "claude-opus-5-5" },
    { data: [{ id: "claude-sonnet-5-5", type: "model" }], has_more: false, first_id: "claude-sonnet-5-5", last_id: "claude-sonnet-5-5" },
  ];
  let n = 0;
  const paged = anthropicClient({
    key: "k",
    baseUrl: "https://anthropic.test",
    maxRetries: 0,
    fetcher: (async () => new Response(JSON.stringify(pages[n++]), { headers: { "content-type": "application/json" } })) as unknown as typeof fetch,
  });
  assert.deepEqual(await anthropicModels(paged), ["claude-opus-5-5", "claude-sonnet-5-5"]);
});
