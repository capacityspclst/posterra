// What the agent's tools need from VS Code: approvals with a diff view, file
// writes that keep open editors in step, commands, questions and checks.

import { promises as fs } from "node:fs";
import * as path from "node:path";
import * as vscode from "vscode";
import type { Decision, EditPreview, Hub, Host, ToolItem } from "./agent/tools";
import { runCommand } from "./agent/run";
import type { ActionCheck, CheckResult } from "./posterra";
import type { AutoApprove } from "./protocol";

/** The URI scheme of the diff view's before and after documents. */
export const DIFF_SCHEME = "posterra-diff";

/** Serves the "before" and "after" sides of a proposed change to the diff editor. */
export class DiffContent implements vscode.TextDocumentContentProvider {
  private readonly docs = new Map<string, string>();
  private readonly changed = new vscode.EventEmitter<vscode.Uri>();
  readonly onDidChange = this.changed.event;

  set(uri: vscode.Uri, text: string): void {
    this.docs.set(uri.toString(), text);
    this.changed.fire(uri);
  }

  drop(uri: vscode.Uri): void {
    this.docs.delete(uri.toString());
  }

  provideTextDocumentContent(uri: vscode.Uri): string {
    return this.docs.get(uri.toString()) ?? "";
  }
}

interface Pending<T> {
  resolve(value: T): void;
}

/** What the host needs from the controller: settings, action checks and connector tools. */
export interface HostOptions {
  autoApprove(): AutoApprove;
  commandTimeoutMs(): number;
  checksOn(): boolean;
  check(action: ActionCheck): Promise<CheckResult>;
  hub(): Hub | null;
  /** Called when the agent is waiting on the developer, so the panel can show it. */
  waiting(): void;
}

/**
 * The agent's tools' view of VS Code: approvals with a diff, file writes that keep open editors in step,
 * commands, questions and checks.
 */
export class VsHost implements Host {
  readonly root: string;
  readonly workspace: string;
  private readonly approvals = new Map<string, Pending<Decision>>();
  private readonly questions = new Map<string, Pending<string>>();
  /** Before and after of each change, so the panel can show the diff later. */
  private readonly changes = new Map<string, EditPreview>();

  constructor(
    private readonly diffs: DiffContent,
    private readonly opts: HostOptions,
  ) {
    const folder = vscode.workspace.workspaceFolders?.[0];
    this.root = folder?.uri.scheme === "file" ? folder.uri.fsPath : "";
    this.workspace = folder?.name ?? "";
  }

  get hub(): Hub | null {
    return this.opts.hub();
  }

  autoApprove(): AutoApprove {
    return this.opts.autoApprove();
  }

  commandTimeoutMs(): number {
    return this.opts.commandTimeoutMs();
  }

  checksOn(): boolean {
    return this.opts.checksOn();
  }

  check(action: ActionCheck): Promise<CheckResult> {
    return this.opts.check(action);
  }

  /** Is the agent waiting on an approval or an answer? */
  waitingOn(): { kind: "approval" | "question"; id: string } | null {
    const a = [...this.approvals.keys()].pop();
    if (a) return { kind: "approval", id: a };
    const q = [...this.questions.keys()].pop();
    return q ? { kind: "question", id: q } : null;
  }

  async approve(item: ToolItem, preview?: EditPreview): Promise<Decision> {
    if (preview) {
      this.changes.set(item.id, preview);
      await this.showDiff(item.id);
    }
    const decision = await new Promise<Decision>((resolve) => {
      this.approvals.set(item.id, { resolve });
      this.opts.waiting();
    });
    if (preview) await this.closeDiff(item.id);
    return decision;
  }

  decide(id: string, decision: Decision): boolean {
    const p = this.approvals.get(id);
    if (!p) return false;
    this.approvals.delete(id);
    p.resolve(decision);
    return true;
  }

  ask(itemId: string): Promise<string> {
    return new Promise<string>((resolve) => {
      this.questions.set(itemId, { resolve });
      this.opts.waiting();
    });
  }

  answer(id: string, text: string): boolean {
    const p = this.questions.get(id);
    if (!p) return false;
    this.questions.delete(id);
    p.resolve(text);
    return true;
  }

  /** On stop: refuse every open approval and close every open question. */
  releaseAll(): void {
    for (const id of [...this.approvals.keys()]) this.decide(id, { approved: false, feedback: "The developer stopped the task." });
    for (const id of [...this.questions.keys()]) this.answer(id, "(The developer stopped the task without answering.)");
  }

  private uris(id: string, preview: EditPreview): [vscode.Uri, vscode.Uri] {
    const name = path.basename(preview.rel);
    const before = vscode.Uri.from({ scheme: DIFF_SCHEME, path: `/${id}/before/${name}` });
    const after = vscode.Uri.from({ scheme: DIFF_SCHEME, path: `/${id}/after/${name}` });
    return [before, after];
  }

  async showDiff(id: string): Promise<boolean> {
    const preview = this.changes.get(id);
    if (!preview) return false;
    const [before, after] = this.uris(id, preview);
    this.diffs.set(before, preview.before ?? "");
    this.diffs.set(after, preview.after);
    const title = `${preview.rel} ${preview.before === null ? "(new file)" : ""} ↔ Posterra Code's change`.replace(/\s+/g, " ");
    await vscode.commands.executeCommand("vscode.diff", before, after, title, { preview: true, preserveFocus: true });
    return true;
  }

  private async closeDiff(id: string): Promise<void> {
    const preview = this.changes.get(id);
    if (!preview) return;
    const [, after] = this.uris(id, preview);
    const tabs = vscode.window.tabGroups.all.flatMap((g) => g.tabs);
    const mine = tabs.filter((t) => t.input instanceof vscode.TabInputTextDiff && t.input.modified.toString() === after.toString());
    if (mine.length) await vscode.window.tabGroups.close(mine, true);
  }

  async writeFile(abs: string, content: string): Promise<void> {
    const uri = vscode.Uri.file(abs);
    const open = vscode.workspace.textDocuments.find((d) => d.uri.toString() === uri.toString());
    if (open) {
      const edit = new vscode.WorkspaceEdit();
      edit.replace(uri, new vscode.Range(open.positionAt(0), open.positionAt(open.getText().length)), content);
      if (await vscode.workspace.applyEdit(edit)) {
        await open.save();
        return;
      }
    }
    await fs.mkdir(path.dirname(abs), { recursive: true });
    await fs.writeFile(abs, content, "utf8");
  }

  run(command: string, cwd: string, onOutput: (s: string) => void, signal: AbortSignal, timeoutMs: number) {
    return runCommand(command, cwd, onOutput, signal, timeoutMs);
  }

  /** Puts every file the task changed back as it was. */
  async undo(checkpoints: Map<string, string | null>): Promise<number> {
    let n = 0;
    for (const [abs, before] of checkpoints) {
      if (before === null) {
        const open = vscode.workspace.textDocuments.find((d) => d.uri.fsPath === abs);
        if (open?.isDirty) await open.save();
        await fs.rm(abs, { force: true });
      } else {
        await this.writeFile(abs, before);
      }
      n++;
    }
    return n;
  }
}
