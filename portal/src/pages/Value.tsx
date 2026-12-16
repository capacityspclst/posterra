// Value: what AI bought. Use cases group the AI ledger's cost by business
// purpose; outcomes (tickets resolved, documents drafted) turn that cost into
// cost per outcome, hours saved, value and return on investment.
import { useState } from "react";
import { api, type LedgerMatch, type UseCase, type UseCaseMeasure, type UseCaseOutcomeRow, type ValueOverview } from "../api";
import { Alert, Badge, Button, Card, Empty, Field, Modal, PageHeader, useLoad, usd } from "../ui";
import { BarList, OTHER, SERIES, STATUS, compact, money } from "../charts";

function months(): string[] {
  const out: string[] = [];
  const d = new Date();
  for (let i = 0; i < 12; i++) out.push(new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() - i, 1)).toISOString().slice(0, 7));
  return out;
}

function monthName(key: string) {
  const [y, m] = key.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(undefined, { month: "long", year: "numeric", timeZone: "UTC" });
}

/** Return on investment as a multiple, like 3.2×. */
export function roiText(r: number | null | undefined) {
  if (r == null) return "–";
  return `${r >= 0 ? "" : "−"}${Math.abs(r) >= 10 ? Math.round(Math.abs(r)) : Math.abs(r).toFixed(1)}×`;
}

/** A plural of a word for a use case's outcome, in simple English rules. */
export function pluralOf(word: string, n = 2) {
  if (n === 1 || !word) return word;
  if (/[^aeiou]y$/.test(word)) return word.slice(0, -1) + "ies";
  if (/(s|x|z|ch|sh)$/.test(word)) return word + "es";
  return word + "s";
}

function plural(n: number, word: string) {
  return `${compact(n)} ${pluralOf(word, n)}`;
}

