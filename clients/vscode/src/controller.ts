// Ties it together: the Posterra connection and its refresh, the spend badge,
// the current task, the panel (webview) and the status bar.

import * as path from "node:path";
import * as vscode from "vscode";
import { listFiles, resolvePath } from "./agent/files";
import { attachMentions } from "./agent/mentions";
import { systemPrompt, workspaceRules } from "./agent/prompt";
import { newId, Task, type TaskDeps } from "./agent/task";
import type { Hub } from "./agent/tools";
import { budgetView, cleanThresholds, type BudgetView } from "./budget";
import { History } from "./history";
import { DiffContent, VsHost } from "./host";
import { McpClient, type McpTool } from "./mcp";
import { CLIENT_NAME, normalizeUrl, Posterra, PosterraError, type ActionCheck } from "./posterra";
import type { AutoApprove, Connection, FromPanel, IdeConfig, Item, Mode, PanelState, ToPanel } from "./protocol";

const KEY_SECRET = "posterra.key";
const MODE_STATE = "posterra.mode";
const MODEL_STATE = "posterra.model";

function settings() {
  return vscode.workspace.getConfiguration("posterra");
}

export class Controller implements vscode.WebviewViewProvider, vscode.Disposable {
  private view: vscode.WebviewView | undefined;
  private config: IdeConfig | null = null;
  private connection: Connection = { state: "signed-out", gatewayUrl: "" };
  private lastReported: number | null = null;
  private pending = 0;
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
  private readonly api: Posterra;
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
    this.api = new Posterra(
      () => settings().get<string>("gatewayUrl", ""),
      () => Promise.resolve(ctx.secrets.get(KEY_SECRET)),
      this.version,
    );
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
    this.status.name = "Posterra spend";
    this.status.command = "posterra.focus";
    this.disposables.push(
      this.status,
      vscode.workspace.onDidChangeConfiguration((e) => {
        if (e.affectsConfiguration("posterra.gatewayUrl")) void this.refresh(true);
        else if (e.affectsConfiguration("posterra")) this.pushState();
      }),
      vscode.window.onDidChangeWindowState((s) => {
        if (s.focused && Date.now() - this.refreshedAt > 30_000) void this.refresh();
      }),
      ctx.secrets.onDidChange((e) => {
        if (e.key === KEY_SECRET) void this.refresh(true);
      }),
    );
  }

  dispose(): void {
    clearTimeout(this.timer);
    clearTimeout(this.saveTimer);
    clearTimeout(this.stateTimer);
    this.task?.cancel();
    for (const d of this.disposables) d.dispose();
  }

  // ---------------------------------------------------------------- connection

  async start(): Promise<void> {
    await this.refresh(true);
  }

  private gatewayUrl(): string {
    return normalizeUrl(settings().get<string>("gatewayUrl", ""));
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

  private async doRefresh(full: boolean): Promise<void> {
    const gatewayUrl = this.gatewayUrl();
    const key = await this.ctx.secrets.get(KEY_SECRET);
    if (!gatewayUrl || !key) {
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
      const cfg = await this.api.config();
      const spent = cfg.budget.spent_usd;
      if (spent !== null && spent !== this.lastReported) {
        // The gateway caught up with what this window estimated.
        this.pending = 0;
        this.lastReported = spent;
      }
      this.config = cfg;
      this.connection = { state: "ready", gatewayUrl, user: cfg.user, keyHint: cfg.key.hint };
      this.refreshedAt = Date.now();
      if (full || Date.now() - this.hubAt > 10 * 60_000) void this.loadHub(cfg, key);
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

  private async loadHub(cfg: IdeConfig, key: string): Promise<void> {
    this.hubAt = Date.now();
    if (!settings().get<boolean>("connectors.enabled", true) || !cfg.gateway.mcp_url) {
      this.hub = null;
      return;
    }
    try {
      const client = new McpClient(cfg.gateway.mcp_url, key, `${CLIENT_NAME}/${this.version}`);
      const tools: McpTool[] = await client.listTools();
      this.hub = tools.length ? { tools, call: (name, args) => client.callTool(name, args) } : null;
    } catch {
      this.hub = null; // the Hub is optional: coding works without it
    }
    this.pushState();
  }

  private async check(action: ActionCheck) {
    try {
      return await this.api.check(action, this.config?.actions.fail ?? "open");
    } catch (err) {
      if (err instanceof PosterraError && err.kind === "switched-off") {
        this.connection = { state: "switched-off", gatewayUrl: this.gatewayUrl(), problem: err.message };
        this.pushState();
        setTimeout(() => this.stopTask(), 0);
        return { decision: "deny" as const, reasons: [err.message] };
      }
      throw err;
    }
  }

  async signIn(): Promise<void> {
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
    if (url.startsWith("http://") && !/^http:\/\/(localhost|127\.|\[::1\])/.test(url)) {
      const go = await vscode.window.showWarningMessage(
        "This address doesn't use HTTPS, so your key and code would cross the network unencrypted.",
        { modal: true },
        "Use it anyway",
      );
      if (go !== "Use it anyway") return;
    }
    const key = await vscode.window.showInputBox({
      title: "Sign in to Posterra (2 of 2)",
      prompt: "Your Posterra coding-tools key. Request one on My AI in Posterra. It's kept in VS Code's secret storage.",
      placeHolder: "sk-…",
      password: true,
      ignoreFocusOut: true,
      validateInput: (v) => (v.trim().length >= 8 ? null : "Paste the whole key"),
    });
    if (!key) return;
    await settings().update("gatewayUrl", url, vscode.ConfigurationTarget.Global);
    await this.ctx.secrets.store(KEY_SECRET, key.trim());
    await this.refresh(true);
    if (this.connection.state === "ready") {
      void vscode.window.showInformationMessage(`Signed in to Posterra as ${this.connection.user}.`);
    } else if ("problem" in this.connection && this.connection.problem) {
      void vscode.window.showErrorMessage(this.connection.problem);
    }
  }

  async signOut(): Promise<void> {
    this.stopTask();
    await this.ctx.secrets.delete(KEY_SECRET);
    this.config = null;
    this.hub = null;
    await this.refresh(true);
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

  /** The alias for a mode: the developer's pick, else the admin's default for that role. */
  private model(mode: Mode): string {
    const chat = this.chatModels().map((m) => m.alias);
    const picked = this.ctx.globalState.get<string>(`${MODEL_STATE}.${mode}`, "");
    if (picked && chat.includes(picked)) return picked;
    const fallback = mode === "plan" ? this.config?.defaults.plan : this.config?.defaults.act;
    if (fallback && chat.includes(fallback)) return fallback;
    return chat[0] ?? "";
  }

  private budget(): BudgetView {
    return budgetView(this.config?.budget, this.pending, cleanThresholds(settings().get("budget.colorThresholds")));
  }

  // ---------------------------------------------------------------- tasks

  private newTask(): Task {
    return new Task(this.taskDeps());
  }

  private taskDeps(): TaskDeps {
    return {
      host: this.host,
      config: () => this.config,
      key: () => Promise.resolve(this.ctx.secrets.get(KEY_SECRET)),
      clientHeader: `${CLIENT_NAME}/${this.version}`,
      mode: () => this.mode(),
      model: (m) => this.model(m),
      maxRequests: () => settings().get<number>("maxRequestsPerTask", 50),
      systemPrompt: async (mode) =>
        systemPrompt({
          mode,
          root: this.host.root,
          workspace: this.host.workspace,
          orgRules: this.config?.rules ?? "",
          projectRules: await workspaceRules(this.host.root),
          hubTools: this.hub?.tools.length ?? 0,
        }),
      onItem: (item) => this.onItem(item),
      onChange: () => {
        this.pushState();
        this.queueSave();
      },
      onSpend: (usd) => {
        this.pending += usd;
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
    const task = (this.task ??= this.newTask());
    this.screen = "chat";
    const { context, files } = await attachMentions(this.host.root, trimmed);
    const done = task.run(trimmed, context, files);
    this.pushState();
    await done;
    void this.history.save(task.save());
    // Spend moved: ask the gateway soon rather than at the next tick.
    setTimeout(() => void this.refresh(), 4000);
  }

  private async mentions(query: string): Promise<string[]> {
    const root = this.host.root;
    if (!root) return [];
    if (!this.fileCache || Date.now() - this.fileCache.at > 30_000) {
      const { files } = await listFiles(root, ".", true, 20_000);
      this.fileCache = { at: Date.now(), files };
    }
    const q = query.toLowerCase();
    const scored: [number, string][] = [];
    for (const f of this.fileCache.files) {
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
    view.onDidChangeVisibility(() => {
      if (view.visible) this.pushState(true);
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
      defaults: { plan: this.config?.defaults.plan ?? "", act: this.config?.defaults.act ?? "" },
      autoApprove: this.autoApprove(),
      hubTools: this.hub?.tools.length ?? 0,
      checksOn: this.config?.actions.check ?? false,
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
      this.status.tooltip = "Posterra Code: sign in with your Posterra key";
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
    const tip = new vscode.MarkdownString(`**Posterra spend**\n\n${b.detail}${c.state === "offline" ? `\n\n_${c.problem}_` : ""}`);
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
        return this.refresh(true);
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
