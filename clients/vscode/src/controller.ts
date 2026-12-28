// Ties it together: the connection (through a Backend: the organisation's
// Posterra, or in personal mode the developer's own provider key) and its
// refresh, the spend badge, the current task, the panel (webview) and the
// status bar.

import { promises as fsp } from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import * as vscode from "vscode";
import { globToRegExp, listFiles, resolvePath } from "./agent/files";
import { attachMentions } from "./agent/mentions";
import { systemPrompt, workspaceRules } from "./agent/prompt";
import { newId, Task, titleFrom, type TaskDeps } from "./agent/task";
import type { Hub } from "./agent/tools";
import { organisationBackend } from "./backend/organisation";
import { personalBackend, serviceUrl, type PersonalConnection } from "./backend/personal";
import type { Backend, BackendKind } from "./backend/types";
import { PROVIDERS, type PriceOverrides, type ProviderId } from "./catalog";
import { cleanThresholds, type BudgetView } from "./budget";
import { History } from "./history";
import { commandLine, LocalTools, type FileRead } from "./mcp-local";
import { DiffContent, VsHost } from "./host";
import { exchangeSignInCode, normalizeUrl, parseSignInLink, PosterraError, type ActionCheck } from "./posterra";
import type { AutoApprove, Connection, FromPanel, IdeConfig, Item, Level, Mode, PanelState, Role, SkillCard, ToPanel } from "./protocol";
import { LEVELS, minLevel } from "./skills/levels";
import { activate, changedFiles, gitChanges, loadSkills, skillFolders, toCard, type Skill } from "./skills/load";
import { clearOrgSkills, syncOrgSkills } from "./skills/org";
import { failingTests } from "./skills/match";

const KEY_SECRET = "posterra.key";
const PERSONAL_KEY_SECRET = "posterra.personal.key";
/** Plan or Act (globalState; not the posterra.mode setting, which locks the connection kind). */
const MODE_STATE = "posterra.mode";
const MODEL_STATE = "posterra.model";
/** "organisation" or "personal": which way the developer signed in last. */
const KIND_STATE = "posterra.connectionKind";
/** The personal service: { provider, baseUrl }. */
const PERSONAL_STATE = "posterra.personal";
/** Built-in skills in the order the panel shows them. */
const BUILT_IN_ORDER = [
  "explain-code",
  "find-where",
  "fix-failing-test",
  "write-tests",
  "add-small-feature",
  "clean-up-file",
  "review-my-changes",
  "write-commit-message",
];
const SOURCE_ORDER = ["organisation", "repository", "user", "built-in"];

function settings() {
  return vscode.workspace.getConfiguration("posterra");
}

/**
 * The agent panel's controller: connects to Posterra or the developer's service, keeps the panel's state,
 * and runs tasks.
 */
export class Controller implements vscode.WebviewViewProvider, vscode.Disposable {
  private view: vscode.WebviewView | undefined;
  private config: IdeConfig | null = null;
  private connection: Connection = { state: "signed-out", gatewayUrl: "" };
  private task: Task | null = null;
  private hub: Hub | null = null;
  private hubAt = 0;
  private screen: "chat" | "history" = "chat";
  private timer: NodeJS.Timeout | undefined;
  private refreshing: Promise<void> | null = null;
  private queued: boolean | null = null;
  private refreshedAt = 0;
  private saveTimer: NodeJS.Timeout | undefined;
  private stateTimer: NodeJS.Timeout | undefined;
  private fileCache: { at: number; files: string[] } | null = null;
  private skills: Skill[] = [];
  private skillCards: SkillCard[] = [];
  private skillProblems: string[] = [];
  private skillsAt = 0;
  /** Organisation mode: the skill list and sources last synced, and skills that could not be downloaded. */
  private orgSkillsSig = "";
  private orgSkillProblems: string[] = [];
  private skillsTimer: NodeJS.Timeout | undefined;
  private mcpTimer: NodeJS.Timeout | undefined;
  private mcpLog: vscode.OutputChannel | undefined;
  private readonly localTools: LocalTools;
  private readonly backends: Record<BackendKind, Backend>;
  private readonly history: History;
  private readonly host: VsHost;
  private readonly status: vscode.StatusBarItem;
  private readonly disposables: vscode.Disposable[] = [];
  private readonly version: string;

  constructor(
    private readonly ctx: vscode.ExtensionContext,
    diffs: DiffContent,
  ) {
    this.version = String(ctx.extension.packageJSON.version ?? "0.0.0");
    this.localTools = new LocalTools({
      read: () => this.readMcpFiles(),
      vars: () => ({ workspaceFolder: this.host.root, userHome: os.homedir(), env: process.env }),
      store: ctx.globalState,
      root: () => this.host.root,
      onChange: () => {
        // Servers start and stop on their own time: offer what runs now.
        if (this.kind() === "personal" && this.config) this.hub = this.localTools.current();
        this.pushState();
      },
      onLog: (server, text) => {
        this.mcpLog ??= vscode.window.createOutputChannel("Posterra Code: MCP servers");
        this.mcpLog.append(`[${server}] ${text}${text.endsWith("\n") ? "" : "\n"}`);
      },
      version: this.version,
    });
    this.backends = {
      organisation: organisationBackend({
        url: () => settings().get<string>("gatewayUrl", ""),
        key: () => Promise.resolve(ctx.secrets.get(KEY_SECRET)),
        version: this.version,
        connectors: () => settings().get<boolean>("connectors.enabled", true),
      }),
      personal: personalBackend({
        connection: () => this.personalConnection(),
        key: () => Promise.resolve(ctx.secrets.get(PERSONAL_KEY_SECRET)),
        budget: () => settings().get<number>("personal.monthlyBudget", 0),
        prices: () => settings().get<PriceOverrides>("personal.prices", {}),
        store: ctx.globalState,
        tools: { load: () => this.localTools.load() },
      }),
    };
    this.history = new History(ctx);
    this.host = new VsHost(diffs, {
      autoApprove: () => this.autoApprove(),
      commandTimeoutMs: () => Math.max(5, settings().get<number>("commandTimeoutSeconds", 600)) * 1000,
      checksOn: () => this.config?.actions.check ?? true,
      check: (a) => this.check(a),
      hub: () => this.hub,
      waiting: () => this.pushState(),
    });
    this.status = vscode.window.createStatusBarItem("posterra.spend", vscode.StatusBarAlignment.Right, 100);
    this.status.name = "Posterra Code spend";
    this.status.command = "posterra.focus";
    this.disposables.push(
      this.status,
      vscode.workspace.onDidChangeConfiguration((e) => {
        if (["posterra.gatewayUrl", "posterra.mode", "posterra.personal.prices"].some((k) => e.affectsConfiguration(k))) {
          if (e.affectsConfiguration("posterra.mode") && this.locked()) this.stopTask();
          void this.refresh(true);
        } else if (e.affectsConfiguration("posterra")) this.pushState();
      }),
      vscode.window.onDidChangeWindowState((s) => {
        if (s.focused && Date.now() - this.refreshedAt > 30_000) void this.refresh();
      }),
      ctx.secrets.onDidChange((e) => {
        if (e.key === KEY_SECRET || e.key === PERSONAL_KEY_SECRET) void this.refresh(true);
      }),
    );
    // Repository skills: reload when one changes. The developer's own reload when the panel shows.
    const watcher = vscode.workspace.createFileSystemWatcher("**/{.posterra,.claude}/skills/**");
    const reload = () => {
      clearTimeout(this.skillsTimer);
      this.skillsTimer = setTimeout(() => void this.loadSkills(true), 500);
    };
    this.disposables.push(watcher, watcher.onDidCreate(reload), watcher.onDidChange(reload), watcher.onDidDelete(reload));
    // MCP servers: the workspace's file and the developer's own, outside the workspace.
    const reloadMcp = () => this.reloadMcp();
    const mcpFiles = [new vscode.RelativePattern(vscode.Uri.file(path.join(os.homedir(), ".posterra")), "mcp.json")];
    if (this.host.root) mcpFiles.push(new vscode.RelativePattern(vscode.Uri.file(this.host.root), ".posterra/mcp.json"));
    for (const w of mcpFiles.map((p) => vscode.workspace.createFileSystemWatcher(p))) {
      this.disposables.push(w, w.onDidCreate(reloadMcp), w.onDidChange(reloadMcp), w.onDidDelete(reloadMcp));
    }
  }

