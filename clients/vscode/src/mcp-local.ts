// The developer's own MCP servers, for personal mode (docs/posterra-code.md,
// "Your own MCP servers"). They're listed in ~/.posterra/mcp.json and in the
// workspace's .posterra/mcp.json, in the usual `mcpServers` format, and run
// over stdio or Streamable HTTP. Organisation mode uses the Connector Hub
// instead.
//
// A workspace's servers are the repository's content: one starts only after
// the developer has seen exactly what it runs and allowed it, and again after
// its entry changes. The developer's own file is theirs, so its servers start
// without asking.

import { createHash } from "node:crypto";
import { pathToFileURL } from "node:url";
import type { Hub } from "./agent/tools";
import { HttpTransport, McpSession, type McpTool, type Transport } from "./mcp";
import { serverEnv, StdioTransport, type StdioOptions } from "./mcp-stdio";
import type { Fetch } from "./posterra";
import type { McpServerView } from "./protocol";

/** Whose file a server came from: the developer's own or the workspace's. */
export type ServerSource = "user" | "workspace";

/** One MCP server from an mcp.json file, checked and with its variables filled in. */
export interface ServerConfig {
  name: string;
  source: ServerSource;
  /** The file it came from. */
  file: string;
  transport: "stdio" | "http";
  command: string;
  args: string[];
  env: Record<string, string>;
  cwd: string;
  url: string;
  headers: Record<string, string>;
  /** Turned off with "disabled": true. */
  disabled: boolean;
  /** Environment variables its entry reads with ${env:NAME} or ${NAME}. */
  reads: string[];
  /** Identifies the entry as written, for approvals. */
  fingerprint: string;
}

/** The most local MCP servers Posterra Code starts. */
export const MAX_SERVERS = 20;
/** The most tools it offers the model from local servers. */
export const MAX_TOOLS = 128;
const NAME = /^[A-Za-z0-9_-]{1,32}$/;
const KNOWN_TYPES = new Set(["stdio", "http", "streamable-http", "streamableHttp"]);

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function stringMap(v: unknown): Record<string, string> | null {
  if (v === undefined) return {};
  if (!isObject(v)) return null;
  const out: Record<string, string> = {};
  for (const [k, x] of Object.entries(v)) {
    if (typeof x !== "string") return null;
    out[k] = x;
  }
  return out;
}

const VAR = /\$\{(?:env:)?([A-Za-z_][A-Za-z0-9_]*)\}/g;

/** Environment variables a string reads, apart from ${workspaceFolder} and ${userHome}. */
function readsOf(values: string[]): string[] {
  const names = new Set<string>();
  for (const v of values) for (const m of v.matchAll(VAR)) if (m[1] !== "workspaceFolder" && m[1] !== "userHome") names.add(m[1]);
  return [...names].sort();
}

/** The values ${workspaceFolder}, ${userHome} and ${env:NAME} stand for in mcp.json. */
export interface Vars {
  workspaceFolder: string;
  userHome: string;
  env: NodeJS.ProcessEnv;
}

/** Fills in ${workspaceFolder}, ${userHome}, ${env:NAME} and ${NAME}. Missing variables are listed, not guessed. */
export function expand(value: string, vars: Vars, missing: Set<string>): string {
  return value.replace(VAR, (whole, name: string) => {
    if (name === "workspaceFolder" && !whole.includes("env:")) return vars.workspaceFolder;
    if (name === "userHome" && !whole.includes("env:")) return vars.userHome;
    const v = vars.env[name];
    if (v === undefined) {
      missing.add(name);
      return "";
    }
    return v;
  });
}

