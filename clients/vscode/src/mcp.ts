// A small MCP client for the Connector Hub (Streamable HTTP). The Hub serves
// every connection the developer may use at /mcp, signed in with the same
// Posterra key. Only tools/list and tools/call are needed.

import type { Fetch } from "./posterra";
import { sseData } from "./llm";

export interface McpTool {
  name: string;
  title?: string;
  description?: string;
  inputSchema?: Record<string, unknown>;
  annotations?: { readOnlyHint?: boolean; destructiveHint?: boolean };
}

interface RpcAnswer {
  id?: number | string | null;
  result?: unknown;
  error?: { code?: number; message?: string };
}

export class McpClient {
  private id = 0;
  private session = "";
  private ready: Promise<void> | null = null;

  constructor(
    private readonly url: string,
    private readonly key: string,
    private readonly client: string,
    private readonly fetcher: Fetch = fetch,
  ) {}

  private async rpc(method: string, params: unknown, notify = false, timeoutMs = 60_000): Promise<unknown> {
    const id = ++this.id;
    const headers: Record<string, string> = {
      Authorization: `Bearer ${this.key}`,
      "Content-Type": "application/json",
      Accept: "application/json, text/event-stream",
      "X-Posterra-Client": this.client,
      "MCP-Protocol-Version": "2025-06-18",
    };
    if (this.session) headers["Mcp-Session-Id"] = this.session;
    const message = notify ? { jsonrpc: "2.0", method, params } : { jsonrpc: "2.0", id, method, params };
    const res = await this.fetcher(this.url, {
      method: "POST",
      headers,
      body: JSON.stringify(message),
      signal: AbortSignal.timeout(timeoutMs),
    });
    const sid = res.headers.get("mcp-session-id");
    if (sid) this.session = sid;
    if (notify) return null;
    if (res.status === 401 || res.status === 403) throw new Error("The Connector Hub didn't accept your Posterra key.");
    if (!res.ok) throw new Error(`The Connector Hub answered ${res.status}.`);
    let answer: RpcAnswer | undefined;
    if ((res.headers.get("content-type") ?? "").includes("text/event-stream") && res.body) {
      for await (const data of sseData(res.body)) {
        const msg = JSON.parse(data) as RpcAnswer;
        if (msg.id === id) {
          answer = msg;
          break;
        }
      }
    } else {
      answer = (await res.json()) as RpcAnswer;
    }
    if (!answer) throw new Error("The Connector Hub didn't answer.");
    if (answer.error) throw new Error(answer.error.message || "The Connector Hub returned an error.");
    return answer.result;
  }

  private init(): Promise<void> {
    this.ready ??= (async () => {
      await this.rpc("initialize", {
        protocolVersion: "2025-06-18",
        capabilities: {},
        clientInfo: { name: "posterra-vscode", version: "0.1.0" },
      });
      await this.rpc("notifications/initialized", {}, true);
    })().catch((err) => {
      this.ready = null;
      throw err;
    });
    return this.ready;
  }

  async listTools(): Promise<McpTool[]> {
    await this.init();
    const tools: McpTool[] = [];
    let cursor: string | undefined;
    for (let page = 0; page < 20; page++) {
      const result = (await this.rpc("tools/list", cursor ? { cursor } : {})) as { tools?: McpTool[]; nextCursor?: string };
      tools.push(...(result?.tools ?? []));
      cursor = result?.nextCursor;
      if (!cursor) break;
    }
    return tools;
  }

  /** Calls a tool and returns its content as text for the model. */
  async callTool(name: string, args: Record<string, unknown>): Promise<{ text: string; isError: boolean }> {
    await this.init();
    const result = (await this.rpc("tools/call", { name, arguments: args }, false, 120_000)) as {
      content?: { type: string; text?: string }[];
      structuredContent?: unknown;
      isError?: boolean;
    };
    const parts = (result?.content ?? []).map((c) => (c.type === "text" ? (c.text ?? "") : `[${c.type} content]`));
    let text = parts.join("\n").trim();
    if (!text && result?.structuredContent !== undefined) text = JSON.stringify(result.structuredContent, null, 2);
    return { text: text || "(no output)", isError: Boolean(result?.isError) };
  }
}

/** Tool names the model sees: hub__<name>, within the 64 characters the API allows. */
export function hubToolName(name: string): string {
  return `hub__${name.replace(/[^a-zA-Z0-9_-]/g, "_")}`.slice(0, 64);
}