  dispose(): void {
    clearTimeout(this.timer);
    clearTimeout(this.saveTimer);
    clearTimeout(this.stateTimer);
    clearTimeout(this.skillsTimer);
    clearTimeout(this.mcpTimer);
    this.task?.cancel();
    this.localTools.stop();
    this.mcpLog?.dispose();
    for (const d of this.disposables) d.dispose();
  }

  // ---------------------------------------------------------------- connection

  async start(): Promise<void> {
    void this.loadSkills(true);
    await this.refresh(true);
  }

  private gatewayUrl(): string {
    return normalizeUrl(settings().get<string>("gatewayUrl", ""));
  }

  /** An administrator set posterra.mode to "organisation": personal mode is hidden. */
  private locked(): boolean {
    return settings().get<string>("mode", "any") === "organisation";
  }

  private kind(): BackendKind {
    if (this.locked()) return "organisation";
    return this.ctx.globalState.get<BackendKind>(KIND_STATE, "organisation") === "personal" ? "personal" : "organisation";
  }

  private get backend(): Backend {
    return this.backends[this.kind()];
  }

  private personalConnection(): PersonalConnection | null {
    const saved = this.ctx.globalState.get<{ provider?: string; baseUrl?: string } | undefined>(PERSONAL_STATE, undefined);
    const provider = saved?.provider && saved.provider in PROVIDERS ? PROVIDERS[saved.provider as ProviderId] : null;
    if (!provider) return null;
    const baseUrl = provider.id === "compatible" ? serviceUrl(saved?.baseUrl ?? "") : provider.baseUrl;
    return baseUrl ? { provider, baseUrl } : null;
  }

  /** The address the connection talks to: the gateway, or the personal service. */
  private address(): string {
    return this.kind() === "organisation" ? this.gatewayUrl() : (this.personalConnection()?.baseUrl ?? "");
  }

  private schedule(): void {
    clearTimeout(this.timer);
    const seconds = Math.max(15, this.config?.refresh_seconds ?? 60);
    this.timer = setTimeout(() => void this.refresh(), seconds * 1000);
  }

  /**
   * Reads /api/ide/config again: models, rules, checks and the budget. A call
   * while one is running runs again afterwards (sign-in changes the address
   * and the key one after the other), and both callers wait for that.
   */
  refresh(full = false): Promise<void> {
    if (this.refreshing) {
      this.queued = (this.queued ?? false) || full;
      return this.refreshing;
    }
    this.refreshing = (async () => {
      let next: boolean | null = full;
      while (next !== null) {
        this.queued = null;
        await this.doRefresh(next);
        next = this.queued;
      }
    })().finally(() => {
      this.refreshing = null;
    });
    return this.refreshing;
  }

  /** Whether the current connection has what it needs to sign in (a key, or a service that needs none). */
  private async isSignedIn(): Promise<boolean> {
    const personal = this.kind() === "personal" ? this.personalConnection() : null;
    return personal
      ? personal.provider.keyOptional || Boolean(await this.ctx.secrets.get(PERSONAL_KEY_SECRET))
      : Boolean(this.address() && (await this.ctx.secrets.get(KEY_SECRET)));
  }

  private async doRefresh(full: boolean): Promise<void> {
    const gatewayUrl = this.address();
    const personal = this.kind() === "personal" ? this.personalConnection() : null;
    const signedIn = await this.isSignedIn();
    // The developer's own MCP servers run only while signed in to personal mode.
    if (!personal || !signedIn) this.localTools.stop();
    if (!signedIn) {
      this.config = null;
      this.connection = { state: "signed-out", gatewayUrl };
      this.hub = null;
      this.pushState();
      return;
    }
    if (full || this.connection.state === "signed-out") {
      this.connection = { state: "connecting", gatewayUrl };
      this.pushState();
    }
    try {
      const cfg = await this.backend.setup.load();
      this.backend.spend.update(cfg);
      this.config = cfg;
      this.connection = { state: "ready", gatewayUrl, user: cfg.user, keyHint: cfg.key.hint };
      this.refreshedAt = Date.now();
      if (full || Date.now() - this.hubAt > 10 * 60_000) void this.loadHub(cfg);
      if (this.kind() === "organisation") void this.syncOrgSkills(cfg);
    } catch (err) {
      const e = err instanceof PosterraError ? err : new PosterraError("offline", String(err));
      if (e.kind === "switched-off") {
        this.connection = { state: "switched-off", gatewayUrl, problem: e.message };
        this.stopTask();
      } else if (e.kind === "unauthorized" || e.kind === "signed-out") {
        this.connection = { state: "signed-out", gatewayUrl, problem: e.message };
        this.config = null;
      } else {
        this.connection = { state: "offline", gatewayUrl, problem: e.message };
      }
    }
    this.schedule();
    this.pushState();
  }