/** The Value page. */
export default function Value() {
  const [month, setMonth] = useState(months()[0]);
  const data = useLoad(() => api.get<ValueOverview>(`/api/value?month=${month}`), [month]);
  const [dialog, setDialog] = useState<{ kind: "case"; c?: UseCase; rule?: { match: LedgerMatch; pattern: string } } | { kind: "outcomes"; c: UseCase } | null>(
    null,
  );
  const d = data.data?.month === month ? data.data : null;
  const [moveError, setMoveError] = useState("");
  const [moving, setMoving] = useState(false);
  const moveUseCase = async (id: string) => {
    setMoveError("");
    setMoving(true);
    try {
      await api.post(`/api/value/use-cases/${id}/move`);
      await data.reload();
    } catch (error) {
      setMoveError((error as Error).message);
    } finally {
      setMoving(false);
    }
  };
  const done = () => {
    setDialog(null);
    data.reload();
  };

  return (
    <div className="stack">
      <PageHeader
        title="Value"
        lead="Track AI spending and outcomes by use case to see cost per outcome, time saved and return."
        actions={
          <>
            <select
              value={month}
              onChange={(e) => { setMoveError(""); setMonth(e.target.value); }}
              disabled={data.loading || moving}
              style={{ width: "auto" }}
              aria-label="Month"
            >
              {months().map((m) => (
                <option key={m} value={m}>
                  {monthName(m)}
                </option>
              ))}
            </select>
            <Button variant="primary" onClick={() => setDialog({ kind: "case" })} disabled={!d}>
              Add use case
            </Button>
          </>
        }
      />
      <Alert>{data.error}</Alert>
      {data.loading && !d && <p role="status" className="muted">Loading value for {monthName(month)}…</p>}

      {d && (
        <div className="grid grid-4">
          <Card className="kpi">
            <div className="kpi-label">Value delivered, {monthName(d.month)}</div>
            <div className="kpi-value num">{usd(d.totals.value_usd)}</div>
            <div className="muted small">{compact(d.totals.hours_saved)} hours of work saved</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Return on AI spend</div>
            <div className="kpi-value num">{roiText(d.totals.roi)}</div>
            <div className="muted small">
              {d.totals.measured_cost_usd > 0 ? `on ${usd(d.totals.measured_cost_usd)} of spend with outcomes` : "Record outcomes to see it"}
            </div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Spend on a use case</div>
            <div className="kpi-value num">{d.totals.assigned_share == null ? "–" : `${Math.round(d.totals.assigned_share * 100)}%`}</div>
            <div className="muted small">
              {usd(d.totals.assigned_usd)} of {usd(d.totals.ai_cost_usd)}
            </div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Unassigned AI spend</div>
            <div className="kpi-value num">{usd(d.totals.unassigned_usd)}</div>
            <div className="muted small">Spend outside tracked use cases</div>
          </Card>
        </div>
      )}

      {d && d.use_cases.length > 0 && (
        <div className="dash dash-1-1">
          <Card title="Value and cost by use case">
            <BarList
              label="Value delivered by each use case this month"
              format={money}
              items={d.use_cases
                .filter((c) => c.value_usd > 0 || c.cost_usd > 0)
                .sort((a, b) => b.value_usd - a.value_usd)
                .map((c, i) => ({
                  key: c.id,
                  label: c.name,
                  value: c.value_usd,
                  color: c.roi != null && c.roi < 0 ? STATUS.bad : SERIES[i % SERIES.length],
                  sub: `costs ${usd(c.cost_usd)} · ${c.roi == null ? "no return measured yet" : `${roiText(c.roi)} return`}`,
                }))}
            />
          </Card>
          <Card title="Cost per outcome">
            <BarList
              label="What one outcome costs in AI for each use case"
              format={(n) => usd(n)}
              items={d.use_cases
                .filter((c) => c.cost_per_outcome_usd != null)
                .map((c) => ({ key: c.id, label: c.name, value: c.cost_per_outcome_usd ?? 0, color: OTHER, sub: `per ${c.outcome_name}` }))}
            />
          </Card>
        </div>
      )}

      {d && (
        <Card className="flush" title="Use cases">
          <Alert>{moveError}</Alert>
          {d.use_cases.length === 0 ? (
            <Empty>
              Add a use case to track what AI costs and delivers for a specific task, such as resolving support tickets.
            </Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Use case</th>
                    <th className="num">AI cost</th>
                    <th className="num">Outcomes</th>
                    <th className="num">Cost per outcome</th>
                    <th className="num">Hours saved</th>
                    <th className="num">Value</th>
                    <th className="num">Return</th>
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {d.use_cases.map((c, i) => (
                    <tr key={c.id}>
                      <td>
                        <strong>{c.name}</strong>
                        <div className="muted small">
                          {[c.owner, c.rules.map((r) => `${d.matches[r.match] ?? r.match}: ${r.pattern}`).join(", ") || "No rules yet"]
                            .filter(Boolean)
                            .join(" · ")}
                        </div>
                      </td>
                      <td className="num">{usd(c.cost_usd)}</td>
                      <td className="num">
                        {plural(c.outcomes, c.outcome_name)}
                        <div className="muted small">{c.measure === "requests" ? "counted from model calls" : "recorded"}</div>
                      </td>
                      <td className="num">{c.cost_per_outcome_usd == null ? "–" : usd(c.cost_per_outcome_usd)}</td>
                      <td className="num">{compact(c.hours_saved)}</td>
                      <td className="num">{c.has_value ? usd(c.value_usd) : <span className="muted small">No value set</span>}</td>
                      <td className="num">{c.roi == null ? "–" : <Badge tone={c.roi >= 1 ? "ok" : c.roi >= 0 ? "warn" : "bad"}>{roiText(c.roi)}</Badge>}</td>
                      <td className="actions-cell">
                        {c.measure === "manual" && (
                          <button className="link-btn" onClick={() => setDialog({ kind: "outcomes", c })}>
                            Record outcomes
                          </button>
                        )}{" "}
                        <button className="link-btn" onClick={() => setDialog({ kind: "case", c })}>
                          Edit
                        </button>
                        {i > 0 && (
                          <>
                            {" "}
                            <button className="link-btn" disabled={moving} onClick={() => moveUseCase(c.id)}>
                              Move up
                            </button>
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {d && d.unassigned_top.length > 0 && (
        <Card title="Spend with no use case yet">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>What</th>
                  <th className="num">Cost</th>
                  <th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {d.unassigned_top.map((u) => (
                  <tr key={`${u.match}:${u.value}`}>
                    <td>
                      <span className="muted small">{d.matches[u.match] ?? u.match}</span> <strong>{u.value}</strong>
                    </td>
                    <td className="num">{usd(u.cost_usd)}</td>
                    <td className="actions-cell">
                      <button className="link-btn" onClick={() => setDialog({ kind: "case", rule: { match: u.match, pattern: u.value } })}>
                        Create use case
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {d && (
        <Card title="Recording outcomes from another system">
          <p className="muted small" style={{ margin: 0 }}>
            A ServiceNow flow, CRM report or scheduled job can post each day's count, for example the tickets an agent resolved:{" "}
            <code>{`POST /api/value/outcomes {"use_case_id": "support-deflection", "day": "2026-12-01", "count": 42}`}</code>. Use a platform admin's token.
            Posting <code>{`{"outcomes": [...]}`}</code> records many at once.
          </p>
        </Card>
      )}

      {dialog?.kind === "case" && d && <UseCaseDialog data={d} c={dialog.c} rule={dialog.rule} onClose={() => setDialog(null)} onDone={done} />}
      {dialog?.kind === "outcomes" && <OutcomesDialog c={dialog.c} month={month} onClose={() => setDialog(null)} onDone={done} />}
    </div>
  );
}

function UseCaseDialog({
  data,
  c,
  rule,
  onClose,
  onDone,
}: {
  data: ValueOverview;
  c?: UseCase;
  rule?: { match: LedgerMatch; pattern: string };
  onClose: () => void;
  onDone: () => void;
}) {
  const [f, setF] = useState({
    name: c?.name ?? (rule ? rule.pattern : ""),
    description: c?.description ?? "",
    owner: c?.owner ?? "",
    outcome_name: c?.outcome_name ?? "",
    measure: (c?.measure ?? "manual") as UseCaseMeasure,
    value_per_outcome_usd: String(c?.value_per_outcome_usd ?? ""),
    minutes_saved_per_outcome: String(c?.minutes_saved_per_outcome ?? ""),
    hourly_cost_usd: String(c?.hourly_cost_usd ?? 60),
  });
  const [rules, setRules] = useState<{ match: LedgerMatch; pattern: string }[]>(c?.rules ?? (rule ? [rule] : [{ match: "agent", pattern: "" }]));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const save = async () => {
    setBusy(true);
    setError("");
    const body = {
      ...f,
      outcome_name: f.outcome_name.trim() || "outcome",
      value_per_outcome_usd: Number(f.value_per_outcome_usd || 0),
      minutes_saved_per_outcome: Number(f.minutes_saved_per_outcome || 0),
      hourly_cost_usd: Number(f.hourly_cost_usd || 0),
      rules: rules.filter((r) => r.pattern.trim()),
    };
    try {
      if (c) await api.put(`/api/value/use-cases/${c.id}`, body);
      else await api.post("/api/value/use-cases", body);
      onDone();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  const per = Number(f.value_per_outcome_usd || 0) + (Number(f.minutes_saved_per_outcome || 0) / 60) * Number(f.hourly_cost_usd || 0);
  return (
    <Modal
      title={c ? `Edit ${c.name}` : "Add a use case"}
      onClose={onClose}
      footer={
        <>
          {c &&
            (removing ? (
              <Button variant="danger" onClick={() => api.del(`/api/value/use-cases/${c.id}`).then(onDone)}>
                Remove it and its outcomes
              </Button>
            ) : (
              <Button onClick={() => setRemoving(true)}>Remove…</Button>
            ))}
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy || !f.name.trim()} onClick={save}>
            {busy ? "Saving…" : "Save"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <Field label="Name" hint="The business purpose, like Support deflection or Contract review.">
        <input value={f.name} onChange={set("name")} />
      </Field>
      <Field label="Owner" hint="Who answers for its value.">
        <input value={f.owner} onChange={set("owner")} />
      </Field>
      <Field
        label="What it covers"
        hint="AI cost that matches any of these is on this use case. Wildcards work (sales-*). The first use case that matches a cost gets it."
      >
        <div className="stack" style={{ gap: 8 }}>
          {rules.map((r, i) => (
            <div key={i} style={{ display: "flex", gap: 8 }}>
              <select
                value={r.match}
                onChange={(e) => setRules(rules.map((x, j) => (j === i ? { ...x, match: e.target.value as LedgerMatch } : x)))}
                style={{ width: "auto" }}
                aria-label="Match on"
              >
                {(Object.keys(data.matches) as LedgerMatch[]).map((m) => (
                  <option key={m} value={m}>
                    {data.matches[m]}
                  </option>
                ))}
              </select>
              <input
                value={r.pattern}
                aria-label="Pattern"
                onChange={(e) => setRules(rules.map((x, j) => (j === i ? { ...x, pattern: e.target.value } : x)))}
              />
              <Button onClick={() => setRules(rules.filter((_, j) => j !== i))} title="Remove this rule">
                ×
              </Button>
            </div>
          ))}
          <div>
            <button className="link-btn" onClick={() => setRules([...rules, { match: "workspace", pattern: "" }])}>
              Add another
            </button>
          </div>
        </div>
      </Field>
      <Field label="One outcome is a…" hint="Singular, like resolved ticket, drafted contract or qualified lead.">
        <input value={f.outcome_name} onChange={set("outcome_name")} placeholder="resolved ticket" />
      </Field>
      <Field label="Count outcomes from">
        <select value={f.measure} onChange={set("measure")}>
          <option value="manual">Counts recorded here or posted by another system</option>
          <option value="requests">Its model calls (one call is one outcome)</option>
        </select>
      </Field>
      <div className="grid grid-3">
        <Field label="Value of one, $" hint="Revenue or cost avoided, if any.">
          <input type="number" min={0} value={f.value_per_outcome_usd} onChange={set("value_per_outcome_usd")} />
        </Field>
        <Field label="Minutes saved each">
          <input type="number" min={0} value={f.minutes_saved_per_outcome} onChange={set("minutes_saved_per_outcome")} />
        </Field>
        <Field label="Cost of an hour, $" hint="Loaded cost of the people whose time it saves.">
          <input type="number" min={0} value={f.hourly_cost_usd} onChange={set("hourly_cost_usd")} />
        </Field>
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        Each {f.outcome_name.trim() || "outcome"} is worth {usd(per)}.
      </p>
    </Modal>
  );
}

function OutcomesDialog({ c, month, onClose, onDone }: { c: UseCase; month: string; onClose: () => void; onDone: () => void }) {
  const today = new Date().toISOString().slice(0, 10);
  const [day, setDay] = useState(today.startsWith(month) ? today : `${month}-01`);
  const [count, setCount] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const rows = useLoad(() => api.get<{ outcomes: UseCaseOutcomeRow[] }>(`/api/value/outcomes?use_case_id=${c.id}&month=${month}`), [c.id, month]);
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await api.post("/api/value/outcomes", { use_case_id: c.id, day, count: Number(count), note });
      onDone();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Modal
      title={`Outcomes: ${c.name}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Close</Button>
          <Button variant="primary" disabled={busy || !count || Number(count) < 0} onClick={save}>
            {busy ? "Recording…" : "Record"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="grid grid-2">
        <Field label="Day">
          <input type="date" value={day} onChange={(e) => setDay(e.target.value)} />
        </Field>
        <Field label={`How many (${c.outcome_name})`}>
          <input type="number" min={0} value={count} onChange={(e) => setCount(e.target.value)} />
        </Field>
      </div>
      <Field label="Note" hint="Optional, like where the number comes from.">
        <input value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>
      <h3 className="small" style={{ margin: "8px 0 4px" }}>
        Recorded in {monthName(month)}
      </h3>
      {(rows.data?.outcomes ?? []).length === 0 ? (
        <Empty>None yet.</Empty>
      ) : (
        <table>
          <tbody>
            {rows.data!.outcomes.map((o) => (
              <tr key={o.id}>
                <td>{o.day}</td>
                <td className="num">{compact(o.count)}</td>
                <td className="muted small">{[o.note, o.created_by].filter(Boolean).join(" · ")}</td>
                <td className="actions-cell">
                  <button className="link-btn" onClick={() => api.del(`/api/value/outcomes/${o.id}`).then(rows.reload)}>
                    Remove
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Modal>
  );
}
