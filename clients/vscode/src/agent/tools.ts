// The agent's tools: what the model may call, and how each call is checked,
// approved and carried out. Every action asks Posterra's policies first (when a
// live policy applies), or in personal mode local guidance, then the developer
// unless they let it run on its own.

import { promises as fs } from "node:fs";
import * as path from "node:path";
import type { ToolSpec } from "../llm";
import type { McpTool } from "../mcp";
import { checkToolName, modelToolName } from "../mcp";
import { guidance } from "../guidance";
import type { ActionCheck, CheckResult } from "../posterra";
import type { AutoApprove, Item, Level, Mode } from "../protocol";
import { allowed, isSafeCommand } from "../skills/levels";
import { applyEdits, diffStats, listFiles, readForModel, readText, resolvePath, searchFiles, type Edit } from "./files";
import { clip, stripAnsi, type RunResult } from "./run";

/** A tool call as the panel shows it. */
export type ToolItem = Extract<Item, { kind: "tool" }>;

/** The developer's answer to an approval, with feedback for the agent. */
export interface Decision {
  approved: boolean;
  feedback?: string;
}

/** A file before and after a change, for the diff the developer approves. */
export interface EditPreview {
  abs: string;
  rel: string;
  before: string | null;
  after: string;
}

/** The connector tools the agent may use, from the Connector Hub or the developer's own MCP servers. */
export interface Hub {
  /** Where the tools come from: the Connector Hub (default), or the developer's own MCP servers. */
  kind?: "hub" | "local";
  tools: McpTool[];
  call(name: string, args: Record<string, unknown>): Promise<{ text: string; isError: boolean }>;
}

/** What the tools need from VS Code. Tests use a fake. */
export interface Host {
  root: string;
  workspace: string;
  autoApprove(): AutoApprove;
  commandTimeoutMs(): number;
  checksOn(): boolean;
  check(action: ActionCheck): Promise<CheckResult>;
  approve(item: ToolItem, preview?: EditPreview): Promise<Decision>;
  /** Waits for the developer's answer to a question item already shown. */
  ask(itemId: string): Promise<string>;
  writeFile(abs: string, content: string): Promise<void>;
  run(command: string, cwd: string, onOutput: (s: string) => void, signal: AbortSignal, timeoutMs: number): Promise<RunResult>;
  hub: Hub | null;
}

/**
 * What the guidance level and the running skill allow: which tools the model
 * sees and what runs without asking.
 */
export interface ToolScope {
  level: Level;
  /** A read-only skill: no edits or commands, whatever the mode. */
  readOnly: boolean;
  /** The connector tools a skill named; null when no skill limits them. */
  skillTools: string[] | null;
  /** The running skill's folder: its files can be read without asking. */
  skillDir?: string;
}

/** No skill, and the developer's own settings: today's behaviour. */
export const OPEN_SCOPE: ToolScope = { level: "expert", readOnly: false, skillTools: null };

/**
 * What a tool call needs from its task: the mode, the scope, cancellation, a way to show progress and a
 * way to keep a file's state for undo.
 */
export interface ToolContext {
  mode: Mode;
  scope: ToolScope;
  signal: AbortSignal;
  emit(item: Item): void;
  /** Remembers a file as it was before this task first changed it. */
  checkpoint(abs: string, before: string | null): void;
}

/** What a tool gives back to the model, and whether it ends the agent's turn. */
export interface ToolResult {
  content: string;
  /** Ends the agent's turn: the task is done, a plan is ready or the developer was asked. */
  stop?: "completion" | "plan";
}

const str = (description: string) => ({ type: "string", description });
const int = (description: string) => ({ type: "integer", description });

function spec(name: string, description: string, properties: Record<string, unknown>, required: string[]): ToolSpec {
  return { type: "function", function: { name, description, parameters: { type: "object", properties, required } } };
}