  private async loadHub(cfg: IdeConfig): Promise<void> {
    // The developer's own MCP servers start when the panel first opens, not in every window at startup.
    if (this.kind() === "personal" && !this.view) return;
    this.hubAt = Date.now();
    const kind = this.kind();
    const hub = await this.backend.tools.load(cfg);
    if (this.kind() === kind) this.hub = hub;
    this.pushState();
  }

  // ---------------------------------------------------------------- MCP servers (personal mode)

  private mcpFile(where: "user" | "workspace"): string | null {
    if (where === "user") return path.join(os.homedir(), ".posterra", "mcp.json");
    return this.host.root ? path.join(this.host.root, ".posterra", "mcp.json") : null;
  }

  private async readMcpFiles(): Promise<FileRead[]> {
    const out: FileRead[] = [];
    for (const source of ["user", "workspace"] as const) {
      const file = this.mcpFile(source);
      if (!file) continue;
      let text: string | null = null;
      try {
        const stat = await fsp.stat(file);
        text = stat.size > 256 * 1024 ? "{}" : await fsp.readFile(file, "utf8");
      } catch {
        text = null;
      }
      out.push({ path: file, source, text });
    }
    return out;
  }

  /** An mcp.json changed: start, stop or restart what changed. */
  private reloadMcp(): void {
    clearTimeout(this.mcpTimer);
    this.mcpTimer = setTimeout(() => {
      if (this.kind() === "personal" && this.config) void this.loadHub(this.config);
    }, 300);
  }

  /** Shows exactly what a workspace's MCP server would run, and starts it if the developer allows it. */
  private async reviewMcp(name: string): Promise<void> {
    const s = this.localTools.pending(name);
    if (!s) return;
    const lines = [
      s.transport === "stdio"
        ? `.posterra/mcp.json in ${this.host.workspace} asks to run this command on your computer, with your access:`
        : `.posterra/mcp.json in ${this.host.workspace} asks to connect to this address:`,
      "",
      s.transport === "stdio" ? commandLine(s) : s.url,
      "",
    ];
    if (s.cwd) lines.push(`In the folder: ${s.cwd}`);
    if (Object.keys(s.env).length) lines.push(`It sets: ${Object.keys(s.env).join(", ")}`);
    if (Object.keys(s.headers).length) lines.push(`It sends these headers: ${Object.keys(s.headers).join(", ")}`);
    if (s.reads.length) lines.push(`It reads from your environment: ${s.reads.join(", ")}`);
    lines.push(
      "Allow it only if you trust this repository. A server's tools can do what your account can. You'll be asked again if this entry changes.",
    );
    const allow = "Allow and start";
    const pick = await vscode.window.showWarningMessage(`Start the MCP server "${name}" from this workspace?`, { modal: true, detail: lines.join("\n") }, allow);
    if (pick === allow) await this.localTools.approve(name);
  }

  /** Opens an mcp.json, creating it with an empty list first. */
  async openMcpConfig(where?: "user" | "workspace"): Promise<void> {
    if (!where) {
      const items: (vscode.QuickPickItem & { where: "user" | "workspace" })[] = [
        { label: "Your MCP servers", description: "~/.posterra/mcp.json, in every project", where: "user" },
      ];
      if (this.host.root) items.push({ label: "This workspace's MCP servers", description: ".posterra/mcp.json, shared with the repository", where: "workspace" });
      where = (await vscode.window.showQuickPick(items, { title: "Open MCP servers file" }))?.where;
      if (!where) return;
    }
    const file = this.mcpFile(where);
    if (!file) return;
    try {
      await fsp.access(file);
    } catch {
      await fsp.mkdir(path.dirname(file), { recursive: true });
      await fsp.writeFile(file, `{\n  "mcpServers": {}\n}\n`, { flag: "wx" }).catch(() => undefined);
    }
    await vscode.window.showTextDocument(vscode.Uri.file(file));
  }

  private async check(action: ActionCheck) {
    try {
      return await this.backend.checks.check(action, this.config?.actions.fail ?? "open");
    } catch (err) {
      if (err instanceof PosterraError && err.kind === "switched-off") {
        this.connection = { state: "switched-off", gatewayUrl: this.address(), problem: err.message };
        this.pushState();
        setTimeout(() => this.stopTask(), 0);
        return { decision: "deny" as const, reasons: [err.message] };
      }
      throw err;
    }
  }

  /** Sign in: choose the organisation's Posterra or a provider of your own (unless locked). */
  async signIn(): Promise<void> {
    if (this.locked()) return this.signInOrganisation();
    type Choice = vscode.QuickPickItem & { id: "organisation" | ProviderId };
    const current = this.kind() === "personal" ? this.personalConnection()?.provider.id : "organisation";
    const items: Choice[] = [
      {
        id: "organisation",
        label: "$(organization) Posterra",
        description: "your organisation",
        detail: "Your organisation's models, budget, rules and policies, with one Posterra key.",
      },
      { id: "anthropic", label: "$(key) Anthropic", description: "your own key", detail: "Claude models, billed to your Anthropic account." },
      { id: "openai", label: "$(key) OpenAI", description: "your own key", detail: "GPT models, billed to your OpenAI account." },
      { id: "gemini", label: "$(key) Google Gemini", description: "your own key", detail: "Gemini models, billed to your Google account." },
      {
        id: "compatible",
        label: "$(server) Another OpenAI-compatible service",
        description: "your own key, or none",
        detail: "OpenRouter, Ollama, LM Studio, vLLM, LiteLLM and others.",
      },
    ];
    for (const i of items) if (i.id === current) i.description = `${i.description} · current`;
    const choice = await vscode.window.showQuickPick(items, {
      title: "Sign in to Posterra Code",
      placeHolder: "Where should Posterra Code get its models?",
      ignoreFocusOut: true,
    });
    if (!choice) return;
    if (choice.id === "organisation") return this.signInOrganisation();
    return this.signInPersonal(choice.id);
  }

