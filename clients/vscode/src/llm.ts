// Model calls in the OpenAI-compatible chat completions format with tools:
// through the Posterra gateway (ADR-0022), or in personal mode straight to
// OpenAI, Gemini or another compatible service. Streams text, reasoning and
// tool calls. The conversation is kept in this format whatever the provider;
// src/anthropic.ts converts it for Anthropic's Messages API.

import type { Fetch } from "./posterra";

/** A tool call the model asked for, in OpenAI's format. */
export interface ToolCall {
  id: string;
  type: "function";
  function: { name: string; arguments: string };
}

/**
 * A provider's own record of an assistant turn, replayed unchanged on the next
 * request to the same provider and model. Anthropic needs this: its thinking
 * blocks carry signatures that must come back exactly as they were sent.
 */
export interface NativeTurn {
  provider: "anthropic";
  model: string;
  content: unknown[];
}

/**
 * A chat message in OpenAI's format. An assistant message may carry the provider's own record of the turn.
 */
export type ChatMessage =
  | { role: "system"; content: string }
  | { role: "user"; content: string }
  | { role: "assistant"; content: string | null; tool_calls?: ToolCall[]; native?: NativeTurn }
  | { role: "tool"; tool_call_id: string; content: string };

/** A tool the model may call, in OpenAI's format. */
export interface ToolSpec {
  type: "function";
  function: { name: string; description: string; parameters: Record<string, unknown> };
}

/** Token counts for one model call. */
export interface Usage {
  /** All input tokens, cached or not. */
  prompt_tokens: number;
  completion_tokens: number;
  /** Input tokens read from the provider's prompt cache (part of prompt_tokens). */
  cache_read_tokens?: number;
  /** Input tokens written to the provider's prompt cache (part of prompt_tokens). */
  cache_write_tokens?: number;
}

/** What the model said in one call: its text, reasoning, tool calls, usage and why it stopped. */
export interface Turn {
  content: string;
  reasoning: string;
  toolCalls: ToolCall[];
  usage: Usage | null;
  finish: string;
  /** The provider's own record of this turn, kept on the assistant message. */
  native?: NativeTurn;
}

/** One streamed chat call: where, with which key, model, messages and tools. */
export interface ChatRequest {
  baseUrl: string;
  key: string;
  /** Sent as X-Posterra-Client to the Posterra gateway; empty for other services. */
  client: string;
  /** In personal mode, the service's name for error messages, for example "OpenAI". */
  provider?: string;
  model: string;
  messages: ChatMessage[];
  tools: ToolSpec[];
  maxTokens?: number | null;
  signal?: AbortSignal;
  onText?: (delta: string) => void;
  onReasoning?: (delta: string) => void;
  fetcher?: Fetch;
}

/**
 * A model call that failed, with a kind the panel can explain: budget, sign-in, switched off, rate limit,
 * context, model, refused, network or cancelled.
 */
export class ModelError extends Error {
  constructor(
    readonly kind: "budget" | "auth" | "switched-off" | "rate" | "context" | "model" | "refused" | "network" | "cancelled",
    message: string,
    readonly status = 0,
  ) {
    super(message);
  }
}

/**
 * Turn an error into one the developer can act on. Without a provider it came
 * from the Posterra gateway; with one, from that service in personal mode.
 */
export function classify(status: number, text: string, provider?: string): ModelError {
  const t = text.toLowerCase();
  if (provider) return classifyProvider(status, t, text, provider);
  if (/budget|exceeded.*spend|max_budget|over budget/.test(t)) {
    return new ModelError(
      "budget",
      "Your Posterra budget is used up, so the gateway refused the call. It resets at the end of the period, or your admin can raise it.",
      status,
    );
  }
  if (status === 401) return new ModelError("auth", "The gateway didn't accept your Posterra key.", status);
  if (status === 403) {
    return new ModelError("switched-off", "Your Posterra admin has switched this key off, so model calls are blocked.", status);
  }
  if (status === 429) return new ModelError("rate", "The gateway's rate limit was reached. Wait a moment and try again.", status);
  if (/context.?(length|window)|maximum context|too many tokens|prompt is too long/.test(t)) {
    return new ModelError("context", "The conversation is too long for this model. Start a new task, or pick a model with a larger context window.", status);
  }
  const brief = text.replace(/\s+/g, " ").trim().slice(0, 400);
  return new ModelError("model", `The model call failed (${status || "no answer"})${brief ? `: ${brief}` : "."}`, status);
}

