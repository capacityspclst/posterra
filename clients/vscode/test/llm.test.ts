// Tests for the gateway chat client: streaming, tool calls, errors and
// stopping.

import assert from "node:assert/strict";
import { test } from "node:test";
import { chat, classify, sseData, TurnBuilder } from "../src/llm";

function stream(parts: string[]): ReadableStream<Uint8Array> {
  const enc = new TextEncoder();
  return new ReadableStream({
    start(c) {
      for (const p of parts) c.enqueue(enc.encode(p));
      c.close();
    },
  });
}

test("server-sent events split across chunks are joined", async () => {
  const out: string[] = [];
  for await (const d of sseData(stream(['data: {"a"', ':1}\n\ndata: {"b":2}\r\n', "data: [DONE]\n", 'data: {"c":3}']))) out.push(d);
  assert.deepEqual(out, ['{"a":1}', '{"b":2}', '{"c":3}']);
});

test("tool call pieces are joined by index, in order", () => {
  const t = new TurnBuilder();
  t.add({ choices: [{ delta: { content: "Let me look. " } }] });
  t.add({ choices: [{ delta: { tool_calls: [{ index: 0, id: "c1", function: { name: "read_", arguments: '{"pa' } }] } }] });
  t.add({ choices: [{ delta: { tool_calls: [{ index: 1, id: "c2", function: { name: "list_files", arguments: "{}" } }] } }] });
  t.add({ choices: [{ delta: { tool_calls: [{ index: 0, function: { name: "file", arguments: 'th":"a.ts"}' } }] } }] });
  t.add({ choices: [{ delta: { reasoning_content: "thinking" }, finish_reason: "tool_calls" }], usage: { prompt_tokens: 10, completion_tokens: 5 } });
  const turn = t.turn();
  assert.equal(turn.content, "Let me look. ");
  assert.equal(turn.reasoning, "thinking");
  assert.deepEqual(
    turn.toolCalls.map((c) => [c.id, c.function.name, c.function.arguments]),
    [
      ["c1", "read_file", '{"path":"a.ts"}'],
      ["c2", "list_files", "{}"],
    ],
  );
  assert.equal(turn.finish, "tool_calls");
  assert.deepEqual(turn.usage, { prompt_tokens: 10, completion_tokens: 5 });
});

test("a tool call without an id gets one", () => {
  const t = new TurnBuilder();
  t.add({ choices: [{ delta: { tool_calls: [{ index: 0, function: { name: "list_files", arguments: "{}" } }] } }] });
  assert.ok(t.turn().toolCalls[0].id.startsWith("call_0_"));
});

test("gateway errors become messages the developer can act on", () => {
  assert.equal(classify(400, "ExceededBudget: Key=sk-... over budget. Spend=41, Budget=40").kind, "budget");
  assert.equal(classify(401, "bad key").kind, "auth");
  assert.equal(classify(403, "blocked").kind, "switched-off");
  assert.equal(classify(429, "slow down").kind, "rate");
  assert.equal(classify(400, "This model's maximum context length is 8192 tokens").kind, "context");
  assert.equal(classify(500, "boom").kind, "model");
});

test("chat streams text and reasoning, sends the Posterra key and alias", async () => {
  let seen: { url: string; headers: Record<string, string>; body: Record<string, unknown> } | null = null;
  const fetcher = (async (url: string, init: RequestInit) => {
    seen = { url, headers: init.headers as Record<string, string>, body: JSON.parse(String(init.body)) };
    return new Response(
      stream([
        'data: {"choices":[{"delta":{"reasoning_content":"hmm "}}]}\n\n',
        'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n',
        'data: {"choices":[{"delta":{"content":" there"},"finish_reason":"stop"}]}\n\n',
        'data: {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":2}}\n\ndata: [DONE]\n\n',
      ]),
      { headers: { "content-type": "text/event-stream" } },
    );
  }) as unknown as typeof fetch;
  const text: string[] = [];
  const turn = await chat({
    baseUrl: "https://gw.example/v1/",
    key: "sk-test",
    client: "posterra-vscode/0.1.0",
    model: "agent-default",
    messages: [{ role: "user", content: "hi" }],
    tools: [],
    fetcher,
    onText: (d) => text.push(d),
  });
  assert.equal(turn.content, "Hi there");
  assert.equal(turn.reasoning, "hmm ");
  assert.deepEqual(text, ["Hi", " there"]);
  assert.deepEqual(turn.usage, { prompt_tokens: 3, completion_tokens: 2 });
  assert.equal(seen!.url, "https://gw.example/v1/chat/completions");
  assert.equal(seen!.headers.Authorization, "Bearer sk-test");
  assert.equal(seen!.headers["X-Posterra-Client"], "posterra-vscode/0.1.0");
  assert.equal(seen!.body.model, "agent-default");
  assert.equal(seen!.body.stream, true);
  assert.equal("tools" in seen!.body, false);
});

test("chat reads a plain JSON answer from a gateway that doesn't stream", async () => {
  const fetcher = (async () =>
    new Response(
      JSON.stringify({
        choices: [{ message: { content: null, tool_calls: [{ id: "x", function: { name: "list_files", arguments: "{}" } }] }, finish_reason: "tool_calls" }],
        usage: { prompt_tokens: 1, completion_tokens: 1 },
      }),
      { headers: { "content-type": "application/json" } },
    )) as unknown as typeof fetch;
  const turn = await chat({ baseUrl: "https://gw/v1", key: "k", client: "c", model: "m", messages: [], tools: [], fetcher });
  assert.equal(turn.toolCalls[0].function.name, "list_files");
});

test("a budget refusal from the gateway says the budget is used up", async () => {
  const fetcher = (async () =>
    new Response(JSON.stringify({ error: { message: "Budget has been exceeded! Current cost: 41, Max budget: 40" } }), { status: 400 })) as unknown as typeof fetch;
  await assert.rejects(
    chat({ baseUrl: "https://gw/v1", key: "k", client: "c", model: "m", messages: [], tools: [], fetcher }),
    (e: Error & { kind?: string }) => e.kind === "budget" && /budget is used up/.test(e.message),
  );
});

test("stopping during a call reports that it was stopped", async () => {
  const ac = new AbortController();
  const fetcher = ((_u: string, init: RequestInit) =>
    new Promise((_, reject) => {
      init.signal?.addEventListener("abort", () => reject(new Error("aborted")));
    })) as unknown as typeof fetch;
  const p = chat({ baseUrl: "https://gw/v1", key: "k", client: "c", model: "m", messages: [], tools: [], fetcher, signal: ac.signal });
  ac.abort();
  await assert.rejects(p, (e: Error & { kind?: string }) => e.kind === "cancelled");
});