/** Reads one mcp.json. Unknown keys are ignored: other tools share the format. */
export function parseMcpConfig(text: string, source: ServerSource, file: string): { servers: ServerConfig[]; problems: string[] } {
  const where = source === "user" ? "~/.posterra/mcp.json" : ".posterra/mcp.json";
  let doc: unknown;
  try {
    doc = JSON.parse(text);
  } catch (err) {
    return { servers: [], problems: [`${where} isn't valid JSON (${(err as Error).message}). Comments aren't allowed.`] };
  }
  const list = isObject(doc) ? (doc.mcpServers ?? doc.servers) : undefined;
  if (!isObject(list)) return { servers: [], problems: [`${where} needs an "mcpServers" object, like {"mcpServers": {"name": {"command": "…"}}}.`] };
  const servers: ServerConfig[] = [];
  const problems: string[] = [];
  for (const [name, entry] of Object.entries(list)) {
    const bad = (why: string) => problems.push(`${name} in ${where}: ${why}`);
    if (!NAME.test(name)) {
      bad("a name may have only letters, digits, - and _, up to 32.");
      continue;
    }
    if (!isObject(entry)) {
      bad("should be an object.");
      continue;
    }
    const type = entry.type;
    if (type === "sse") {
      bad('uses the older SSE transport, which Posterra Code doesn\'t support. Most servers also offer Streamable HTTP ("type": "http").');
      continue;
    }
    if (type !== undefined && (typeof type !== "string" || !KNOWN_TYPES.has(type))) {
      bad('"type" should be "stdio" or "http".');
      continue;
    }
    const hasCommand = entry.command !== undefined;
    const hasUrl = entry.url !== undefined;
    if (hasCommand && hasUrl) {
      bad('has both "command" and "url"; keep one.');
      continue;
    }
    const transport: "stdio" | "http" = type === "stdio" || (type === undefined && hasCommand) ? "stdio" : "http";
    const env = stringMap(entry.env);
    const headers = stringMap(entry.headers);
    const args = entry.args ?? [];
    if (transport === "stdio") {
      if (typeof entry.command !== "string" || !entry.command.trim()) {
        bad('needs a "command" to run.');
        continue;
      }
      if (!Array.isArray(args) || args.some((a) => typeof a !== "string")) {
        bad('"args" should be a list of strings.');
        continue;
      }
      if (env === null) {
        bad('"env" should map names to strings.');
        continue;
      }
      if (entry.cwd !== undefined && typeof entry.cwd !== "string") {
        bad('"cwd" should be a folder path.');
        continue;
      }
    } else {
      if (typeof entry.url !== "string" || !entry.url.trim()) {
        bad('needs a "url", or a "command" to run.');
        continue;
      }
      if (headers === null) {
        bad('"headers" should map names to strings.');
        continue;
      }
    }
    const command = transport === "stdio" ? String(entry.command) : "";
    const cwd = typeof entry.cwd === "string" ? entry.cwd : "";
    const url = transport === "http" ? String(entry.url) : "";
    const strArgs = transport === "stdio" ? (args as string[]) : [];
    const own = transport === "stdio" ? (env ?? {}) : {};
    const hdrs = transport === "http" ? (headers ?? {}) : {};
    const fingerprint = createHash("sha256")
      .update(JSON.stringify([source, file, name, transport, command, strArgs, Object.entries(own).sort(), cwd, url, Object.entries(hdrs).sort()]))
      .digest("hex");
    servers.push({
      name,
      source,
      file,
      transport,
      command,
      args: strArgs,
      env: own,
      cwd,
      url,
      headers: hdrs,
      disabled: entry.disabled === true,
      reads: readsOf([command, ...strArgs, ...Object.values(own), cwd, url, ...Object.values(hdrs)]),
      fingerprint,
    });
  }
  return { servers, problems };
}

/**
 * The servers to run: the developer's own first, then the workspace's. A
 * workspace server can't take the name of one of the developer's, so a
 * repository can't stand in for a server they set up themselves.
 */
export function mergeServers(user: ServerConfig[], workspace: ServerConfig[]): { servers: ServerConfig[]; problems: string[] } {
  const problems: string[] = [];
  const taken = new Set(user.map((s) => s.name));
  const servers = [...user];
  for (const s of workspace) {
    if (taken.has(s.name)) problems.push(`${s.name} in .posterra/mcp.json has the same name as one of your own servers, so yours is used. Rename one to use both.`);
    else servers.push(s);
  }
  if (servers.length > MAX_SERVERS) {
    problems.push(`Only the first ${MAX_SERVERS} MCP servers are used.`);
    servers.length = MAX_SERVERS;
  }
  return { servers, problems };
}

/** A command line to show the developer, quoted where needed. */
export function commandLine(s: ServerConfig): string {
  return [s.command, ...s.args].map((a) => (/^[\w\-./:=@${}]+$/.test(a) ? a : JSON.stringify(a))).join(" ");
}

/** Where a non-local HTTP server must use HTTPS. */
function plainHttpProblem(url: string): string | null {
  let u: URL;
  try {
    u = new URL(url);
  } catch {
    return `${url} isn't a valid address.`;
  }
  if (u.protocol === "https:") return null;
  if (u.protocol !== "http:") return `${url} should start with https://.`;
  const host = u.hostname.replace(/^\[|\]$/g, "");
  return host === "localhost" || host === "::1" || /^127\./.test(host) ? null : `${url} uses plain http to another computer; use https.`;
}

/** One mcp.json file as read. */
export interface FileRead {
  path: string;
  source: ServerSource;
  /** null when the file doesn't exist. */
  text: string | null;
}

/** Approvals of workspace servers, by fingerprint, kept in the extension's global storage. */
export interface ApprovalStore {
  get<T>(key: string, fallback: T): T;
  update(key: string, value: unknown): Thenable<void> | Promise<void>;
}

const APPROVED_KEY = "posterra.mcp.approved";

