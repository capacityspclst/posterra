// Model calls through the Posterra gateway, in the OpenAI-compatible chat
// completions format with tools (ADR-0022). Streams text, reasoning and tool
// calls. No vendor SDK, so any model behind a Posterra alias works the same.

import type { Fetch } from "./posterra";

export interface ToolCall {
  id: string;
  type: "function";
  function: { name: string; arguments: string };
}

export type ChatMessage =
  | { role: "system"; content: string }
  | { role: "user"; content: string }
  | { role: "assistant"; content: string | null; tool_calls?: ToolCall[] }
  | { role: "tool"; tool_call_id: string; content: string };

export interface ToolSpec {
  type: "function";
  function: { name: string; description: string; parameters: Record<string, unknown> };
}

export interface Usage {
  prompt_tokens: number;
  completion_tokens: number;
}

export interface Turn {
  content: string;
  reasoning: string;
  toolCalls: ToolCall[];
  usage: Usage | null;
  finish: string;
}

export interface ChatRequest {
  baseUrl: string;
  key: string;
  client: string;
  model: string;
  messages: ChatMessage[];
  tools: ToolSpec[];
  maxTokens?: number | null;
  signal?: AbortSignal;
  onText?: (delta: string) => void;
  onReasoning?: (delta: string) => void;
  fetcher?: Fetch;
}

export class ModelError extends Error {
  constructor(
    readonly kind: "budget" | "auth" | "switched-off" | "rate" | "context" | "model" | "network" | "cancelled",
    message: string,
    readonly status = 0,
  ) {
    super(message);
  }
}

/** Turn a gateway error into one the developer can act on. */
export function classify(status: number, text: string): ModelError {
  const t = text.toLowerCase();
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
  usage?: Usage | null;
  error?: { message?: string };
}

/** Builds one turn from streamed chunks, joining tool call pieces by index. */
export class TurnBuilder {
  content = "";
  reasoning = "";
  finish = "";
  usage: Usage | null = null;
  private calls = new Map<number, ToolCall>();

  add(chunk: Chunk, onText?: (d: string) => void, onReasoning?: (d: string) => void): void {
    if (chunk.error?.message) throw classify(0, chunk.error.message);
    if (chunk.usage) this.usage = chunk.usage;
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

export async function chat(req: ChatRequest): Promise<Turn> {
  const fetcher = req.fetcher ?? fetch;
  const body: Record<string, unknown> = {
    model: req.model,
    messages: req.messages,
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
        "X-Posterra-Client": req.client,
      },
      body: JSON.stringify(body),
      signal: req.signal,
    });
  } catch (err) {
    if (req.signal?.aborted) throw new ModelError("cancelled", "Stopped.");
    throw new ModelError("network", `The gateway couldn't be reached: ${err instanceof Error ? err.message : String(err)}`);
  }
  if (!res.ok) throw classify(res.status, errorText(await res.text().catch(() => "")));
  const builder = new TurnBuilder();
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
    throw new ModelError("network", `The answer from the gateway was cut off: ${err instanceof Error ? err.message : String(err)}`);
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