function classifyProvider(status: number, t: string, text: string, provider: string): ModelError {
  if (status === 401) return new ModelError("auth", `${provider} didn't accept your API key. Sign in again with a current key.`, status);
  if (status === 402 || /credit balance|insufficient_quota|exceeded your current quota|billing/.test(t)) {
    return new ModelError("budget", `Your ${provider} account is out of credit or over its spending limit. Add credit with ${provider}, then try again.`, status);
  }
  if (status === 403) return new ModelError("auth", `${provider} refused this request for your key. Check the key's permissions, or pick another model.`, status);
  if (status === 404) return new ModelError("model", `${provider} doesn't offer this model to your key. Pick another model.`, status);
  if (status === 429) return new ModelError("rate", `${provider}'s rate limit was reached. Wait a moment and try again.`, status);
  if (status === 529 || /overloaded/.test(t)) return new ModelError("rate", `${provider} is busy right now. Wait a moment and try again.`, status);
  if (/context.?(length|window)|maximum context|too many tokens|prompt is too long/.test(t)) {
    return new ModelError("context", "The conversation is too long for this model. Start a new task, or pick a model with a larger context window.", status);
  }
  const brief = text.replace(/\s+/g, " ").trim().slice(0, 400);
  return new ModelError("model", `${provider} couldn't answer (${status || "no answer"})${brief ? `: ${brief}` : "."}`, status);
}

function errorText(raw: string): string {
  try {
    const body = JSON.parse(raw) as { error?: { message?: string } | string; detail?: string };
    if (typeof body.error === "string") return body.error;
    return body.error?.message || body.detail || raw;
  } catch {
    return raw;
  }
}

/** Split a server-sent events stream into the JSON of each data line. */
export async function* sseData(body: ReadableStream<Uint8Array>): AsyncGenerator<string> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let nl: number;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).replace(/\r$/, "");
        buf = buf.slice(nl + 1);
        if (line.startsWith("data:")) {
          const data = line.slice(5).trim();
          if (data && data !== "[DONE]") yield data;
        }
      }
    }
    const rest = buf.trim();
    if (rest.startsWith("data:")) {
      const data = rest.slice(5).trim();
      if (data && data !== "[DONE]") yield data;
    }
  } finally {
    reader.releaseLock();
  }
}

interface Delta {
  content?: string | null;
  reasoning_content?: string | null;
  reasoning?: string | null;
  tool_calls?: { index?: number; id?: string; function?: { name?: string; arguments?: string } }[];
}

interface Chunk {
  choices?: { delta?: Delta; message?: Delta; finish_reason?: string | null }[];
  usage?: (Usage & { prompt_tokens_details?: { cached_tokens?: number } | null }) | null;
  error?: { message?: string };
}

/** Builds one turn from streamed chunks, joining tool call pieces by index. */
export class TurnBuilder {
  content = "";
  reasoning = "";
  finish = "";
  usage: Usage | null = null;
  private calls = new Map<number, ToolCall>();

  constructor(private readonly provider?: string) {}

