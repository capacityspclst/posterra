// The agent panel.

import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { money, type BudgetView } from "../src/budget";
import type { AutoApprove, Item, Level, ModelInfo, PanelState } from "../src/protocol";
import { allowed, LEVEL_NAMES, LEVEL_SUMMARY, LEVELS } from "../src/skills/levels";
import { suggestSkill } from "../src/skills/match";
import { Icon, Mark } from "./icons";
import { ItemView } from "./items";
import { McpAttention, McpFacts, McpServers } from "./mcp";
import { SkillCards, SkillForm, SuggestionBar, type Picked } from "./skills";
import { post, save, saved } from "./vscode";

const LEVEL_TEXT: Record<BudgetView["level"], string> = {
  none: "No budget limit",
  unknown: "Spend unavailable",
  ok: "Well within budget",
  notice: "Over half the budget used",
  warn: "Nearing the budget",
  critical: "Almost at the budget",
  over: "Budget used up",
};

/** The spend badge: budget used and this task's cost, with details on click. */
export function SpendBadge({ budget, taskCost, personal = false }: { budget: BudgetView; taskCost: number | null; personal?: boolean }) {
  const [open, setOpen] = useState(false);
  const pct = budget.percent === null ? null : Math.min(100, budget.percent);
  return (
    <div className="badge-wrap">
      <button
        type="button"
        className={`badge lvl-${budget.level}`}
        aria-expanded={open}
        aria-label={`Spend: ${budget.detail}`}
        title={budget.detail}
        onClick={() => setOpen(!open)}
      >
        <span className="badge-dot" aria-hidden="true" />
        <span className="badge-label">{budget.label}</span>
        {pct !== null && (
          <span className="badge-bar" aria-hidden="true">
            <span style={{ width: `${Math.max(3, pct)}%` }} />
          </span>
        )}
      </button>
      {open && (
        <div className="badge-pop" role="dialog" aria-label="Spend">
          <div className={`badge-pop-title lvl-${budget.level}`}>
            <span className="badge-dot" aria-hidden="true" /> {LEVEL_TEXT[budget.level]}
          </div>
          <p>{budget.detail}</p>
          {taskCost !== null && <p className="muted small">This task so far: about {money(taskCost)}.</p>}
          <p className="muted small">
            {personal
              ? "Spend is worked out on this computer from token counts and the model catalog's prices."
              : "Spend comes from your Posterra gateway and updates as you work."}
          </p>
          <div className="badge-pop-actions">
            <button type="button" className="link small" onClick={() => post({ type: "refresh" })}>
              Refresh now
            </button>
            <button type="button" className="link small" onClick={() => setOpen(false)}>
              Close
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function Header({ state }: { state: PanelState }) {
  const c = state.connection;
  const showBadge = c.state === "ready" || c.state === "offline";
  return (
    <header className="top">
      <div className="brand">
        <Mark />
        <span>Posterra Code</span>
      </div>
      {showBadge && <SpendBadge budget={state.budget} taskCost={state.task ? state.task.cost : null} personal={state.personal !== null} />}
      {c.state === "switched-off" && <span className="badge lvl-over">Switched off</span>}
    </header>
  );
}

function Banner({ state }: { state: PanelState }) {
  const c = state.connection;
  if (c.state === "offline") {
    return (
      <div className="banner warn" role="status">
        {Icon.warn()}
        <div>
          <div>{c.problem}</div>
          <button type="button" className="link small" onClick={() => post({ type: "retry" })}>
            Try again
          </button>
        </div>
      </div>
    );
  }
  if (c.state === "switched-off") {
    return (
      <div className="banner error" role="alert">
        {Icon.lock()}
        <div>
          <strong>Your Posterra admin switched this key off.</strong>
          <div>{c.problem}</div>
          <div className="small">The agent has stopped. Ask your admin to switch it back on.</div>
        </div>
      </div>
    );
  }
  if (c.state === "ready" && state.budget.level === "over") {
    return (
      <div className="banner error" role="alert">
        {Icon.warn()}
        <div>
          {state.personal ? (
            <>
              <strong>Your monthly budget is used up.</strong> Posterra Code pauses model calls until next month. Raise the budget in its settings to keep going.
            </>
          ) : (
            <>
              <strong>Your budget is used up.</strong> The gateway refuses model calls until it resets, or until your admin raises it.
            </>
          )}
        </div>
      </div>
    );
  }
  return null;
}

function Welcome({ state }: { state: PanelState }) {
  const c = state.connection;
  const problem = c.state === "signed-out" ? c.problem : undefined;
  return (
    <div className="welcome">
      <Mark size={48} />
      <h2>Posterra Code</h2>
      <p>
        {state.locked
          ? "A coding agent that works through your organisation's Posterra: its models, budget, rules and policies, with one Posterra key."
          : "A coding agent for VS Code. Sign in through your organisation's Posterra, or with your own Anthropic, OpenAI or Google Gemini key."}
      </p>
      {problem && (
        <div className="banner error" role="alert">
          {Icon.warn()}
          <div>{problem}</div>
        </div>
      )}
      {c.state === "connecting" ? (
        <p className="muted">
          <span className="spinner" aria-hidden="true" /> Connecting to {c.gatewayUrl}…
        </p>
      ) : (
        <button type="button" className="btn primary big" onClick={() => post({ type: "signIn" })}>
          {state.locked ? "Sign in with a Posterra key" : "Sign in"}
        </button>
      )}
      <p className="muted small">
        {state.locked ? (
          <>
            You need your organisation's gateway address and a coding-tools key. Request the key in Posterra under <strong>My workspace › Access &amp; requests</strong>.
          </>
        ) : (
          <>
            For your organisation's Posterra, you need its gateway address and a coding-tools key from <strong>My workspace › Access &amp; requests</strong>. A key of your own
            stays in VS Code's secret storage and goes only to its provider.
          </>
        )}
      </p>
    </div>
  );
}

function Empty({ state, picked, onPick }: { state: PanelState; picked: Picked | null; onPick: (p: Picked | null) => void }) {
  if (picked) {
    return (
      <div className="empty">
        <SkillForm state={state} picked={picked} onBack={() => onPick(null)} />
      </div>
    );
  }
  const act = state.models.find((m) => m.alias === state.model.act);
  const plan = state.models.find((m) => m.alias === state.model.plan);
  return (
    <div className="empty">
      <McpAttention state={state} />
      <SkillCards state={state} onPick={onPick} />
      <ul className="facts">
        <li>
          {Icon.spark()} Each step uses a model picked for it: <code>{plan?.alias ?? "—"}</code> plans, <code>{act?.alias ?? "—"}</code> makes changes.
        </li>
        {state.personal ? (
          <li>
            {Icon.shield()} Using your {state.personal.provider} key. Risky commands and files that may hold secrets always ask first: that's local
            guidance, not an organisation's policy.
          </li>
        ) : (
          state.checksOn && (
            <li>
              {Icon.shield()} Your organisation's policies check each action before it runs.
            </li>
          )
        )}
        {state.mcp ? (
          <McpFacts state={state} />
        ) : (
          state.hubTools > 0 && (
            <li>
              {Icon.plug()} {state.hubTools} Connector Hub tool{state.hubTools === 1 ? "" : "s"} available.
            </li>
          )
        )}
        <li>
          Or describe what you want below. Type <code>@</code> to attach a file.
        </li>
      </ul>
    </div>
  );
}

function compact(n: number): string {
  return n >= 1000 ? `${Math.round(n / 1000)}k` : String(n);
}

function TaskBar({ state }: { state: PanelState }) {
  const t = state.task!;
  const pct = t.contextWindow ? Math.min(100, (t.contextTokens / t.contextWindow) * 100) : null;
  return (
    <div className="taskbar">
      <div className="task-title" title={t.title}>
        {t.title}
      </div>
      <div className="task-meta">
        {pct !== null && t.contextTokens > 0 && (
          <span className="ctx" title={`About ${t.contextTokens.toLocaleString()} of ${t.contextWindow!.toLocaleString()} tokens of the model's context window are in use`}>
            <span className={`ctx-bar${pct > 80 ? " high" : ""}`} aria-hidden="true">
              <span style={{ width: `${Math.max(2, pct)}%` }} />
            </span>
            {compact(t.contextTokens)}/{compact(t.contextWindow!)}
          </span>
        )}
        <span className="level-pill" title={`${LEVEL_NAMES[t.level]}: ${LEVEL_SUMMARY[t.level]}`}>
          {LEVEL_NAMES[t.level]}
        </span>
        <span title="This task's spend, worked out from tokens and the model's price">{money(t.cost)}</span>
        {t.canUndo && (
          <button type="button" className="icon-btn" title="Undo this task's file changes" aria-label="Undo this task's file changes" onClick={() => post({ type: "undoTask" })}>
            {Icon.undo()}
          </button>
        )}
      </div>
    </div>
  );
}

function modelLabel(m: ModelInfo, isDefault: boolean): string {
  const bits = [m.alias];
  if (m.location === "local") bits.push("local");
  if (m.input_cost_per_mtok === null && m.output_cost_per_mtok === null) bits.push("price unknown");
  if (m.tool_calling === false || m.agent_check?.ok === false) bits.push("⚠ tools");
  if (isDefault) bits.push("default");
  return bits.join(" · ");
}

function modelTitle(m: ModelInfo | undefined): string {
  if (!m) return "";
  const parts = [m.description || m.alias];
  if (m.context_window) parts.push(`${m.context_window.toLocaleString()} token window`);
  if (m.tool_calling === false || m.agent_check?.ok === false) parts.push("didn't pass Posterra's agent check: tool calls may fail");
  else if (m.agent_check?.ok) parts.push("passed Posterra's agent check");
  if (m.input_cost_per_mtok || m.output_cost_per_mtok) parts.push(`$${m.input_cost_per_mtok ?? 0} in / $${m.output_cost_per_mtok ?? 0} out per million tokens`);
  return parts.join(" · ");
}

const AUTO: [keyof AutoApprove, string][] = [
  ["readFiles", "Read files"],
  ["editFiles", "Edit files"],
  ["commands", "Run commands"],
  ["connectorReads", "Tool look-ups"],
];

/** What runs without asking at this level, in a few words. */
function runsAlone(level: Level, value: AutoApprove): string {
  const a = allowed(level, value);
  const on: string[] = [];
  if (value.readFiles) on.push("reading files");
  if (a.autoEdits) on.push("edits");
  if (a.autoCommands === "all") on.push("commands");
  else if (a.autoCommands === "safe") on.push("tests");
  if (value.connectorReads) on.push("look-ups");
  return on.length ? on.join(", ") : "nothing";
}

function Advanced({ state }: { state: PanelState }) {
  const [open, setOpen] = useState(false);
  const value = state.autoApprove;
  const level = state.task?.level ?? state.level;
  const expert = level === "expert";
  const chat = state.models;
  return (
    <div className="auto">
      <button type="button" className="link small auto-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon.chevron open={open} /> Runs without asking: {runsAlone(level, value)} · Advanced
      </button>
      {open && (
        <div className="advanced">
          <div className="adv-models">
            {(["plan", "act"] as const).map((m) => {
              const alias = state.model[m];
              const current = chat.find((x) => x.alias === alias);
              return (
                <label key={m}>
                  <span>{m === "plan" ? "Planning model" : "Model for changes"}</span>
                  <select
                    className="model"
                    value={alias}
                    title={modelTitle(current)}
                    onChange={(e) => post({ type: "setModel", mode: m, alias: e.target.value })}
                  >
                    {chat.length === 0 && <option value="">No chat models on your key</option>}
                    {chat.map((x) => (
                      <option key={x.alias} value={x.alias}>
                        {modelLabel(x, x.alias === state.defaults[m])}
                      </option>
                    ))}
                  </select>
                </label>
              );
            })}
            <div className="muted small">Skills can ask for a different model for a step. The panel says which one each step used.</div>
          </div>
          <div className="auto-list">
            {AUTO.map(([k, l]) => {
              const capped = !expert && (k === "editFiles" || k === "commands");
              return (
                <label key={k} className={capped ? "capped" : ""} title={capped ? `Not at ${LEVEL_NAMES[level]}` : undefined}>
                  <input
                    type="checkbox"
                    checked={value[k]}
                    disabled={capped}
                    onChange={(e) => post({ type: "setAutoApprove", key: k, value: e.target.checked })}
                  />
                  {l}
                </label>
              );
            })}
            <div className="muted small">
              {expert
                ? "Risky commands still ask. Policies still check every action. Anything outside the workspace always asks."
                : `At ${LEVEL_NAMES[level]}, you review every change${level === "standard" ? ", and only tests and safe commands run on their own" : " and every command asks"}. Choose Expert to use your own settings.`}
            </div>
          </div>
          <McpServers state={state} />
        </div>
      )}
    </div>
  );
}

interface Draft {
  draft: string;
}

function Composer({ state, picked, onPick }: { state: PanelState; picked: Picked | null; onPick: (p: Picked | null) => void }) {
  const [text, setText] = useState(() => saved<Draft>().draft ?? "");
  const [dismissed, setDismissed] = useState("");
  const [mentions, setMentions] = useState<{ query: string; start: number; paths: string[]; active: number } | null>(null);
  const seq = useRef(0);
  const box = useRef<HTMLTextAreaElement>(null);
  const t = state.task;
  const running = t?.running ?? false;
  const items = t?.items ?? [];
  const waitingApproval = items.some((i) => i.kind === "tool" && i.status === "approval");
  const waitingAnswer = items.some((i) => i.kind === "question" && i.answer === undefined);
  const blocked = state.connection.state === "switched-off";
  const busy = running && !waitingApproval && !waitingAnswer;

  useEffect(() => save<Draft>({ draft: text }), [text]);

  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(240, el.scrollHeight)}px`;
  }, [text]);

  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      const m = e.data;
      if (m?.type === "mentions" && m.seq === seq.current) {
        setMentions((cur) => (cur ? { ...cur, paths: m.paths, active: 0 } : cur));
      } else if (m?.type === "insert") {
        setText((cur) => (cur && !cur.endsWith(" ") ? `${cur} ` : cur) + m.text);
        box.current?.focus();
      } else if (m?.type === "focus") {
        box.current?.focus();
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  const findMention = (value: string, caret: number) => {
    const before = value.slice(0, caret);
    const m = /(^|\s)@([\w.\/-]*)$/.exec(before);
    if (!m) {
      setMentions(null);
      return;
    }
    seq.current++;
    post({ type: "mention", query: m[2], seq: seq.current });
    setMentions((cur) => ({ query: m[2], start: caret - m[2].length - 1, paths: cur?.paths ?? [], active: 0 }));
  };

  const pick = (p: string) => {
    if (!mentions) return;
    const el = box.current!;
    const caret = el.selectionStart;
    const next = `${text.slice(0, mentions.start)}@${p} ${text.slice(caret)}`;
    setText(next);
    setMentions(null);
    requestAnimationFrame(() => {
      const pos = mentions.start + p.length + 2;
      el.focus();
      el.setSelectionRange(pos, pos);
    });
  };

  const submit = () => {
    const v = text.trim();
    if (!v || blocked || busy) return;
    post({ type: "send", text: v });
    setText("");
    setMentions(null);
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (mentions && mentions.paths.length) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const d = e.key === "ArrowDown" ? 1 : -1;
        setMentions({ ...mentions, active: (mentions.active + d + mentions.paths.length) % mentions.paths.length });
        return;
      }
      if (e.key === "Enter" || e.key === "Tab") {
        e.preventDefault();
        pick(mentions.paths[mentions.active]);
        return;
      }
      if (e.key === "Escape") {
        setMentions(null);
        return;
      }
    }
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  const placeholder = blocked
    ? "Switched off by your Posterra admin"
    : waitingAnswer
      ? "Type your answer…"
      : waitingApproval
        ? "Say what to do instead (this declines the action)…"
        : busy
          ? "The agent is working…"
          : t
            ? "Reply, or ask for more…"
            : picked
              ? "Or describe a different task…"
            : state.mode === "plan"
              ? "Describe the task. The agent explores and proposes a plan."
              : "Describe the task. Type @ to attach files.";

  const current = state.models.find((m) => m.alias === state.model[state.mode]);
  const suggestion = !t && !picked && text.trim().length >= 8 ? suggestSkill(text, state.skills) : null;
  const shown = suggestion && suggestion.skill.name !== dismissed ? suggestion : null;

  return (
    <div className="composer">
      {shown && (
        <SuggestionBar
          suggestion={shown}
          onUse={() => {
            onPick({ name: shown.skill.name, note: text.trim() });
            setText("");
          }}
          onDismiss={() => setDismissed(shown.skill.name)}
        />
      )}
      <Advanced state={state} />
      <div className={`input-wrap${busy ? " busy" : ""}`}>
        {mentions && mentions.paths.length > 0 && (
          <ul className="mentions" role="listbox" aria-label="Files">
            {mentions.paths.map((p, i) => (
              <li
                key={p}
                role="option"
                aria-selected={i === mentions.active}
                className={i === mentions.active ? "active" : ""}
                onMouseDown={(e) => {
                  e.preventDefault();
                  pick(p);
                }}
              >
                {Icon.file()} <span className="mono">{p}</span>
              </li>
            ))}
          </ul>
        )}
        <textarea
          ref={box}
          value={text}
          rows={2}
          disabled={blocked}
          placeholder={placeholder}
          aria-label="Message to the agent"
          onChange={(e) => {
            setText(e.target.value);
            findMention(e.target.value, e.target.selectionStart);
          }}
          onKeyDown={onKey}
          onBlur={() => setTimeout(() => setMentions(null), 100)}
        />
        <div className="input-bar">
          <div className="seg" role="radiogroup" aria-label="Mode">
            {(["plan", "act"] as const).map((m) => (
              <button
                type="button"
                key={m}
                role="radio"
                aria-checked={state.mode === m}
                className={state.mode === m ? "on" : ""}
                title={m === "plan" ? "Plan: explore and propose, no changes" : "Act: change files and run commands"}
                onClick={() => post({ type: "setMode", mode: m })}
              >
                {m === "plan" ? "Plan" : "Act"}
              </button>
            ))}
          </div>
          <label
            className="level-select"
            title={`${LEVEL_NAMES[state.level]}: ${LEVEL_SUMMARY[state.level]}${state.levelCap ? `. Your organisation allows up to ${LEVEL_NAMES[state.levelCap]}.` : ""}`}
          >
            {Icon.level()}
            <select value={state.level} aria-label="Guidance level" onChange={(e) => post({ type: "setLevel", level: e.target.value as Level })}>
              {LEVELS.map((l) => {
                const over = state.levelCap !== null && LEVELS.indexOf(l) > LEVELS.indexOf(state.levelCap);
                return (
                  <option key={l} value={l} disabled={over}>
                    {LEVEL_NAMES[l]}
                    {over ? " (not allowed)" : ""}
                  </option>
                );
              })}
            </select>
          </label>
          <span className="grow" />
          {running ? (
            <button type="button" className="btn stop" onClick={() => post({ type: "cancel" })} title="Stop the agent">
              {Icon.stop()} <span className="stop-label">Stop</span>
            </button>
          ) : null}
          {!busy && (
            <button type="button" className="btn primary send" disabled={!text.trim() || blocked} onClick={submit} title="Send (Enter)" aria-label="Send">
              {Icon.send()}
            </button>
          )}
        </div>
      </div>
      {current && (current.tool_calling === false || current.agent_check?.ok === false) && (
        <div className="muted small warn-text">
          {Icon.warn()} <code>{current.alias}</code> didn't pass Posterra's agent check, so it may not use tools reliably.
        </div>
      )}
    </div>
  );
}

function when(at: number): string {
  const d = Date.now() - at;
  if (d < 60_000) return "just now";
  if (d < 3_600_000) return `${Math.floor(d / 60_000)} min ago`;
  if (d < 86_400_000) return `${Math.floor(d / 3_600_000)} h ago`;
  return new Date(at).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function HistoryView({ state }: { state: PanelState }) {
  const [q, setQ] = useState("");
  const list = state.history.filter((h) => h.title.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="history">
      <div className="history-head">
        <button type="button" className="icon-btn" aria-label="Back to the chat" title="Back" onClick={() => post({ type: "showView", view: "chat" })}>
          {Icon.back()}
        </button>
        <h2>Task history</h2>
      </div>
      <input className="filter" placeholder="Filter tasks" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Filter tasks" />
      {list.length === 0 ? (
        <p className="muted">{state.history.length ? "No tasks match." : "Tasks you run are kept here."}</p>
      ) : (
        <ul className="history-list">
          {list.map((h) => (
            <li key={h.id}>
              <button type="button" className="history-item" onClick={() => post({ type: "openTask", id: h.id })}>
                <span className="history-title">{h.title}</span>
                <span className="muted small">
                  {when(h.at)} · {money(h.cost)} · {h.mode === "plan" ? "Plan" : "Act"}
                </span>
              </button>
              <button type="button" className="icon-btn" aria-label={`Delete ${h.title}`} title="Delete" onClick={() => post({ type: "deleteTask", id: h.id })}>
                {Icon.trash()}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Conversation({ state }: { state: PanelState }) {
  const t = state.task!;
  const end = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const items: Item[] = t.items;
  const visible = useMemo(() => items.filter((i) => !(i.kind === "assistant" && !i.text.trim() && !i.reasoning.trim() && !i.streaming)), [items]);
  useLayoutEffect(() => {
    if (stick.current) end.current?.scrollIntoView({ block: "end" });
  });
  const lastId = visible[visible.length - 1]?.id;
  const waitingId = [...visible].reverse().find((i) => (i.kind === "tool" && i.status === "approval") || (i.kind === "question" && i.answer === undefined))?.id;
  return (
    <div
      className="conversation"
      ref={list}
      onScroll={(e) => {
        const el = e.currentTarget;
        stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
      }}
      aria-live="polite"
    >
      {visible.map((item) => (
        <ItemView key={item.id} item={item} latest={item.id === lastId || item.id === waitingId} mode={state.mode} running={t.running} />
      ))}
      {!t.running && state.mode === "plan" && visible[visible.length - 1]?.kind === "assistant" && !t.skill?.readOnly && (
        <div className="plan-next">
          <span className="muted small">Ready for changes?</span>
          <button type="button" className="btn small-btn" onClick={() => post({ type: "switchToAct" })}>
            Switch to Act and go ahead
          </button>
        </div>
      )}
      {t.running && !waitingId && visible[visible.length - 1]?.kind !== "assistant" && (
        <div className="working">
          <span className="spinner" aria-hidden="true" /> Working…
        </div>
      )}
      <div ref={end} />
    </div>
  );
}

interface PickedDraft {
  picked: Picked | null;
}

/** The agent panel. */
export function App({ state }: { state: PanelState | null }) {
  const [picked, setPickedState] = useState<Picked | null>(() => saved<PickedDraft>().picked ?? null);
  const setPicked = (p: Picked | null) => {
    setPickedState(p);
    save<PickedDraft>({ picked: p });
  };
  const hasTask = Boolean(state?.task);
  useEffect(() => {
    // A task started (from the form or the chat box): the form is done.
    if (hasTask && picked) setPicked(null);
  }, [hasTask]);
  if (!state) return <div className="loading">Loading…</div>;
  const c = state.connection;
  const signedIn = c.state === "ready" || c.state === "offline" || c.state === "switched-off";
  return (
    <div className="app">
      <Header state={state} />
      {signedIn && <Banner state={state} />}
      {!signedIn ? (
        <Welcome state={state} />
      ) : state.view === "history" ? (
        <HistoryView state={state} />
      ) : (
        <>
          {state.task ? (
            <>
              <TaskBar state={state} />
              <Conversation state={state} />
            </>
          ) : (
            <Empty state={state} picked={picked} onPick={setPicked} />
          )}
          <Composer state={state} picked={picked} onPick={setPicked} />
        </>
      )}
    </div>
  );
}