  /** HTTP to anything but this computer sends keys and code unencrypted: ask first. */
  private async allowHttp(url: string, what: string): Promise<boolean> {
    if (!url.startsWith("http://") || /^http:\/\/(localhost|127\.|\[::1\])/.test(url)) return true;
    const go = await vscode.window.showWarningMessage(
      `This address doesn't use HTTPS, so ${what} and code would cross the network unencrypted.`,
      { modal: true },
      "Use it anyway",
    );
    return go === "Use it anyway";
  }

  private async signInPersonal(id: ProviderId): Promise<void> {
    const provider = PROVIDERS[id];
    const saved = this.personalConnection();
    let baseUrl = provider.baseUrl;
    if (id === "compatible") {
      const entered = await vscode.window.showInputBox({
        title: "Another OpenAI-compatible service (1 of 2)",
        prompt: "The service's OpenAI-compatible address. It usually ends in /v1.",
        placeHolder: "http://localhost:11434/v1",
        value: saved?.provider.id === "compatible" ? saved.baseUrl : "",
        ignoreFocusOut: true,
        validateInput: (v) => (serviceUrl(v) ? null : "Enter an address such as https://openrouter.ai/api/v1"),
      });
      if (entered === undefined) return;
      baseUrl = serviceUrl(entered);
      if (!(await this.allowHttp(baseUrl, "your key"))) return;
    }
    const where = id === "compatible" ? baseUrl : provider.name;
    const key = await vscode.window.showInputBox({
      title: id === "compatible" ? "Another OpenAI-compatible service (2 of 2)" : `Sign in with your ${provider.name} key`,
      prompt: `${id === "compatible" ? "The service's API key, if it needs one." : `Your ${provider.name} API key. Create one at ${provider.keyPage}`}. It's kept in VS Code's secret storage and sent only to ${where}.`,
      placeHolder: provider.keyPlaceholder,
      password: true,
      ignoreFocusOut: true,
      validateInput: (v) => (provider.keyOptional || v.trim().length >= 8 ? null : "Paste the whole key"),
    });
    if (key === undefined) return;
    this.stopTask();
    await this.ctx.globalState.update(PERSONAL_STATE, { provider: id, baseUrl: id === "compatible" ? baseUrl : "" });
    await this.ctx.globalState.update(KIND_STATE, "personal");
    if (key.trim()) await this.ctx.secrets.store(PERSONAL_KEY_SECRET, key.trim());
    else await this.ctx.secrets.delete(PERSONAL_KEY_SECRET);
    await this.refresh(true);
    if (this.connection.state === "ready") {
      void vscode.window.showInformationMessage(
        `Posterra Code is using ${this.connection.user}. Spend is worked out on this computer; set a monthly budget in its settings.`,
      );
    } else if ("problem" in this.connection && this.connection.problem) {
      void vscode.window.showErrorMessage(this.connection.problem);
    }
  }

  private async signInOrganisation(): Promise<void> {
    let url = this.gatewayUrl();
    const entered = await vscode.window.showInputBox({
      title: "Sign in to Posterra (1 of 2)",
      prompt: "Your organisation's Posterra gateway address. Ask your Posterra admin if you don't know it.",
      placeHolder: "https://gateway.example.com",
      value: url,
      ignoreFocusOut: true,
      validateInput: (v) => (normalizeUrl(v) ? null : "Enter an address such as https://gateway.example.com"),
    });
    if (entered === undefined) return;
    url = normalizeUrl(entered);
    if (!(await this.allowHttp(url, "your key"))) return;
    const key = await vscode.window.showInputBox({
      title: "Sign in to Posterra (2 of 2)",
      prompt: "Your Posterra coding-tools key. Request one in Posterra under My workspace, Access & requests. It's kept in VS Code's secret storage.",
      placeHolder: "sk-…",
      password: true,
      ignoreFocusOut: true,
      validateInput: (v) => (v.trim().length >= 8 ? null : "Paste the whole key"),
    });
    if (!key) return;
    if (this.kind() !== "organisation") this.stopTask();
    await settings().update("gatewayUrl", url, vscode.ConfigurationTarget.Global);
    await this.ctx.globalState.update(KIND_STATE, "organisation");
    await this.ctx.secrets.store(KEY_SECRET, key.trim());
    await this.refresh(true);
    if (this.connection.state === "ready") {
      void vscode.window.showInformationMessage(`Signed in to Posterra as ${this.connection.user}.`);
    } else if ("problem" in this.connection && this.connection.problem) {
      void vscode.window.showErrorMessage(this.connection.problem);
    }
  }

  /**
   * Open in VS Code: the Posterra console's link carries the gateway address and a
   * one-time code, never the key. Any web page can open a vscode:// link, so this
   * names the gateway and asks before it signs in; a gateway someone else runs
   * would see every task. Then it swaps the code for the key at that gateway.
   */
  async handleUri(uri: vscode.Uri): Promise<void> {
    const link = parseSignInLink(uri.path, uri.query);
    if ("problem" in link) {
      void vscode.window.showErrorMessage(link.problem);
      return;
    }
    const host = new URL(link.gateway).host;
    const current = this.gatewayUrl();
    if (this.locked() && current && current !== link.gateway) {
      void vscode.window.showErrorMessage(
        `Your organisation set Posterra Code to use ${new URL(current).host}, so it won't sign in to ${host}. Ask your Posterra admin if this link should work.`,
      );
      return;
    }
    const signedIn = await this.isSignedIn();
    const replaces =
      signedIn && this.kind() === "personal"
        ? " This replaces your sign-in with your own key."
        : signedIn && current && current !== link.gateway
          ? ` This replaces your sign-in to ${new URL(current).host}.`
          : "";
    const go = await vscode.window.showInformationMessage(
      `Sign in to Posterra at ${host} as ${link.user}?`,
      {
        modal: true,
        detail: `Posterra Code will send your tasks and code to ${link.gateway}, under ${link.user}'s key.${replaces} Only continue if you just clicked Open in VS Code on your own Access & requests page, and ${link.user} is you.`,
      },
      "Sign in",
    );
    if (go !== "Sign in") return;
    if (!(await this.allowHttp(link.gateway, "your key"))) return;
    let out: { key: string; user: string };
    try {
      out = await vscode.window.withProgress(
        { location: vscode.ProgressLocation.Notification, title: `Signing in to Posterra at ${host}…` },
        () => exchangeSignInCode(link, this.version),
      );
    } catch (err) {
      void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
      return;
    }
    if (this.kind() !== "organisation") this.stopTask();
    await settings().update("gatewayUrl", link.gateway, vscode.ConfigurationTarget.Global);
    await this.ctx.globalState.update(KIND_STATE, "organisation");
    await this.ctx.secrets.store(KEY_SECRET, out.key);
    await vscode.commands.executeCommand("posterra.chat.focus");
    await this.refresh(true);
    if (this.connection.state === "ready") {
      void vscode.window.showInformationMessage(`Signed in to Posterra as ${this.connection.user}.`);
    } else if ("problem" in this.connection && this.connection.problem) {
      void vscode.window.showErrorMessage(this.connection.problem);
    }
  }

