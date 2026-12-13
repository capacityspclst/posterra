// Personal mode: the developer's own MCP servers, from ~/.posterra/mcp.json and
// the workspace's .posterra/mcp.json. A notice on the start screen when one
// needs attention (above the skill cards), the tools on offer, and the full
// list under Advanced.

import type { McpServerView, PanelState } from "../src/protocol";
import { Icon } from "./icons";
import { post } from "./vscode";

const STATE_TEXT: Record<McpServerView["state"], string> = {
  starting: "Starting…",
  running: "Running",
  waiting: "Waiting for your OK",
  failed: "Couldn't start",
  off: "Turned off",
};

function toolCount(n: number): string {
  return `${n} tool${n === 1 ? "" : "s"}`;
}

/** On the start screen, in the list of facts: the tools on offer. */
export function McpFacts({ state }: { state: PanelState }) {
  const mcp = state.mcp;
  if (!mcp || state.hubTools === 0) return null;
  const running = mcp.servers.filter((s) => s.state === "running");
  return (
    <li>
      {Icon.plug()} {toolCount(state.hubTools)} from your MCP servers ({running.map((s) => s.name).join(", ")}).
    </li>
  );
}

/** Above the skill cards: servers that need the developer, so they aren't missed below the cards. */
export function McpAttention({ state }: { state: PanelState }) {
  const servers = state.mcp?.servers.filter((s) => s.state === "waiting" || s.state === "failed") ?? [];
  if (!servers.length) return null;
  return (
    <ul className="mcp-callout" aria-label="MCP servers that need you">
      {servers.map((s) => (
        <li key={s.name}>
          {Icon.warn()}
          <span>
            {s.state === "waiting" ? (
              <>
                This workspace's MCP server <code>{s.name}</code> waits for your OK before it starts.{" "}
                <button type="button" className="link" onClick={() => post({ type: "mcpReview", name: s.name })}>
                  Review
                </button>
              </>
            ) : (
              <>
                The MCP server <code>{s.name}</code> couldn't start. {s.problem}{" "}
                <button type="button" className="link" onClick={() => post({ type: "mcpRestart", name: s.name })}>
                  Try again
                </button>
              </>
            )}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** Under Advanced: every server, its state and what it runs. */
export function McpServers({ state }: { state: PanelState }) {
  const mcp = state.mcp;
  if (!mcp) return null;
  return (
    <div className="mcp">
      <div className="mcp-head">
        <span>MCP servers</span>
        <span className="muted small">
          Edit:{" "}
          <button type="button" className="link" title="~/.posterra/mcp.json" onClick={() => post({ type: "mcpOpenConfig", where: "user" })}>
            yours
          </button>
          {state.workspace && (
            <>
              {" · "}
              <button type="button" className="link" title=".posterra/mcp.json" onClick={() => post({ type: "mcpOpenConfig", where: "workspace" })}>
                this workspace's
              </button>
            </>
          )}
        </span>
      </div>
      {mcp.servers.length === 0 ? (
        <div className="muted small">
          None yet. Add servers to <code>~/.posterra/mcp.json</code>, or to <code>.posterra/mcp.json</code> to share them with the repository, in the
          usual <code>mcpServers</code> format.
        </div>
      ) : (
        <ul className="mcp-list">
          {mcp.servers.map((s) => (
            <li key={s.name} className={`mcp-server ${s.state}`}>
              <div className="mcp-row">
                <span className="mcp-dot" aria-hidden="true" />
                <code className="mcp-name">{s.name}</code>
                {s.source === "workspace" && <span className="tag small">workspace</span>}
                <span className="muted small grow">{s.state === "running" ? toolCount(s.tools) : STATE_TEXT[s.state]}</span>
                {s.state === "waiting" && (
                  <button type="button" className="link small" onClick={() => post({ type: "mcpReview", name: s.name })}>
                    Review
                  </button>
                )}
                {(s.state === "failed" || s.state === "running") && (
                  <button type="button" className="link small" onClick={() => post({ type: "mcpRestart", name: s.name })}>
                    Restart
                  </button>
                )}
              </div>
              <div className="mcp-target muted small" title={s.target}>
                {s.target}
              </div>
              {s.problem && s.state === "failed" && <div className="mcp-problem small">{s.problem}</div>}
            </li>
          ))}
        </ul>
      )}
      {mcp.problems.length > 0 && (
        <ul className="mcp-problems small">
          {mcp.problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      <div className="muted small">
        A server's tools can do what your account can. Tools that only read may run without asking; the rest always ask. At Guided, only tools that read are
        offered.
      </div>
    </div>
  );
}
