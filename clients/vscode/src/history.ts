// Saved tasks, one JSON file each in the extension's storage, with a short
// index in global state for the history list.

import * as vscode from "vscode";
import type { SavedTask } from "./agent/task";
import type { HistoryEntry } from "./protocol";

const INDEX = "posterra.history";
const KEEP = 200;

/** Saved tasks: one JSON file each in the extension's storage, and an index for the history list. */
export class History {
  constructor(private readonly ctx: vscode.ExtensionContext) {}

  private dir(): vscode.Uri {
    return vscode.Uri.joinPath(this.ctx.globalStorageUri, "tasks");
  }

  private file(id: string): vscode.Uri {
    if (!/^[a-z0-9]+$/i.test(id)) throw new Error("bad task id");
    return vscode.Uri.joinPath(this.dir(), `${id}.json`);
  }

  list(): HistoryEntry[] {
    return this.ctx.globalState.get<HistoryEntry[]>(INDEX, []);
  }

  async save(task: SavedTask): Promise<void> {
    if (!task.messages.some((m) => m.role === "user")) return;
    await vscode.workspace.fs.createDirectory(this.dir());
    await vscode.workspace.fs.writeFile(this.file(task.id), Buffer.from(JSON.stringify(task)));
    const entry: HistoryEntry = { id: task.id, title: task.title, at: task.updatedAt, cost: task.cost, mode: task.mode };
    const rest = this.list().filter((e) => e.id !== task.id);
    const next = [entry, ...rest].sort((a, b) => b.at - a.at);
    for (const old of next.slice(KEEP)) await this.removeFile(old.id);
    await this.ctx.globalState.update(INDEX, next.slice(0, KEEP));
  }

  async load(id: string): Promise<SavedTask | null> {
    try {
      const raw = await vscode.workspace.fs.readFile(this.file(id));
      return JSON.parse(Buffer.from(raw).toString("utf8")) as SavedTask;
    } catch {
      return null;
    }
  }

  private async removeFile(id: string): Promise<void> {
    try {
      await vscode.workspace.fs.delete(this.file(id));
    } catch {
      // already gone
    }
  }

  async remove(id: string): Promise<void> {
    await this.removeFile(id);
    await this.ctx.globalState.update(
      INDEX,
      this.list().filter((e) => e.id !== id),
    );
  }
}
