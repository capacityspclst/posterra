// A small MCP client: just initialize, tools/list and tools/call. It talks
// over a Transport: Streamable HTTP here (the Connector Hub, and the
// developer's own HTTP servers), or stdio (./mcp-stdio.ts) for servers the
// developer runs on their own computer in personal mode.

import type { Fetch } from "./posterra";
import { sseData } from "./llm";

/** The MCP protocol version Posterra Code speaks. */
export const MCP_PROTOCOL_VERSION = "2025-06-18";

/** A tool an MCP server offers. */
export interface McpTool {
  /** The tool's name; for a local server, "<server>.<tool>". */
  name: string;
  title?: string;
  description?: string;
  inputSchema?: Record<string, unknown>;
  annotations?: { readOnlyHint?: boolean; destructiveHint?: boolean };
  /** Set for tools from the developer's own MCP servers: the server's name. */
  server?: string;
}

/** A JSON-RPC message, request or response. */
export interface RpcMessage {
  jsonrpc?: "2.0";
  id?: number | string | null;
  method?: string;
  params?: unknown;
  result?: unknown;
  error?: { code?: number; message?: string };
}

/** Carries JSON-RPC messages to one MCP server. */
export interface Transport {
  /** Sends a request and resolves with its answer; a message without an id is a notification and resolves null. */
  request(message: RpcMessage, timeoutMs: number): Promise<RpcMessage | null>;
  close(): void;
}

/** Where and how to reach an MCP server over Streamable HTTP. */
export interface HttpTransportOptions {
  url: string;
  headers: Record<string, string>;
  /** Who answers, for messages: "The Connector Hub", or "Your MCP server github". */
  name: string;
  /** Said when the server refuses the credentials. */
  authProblem: string;
  fetcher?: Fetch;
}

/** Streamable HTTP: one POST per message; the answer is JSON or an event stream. */
export class HttpTransport implements Transport {
  private session = "";

  constructor(private readonly o: HttpTransportOptions) {}

  async request(message: RpcMessage, timeoutMs: number): Promise<RpcMessage | null> {
    const headers: Record<string, string> = {
      ...this.o.headers,
      "Content-Type": "application/json",
      Accept: "application/json, text/event-stream",
      "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
    };
    if (this.session) headers["Mcp-Session-Id"] = this.session;
    const res = await (this.o.fetcher ?? fetch)(this.o.url, {
      method: "POST",
      headers,
      body: JSON.stringify(message),
      signal: AbortSignal.timeout(timeoutMs),
    });
    const sid = res.headers.get("mcp-session-id");
    if (sid) this.session = sid;
    if (message.id === undefined) return null;
    if (res.status === 401 || res.status === 403) throw new Error(this.o.authProblem);
    if (!res.ok) throw new Error(`${this.o.name} answered ${res.status}.`);
    if ((res.headers.get("content-type") ?? "").includes("text/event-stream") && res.body) {
      for await (const data of sseData(res.body)) {
        const msg = JSON.parse(data) as RpcMessage;
        if (msg.id === message.id) return msg;
      }
      return null;
    }
    return (await res.json()) as RpcMessage;
  }

  close(): void {
    if (!this.session) return;
    // Ends the session on the server; nothing waits for it.
    const headers = { ...this.o.headers, "Mcp-Session-Id": this.session, "MCP-Protocol-Version": MCP_PROTOCOL_VERSION };
    this.session = "";
    void (this.o.fetcher ?? fetch)(this.o.url, { method: "DELETE", headers, signal: AbortSignal.timeout(5000) }).catch(() => undefined);
  }
}

/** One MCP server: initializes once, then lists and calls tools. */
export class McpSession {
  private id = 0;
  private ready: Promise<void> | null = null;

  constructor(
    private readonly transport: Transport,
    /** Who answers, for messages. */
    private readonly name: string,
    /** What this client offers the server (roots, for a local one). */
    private readonly capabilities: Record<string, unknown> = {},
    private readonly version = "0.1.0",
  ) {}