const READ_TOOLS: ToolSpec[] = [
  spec(
    "read_file",
    "Read a text file. Large files are shown in parts: use start_line and end_line to read more.",
    { path: str("Path relative to the workspace"), start_line: int("First line, from 1"), end_line: int("Last line") },
    ["path"],
  ),
  spec(
    "list_files",
    "List the files in a folder. Recursive by default; files ignored by Git are left out.",
    { path: str("Folder relative to the workspace; '.' for the top"), recursive: { type: "boolean", description: "Include subfolders (default true)" } },
    [],
  ),
  spec(
    "search_files",
    "Search file contents with a regular expression (case-insensitive). Returns matching lines with their file and line number.",
    {
      pattern: str("Regular expression, for example 'def handle_|class Handler'"),
      path: str("Folder to search, relative to the workspace (default '.')"),
      file_pattern: str("Only files matching this glob, for example '*.ts' or 'src/**/*.py'"),
    },
    ["pattern"],
  ),
  spec(
    "ask_followup_question",
    "Ask the developer a question when you need information you can't find in the code. Offer 2 to 5 short likely answers when you can.",
    { question: str("The question"), options: { type: "array", items: { type: "string" }, description: "Likely answers the developer can pick" } },
    ["question"],
  ),
];

const ACT_TOOLS: ToolSpec[] = [
  spec(
    "write_to_file",
    "Create a file, or replace a file's whole content. Folders are created as needed. For changes to part of an existing file, use replace_in_file.",
    { path: str("Path relative to the workspace"), content: str("The complete file content") },
    ["path", "content"],
  ),
  spec(
    "replace_in_file",
    "Change part of an existing file. Each edit replaces one exact piece of text with new text. Copy the search text exactly from the file, with enough lines to match only one place. Edits apply in order.",
    {
      path: str("Path relative to the workspace"),
      edits: {
        type: "array",
        description: "The changes, in order from the top of the file",
        items: {
          type: "object",
          properties: { search: str("Exact text to find"), replace: str("Text to put in its place") },
          required: ["search", "replace"],
        },
      },
    },
    ["path", "edits"],
  ),
  spec(
    "execute_command",
    "Run a shell command in the workspace (or in cwd). It can't read input and stops at a time limit. Returns the exit code and output.",
    {
      command: str("The command line"),
      cwd: str("Folder to run it in, relative to the workspace (default: the workspace)"),
      why: str("One plain sentence for the developer: why this command is needed"),
    },
    ["command"],
  ),
  spec(
    "attempt_completion",
    "Finish the task. Give a short summary of what you changed and how you checked it. The developer can reply to ask for more.",
    { result: str("Summary for the developer, in Markdown") },
    ["result"],
  ),
];

const PLAN_TOOLS: ToolSpec[] = [
  spec(
    "present_plan",
    "Show the developer your plan. They review it and switch to Act mode to carry it out.",
    { plan: str("The plan in Markdown: numbered steps, the files involved, and how you'll check the result") },
    ["plan"],
  ),
];

function inSkill(t: McpTool, names: string[] | null): boolean {
  return names === null || names.some((n) => n === t.name || n === modelToolName(t) || n === checkToolName(t));
}

function hubSpecs(tools: McpTool[], mode: Mode, scope: ToolScope): ToolSpec[] {
  const writes = mode === "act" && !scope.readOnly && allowed(scope.level, { editFiles: false, commands: false }).writeTools;
  return tools
    .filter((t) => inSkill(t, scope.skillTools))
    .filter((t) => writes || t.annotations?.readOnlyHint)
    .map((t) =>
      spec(
        modelToolName(t),
        `${t.title ? `${t.title}: ` : ""}${t.description ?? ""}`.slice(0, 1000) || t.name,
        (t.inputSchema?.properties as Record<string, unknown>) ?? {},
        (t.inputSchema?.required as string[]) ?? [],
      ),
    );
}

/**
 * The tools the model may call: the read tools, the mode's own tools (act: edit, run and finish; plan:
 * present a plan) unless the scope is read-only, and the connector tools.
 */
export function toolSpecs(mode: Mode, hub: Hub | null, scope: ToolScope = OPEN_SCOPE): ToolSpec[] {
  const own = scope.readOnly ? [] : mode === "act" ? ACT_TOOLS : PLAN_TOOLS;
  return [...READ_TOOLS, ...own, ...hubSpecs(hub?.tools ?? [], mode, scope)];
}

function inside(abs: string, dir: string | undefined): boolean {
  if (!dir) return false;
  const rel = path.relative(dir, abs);
  return rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel));
}

function parseArgs(raw: string): Record<string, unknown> {
  if (!raw || !raw.trim()) return {};
  const value = JSON.parse(raw) as unknown;
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("not an object");
  return value as Record<string, unknown>;
}