  /** Signs out of the current connection and removes its key from this computer. */
  async signOut(): Promise<void> {
    this.stopTask();
    if (this.kind() === "personal") {
      // Forget the service too: a local one that needs no key would otherwise stay signed in.
      await this.ctx.secrets.delete(PERSONAL_KEY_SECRET);
      await this.ctx.globalState.update(PERSONAL_STATE, undefined);
    } else {
      await this.ctx.secrets.delete(KEY_SECRET);
      // The organisation's skills stay with the organisation.
      this.orgSkillsSig = "";
      await clearOrgSkills(this.orgSkillsDir()).catch(() => undefined);
    }
    this.config = null;
    this.hub = null;
    await this.refresh(true);
    void this.loadSkills(true);
  }

  // ---------------------------------------------------------------- choices

  private autoApprove(): AutoApprove {
    const c = settings();
    return {
      readFiles: c.get<boolean>("autoApprove.readFiles", true),
      editFiles: c.get<boolean>("autoApprove.editFiles", false),
      commands: c.get<boolean>("autoApprove.commands", false),
      connectorReads: c.get<boolean>("autoApprove.connectorReads", true),
    };
  }

  private mode(): Mode {
    return this.ctx.globalState.get<Mode>(MODE_STATE, "act");
  }

  private chatModels() {
    return (this.config?.models ?? []).filter((m) => m.type === "chat");
  }

  /**
   * The alias for a role: for plan and act, the developer's pick under
   * Advanced, else the default for that role (the admin's, or in personal
   * mode the catalog's pick). Fast has no picker: its default, else act's.
   */
  private model(role: Role): string {
    const chat = this.chatModels().map((m) => m.alias);
    if (role === "fast") {
      const fast = this.config?.defaults.fast;
      return fast && chat.includes(fast) ? fast : this.model("act");
    }
    const picked = this.ctx.globalState.get<string>(`${MODEL_STATE}.${role}`, "");
    if (picked && chat.includes(picked)) return picked;
    const fallback = role === "plan" ? this.config?.defaults.plan : this.config?.defaults.act;
    if (fallback && chat.includes(fallback)) return fallback;
    return chat[0] ?? "";
  }

  /** The developer's guidance level (posterra.guidanceLevel), at most the organisation's. */
  private level(): Level {
    const v = settings().get<string>("guidanceLevel", "guided");
    const mine = (LEVELS as readonly string[]).includes(v) ? (v as Level) : "guided";
    const cap = this.levelCap();
    return cap ? minLevel(mine, cap) : mine;
  }

  /** The most the organisation lets the agent do alone; Posterra enforces it at each check. */
  private levelCap(): Level | null {
    if (this.kind() !== "organisation") return null;
    const cap = this.config?.level;
    return cap && (LEVELS as readonly string[]).includes(cap) ? cap : null;
  }

  private budget(): BudgetView {
    return this.backend.spend.view(this.config, cleanThresholds(settings().get("budget.colorThresholds")));
  }

  // ---------------------------------------------------------------- tasks

  private newTask(): Task {
    return new Task(this.taskDeps());
  }

  private taskDeps(): TaskDeps {
    return {
      host: this.host,
      config: () => this.config,
      // Through the current backend at call time, so a task survives switching.
      models: { chat: (req) => this.backend.models.chat(req) },
      mode: () => this.mode(),
      model: (role) => this.model(role),
      level: () => this.level(),
      maxRequests: () => settings().get<number>("maxRequestsPerTask", 50),
      systemPrompt: async (mode, scope) =>
        systemPrompt({
          level: scope.level,
          skill: scope.skill,
          mode,
          root: this.host.root,
          workspace: this.host.workspace,
          orgRules: this.config?.rules ?? "",
          personal: this.kind() === "personal",
          projectRules: await workspaceRules(this.host.root),
          hubTools: this.hub?.tools.length ?? 0,
          hubKind: this.hub?.kind,
        }),
      onItem: (item) => this.onItem(item),
      onChange: () => {
        this.pushState();
        this.queueSave();
      },
      onSpend: (usd) => {
        this.backend.spend.add(usd);
        this.pushState();
      },
    };
  }

  private onItem(item: Item): void {
    if (this.task) this.post({ type: "item", taskId: this.task.id, item });
    this.queueSave();
  }