  private async rpc(method: string, params: unknown, timeoutMs = 60_000): Promise<unknown> {
    const id = ++this.id;
    const answer = await this.transport.request({ jsonrpc: "2.0", id, method, params }, timeoutMs);
    if (!answer) throw new Error(`${this.name} didn't answer.`);
    if (answer.error) throw new Error(answer.error.message || `${this.name} returned an error.`);
    return answer.result;
  }

  /** Connects. Called by the others; call it directly to find problems early. */
  init(timeoutMs = 60_000): Promise<void> {
    this.ready ??= (async () => {
      await this.rpc(
        "initialize",
        { protocolVersion: MCP_PROTOCOL_VERSION, capabilities: this.capabilities, clientInfo: { name: "posterra-vscode", version: this.version } },
        timeoutMs,
      );
      await this.transport.request({ jsonrpc: "2.0", method: "notifications/initialized", params: {} }, timeoutMs);
    })().catch((err) => {
      this.ready = null;
      throw err;
    });
    return this.ready;
  }

  async listTools(timeoutMs = 60_000): Promise<McpTool[]> {
    await this.init();
    const tools: McpTool[] = [];
    let cursor: string | undefined;
    for (let page = 0; page < 20; page++) {
      const result = (await this.rpc("tools/list", cursor ? { cursor } : {}, timeoutMs)) as { tools?: McpTool[]; nextCursor?: string };
      tools.push(...(result?.tools ?? []));
      cursor = result?.nextCursor;
      if (!cursor) break;
    }
    return tools;
  }

  /** Calls a tool and returns its content as text for the model. */
  async callTool(name: string, args: Record<string, unknown>): Promise<{ text: string; isError: boolean }> {
    await this.init();
    const result = (await this.rpc("tools/call", { name, arguments: args }, 120_000)) as {
      content?: { type: string; text?: string }[];
      structuredContent?: unknown;
      isError?: boolean;
    };
    const parts = (result?.content ?? []).map((c) => (c.type === "text" ? (c.text ?? "") : `[${c.type} content]`));
    let text = parts.join("\n").trim();
    if (!text && result?.structuredContent !== undefined) text = JSON.stringify(result.structuredContent, null, 2);
    return { text: text || "(no output)", isError: Boolean(result?.isError) };
  }

  close(): void {
    this.ready = null;
    this.transport.close();
  }
}

/**
 * The Connector Hub (Streamable HTTP). The Hub serves every connection the
 * developer may use at /mcp, signed in with the same Posterra key.
 */
export class McpClient extends McpSession {
  constructor(url: string, key: string, client: string, fetcher: Fetch = fetch) {
    super(
      new HttpTransport({
        url,
        headers: { Authorization: `Bearer ${key}`, "X-Posterra-Client": client },
        name: "The Connector Hub",
        authProblem: "The Connector Hub didn't accept your Posterra key.",
        fetcher,
      }),
      "The Connector Hub",
    );
  }
}

function safeName(name: string): string {
  return name.replace(/[^a-zA-Z0-9_-]/g, "_");
}

/** Tool names the model sees: hub__<name>, within the 64 characters the API allows. */
export function hubToolName(name: string): string {
  return `hub__${safeName(name)}`.slice(0, 64);
}

/** The name the model sees for any MCP tool: hub__<name>, or mcp__<server>__<tool> for the developer's own servers. */
export function modelToolName(t: McpTool): string {
  if (!t.server) return hubToolName(t.name);
  return `mcp__${t.server}__${safeName(t.name.slice(t.server.length + 1))}`.slice(0, 64);
}

/** The tool as action checks and the history name it: hub/<name> or mcp/<server>.<tool>. */
export function checkToolName(t: McpTool): string {
  return `${t.server ? "mcp" : "hub"}/${t.name}`;
}