/** What the local MCP manager needs from the extension. */
export interface LocalToolsOptions {
  /** The two files, read fresh each time. */
  read(): Promise<FileRead[]>;
  vars(): Vars;
  store: ApprovalStore;
  /** The workspace folder: stdio servers start there unless they set cwd; it's also their root. */
  root(): string;
  /** Something changed that the panel shows. */
  onChange(): void;
  onLog?(server: string, text: string): void;
  fetcher?: Fetch;
  spawn?: StdioOptions["spawn"];
  /** Tests make their own transports. */
  transport?: (s: ServerConfig, hooks: { onToolsChanged(): void; onExit(problem: string): void }) => Transport;
  version?: string;
}

interface Running {
  config: ServerConfig;
  session: McpSession | null;
  state: McpServerView["state"];
  tools: McpTool[];
  problem?: string;
}

/** Runs the developer's MCP servers and offers their tools as one Hub. */
export class LocalTools {
  private servers = new Map<string, Running>();
  private problems: string[] = [];
  private loading: Promise<void> | null = null;
  private readonly hub: Hub;

  constructor(private readonly o: LocalToolsOptions) {
    const tools: McpTool[] = [];
    this.hub = {
      kind: "local",
      tools,
      call: (name, args) => this.call(name, args),
    };
  }

  private approved(s: ServerConfig): boolean {
    return s.source === "user" || this.o.store.get<string[]>(APPROVED_KEY, []).includes(s.fingerprint);
  }

  /** Reads the files, starts what's new or changed, stops what's gone. Returns the tools, or null when there are none. */
  async load(): Promise<Hub | null> {
    this.loading ??= this.doLoad().finally(() => {
      this.loading = null;
    });
    await this.loading;
    return this.hub.tools.length ? this.hub : null;
  }

  private async doLoad(): Promise<void> {
    const files = await this.o.read();
    const problems: string[] = [];
    const parsed: Record<ServerSource, ServerConfig[]> = { user: [], workspace: [] };
    for (const f of files) {
      if (f.text === null) continue;
      const r = parseMcpConfig(f.text, f.source, f.path);
      parsed[f.source].push(...r.servers);
      problems.push(...r.problems);
    }
    const merged = mergeServers(parsed.user, parsed.workspace);
    problems.push(...merged.problems);
    this.problems = problems;

    const wanted = new Map(merged.servers.map((s) => [s.name, s]));
    for (const [name, r] of this.servers) {
      const next = wanted.get(name);
      if (!next || next.fingerprint !== r.config.fingerprint || next.disabled !== r.config.disabled) {
        this.servers.delete(name);
        r.session?.close();
      }
    }
    const starts: Promise<void>[] = [];
    for (const s of merged.servers) {
      const have = this.servers.get(s.name);
      // Keep what runs; try a failed one again; look again at one waiting (another window may have allowed it).
      if (have && have.state !== "waiting" && have.state !== "failed") continue;
      have?.session?.close();
      const r: Running = { config: s, session: null, state: "off", tools: [] };
      this.servers.set(s.name, r);
      if (s.disabled) continue;
      if (!this.approved(s)) {
        r.state = "waiting";
        continue;
      }
      starts.push(this.start(r));
    }
    this.rebuild();
    this.o.onChange();
    await Promise.allSettled(starts);
  }

  private async start(r: Running): Promise<void> {
    const s = r.config;
    r.state = "starting";
    r.problem = undefined;
    r.tools = [];
    const vars = this.o.vars();
    const missing = new Set<string>();
    const x = (v: string) => expand(v, vars, missing);
    const fail = (problem: string) => {
      r.state = "failed";
      r.problem = problem;
      r.tools = [];
      const old = r.session;
      r.session = null;
      old?.close();
      this.rebuild();
      this.o.onChange();
    };
    const hooks = {
      onToolsChanged: () => {
        if (this.servers.get(s.name) === r && r.state === "running") void this.list(r);
      },
      onExit: (problem: string) => {
        if (this.servers.get(s.name) === r && r.session && r.state !== "failed") fail(problem);
      },
    };
    let transport: Transport;
    if (this.o.transport) {
      transport = this.o.transport(s, hooks);
    } else if (s.transport === "stdio") {
      const env: Record<string, string> = {};
      for (const [k, v] of Object.entries(s.env)) env[k] = x(v);
      const command = x(s.command);
      const args = s.args.map(x);
      const cwd = s.cwd ? x(s.cwd) : this.o.root() || vars.userHome;
      if (missing.size) return fail(`It needs ${[...missing].map((m) => `$${m}`).join(", ")}, which ${missing.size === 1 ? "isn't" : "aren't"} set in VS Code's environment.`);
      const root = this.o.root();
      transport = new StdioTransport({
        command,
        args,
        env: serverEnv(env),
        cwd,
        roots: () => (root ? [{ uri: pathToFileURL(root).href, name: root.split(/[\\/]/).pop() || root }] : []),
        onToolsChanged: hooks.onToolsChanged,
        onExit: hooks.onExit,
        onLog: (text) => this.o.onLog?.(s.name, text),
        spawn: this.o.spawn,
      });
    } else {
      const url = x(s.url);
      const headers: Record<string, string> = {};
      for (const [k, v] of Object.entries(s.headers)) headers[k] = x(v);
      if (missing.size) return fail(`It needs ${[...missing].map((m) => `$${m}`).join(", ")}, which ${missing.size === 1 ? "isn't" : "aren't"} set in VS Code's environment.`);
      const plain = plainHttpProblem(url);
      if (plain) return fail(plain);
      transport = new HttpTransport({
        url,
        headers,
        name: `Your MCP server ${s.name}`,
        authProblem: `${s.name} didn't accept the credentials in its headers.`,
        fetcher: this.o.fetcher,
      });
    }
    const caps = s.transport === "stdio" ? { roots: { listChanged: false } } : {};
    r.session = new McpSession(transport, `Your MCP server ${s.name}`, caps, this.o.version);
    this.o.onChange();
    try {
      await r.session.init(60_000);
      await this.list(r);
    } catch (err) {
      if (this.servers.get(s.name) === r && (r.state as McpServerView["state"]) !== "failed") fail(err instanceof Error ? err.message : String(err));
    }
  }