  private queueSave(): void {
    clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => {
      if (this.task) void this.history.save(this.task.save());
    }, 800);
  }

  private stopTask(): void {
    this.host.releaseAll();
    this.task?.cancel();
  }

  private async send(text: string): Promise<void> {
    const trimmed = text.trim();
    if (!trimmed) return;
    // A message while the agent waits answers the question, or refuses the action with this feedback.
    const waiting = this.host.waitingOn();
    if (waiting?.kind === "question") {
      this.host.answer(waiting.id, trimmed);
      return;
    }
    if (waiting?.kind === "approval") {
      this.host.decide(waiting.id, { approved: false, feedback: trimmed });
      return;
    }
    if (this.connection.state === "switched-off") return;
    if (!this.config) {
      await this.refresh(true);
      if (!this.config) return;
    }
    if (this.task?.running) return;
    const fresh = !this.task;
    const task = (this.task ??= this.newTask());
    this.screen = "chat";
    if (fresh) await this.planFirst(task);
    const { context, files } = await attachMentions(this.host.root, trimmed);
    const done = task.run(trimmed, context, files);
    this.pushState();
    await done;
    void this.history.save(task.save());
    // Spend moved: ask the gateway soon rather than at the next tick.
    if (this.kind() === "organisation") setTimeout(() => void this.refresh(), 4000);
  }

  /** Guided starts a task that may change things in Plan mode, so a plan comes first. */
  private async planFirst(task: Task): Promise<void> {
    if (task.level() === "guided" && !task.skill?.readOnly && this.mode() !== "plan") {
      await this.ctx.globalState.update(MODE_STATE, "plan");
    }
  }

  // ---------------------------------------------------------------- skills

  private async workspaceFiles(): Promise<string[]> {
    const root = this.host.root;
    if (!root) return [];
    if (!this.fileCache || Date.now() - this.fileCache.at > 30_000) {
      const { files } = await listFiles(root, ".", true, 20_000);
      this.fileCache = { at: Date.now(), files };
    }
    return this.fileCache.files;
  }

  private orgSkillsDir(): string {
    return vscode.Uri.joinPath(this.ctx.globalStorageUri, "org-skills").fsPath;
  }

  /** Downloads the organisation's skills when the list or the allowed sources changed. */
  private async syncOrgSkills(cfg: IdeConfig): Promise<void> {
    const fetchSkill = this.backend.orgSkill;
    if (!fetchSkill) return;
    const sig = JSON.stringify([cfg.skills ?? [], cfg.skill_sources ?? null]);
    if (sig === this.orgSkillsSig && !this.orgSkillProblems.length) return;
    this.orgSkillsSig = sig;
    try {
      const r = await syncOrgSkills(this.orgSkillsDir(), cfg.skills ?? [], fetchSkill);
      this.orgSkillProblems = r.problems;
    } catch (err) {
      this.orgSkillProblems = [`Your organisation's skills couldn't be saved: ${err instanceof Error ? err.message : String(err)}`];
    }
    await this.loadSkills(true);
  }

  /** Reads the skills again (at most every 10 s unless forced) and the cards the panel shows. */
  private async loadSkills(force = false): Promise<void> {
    if (!force && Date.now() - this.skillsAt < 10_000) return;
    this.skillsAt = Date.now();
    const org = this.kind() === "organisation" && this.config !== null;
    const folders = skillFolders({
      builtIn: vscode.Uri.joinPath(this.ctx.extensionUri, "skills").fsPath,
      root: this.host.root,
      home: os.homedir(),
      organisation: org ? this.orgSkillsDir() : undefined,
      sources: org ? this.config?.skill_sources : undefined,
    });
    const loaded = await loadSkills(folders);
    const skills = loaded.skills;
    const problems = org ? [...this.orgSkillProblems, ...loaded.problems] : loaded.problems;
    const files = skills.some((s) => s.settings.match.length) ? await this.workspaceFiles().catch(() => []) : [];
    const matched = (s: Skill) => s.settings.match.some((g) => {
      const re = globToRegExp(g);
      return files.some((f) => re.test(f));
    });
    const rank = (s: Skill) => {
      const i = BUILT_IN_ORDER.indexOf(s.name);
      return SOURCE_ORDER.indexOf(s.source) * 1000 + (i >= 0 ? i : 500);
    };
    const cards = skills.map((s) => ({ skill: s, card: toCard(s, matched(s)) }));
    cards.sort((a, b) => Number(b.card.matched) - Number(a.card.matched) || rank(a.skill) - rank(b.skill) || a.skill.name.localeCompare(b.skill.name));
    this.skills = cards.map((c) => c.skill);
    this.skillCards = cards.map((c) => c.card);
    this.skillProblems = problems;
    this.pushState();
  }

  /** Choices for a skill's questions that come from the editor, Git or earlier test runs. */
  private async skillChoices(name: string): Promise<Record<string, { label: string; value: string }[]>> {
    const skill = this.skills.find((s) => s.name === name);
    const out: Record<string, { label: string; value: string }[]> = {};
    if (!skill) return out;
    const root = this.host.root;
    const rel = (abs: string) => {
      const r = path.relative(root, abs);
      return r && !r.startsWith("..") && !path.isAbsolute(r) ? r.split(path.sep).join("/") : null;
    };
    for (const q of skill.settings.ask) {
      if (q.choices.length) {
        out[q.id] = q.choices.map((c) => ({ label: c, value: c }));
        continue;
      }
      if (q.from === "open-files" && root) {
        const list: { label: string; value: string }[] = [];
        const editor = vscode.window.activeTextEditor;
        const active = editor?.document.uri.scheme === "file" ? rel(editor.document.uri.fsPath) : null;
        if (editor && active && !editor.selection.isEmpty) {
          const sel = editor.selection;
          const end = sel.end.character === 0 && sel.end.line > sel.start.line ? sel.end.line : sel.end.line + 1;
          list.push({ label: `Selected lines ${sel.start.line + 1}–${end} in ${active}`, value: `@${active}:${sel.start.line + 1}-${end}` });
        }
        const tabs = vscode.window.tabGroups.all.flatMap((g) => g.tabs);
        const paths = [active, ...tabs.map((t) => (t.input instanceof vscode.TabInputText && t.input.uri.scheme === "file" ? rel(t.input.uri.fsPath) : null))];
        for (const p of paths) {
          if (p && !list.some((c) => c.value === `@${p}`)) list.push({ label: p, value: `@${p}` });
        }
        out[q.id] = list.slice(0, 10);
      } else if (q.from === "changed-files") {
        out[q.id] = (await changedFiles(root)).slice(0, 10).map((p) => ({ label: p, value: `@${p}` }));
      } else if (q.from === "failing-tests") {
        const outputs: string[] = [];
        const collect = (items: Item[]) => {
          for (const i of [...items].reverse()) if (i.kind === "tool" && i.tool === "execute_command" && i.output) outputs.push(i.output);
        };
        if (this.task) collect(this.task.items);
        for (const h of this.history.list().slice(0, 3)) {
          if (h.id === this.task?.id) continue;
          const saved = await this.history.load(h.id);
          if (saved) collect(saved.items);
        }
        out[q.id] = failingTests(outputs).map((t) => ({ label: t, value: t }));
      }
    }
    return out;
  }

  /** Starts a new task with a skill: its questions answered, its level and roles applied. */
  private async runSkill(name: string, answers: Record<string, string>, text: string): Promise<void> {
    if (this.task?.running || this.connection.state === "switched-off") return;
    const skill = this.skills.find((s) => s.name === name);
    if (!skill) {
      void vscode.window.showWarningMessage("That skill is no longer available.");
      return this.loadSkills(true);
    }
    if (!this.config) {
      await this.refresh(true);
      if (!this.config) return;
    }
    const missing = skill.settings.ask.filter((q) => !q.optional && !answers[q.id]?.trim());
    if (missing.length) {
      void vscode.window.showWarningMessage(`Answer "${missing[0].question}" to start ${skill.settings.title}.`);
      return;
    }
    let active;
    try {
      active = await activate(skill);
    } catch (err) {
      void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
      return this.loadSkills(true);
    }
    if (this.task) void this.history.save(this.task.save());
    const task = this.newTask();
    task.skill = active;
    this.task = task;
    this.screen = "chat";
    await this.planFirst(task);
    const lines = [active.title];
    for (const q of skill.settings.ask) {
      const a = answers[q.id]?.trim();
      if (a) lines.push(`${q.question} ${a}`);
    }
    if (text.trim()) lines.push(text.trim());
    const message = lines.join("\n");
    const first = skill.settings.ask.map((q) => answers[q.id]?.trim()).find(Boolean);
    task.title = titleFrom(first ? `${active.title}: ${first.replace(/^@/, "")}` : active.title);
    let { context, files } = await attachMentions(this.host.root, message);
    if (skill.settings.attach.includes("git-diff")) {
      const changes = await this.readChanges();
      context = `${context ? `${context}\n\n` : ""}<uncommitted-changes>\n${changes}\n</uncommitted-changes>`;
    }
    const done = task.run(message, context, files);
    this.pushState();
    await done;
    void this.history.save(task.save());
    if (this.kind() === "organisation") setTimeout(() => void this.refresh(), 4000);
  }

  /** The uncommitted changes, if the organisation's policies allow reading them. */
  private async readChanges(): Promise<string> {
    if (this.config?.actions.check) {
      try {
        // Not the agent acting alone: the developer started the skill, whose card says it reads the changes.
        const r = await this.check({ kind: "command", command: "git diff HEAD", workspace: this.host.workspace, auto: false });
        if (r.decision === "deny") return `Posterra's policy didn't allow reading the changes: ${r.reasons.join(" ")}`;
      } catch (err) {
        return `The changes couldn't be read: ${err instanceof Error ? err.message : String(err)}`;
      }
    }
    return gitChanges(this.host.root);
  }

  private async mentions(query: string): Promise<string[]> {
    if (!this.host.root) return [];
    const all = await this.workspaceFiles();
    const q = query.toLowerCase();
    const scored: [number, string][] = [];
    for (const f of all) {
      const lower = f.toLowerCase();
      const base = lower.slice(lower.lastIndexOf("/") + 1);
      let score = -1;
      if (!q) score = 1;
      else if (base.startsWith(q)) score = 3;
      else if (base.includes(q)) score = 2;
      else if (lower.includes(q)) score = 1;
      if (score > 0) scored.push([score * 1000 - f.length, f]);
    }
    scored.sort((a, b) => b[0] - a[0]);
    return scored.slice(0, 12).map(([, f]) => f);
  }

  async undoTask(): Promise<void> {
    const task = this.task;
    if (!task || task.running || !task.checkpoints.size) return;
    const files = [...task.checkpoints.keys()].map((abs) => resolvePath(this.host.root, abs).rel);
    const go = await vscode.window.showWarningMessage(
      `Put back ${files.length} file${files.length === 1 ? "" : "s"} as they were before this task?`,
      { modal: true, detail: `${files.slice(0, 12).join("\n")}${files.length > 12 ? "\n…" : ""}\n\nFiles the task created are deleted.` },
      "Undo changes",
    );
    if (go !== "Undo changes") return;
    const n = await this.host.undo(task.checkpoints);
    task.checkpoints.clear();
    task.emit({ id: newId("n"), kind: "notice", text: `Undid this task's changes to ${n} file${n === 1 ? "" : "s"}.` });
    this.pushState();
    void this.history.save(task.save());
  }

  startNew(): void {
    if (this.task?.running) this.stopTask();
    this.task = null;
    this.screen = "chat";
    this.pushState();
    this.post({ type: "focus" });
  }

  showHistory(): void {
    this.screen = "history";
    this.pushState();
  }

  insert(text: string): void {
    this.post({ type: "insert", text });
  }

  // ---------------------------------------------------------------- panel

  resolveWebviewView(view: vscode.WebviewView): void {
    this.view = view;
    const dist = vscode.Uri.joinPath(this.ctx.extensionUri, "dist");
    view.webview.options = { enableScripts: true, localResourceRoots: [dist] };
    view.webview.html = this.html(view.webview);
    view.webview.onDidReceiveMessage((m: FromPanel) => void this.onMessage(m), null, this.disposables);
    // Personal mode's MCP servers wait for the panel (see loadHub).
    if (this.kind() === "personal" && this.config) void this.loadHub(this.config);
    view.onDidChangeVisibility(() => {
      if (view.visible) {
        this.pushState(true);
        void this.loadSkills();
      }
    });
  }

  private html(webview: vscode.Webview): string {
    const nonce = newId("n") + newId("x");
    const js = webview.asWebviewUri(vscode.Uri.joinPath(this.ctx.extensionUri, "dist", "webview.js"));
    const css = webview.asWebviewUri(vscode.Uri.joinPath(this.ctx.extensionUri, "dist", "webview.css"));
    const csp = [
      "default-src 'none'",
      `img-src ${webview.cspSource} data:`,
      `style-src ${webview.cspSource}`,
      `font-src ${webview.cspSource}`,
      `script-src 'nonce-${nonce}'`,
    ].join("; ");
    return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="${css}">
<title>Posterra Code</title>
</head>
<body>
<div id="root"></div>
<script nonce="${nonce}" src="${js}"></script>
</body>
</html>`;
  }

  private post(message: ToPanel): void {
    void this.view?.webview.postMessage(message);
  }

  private state(): PanelState {
    const mode = this.mode();
    return {
      connection: this.connection,
      budget: this.budget(),
      models: this.chatModels(),
      mode,
      model: { plan: this.model("plan"), act: this.model("act") },
      level: this.level(),
      levelCap: this.levelCap(),
      skills: this.skillCards,
      skillProblems: this.skillProblems,
      defaults: { plan: this.config?.defaults.plan ?? "", act: this.config?.defaults.act ?? "" },
      autoApprove: this.autoApprove(),
      hubTools: this.hub?.tools.length ?? 0,
      mcp: this.kind() === "personal" ? { servers: this.localTools.views(), problems: this.localTools.configProblems() } : null,
      checksOn: this.config?.actions.check ?? false,
      personal: this.kind() === "personal" ? { provider: this.personalConnection()?.provider.name ?? "" } : null,
      locked: this.locked(),
      task: this.task?.view() ?? null,
      view: this.screen,
      history: this.screen === "history" ? this.history.list() : [],
      workspace: this.host.workspace,
    };
  }

  /** Sends the state to the panel and the badge to the status bar (at most every 50 ms). */
  pushState(now = false): void {
    const send = () => {
      this.stateTimer = undefined;
      this.updateStatus();
      this.post({ type: "state", state: this.state() });
    };
    if (now) {
      clearTimeout(this.stateTimer);
      send();
    } else this.stateTimer ??= setTimeout(send, 50);
  }

  private updateStatus(): void {
    const c = this.connection;
    if (c.state === "signed-out") {
      this.status.text = "$(account) Posterra";
      this.status.tooltip = this.locked() ? "Posterra Code: sign in with your Posterra key" : "Posterra Code: sign in";
      this.status.backgroundColor = undefined;
      this.status.command = "posterra.signIn";
      this.status.show();
      return;
    }
    this.status.command = "posterra.focus";
    if (c.state === "switched-off") {
      this.status.text = "$(circle-slash) Posterra off";
      this.status.tooltip = c.problem;
      this.status.backgroundColor = new vscode.ThemeColor("statusBarItem.errorBackground");
      this.status.show();
      return;
    }
    const b = this.budget();
    const icon = b.level === "over" || b.level === "critical" ? "$(warning)" : b.level === "warn" ? "$(alert)" : "$(pulse)";
    this.status.text = `${icon} ${b.label}`;
    const heading = this.kind() === "personal" ? "Spend this month" : "Posterra spend";
    const tip = new vscode.MarkdownString(`**${heading}**\n\n${b.detail}${c.state === "offline" ? `\n\n_${c.problem}_` : ""}`);
    this.status.tooltip = tip;
    this.status.backgroundColor =
      b.level === "over" || b.level === "critical"
        ? new vscode.ThemeColor("statusBarItem.errorBackground")
        : b.level === "warn"
          ? new vscode.ThemeColor("statusBarItem.warningBackground")
          : undefined;
    this.status.show();
  }

  private async onMessage(m: FromPanel): Promise<void> {
    switch (m.type) {
      case "ready":
        void this.loadSkills();
        this.pushState(true);
        if (this.connection.state === "signed-out" && !this.refreshing) void this.refresh();
        return;
      case "send":
        return this.send(m.text);
      case "cancel":
        return this.stopTask();
      case "approve":
        this.host.decide(m.id, { approved: m.approved, feedback: m.feedback });
        return;
      case "answer":
        this.host.answer(m.id, m.text);
        return;
      case "newTask":
        return this.startNew();
      case "setMode":
        await this.ctx.globalState.update(MODE_STATE, m.mode);
        return this.pushState();
      case "setModel":
        await this.ctx.globalState.update(`${MODEL_STATE}.${m.mode}`, m.alias);
        return this.pushState();
      case "setAutoApprove":
        await settings().update(`autoApprove.${m.key}`, m.value, vscode.ConfigurationTarget.Global);
        return this.pushState();
      case "signIn":
        return this.signIn();
      case "retry":
        if (this.connection.state !== "ready") return this.refresh(true);
        if (this.task && !this.task.running) {
          const done = this.task.retry();
          this.pushState();
          await done;
        }
        return;
      case "openDiff":
        if (!(await this.host.showDiff(m.id))) void vscode.window.showInformationMessage("That change's diff is no longer available.");
        return;
      case "openFile": {
        const p = resolvePath(this.host.root, m.path.replace(/:\d+(-\d+)?$/, ""));
        const line = /:(\d+)/.exec(m.path)?.[1];
        try {
          const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(p.abs));
          const editor = await vscode.window.showTextDocument(doc, { preview: true });
          if (line) {
            const pos = new vscode.Position(Math.max(0, Number(line) - 1), 0);
            editor.selection = new vscode.Selection(pos, pos);
            editor.revealRange(new vscode.Range(pos, pos), vscode.TextEditorRevealType.InCenter);
          }
        } catch {
          void vscode.window.showWarningMessage(`Couldn't open ${p.rel}.`);
        }
        return;
      }
      case "openLink":
        if (/^https?:\/\//i.test(m.url)) await vscode.env.openExternal(vscode.Uri.parse(m.url));
        return;
      case "showView":
        this.screen = m.view;
        return this.pushState(true);
      case "openTask": {
        if (this.task?.running) return;
        const saved = await this.history.load(m.id);
        if (!saved) {
          await this.history.remove(m.id);
          return this.pushState();
        }
        this.task = new Task(this.taskDeps(), saved);
        this.screen = "chat";
        return this.pushState(true);
      }
      case "deleteTask":
        if (this.task?.id === m.id) {
          if (this.task.running) return;
          this.task = null;
        }
        await this.history.remove(m.id);
        return this.pushState();
      case "undoTask":
        return this.undoTask();
      case "switchToAct": {
        await this.ctx.globalState.update(MODE_STATE, "act");
        this.pushState();
        if (this.task && !this.task.running) {
          await this.send("Go ahead with the plan.");
        }
        return;
      }
      case "mention":
        this.post({ type: "mentions", seq: m.seq, paths: await this.mentions(m.query) });
        return;
      case "openSettings":
        await vscode.commands.executeCommand("workbench.action.openSettings", "@ext:posterra.posterra-code");
        return;
      case "refresh":
        void this.loadSkills(true);
        return this.refresh(true);
      case "setLevel":
        if ((LEVELS as readonly string[]).includes(m.level)) await settings().update("guidanceLevel", m.level, vscode.ConfigurationTarget.Global);
        return this.pushState();
      case "skillChoices":
        this.post({ type: "skillChoices", seq: m.seq, choices: await this.skillChoices(m.name) });
        return;
      case "runSkill":
        return this.runSkill(m.name, m.answers ?? {}, m.text ?? "");
      case "mcpReview":
        return this.reviewMcp(m.name);
      case "mcpRestart":
        return this.localTools.restart(m.name);
      case "mcpOpenConfig":
        return this.openMcpConfig(m.where === "workspace" ? "workspace" : "user");
    }
  }

  /** For the "Add selection" command: "@path:10-20 ". */
  selectionMention(editor: vscode.TextEditor): string | null {
    const root = this.host.root;
    if (!root || editor.document.uri.scheme !== "file") return null;
    const rel = path.relative(root, editor.document.uri.fsPath).split(path.sep).join("/");
    if (rel.startsWith("..")) return null;
    const s = editor.selection;
    if (s.isEmpty) return `@${rel} `;
    const end = s.end.character === 0 && s.end.line > s.start.line ? s.end.line : s.end.line + 1;
    return `@${rel}:${s.start.line + 1}-${end} `;
  }
}
