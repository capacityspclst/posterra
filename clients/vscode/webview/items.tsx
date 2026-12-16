// The conversation: messages, tool calls with their approvals, questions,
// plans and results.

import { useEffect, useRef, useState } from "react";
import type { Item, Mode } from "../src/protocol";
import { Icon, toolIcon } from "./icons";
import { Markdown } from "./markdown";
import { post } from "./vscode";

type ToolItem = Extract<Item, { kind: "tool" }>;

const STATUS: Record<ToolItem["status"], string> = {
  approval: "Needs your OK",
  checking: "Checking policy",
  running: "Running",
  done: "Done",
  denied: "Not allowed",
  blocked: "Blocked by policy",
  error: "Failed",
};

function Output({ text, live }: { text: string; live: boolean }) {
  const ref = useRef<HTMLPreElement>(null);
  useEffect(() => {
    if (live && ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [text, live]);
  return (
    <pre className="output" ref={ref} tabIndex={0} aria-label="Output">
      {text || (live ? "…" : "(no output)")}
    </pre>
  );
}

function approveLabel(item: ToolItem): string {
  if (item.tool === "execute_command") return "Run command";
  if (item.tool === "write_to_file") return item.diff?.created ? "Create file" : "Save file";
  if (item.tool === "replace_in_file") return "Save changes";
  if (item.tool.startsWith("hub__")) return item.changes ? "Allow change" : "Allow";
  return "Allow";
}

function why(item: ToolItem): string {
  if (item.outside) return "It's outside your workspace folder.";
  if (item.tool === "execute_command") return "Commands ask first at your guidance level, so you can check each one.";
  if (item.tool === "write_to_file" || item.tool === "replace_in_file") return "Changes ask first. The proposed change is open in a diff.";
  if (item.changes && item.tool.startsWith("mcp__")) return "This tool, from one of your MCP servers, may make changes.";
  if (item.changes) return "This connector tool makes changes in another system.";
  return "";
}

/** A tool call in the conversation, with its status, output, diff counts and why it asked or was blocked. */
export function ToolRow({ item, latest }: { item: ToolItem; latest: boolean }) {
  const isCommand = item.tool === "execute_command";
  const isEdit = item.tool === "write_to_file" || item.tool === "replace_in_file";
  const isFile = item.tool === "read_file" || isEdit;
  const hasOutput =
    (isCommand || item.tool.startsWith("hub__")) &&
    item.output !== undefined &&
    (item.output !== "" || item.status === "running") &&
    !["approval", "checking", "blocked", "denied"].includes(item.status);
  const [open, setOpen] = useState(isCommand);
  const asking = item.status === "approval";
  const live = item.status === "running";
  const short = ["list_files", "search_files", "read_file"].includes(item.tool) && item.status === "done";
  return (
    <div className={`tool st-${item.status}${asking ? " asking" : ""}${short ? " compact" : ""}`}>
      <div className="tool-head">
        <span className="tool-icon">{toolIcon(item.tool)}</span>
        <span className="tool-verb">{item.verb}</span>
        {isFile ? (
          <button type="button" className="tool-target link mono" title={`Open ${item.target}`} onClick={() => post({ type: "openFile", path: item.target })}>
            {item.target}
          </button>
        ) : (
          <span className={`tool-target${isCommand || item.tool === "search_files" ? " mono" : ""}`} title={item.target}>
            {item.target}
          </span>
        )}
        {item.diff && (
          <span className="diffstat" aria-label={`${item.diff.added} lines added, ${item.diff.removed} removed`}>
            <span className="add">+{item.diff.added}</span>
            <span className="del">−{item.diff.removed}</span>
          </span>
        )}
        {item.output && short && <span className="muted small">{item.output}</span>}
        <span className={`pill st-${item.status}`}>
          {item.status === "checking" || live ? <span className="spinner" aria-hidden="true" /> : null}
          {STATUS[item.status]}
        </span>
      </div>
      {item.why && <div className="tool-why">{item.why}</div>}
      {item.outside && item.status !== "done" && <div className="tool-note warn-text">{Icon.warn()} Outside the workspace</div>}
      {item.note && item.status !== "blocked" && <div className="tool-note">{item.status === "denied" ? `Your note: ${item.note}` : item.note}</div>}
      {item.policy && (
        <div className="policy" role="alert">
          <div className="policy-title">
            {Icon.shield()} Your organisation's policy blocked this
          </div>
          <ul>
            {item.policy.map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        </div>
      )}
      {hasOutput && (
        <div className="tool-body">
          <button type="button" className="link small" aria-expanded={open} onClick={() => setOpen(!open)}>
            <Icon.chevron open={open} /> {open ? "Hide output" : "Show output"}
          </button>
          {open && <Output text={item.output ?? ""} live={live} />}
        </div>
      )}
      {isEdit && (item.status === "done" || asking) && (
        <div className="tool-actions-inline">
          <button type="button" className="link small" onClick={() => post({ type: "openDiff", id: item.id })}>
            {Icon.diff()} {asking ? "Open the diff" : "View diff"}
          </button>
        </div>
      )}
      {asking && latest && (
        <div className="approve">
          {why(item) && <div className="muted small">{why(item)}</div>}
          <div className="approve-buttons">
            <button type="button" className="btn primary" autoFocus onClick={() => post({ type: "approve", id: item.id, approved: true })}>
              {Icon.check()} {approveLabel(item)}
            </button>
            <button type="button" className="btn" onClick={() => post({ type: "approve", id: item.id, approved: false })}>
              {Icon.x()} Don't allow
            </button>
          </div>
          <div className="muted small">Or type below to say what to do instead.</div>
        </div>
      )}
    </div>
  );
}

function Reasoning({ text, streaming }: { text: string; streaming: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="reasoning">
      <button type="button" className="link small" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon.chevron open={open} /> {streaming ? "Thinking…" : "Thoughts"}
      </button>
      {open && <div className="reasoning-text">{text}</div>}
    </div>
  );
}

/** One entry in the conversation. */
export function ItemView({ item, latest, mode, running }: { item: Item; latest: boolean; mode: Mode; running: boolean }) {
  switch (item.kind) {
    case "user":
      return (
        <div className="msg user">
          <div className="user-text">{item.text}</div>
          {item.files && (
            <div className="chips">
              {item.files.map((f) => (
                <button type="button" key={f} className="chip mono" onClick={() => post({ type: "openFile", path: f })}>
                  {Icon.file()} {f}
                </button>
              ))}
            </div>
          )}
        </div>
      );
    case "assistant":
      if (!item.text.trim() && !item.reasoning.trim() && !item.streaming) return null;
      return (
        <div className="msg assistant">
          {item.reasoning.trim() && <Reasoning text={item.reasoning} streaming={item.streaming && !item.text} />}
          {item.text.trim() ? <Markdown text={item.text} /> : item.streaming && !item.reasoning ? <span className="dots" aria-label="Working" /> : null}
        </div>
      );
    case "tool":
      return <ToolRow item={item} latest={latest} />;
    case "question":
      return (
        <div className={`card question${item.answer === undefined ? " asking" : ""}`}>
          <div className="card-title">Question</div>
          <Markdown text={item.text} />
          {item.answer === undefined ? (
            <>
              {item.options.length > 0 && (
                <div className="options">
                  {item.options.map((o) => (
                    <button type="button" key={o} className="btn" onClick={() => post({ type: "answer", id: item.id, text: o })}>
                      {o}
                    </button>
                  ))}
                </div>
              )}
              <div className="muted small">Or type your answer below.</div>
            </>
          ) : (
            <div className="answer">
              <span className="muted small">You answered</span> {item.answer}
            </div>
          )}
        </div>
      );
    case "completion":
      return (
        <div className="card done">
          <div className="card-title">
            {Icon.check()} Task complete
          </div>
          <Markdown text={item.text} />
        </div>
      );
    case "plan":
      return (
        <div className="card plan">
          <div className="card-title">Plan</div>
          <Markdown text={item.text} />
          {latest && mode === "plan" && !running && (
            <div className="approve-buttons">
              <button type="button" className="btn primary" onClick={() => post({ type: "switchToAct" })}>
                Switch to Act and carry it out
              </button>
            </div>
          )}
          {latest && mode === "plan" && !running && <div className="muted small">Or reply below to change the plan.</div>}
        </div>
      );
    case "error":
      return (
        <div className="card error" role="alert">
          <div className="card-title">
            {Icon.warn()} Something went wrong
          </div>
          <div>{item.text}</div>
          {item.retry && latest && !running && (
            <div className="approve-buttons">
              <button type="button" className="btn" onClick={() => post({ type: "retry" })}>
                Try again
              </button>
            </div>
          )}
        </div>
      );
    case "notice":
      return <div className="notice">{item.text}</div>;
    case "step":
      return (
        <div className="step">
          {Icon.spark()} <span>{item.text}</span>
        </div>
      );
  }
}