  private async list(r: Running): Promise<void> {
    const tools = await r.session!.listTools(30_000);
    if (this.servers.get(r.config.name) !== r || !r.session) return;
    r.tools = tools
      .filter((t) => typeof t?.name === "string" && t.name)
      .map((t) => ({ ...t, name: `${r.config.name}.${t.name}`, server: r.config.name }));
    r.state = "running";
    this.rebuild();
    this.o.onChange();
  }

  /** Puts the running servers' tools in the Hub, in place: a task already running sees the change. */
  private rebuild(): void {
    const all: McpTool[] = [];
    for (const r of this.servers.values()) if (r.state === "running") all.push(...r.tools);
    const over = all.length > MAX_TOOLS;
    this.hub.tools.splice(0, this.hub.tools.length, ...all.slice(0, MAX_TOOLS));
    this.problems = this.problems.filter((p) => !p.startsWith("Only the first ") || !p.includes(" MCP tools "));
    if (over) this.problems.push(`Only the first ${MAX_TOOLS} MCP tools are offered to the model (your servers have ${all.length}). Turn off servers you don't need with "disabled": true.`);
  }

  private async call(name: string, args: Record<string, unknown>): Promise<{ text: string; isError: boolean }> {
    const dot = name.indexOf(".");
    const r = this.servers.get(name.slice(0, dot));
    if (!r || !r.session || r.state !== "running") return { text: `The MCP server ${name.slice(0, dot)} isn't running${r?.problem ? `: ${r.problem}` : "."}`, isError: true };
    return r.session.callTool(name.slice(dot + 1), args);
  }

  /** The tools now, or null when no server offers any. */
  current(): Hub | null {
    return this.hub.tools.length ? this.hub : null;
  }

  /** The workspace server waiting for approval, for the review dialog. */
  pending(name: string): ServerConfig | null {
    const r = this.servers.get(name);
    return r && r.state === "waiting" ? r.config : null;
  }

  /** The developer allowed a workspace server: remember its entry as written, then start it. */
  async approve(name: string): Promise<void> {
    const r = this.servers.get(name);
    if (!r || r.state !== "waiting") return;
    const list = this.o.store.get<string[]>(APPROVED_KEY, []).filter((f) => f !== r.config.fingerprint);
    await this.o.store.update(APPROVED_KEY, [...list, r.config.fingerprint].slice(-200));
    await this.start(r);
  }

  /** Starts a stopped or failed server again. */
  async restart(name: string): Promise<void> {
    const r = this.servers.get(name);
    if (!r || r.state === "waiting" || r.config.disabled) return;
    const old = r.session;
    r.session = null;
    old?.close();
    await this.start(r);
  }

  views(): McpServerView[] {
    return [...this.servers.values()].map((r) => ({
      name: r.config.name,
      source: r.config.source,
      transport: r.config.transport,
      target: r.config.transport === "stdio" ? commandLine(r.config) : r.config.url,
      state: r.state,
      tools: r.tools.length,
      problem: r.problem,
    }));
  }

  configProblems(): string[] {
    return this.problems;
  }

  /** Stops every server. */
  stop(): void {
    const all = [...this.servers.values()];
    this.servers.clear();
    for (const r of all) r.session?.close();
    this.hub.tools.splice(0);
    this.problems = [];
  }
}