const s = (v: unknown): string => (typeof v === "string" ? v : v === undefined || v === null ? "" : String(v));
const n = (v: unknown): number | undefined => {
  const x = typeof v === "string" ? Number(v) : v;
  return typeof x === "number" && Number.isFinite(x) ? x : undefined;
};

function verbFor(name: string): string {
  return (
    {
      read_file: "Read",
      list_files: "List",
      search_files: "Search",
      write_to_file: "Write",
      replace_in_file: "Edit",
      execute_command: "Run",
    }[name] ?? "Use"
  );
}

/**
 * The command line from `command`, or from `cmd`, which some models send as
 * an argument list (gpt-oss, for example): ["bash", "-lc", "pytest -q"] is the
 * script itself, and other lists are quoted for the shell.
 */
export function commandLine(v: unknown): string {
  if (Array.isArray(v)) {
    const parts = v.map((x) => s(x));
    if (parts.length === 3 && /^(\/\S*\/)?(ba|z|da)?sh$/.test(parts[0]) && /^-l?c$/.test(parts[1])) return parts[2].trim();
    return parts.map((p) => (/^[\w@%+=:,./-]+$/.test(p) ? p : `'${p.replace(/'/g, `'\\''`)}'`)).join(" ").trim();
  }
  return s(v).trim();
}

/**
 * Runs the agent's tool calls: asks for approval, checks with Posterra, then reads, edits, runs commands
 * or calls connector tools.
 */
export class Tools {
  constructor(private readonly host: Host) {}

  private item(id: string, tool: string, target: string, extra: Partial<ToolItem> = {}): ToolItem {
    return { id, kind: "tool", tool, verb: verbFor(tool), target, status: "running", ...extra };
  }

  /**
   * Policy first, then approval. Returns null when the action may go ahead,
   * or the message for the model when it may not.
   */
  private async gate(
    ctx: ToolContext,
    item: ToolItem,
    action: ActionCheck,
    autoOk: boolean,
    preview?: EditPreview,
  ): Promise<string | null> {
    if (this.host.checksOn()) {
      item.status = "checking";
      ctx.emit(item);
      // auto: whether it would go ahead without asking, so Posterra can hold it to the organisation's level.
      const r = await this.host.check({ ...action, workspace: this.host.workspace, auto: autoOk });
      if (r.decision === "deny") {
        item.status = "blocked";
        item.policy = r.reasons.length ? r.reasons : ["A Posterra policy blocked this action."];
        ctx.emit(item);
        return `Posterra blocked this action under your organisation's policy: ${item.policy.join(" ")} Don't try to get around the policy. Choose another approach, or tell the developer what you need.`;
      }
      if (r.unavailable) item.note = r.reasons[0];
      if (r.decision === "ask") {
        autoOk = false;
        item.note = r.reasons.join(" ");
      }
    }
    if (!autoOk) {
      item.status = "approval";
      ctx.emit(item);
      const d = await this.host.approve(item, preview);
      if (!d.approved) {
        item.status = "denied";
        if (d.feedback) item.note = d.feedback;
        ctx.emit(item);
        return d.feedback
          ? `The developer didn't allow this action and said: ${d.feedback}`
          : "The developer didn't allow this action. Don't repeat it; continue another way or ask what they'd like.";
      }
    }
    item.status = "running";
    ctx.emit(item);
    return null;
  }

  async execute(callId: string, name: string, rawArgs: string, ctx: ToolContext): Promise<ToolResult> {
    const id = `tool-${callId}`;
    let args: Record<string, unknown>;
    try {
      args = parseArgs(rawArgs);
    } catch {
      ctx.emit(this.item(id, name, "", { status: "error", note: "The model sent arguments that weren't valid JSON." }));
      return { content: `Error: the arguments for ${name} weren't valid JSON. Call the tool again with a JSON object.` };
    }
    const offered = new Set(toolSpecs(ctx.mode, this.host.hub, ctx.scope).map((t) => t.function.name));
    if (!offered.has(name)) {
      const exists = toolSpecs("act", this.host.hub).some((t) => t.function.name === name);
      return {
        content: !exists
          ? `Error: there's no tool called ${name}.`
          : ctx.scope.readOnly
            ? `Error: ${name} isn't available: this skill only reads and answers.`
            : ctx.mode === "plan"
              ? `Error: ${name} isn't available in Plan mode. Finish exploring and call present_plan; the developer switches to Act mode to make changes.`
              : `Error: ${name} isn't available at the developer's guidance level. Choose another approach, or tell the developer what you need.`,
      };
    }
    try {
      switch (name) {
        case "read_file":
          return await this.readFile(id, args, ctx);
        case "list_files":
          return await this.listFiles(id, args, ctx);
        case "search_files":
          return await this.search(id, args, ctx);
        case "write_to_file":
          return await this.write(id, args, ctx);
        case "replace_in_file":
          return await this.replace(id, args, ctx);
        case "execute_command":
          return await this.command(id, args, ctx);
        case "ask_followup_question":
          return await this.question(id, args, ctx);
        case "attempt_completion":
          ctx.emit({ id, kind: "completion", text: s(args.result) || "Done." });
          return { content: "The developer has seen your summary. Wait for their reply.", stop: "completion" };
        case "present_plan":
          ctx.emit({ id, kind: "plan", text: s(args.plan) || "(empty plan)" });
          return { content: "The developer has seen your plan. Wait for them to reply or switch to Act mode.", stop: "plan" };
        default:
          return await this.hubCall(id, name, args, ctx);
      }
    } catch (err) {
      if (ctx.signal.aborted) throw err;
      const message = err instanceof Error ? err.message : String(err);
      return { content: `Error: ${message}` };
    }
  }

  private fail(ctx: ToolContext, item: ToolItem, message: string): ToolResult {
    item.status = "error";
    item.note = message;
    ctx.emit(item);
    return { content: `Error: ${message}` };
  }

  private async readFile(id: string, args: Record<string, unknown>, ctx: ToolContext): Promise<ToolResult> {
    const p = resolvePath(this.host.root, s(args.path));
    const start = n(args.start_line);
    const end = n(args.end_line);
    const range = start || end ? `:${start ?? 1}-${end ?? ""}` : "";
    const skillFile = p.outside && inside(p.abs, ctx.scope.skillDir);
    const item = this.item(id, "read_file", p.rel + range, { outside: p.outside && !skillFile, note: skillFile ? "From the skill's folder" : undefined });
    const blocked = await this.gate(ctx, item, { kind: "read", path: p.rel, outside_workspace: p.outside }, (!p.outside || skillFile) && this.host.autoApprove().readFiles);
    if (blocked) return { content: blocked };
    let text: string;
    try {
      text = await readForModel(p.abs, start, end);
    } catch (err) {
      const code = (err as NodeJS.ErrnoException).code;
      return this.fail(ctx, item, code === "ENOENT" ? `${p.rel} doesn't exist.` : err instanceof Error ? err.message : String(err));
    }
    item.status = "done";
    ctx.emit(item);
    return { content: text };
  }

  private async listFiles(id: string, args: Record<string, unknown>, ctx: ToolContext): Promise<ToolResult> {
    const p = resolvePath(this.host.root, s(args.path) || ".");
    const recursive = args.recursive !== false && args.recursive !== "false";
    const skillFile = p.outside && inside(p.abs, ctx.scope.skillDir);
    const item = this.item(id, "list_files", p.rel === "." ? this.host.workspace || "." : `${p.rel}/`, { outside: p.outside && !skillFile });
    const blocked = await this.gate(ctx, item, { kind: "read", path: p.rel, outside_workspace: p.outside }, (!p.outside || skillFile) && this.host.autoApprove().readFiles);
    if (blocked) return { content: blocked };
    let result: { files: string[]; truncated: boolean };
    try {
      result = await listFiles(this.host.root, p.abs, recursive, 1000);
    } catch (err) {
      return this.fail(ctx, item, (err as NodeJS.ErrnoException).code === "ENOENT" ? `${p.rel} doesn't exist.` : String(err));
    }
    item.status = "done";
    item.output = `${result.files.length}${result.truncated ? "+" : ""} files`;
    ctx.emit(item);
    if (!result.files.length) return { content: "(no files)" };
    return { content: result.files.join("\n") + (result.truncated ? "\n[More files not shown. List a subfolder to see them.]" : "") };
  }

  private async search(id: string, args: Record<string, unknown>, ctx: ToolContext): Promise<ToolResult> {
    const p = resolvePath(this.host.root, s(args.path) || ".");
    const pattern = s(args.pattern);
    const glob = s(args.file_pattern) || undefined;
    const item = this.item(id, "search_files", `/${pattern}/${glob ? ` in ${glob}` : ""}${p.rel !== "." ? ` under ${p.rel}` : ""}`, {
      outside: p.outside,
    });
    if (!pattern) return this.fail(ctx, item, "The search pattern is empty.");
    const blocked = await this.gate(ctx, item, { kind: "read", path: p.rel, outside_workspace: p.outside }, !p.outside && this.host.autoApprove().readFiles);
    if (blocked) return { content: blocked };
    let r: Awaited<ReturnType<typeof searchFiles>>;
    try {
      r = await searchFiles(p.outside ? p.abs : this.host.root, p.outside ? "." : p.rel, pattern, glob);
    } catch (err) {
      return this.fail(ctx, item, err instanceof Error ? err.message : String(err));
    }
    item.status = "done";
    item.output = `${r.hits.length}${r.truncated ? "+" : ""} matches in ${new Set(r.hits.map((h) => h.file)).size} files`;
    ctx.emit(item);
    if (!r.hits.length) return { content: `No matches in ${r.filesSearched} files.` };
    const lines = r.hits.map((h) => `${h.file}:${h.line}: ${h.text}`);
    return { content: lines.join("\n") + (r.truncated ? "\n[More matches not shown. Narrow the search.]" : "") };
  }

  private async applyChange(ctx: ToolContext, item: ToolItem, p: ReturnType<typeof resolvePath>, before: string | null, after: string): Promise<ToolResult> {
    item.diff = diffStats(before, after);
    const preview: EditPreview = { abs: p.abs, rel: p.rel, before, after };
    const auto = !p.outside && allowed(ctx.scope.level, this.host.autoApprove()).autoEdits;
    const blocked = await this.gate(ctx, item, { kind: "write", path: p.rel, outside_workspace: p.outside }, auto, preview);
    if (blocked) return { content: blocked };
    ctx.checkpoint(p.abs, before);
    await fs.mkdir(path.dirname(p.abs), { recursive: true });
    await this.host.writeFile(p.abs, after);
    item.status = "done";
    ctx.emit(item);
    const what = before === null ? "Created" : "Saved";
    return { content: `${what} ${p.rel} (${item.diff.added} lines added, ${item.diff.removed} removed).` };
  }

  private async write(id: string, args: Record<string, unknown>, ctx: ToolContext): Promise<ToolResult> {
    const p = resolvePath(this.host.root, s(args.path));
    const item = this.item(id, "write_to_file", p.rel, { outside: p.outside, changes: true });
    if (!s(args.path)) return this.fail(ctx, item, "No path was given.");
    let content = s(args.content);
    // Some models wrap the whole file in a code fence.
    const fence = /^```[\w.-]*\n([\s\S]*?)\n```\s*$/.exec(content);
    if (fence) content = fence[1];
    const before = await readText(p.abs);
    item.verb = before === null ? "Create" : "Write";
    if (before === content) {
      item.status = "done";
      item.note = "No change";
      ctx.emit(item);
      return { content: `${p.rel} already has exactly this content. Nothing changed.` };
    }
    return this.applyChange(ctx, item, p, before, content);
  }

  private async replace(id: string, args: Record<string, unknown>, ctx: ToolContext): Promise<ToolResult> {
    const p = resolvePath(this.host.root, s(args.path));
    const item = this.item(id, "replace_in_file", p.rel, { outside: p.outside, changes: true });
    const before = await readText(p.abs);
    if (before === null) return this.fail(ctx, item, `${p.rel} doesn't exist. Use write_to_file to create it.`);
    let edits = args.edits as Edit[] | string | undefined;
    if (typeof edits === "string") {
      try {
        edits = JSON.parse(edits) as Edit[];
      } catch {
        return this.fail(ctx, item, "The edits weren't a list of {search, replace} objects.");
      }
    }
    if (!Array.isArray(edits) || !edits.length) return this.fail(ctx, item, "No edits were given.");
    let after: string;
    try {
      after = applyEdits(before, edits.map((e) => ({ search: s(e?.search), replace: s(e?.replace) })));
    } catch (err) {
      return this.fail(ctx, item, err instanceof Error ? err.message : String(err));
    }
    if (after === before) {
      item.status = "done";
      item.note = "No change";
      ctx.emit(item);
      return { content: "The edits didn't change the file." };
    }
    return this.applyChange(ctx, item, p, before, after);
  }

  private async command(id: string, args: Record<string, unknown>, ctx: ToolContext): Promise<ToolResult> {
    const command = commandLine(args.command ?? args.cmd);
    const cwd = resolvePath(this.host.root, s(args.cwd) || ".");
    const item = this.item(id, "execute_command", command, { outside: cwd.outside, output: "", why: s(args.why).trim().slice(0, 300) || undefined });
    if (!command) return this.fail(ctx, item, "The command is empty.");
    if (cwd.outside || s(args.cwd)) item.note = `in ${cwd.rel}`;
    const may = allowed(ctx.scope.level, this.host.autoApprove()).autoCommands;
    let auto = !cwd.outside && (may === "all" || (may === "safe" && isSafeCommand(command)));
    if (auto) {
      // Even when commands run on their own, risky ones ask (local guidance).
      const g = guidance({ kind: "command", command });
      if (g.decision === "ask") {
        auto = false;
        item.note = g.reasons.join(" ");
      }
    }
    const blocked = await this.gate(ctx, item, { kind: "command", command, path: s(args.cwd) ? cwd.rel : undefined, outside_workspace: cwd.outside }, auto);
    if (blocked) return { content: blocked };
    let shown = "";
    let last = 0;
    const r = await this.host.run(
      command,
      cwd.abs,
      (chunk) => {
        shown += chunk;
        if (shown.length > 60_000) shown = shown.slice(-50_000);
        const t = Date.now();
        if (t - last > 120) {
          last = t;
          item.output = stripAnsi(shown);
          ctx.emit(item);
        }
      },
      ctx.signal,
      this.host.commandTimeoutMs(),
    );
    item.output = stripAnsi(shown);
    item.status = r.exitCode === 0 ? "done" : "error";
    item.note = r.stopped ? "Stopped" : r.timedOut ? "Stopped at the time limit" : r.exitCode === 0 ? undefined : `Exit code ${r.exitCode ?? "unknown"}`;
    ctx.emit(item);
    if (r.stopped) return { content: "The developer stopped the command." };
    const status = r.timedOut
      ? `The command was stopped after ${Math.round(this.host.commandTimeoutMs() / 1000)} seconds.`
      : `Exit code: ${r.exitCode ?? "unknown"}`;
    return { content: `${status}\nOutput:\n${clip(r.output) || "(no output)"}` };
  }

  private async question(id: string, args: Record<string, unknown>, ctx: ToolContext): Promise<ToolResult> {
    const options = Array.isArray(args.options) ? args.options.map(s).filter(Boolean).slice(0, 6) : [];
    const item: Item = { id, kind: "question", text: s(args.question) || "Could you say more?", options };
    ctx.emit(item);
    const answer = await this.host.ask(id);
    ctx.emit({ ...item, answer });
    return { content: `The developer answered: ${answer}` };
  }

  private async hubCall(id: string, name: string, args: Record<string, unknown>, ctx: ToolContext): Promise<ToolResult> {
    const hub = this.host.hub;
    const tool = hub?.tools.find((t) => modelToolName(t) === name);
    if (!hub || !tool) return { content: `Error: there's no tool called ${name}.` };
    const readOnly = Boolean(tool.annotations?.readOnlyHint);
    const argText = JSON.stringify(args);
    const verb = readOnly ? "Look up" : "Change";
    // "Look up" + "Look up a ticket" reads twice: drop the verb from the title.
    const title = tool.title && tool.title.toLowerCase().startsWith(`${verb.toLowerCase()} `) ? tool.title.slice(verb.length + 1) : tool.title;
    const item = this.item(id, name, tool.server && title ? `${title} · ${tool.server}` : title || tool.name, {
      verb,
      changes: !readOnly,
      note: argText.length > 2 ? argText.slice(0, 300) : undefined,
    });
    const blocked = await this.gate(ctx, item, { kind: "mcp", tool: checkToolName(tool), arguments: argText }, readOnly && this.host.autoApprove().connectorReads);
    if (blocked) return { content: blocked };
    const r = await hub.call(tool.name, args);
    item.status = r.isError ? "error" : "done";
    item.output = clip(r.text, 4000);
    ctx.emit(item);
    return { content: (r.isError ? "The tool reported an error:\n" : "") + clip(r.text) };
  }
}
