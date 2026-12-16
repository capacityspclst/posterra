// AIOps copilot: ask Posterra about its own operation in plain language. A chat
// model on Posterra's gateway answers with read-only tools over Posterra's records,
// shows the evidence it used, and can propose a ServiceNow incident that an
// admin reviews and opens with the trace ids attached.
import { useEffect, useRef, useState } from "react";
import { api, type CopilotAnswer, type CopilotIncident, type CopilotOverview } from "../api";
import { Alert, Button, Card, Field, PageHeader, useLoad } from "../ui";

type Turn = { role: "user"; content: string } | { role: "assistant"; content: string; reply: CopilotAnswer };

const TOOL_LABEL: Record<string, string> = {
  spend_by_day: "Spend by day",
  explain_spend_change: "Spend change",
  top_spenders: "Top spenders",
  failures: "Failures",
  recent_alerts: "Alerts",
  recent_changes: "Admin changes",
  policy_activity: "Policy activity",
  agent_risks: "Agent risks",
  budgets: "Budgets",
  propose_incident: "Incident draft",
};

/** The Ask Posterra page: the operations copilot. */
export default function Copilot() {
  const data = useLoad(() => api.get<CopilotOverview>("/api/copilot"), []);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [alias, setAlias] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const d = data.data;

  useEffect(() => {
    if (d && !alias) setAlias(d.settings.alias);
  }, [d, alias]);
  useEffect(() => {
    end.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [turns, busy]);

  const ask = async (q: string) => {
    const text = q.trim();
    if (!text || busy || !d) return;
    const history = turns.map((t) => ({ role: t.role, content: t.content }));
    setTurns((ts) => [...ts, { role: "user", content: text }]);
    setQuestion("");
    setBusy(true);
    setError("");
    try {
      const reply = await api.post<CopilotAnswer>("/api/copilot/ask", { question: text, history, alias });
      setTurns((ts) => [...ts, { role: "assistant", content: reply.answer, reply }]);
    } catch (e) {
      setError((e as Error).message);
      setTurns((ts) => ts.slice(0, -1));
      setQuestion(text);
    } finally {
      setBusy(false);
    }
  };

  const saveAlias = async (value: string) => {
    setError("");
    try {
      await api.put("/api/copilot/settings", { alias: value, connection_id: d?.settings.connection_id ?? "" });
      setAlias(value);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="stack">
      <PageHeader
        title="Ask Posterra"
        lead="Ask about spend, failures, alerts, policies, agents and changes. Posterra's copilot answers from Posterra's own records, never from prompt text, and shows what it looked at. It can draft a ServiceNow incident for you to review and open."
        actions={
          d && (
            <label className="row small">
              Model
              <select value={alias} onChange={(e) => saveAlias(e.target.value)} style={{ width: "auto" }}>
                {d.aliases.map((a) => (
                  <option key={a} value={a}>
                    {a}
                  </option>
                ))}
              </select>
            </label>
          )
        }
      />
      <Alert>{data.error}</Alert>
      <Card className="copilot">
        {turns.length === 0 && d && (
          <div className="stack" style={{ gap: 8 }}>
            <p className="muted small">Try one of these:</p>
            <div className="row">
              {d.suggestions.map((s) => (
                <button key={s} className="suggestion" onClick={() => ask(s)} disabled={busy}>
                  {s}
                </button>
              ))}
            </div>
          </div>
        )}
        <div className="copilot-log">
          {turns.map((t, i) =>
            t.role === "user" ? (
              <div key={i} className="bubble bubble-user">
                {t.content}
              </div>
            ) : (
              <Answer key={i} reply={t.reply} overview={d} />
            ),
          )}
          {busy && <div className="bubble muted">Looking at Posterra's records…</div>}
          <div ref={end} />
        </div>
        <Alert>{error}</Alert>
        <form
          className="copilot-input"
          onSubmit={(e) => {
            e.preventDefault();
            ask(question);
          }}
        >
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Why did spend spike on Tuesday?"
            aria-label="Question"
            maxLength={2000}
            disabled={busy || !d}
          />
          <Button variant="primary" type="submit" disabled={busy || !d || !question.trim()}>
            Ask
          </Button>
        </form>
        <p className="muted small" style={{ margin: 0 }}>
          The copilot sends usage figures, names and admin changes to the model you pick. Pick a local alias to keep them on site.
        </p>
      </Card>
    </div>
  );
}

function Answer({ reply, overview }: { reply: CopilotAnswer; overview: CopilotOverview | null }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="bubble bubble-answer">
      <div style={{ whiteSpace: "pre-wrap" }}>{reply.answer || "(No answer.)"}</div>
      {reply.steps.length > 0 && (
        <div className="small" style={{ marginTop: 8 }}>
          <button className="linkish" onClick={() => setOpen(!open)} aria-expanded={open}>
            {open ? "Hide" : "Show"} what I looked at ({reply.steps.length})
          </button>
          {open && (
            <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
              {reply.steps.map((s, i) => (
                <li key={i}>
                  <strong>{TOOL_LABEL[s.tool] ?? s.tool}</strong>
                  {Object.keys(s.args).length > 0 && <span className="muted mono"> {JSON.stringify(s.args)}</span>}: {s.summary}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {reply.incident && <IncidentDraft draft={reply.incident} traceId={reply.trace_id} overview={overview} />}
    </div>
  );
}

function IncidentDraft({ draft, traceId, overview }: { draft: CopilotIncident; traceId: string; overview: CopilotOverview | null }) {
  const conns = overview?.servicenow ?? [];
  const [form, setForm] = useState(draft);
  const [conn, setConn] = useState(overview?.settings.connection_id || conns.find((c) => c.ready)?.id || "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<{ number: string; link: string } | null>(null);
  const traces = Array.from(new Set([traceId, ...(draft.description.match(/\b[0-9a-f]{32}\b/g) ?? [])].filter(Boolean)));

  const open = async () => {
    setBusy(true);
    setError("");
    try {
      setDone(await api.post<{ number: string; link: string }>("/api/copilot/incident", { connection_id: conn, ...form, trace_ids: traces }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (done)
    return (
      <Alert tone="ok">
        Opened {done.number}.{" "}
        {done.link && (
          <a href={done.link} target="_blank" rel="noreferrer">
            Open in ServiceNow
          </a>
        )}
      </Alert>
    );
  return (
    <div className="incident-draft">
      <strong>Draft incident</strong>
      <Alert>{error}</Alert>
      {conns.length === 0 ? (
        <p className="muted small">Add a ServiceNow connection with "Open an incident" approved and writes allowed to open this from here.</p>
      ) : (
        <div className="form-grid">
          <Field label="Short description">
            <input value={form.short_description} maxLength={160} onChange={(e) => setForm({ ...form, short_description: e.target.value })} />
          </Field>
          <Field label="Urgency">
            <select value={form.urgency} onChange={(e) => setForm({ ...form, urgency: e.target.value as CopilotIncident["urgency"] })}>
              <option value="1">1 (high)</option>
              <option value="2">2 (medium)</option>
              <option value="3">3 (low)</option>
            </select>
          </Field>
          <div className="full">
            <Field label="Description" hint={traces.length ? `Trace ids attached: ${traces.map((t) => t.slice(0, 12) + "…").join(", ")}` : undefined}>
              <textarea rows={5} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            </Field>
          </div>
          <Field label="ServiceNow connection">
            <select value={conn} onChange={(e) => setConn(e.target.value)}>
              {conns.map((c) => (
                <option key={c.id} value={c.id} disabled={!c.ready}>
                  {c.name}
                  {c.ready ? "" : " (needs Open an incident and writes)"}
                </option>
              ))}
            </select>
          </Field>
          <div className="row" style={{ alignItems: "flex-end" }}>
            <Button variant="primary" onClick={open} disabled={busy || !conn || !form.short_description.trim()}>
              {busy ? "Opening…" : "Open incident"}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
