// Posterra Code: a coding agent that works through your organisation's Posterra.

import * as vscode from "vscode";
import { Controller } from "./controller";
import { DIFF_SCHEME, DiffContent } from "./host";

/** Start Posterra Code: register the panel, the diff view, the sign-in link handler and the commands. */
export function activate(ctx: vscode.ExtensionContext): void {
  const diffs = new DiffContent();
  const controller = new Controller(ctx, diffs);
  const focus = () => vscode.commands.executeCommand("posterra.chat.focus");
  ctx.subscriptions.push(
    controller,
    vscode.workspace.registerTextDocumentContentProvider(DIFF_SCHEME, diffs),
    vscode.window.registerWebviewViewProvider("posterra.chat", controller, { webviewOptions: { retainContextWhenHidden: true } }),
    vscode.commands.registerCommand("posterra.focus", focus),
    vscode.commands.registerCommand("posterra.newTask", async () => {
      await focus();
      controller.startNew();
    }),
    vscode.commands.registerCommand("posterra.history", async () => {
      await focus();
      controller.showHistory();
    }),
    // Open in VS Code from the Posterra console: vscode://posterra.posterra-code/sign-in?…
    vscode.window.registerUriHandler({ handleUri: (uri) => controller.handleUri(uri) }),
    vscode.commands.registerCommand("posterra.signIn", () => controller.signIn()),
    vscode.commands.registerCommand("posterra.signOut", () => controller.signOut()),
    vscode.commands.registerCommand("posterra.refresh", () => controller.refresh(true)),
    vscode.commands.registerCommand("posterra.undoTask", () => controller.undoTask()),
    vscode.commands.registerCommand("posterra.openMcpConfig", () => controller.openMcpConfig()),
    vscode.commands.registerCommand("posterra.openSettings", () =>
      vscode.commands.executeCommand("workbench.action.openSettings", "@ext:posterra.posterra-code"),
    ),
    vscode.commands.registerCommand("posterra.addSelection", async () => {
      const editor = vscode.window.activeTextEditor;
      const mention = editor ? controller.selectionMention(editor) : null;
      if (!mention) {
        void vscode.window.showInformationMessage("Select some code in a file inside the workspace first.");
        return;
      }
      await focus();
      // The panel may be loading: give it a moment before inserting.
      setTimeout(() => controller.insert(mention), 150);
    }),
  );
  void controller.start();
}

/** Nothing to clean up beyond what VS Code disposes. */
export function deactivate(): void {}
