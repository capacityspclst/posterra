// The stdio transport for the developer's own MCP servers (personal mode):
// Posterra Code starts the server as a child process and exchanges
// newline-delimited JSON-RPC on its stdin and stdout. What it writes to
// stderr is kept, briefly, to explain a failure.

import { spawn, type ChildProcess, type SpawnOptions } from "node:child_process";
import type { RpcMessage, Transport } from "./mcp";

/** Environment variables a server inherits from VS Code. Everything else it gets only from its own `env`. */
const INHERITED_ENV =
  process.platform === "win32"
    ? ["APPDATA", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "PATH", "PATHEXT", "PROCESSOR_ARCHITECTURE", "PROGRAMFILES", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP", "USERNAME", "USERPROFILE", "COMSPEC"]
    : ["HOME", "LOGNAME", "PATH", "SHELL", "TERM", "USER", "LANG", "LC_ALL", "TMPDIR"];

/** The child's environment: the small inherited set, then the server's own variables. */
export function serverEnv(own: Record<string, string>, from: NodeJS.ProcessEnv = process.env): Record<string, string> {
  const env: Record<string, string> = {};
  for (const k of INHERITED_ENV) {
    const v = from[k];
    // Skip exported shell functions, as the MCP SDK does.
    if (v !== undefined && !v.startsWith("()")) env[k] = v;
  }
  return { ...env, ...own };
}

/** Quotes one argument for cmd.exe, so `npx` and other .cmd launchers work on Windows. */
function winQuote(a: string): string {
  return /^[\w\-./:=@\\]+$/.test(a) ? a : `"${a.replace(/(\\*)"/g, '$1$1\\"').replace(/(\\+)$/, "$1$1")}"`;
}

const MAX_LINE = 16 * 1024 * 1024;
const STDERR_KEEP = 2000;

type Spawn = (command: string, args: string[], options: SpawnOptions) => ChildProcess;

/** How to start a local MCP server and what to tell the extension. */
export interface StdioOptions {
  command: string;
  args: string[];
  env: Record<string, string>;
  cwd: string;
  /** The folders the server may work in, answered to roots/list. */
  roots: () => { uri: string; name: string }[];
  /** The server said its tools changed. */
  onToolsChanged?: () => void;
  /** The process ended or couldn't start; the reason in plain words. */
  onExit?: (problem: string) => void;
  /** Each stderr chunk, for an output channel. */
  onLog?: (text: string) => void;
  spawn?: Spawn;
}

interface Pending {
  resolve(m: RpcMessage): void;
  reject(e: Error): void;
  timer: NodeJS.Timeout;
}

/** An MCP server run as a child process, speaking JSON-RPC over stdin and stdout. */
export class StdioTransport implements Transport {
  private child: ChildProcess | null = null;
  private buffer = "";
  private stderr = "";
  private ended: string | null = null;
  private readonly pending = new Map<number | string, Pending>();

  constructor(private readonly o: StdioOptions) {}

  private start(): ChildProcess {
    if (this.child) return this.child;
    const win = process.platform === "win32";
    const options: SpawnOptions = {
      cwd: this.o.cwd,
      env: this.o.env,
      stdio: ["pipe", "pipe", "pipe"],
      windowsHide: true,
      // Its own process group, so stopping it also stops what it started (npx, uvx).
      detached: !win,
      shell: win,
    };
    const child = (this.o.spawn ?? spawn)(win ? winQuote(this.o.command) : this.o.command, win ? this.o.args.map(winQuote) : this.o.args, options);
    this.child = child;
    child.stdout?.setEncoding("utf8");
    child.stderr?.setEncoding("utf8");
    child.stdout?.on("data", (chunk: string) => this.read(chunk));
    child.stderr?.on("data", (chunk: string) => {
      this.stderr = (this.stderr + chunk).slice(-STDERR_KEEP);
      this.o.onLog?.(chunk);
    });
    child.stdin?.on("error", () => undefined); // reported through 'exit' instead
    child.on("error", (err: NodeJS.ErrnoException) => {
      this.end(err.code === "ENOENT" ? `Couldn't find the command ${this.o.command}. Check it's installed and on your PATH.` : `Couldn't start ${this.o.command}: ${err.message}`);
    });
    child.on("exit", (code, signal) => {
      const last = this.stderr.trim().split("\n").slice(-3).join(" ").slice(-400);
      this.end(`It stopped (${signal ? `signal ${signal}` : `exit code ${code}`})${last ? `: ${last}` : "."}`);
    });
    return child;
  }

  private end(problem: string): void {
    if (this.ended) return;
    this.ended = problem;
    for (const [id, p] of this.pending) {
      clearTimeout(p.timer);
      p.reject(new Error(problem));
      this.pending.delete(id);
    }
    this.o.onExit?.(problem);
  }

  private read(chunk: string): void {
    this.buffer += chunk;
    if (this.buffer.length > MAX_LINE) {
      this.end("It sent a message larger than 16 MB.");
      this.close();
      return;
    }
    let nl: number;
    while ((nl = this.buffer.indexOf("\n")) >= 0) {
      const line = this.buffer.slice(0, nl).trim();
      this.buffer = this.buffer.slice(nl + 1);
      if (!line) continue;
      let msg: RpcMessage;
      try {
        msg = JSON.parse(line) as RpcMessage;
      } catch {
        this.o.onLog?.(`(not JSON on stdout) ${line.slice(0, 200)}\n`);
        continue;
      }
      this.handle(msg);
    }
  }

  private handle(msg: RpcMessage): void {
    if (msg.method && msg.id !== undefined && msg.id !== null) {
      // A request from the server.
      if (msg.method === "ping") this.write({ jsonrpc: "2.0", id: msg.id, result: {} });
      else if (msg.method === "roots/list") this.write({ jsonrpc: "2.0", id: msg.id, result: { roots: this.o.roots() } });
      else this.write({ jsonrpc: "2.0", id: msg.id, error: { code: -32601, message: `Posterra Code doesn't support ${msg.method}.` } });
      return;
    }
    if (msg.method) {
      if (msg.method === "notifications/tools/list_changed") this.o.onToolsChanged?.();
      return;
    }
    if (msg.id === undefined || msg.id === null) return;
    const p = this.pending.get(msg.id);
    if (!p) return;
    clearTimeout(p.timer);
    this.pending.delete(msg.id);
    p.resolve(msg);
  }

  private write(msg: RpcMessage): void {
    this.child?.stdin?.write(`${JSON.stringify(msg)}\n`);
  }

  request(message: RpcMessage, timeoutMs: number): Promise<RpcMessage | null> {
    if (this.ended) return Promise.reject(new Error(this.ended));
    this.start();
    if (this.ended) return Promise.reject(new Error(this.ended));
    if (message.id === undefined || message.id === null) {
      this.write(message);
      return Promise.resolve(null);
    }
    const id = message.id;
    return new Promise<RpcMessage>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`It didn't answer ${message.method ?? "a request"} within ${Math.round(timeoutMs / 1000)} seconds.`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      this.write(message);
    });
  }

  /** Stops the server: closes its input, then asks it to stop, then makes it. */
  close(): void {
    const child = this.child;
    this.child = null;
    this.end("It was stopped.");
    if (!child || child.exitCode !== null) return;
    child.stdin?.end();
    const signal = (sig: NodeJS.Signals) => {
      if (child.exitCode !== null || child.signalCode !== null) return;
      try {
        if (child.pid && process.platform !== "win32") process.kill(-child.pid, sig);
        else child.kill(sig);
      } catch {
        // already gone
      }
    };
    setTimeout(() => signal("SIGTERM"), 1000).unref();
    setTimeout(() => signal("SIGKILL"), 4000).unref();
  }
}