  add(chunk: Chunk, onText?: (d: string) => void, onReasoning?: (d: string) => void): void {
    if (chunk.error?.message) throw classify(0, chunk.error.message, this.provider);
    if (chunk.usage) {
      const cached = chunk.usage.prompt_tokens_details?.cached_tokens;
      this.usage = { prompt_tokens: chunk.usage.prompt_tokens ?? 0, completion_tokens: chunk.usage.completion_tokens ?? 0 };
      if (cached) this.usage.cache_read_tokens = cached;
    }
    for (const choice of chunk.choices ?? []) {
      const d = choice.delta ?? choice.message ?? {};
      if (d.content) {
        this.content += d.content;
        onText?.(d.content);
      }
      const r = d.reasoning_content ?? d.reasoning;
      if (r) {
        this.reasoning += r;
        onReasoning?.(r);
      }
      for (const [i, tc] of (d.tool_calls ?? []).entries()) {
        const index = tc.index ?? i;
        const call = this.calls.get(index) ?? { id: "", type: "function", function: { name: "", arguments: "" } };
        if (tc.id) call.id = tc.id;
        if (tc.function?.name) call.function.name += tc.function.name;
        if (tc.function?.arguments) call.function.arguments += tc.function.arguments;
        this.calls.set(index, call);
      }
      if (choice.finish_reason) this.finish = choice.finish_reason;
    }
  }

  turn(): Turn {
    const toolCalls = [...this.calls.entries()]
      .sort((a, b) => a[0] - b[0])
      .map(([i, c]) => ({ ...c, id: c.id || `call_${i}_${Date.now().toString(36)}` }))
      .filter((c) => c.function.name);
    return { content: this.content, reasoning: this.reasoning, toolCalls, usage: this.usage, finish: this.finish };
  }
}

/** Stream one chat completion and return the whole turn. Errors become ModelError with a plain message. */
export async function chat(req: ChatRequest): Promise<Turn> {
  const fetcher = req.fetcher ?? fetch;
  const who = req.provider ?? "The gateway";
  const body: Record<string, unknown> = {
    model: req.model,
    // Only the fields the format defines: a provider's own record stays here.
    messages: req.messages.map((m) => (m.role === "assistant" && m.native ? { role: m.role, content: m.content, ...(m.tool_calls ? { tool_calls: m.tool_calls } : {}) } : m)),
    stream: true,
    stream_options: { include_usage: true },
  };
  if (req.tools.length) {
    body.tools = req.tools;
    body.tool_choice = "auto";
  }
  if (req.maxTokens) body.max_tokens = req.maxTokens;
  let res: Response;
  try {
    res = await fetcher(`${req.baseUrl.replace(/\/+$/, "")}/chat/completions`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${req.key}`,
        "Content-Type": "application/json",
        Accept: "text/event-stream",
        ...(req.client ? { "X-Posterra-Client": req.client } : {}),
      },
      body: JSON.stringify(body),
      signal: req.signal,
    });
  } catch (err) {
    if (req.signal?.aborted) throw new ModelError("cancelled", "Stopped.");
    throw new ModelError("network", `${who} couldn't be reached: ${err instanceof Error ? err.message : String(err)}`);
  }
  if (!res.ok) throw classify(res.status, errorText(await res.text().catch(() => "")), req.provider);
  const builder = new TurnBuilder(req.provider);
  const type = res.headers.get("content-type") ?? "";
  try {
    if (!type.includes("text/event-stream") || !res.body) {
      // A gateway that ignores stream: true answers with one JSON body.
      builder.add(JSON.parse(await res.text()) as Chunk, req.onText, req.onReasoning);
    } else {
      for await (const data of sseData(res.body)) {
        let chunk: Chunk;
        try {
          chunk = JSON.parse(data) as Chunk;
        } catch {
          continue;
        }
        builder.add(chunk, req.onText, req.onReasoning);
      }
    }
  } catch (err) {
    if (req.signal?.aborted) throw new ModelError("cancelled", "Stopped.");
    if (err instanceof ModelError) throw err;
    throw new ModelError("network", `The answer from ${req.provider ?? "the gateway"} was cut off: ${err instanceof Error ? err.message : String(err)}`);
  }
  return builder.turn();
}

/** Rough token count: about four characters a token. */
export function estimateTokens(messages: ChatMessage[], tools: ToolSpec[] = []): number {
  let chars = JSON.stringify(tools).length;
  for (const m of messages) {
    chars += (m.content ?? "").length + 8;
    if (m.role === "assistant" && m.tool_calls) chars += JSON.stringify(m.tool_calls).length;
  }
  return Math.ceil(chars / 4);
}
