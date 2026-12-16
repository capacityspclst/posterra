// AI ledger: every AI cost for a month (gateway, local GPUs, use outside
// Posterra, seat subscriptions, AI paid on cards and expense reports) charged to cost centres, with exports for finance.
import { useState } from "react";
import { api, type Ledger as LedgerData, type LedgerMatch, type SeatPlan } from "../api";
import { Alert, Badge, Button, Card, Empty, Field, Modal, PageHeader, tokens, useLoad, usd } from "../ui";
import { BarChart, Donut, SERIES, money } from "../charts";

const CATEGORY_SERIES = [
  { key: "gateway", label: "Gateway", color: SERIES[0] },
  { key: "gpu", label: "Local GPU", color: SERIES[2] },
  { key: "outside", label: "Outside Posterra", color: SERIES[1] },
  { key: "seats", label: "Seats", color: SERIES[3] },
  { key: "expenses", label: "Cards and expenses", color: SERIES[4] },
];

const CATEGORY_LABEL = {
  gateway: "Gateway",
  gpu: "Local GPU",
  outside: "Outside Posterra",
  seats: "Seats",
  expenses: "Cards and expenses",
} as const;

function months(): string[] {
  const out: string[] = [];
  const d = new Date();
  for (let i = 0; i < 12; i++) {
    const m = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() - i, 1));
    out.push(m.toISOString().slice(0, 7));
  }
  return out;
}

function monthName(key: string) {
  const [y, m] = key.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(undefined, {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

function perM(n: number | null) {
  return n == null ? "Unavailable" : `${usd(n)} / 1M tokens`;
}

function needsInvoiceReview({ difference_pct, difference_usd }: LedgerData["reconciliation"][number]) {
  return difference_pct == null ? difference_usd !== 0 : Math.abs(difference_pct) > 0.05;
}

/** The AI ledger page. */
export default function Ledger() {
  const [month, setMonth] = useState(months()[0]);
  return (
    <div className="stack ledger-page">
      <PageHeader
        title="AI ledger"
        lead="Review monthly AI costs, assign them to teams and export them for finance."
        actions={
          <>
            <select value={month} onChange={(e) => setMonth(e.target.value)} style={{ width: "auto" }} aria-label="Month">
              {months().map((m) => (
                <option key={m} value={m}>
                  {monthName(m)}
                </option>
              ))}
            </select>
            <a className="btn btn-secondary" style={{ textDecoration: "none" }} href={`/api/ledger/export?month=${month}&format=chargeback`}>
              Export chargeback CSV
            </a>
            <a className="btn btn-primary" style={{ textDecoration: "none" }} href={`/api/ledger/export?month=${month}&format=focus`}>
              Export FOCUS CSV
            </a>
          </>
        }
      />
      <LedgerMonth key={month} month={month} />
    </div>
  );
}

function LedgerMonth({ month }: { month: string }) {
  const data = useLoad(() => api.get<LedgerData>(`/api/ledger?month=${month}`), [month]);
  const [message, setMessage] = useState<{
    tone: "ok" | "bad";
    text: string;
  } | null>(null);
  const [dialog, setDialog] = useState<
    | { kind: "centre" }
    | { kind: "rule"; match?: LedgerMatch; pattern?: string }
    | { kind: "plan"; plan?: SeatPlan }
    | { kind: "invoice" }
    | { kind: "gpu"; server: LedgerData["servers"][number] }
    | null
  >(null);
  const [removing, setRemoving] = useState("");
  const d = data.data;
  const centreName = (id: string) => d?.cost_centres.find((c) => c.id === id)?.name ?? "Unallocated";

  const act = async (fn: () => Promise<unknown>, text: string) => {
    try {
      await fn();
      setMessage({ tone: "ok", text });
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    }
    data.reload();
  };
  const done = (text: string) => {
    setDialog(null);
    setMessage({ tone: "ok", text });
    data.reload();
  };

  const [category, setCategory] = useState("");
  const [allocation, setAllocation] = useState("");
  const matchingLines = d?.lines.filter((line) =>
    (!category || line.category === category) &&
    (!allocation || (allocation === "assigned" ? Boolean(line.cost_centre) : !line.cost_centre)),
  ) ?? [];
  const shownLines = matchingLines.slice(0, 25);
  const invoiceDifferences = d?.reconciliation.filter(needsInvoiceReview).length ?? 0;

  return (
    <>
      <Alert>{data.error}</Alert>
      {data.loading && <p className="muted" role="status">Loading ledger for {monthName(month)}…</p>}
      {message && <Alert tone={message.tone}>{message.text}</Alert>}

      {d && (
        <div className="grid grid-4">
          <Card className="kpi">
            <div className="kpi-label">Recorded AI cost</div>
            <div className="kpi-value num">{usd(d.totals.total_usd)}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Charged to a cost centre</div>
            <div className="kpi-value num">{d.totals.allocated_share == null ? "Unavailable" : `${Math.round(d.totals.allocated_share * 100)}%`}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Known unused capacity</div>
            <div className="kpi-value num">{usd(d.totals.idle_seats_usd + d.totals.idle_gpu_usd)}</div>
            <div className="muted small">Unused seats and idle GPUs</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Local model cost</div>
            <div className="kpi-value num" style={{ fontSize: "1.25rem" }}>
              {perM(d.unit_costs.local_per_million_tokens)}
            </div>
          </Card>
        </div>
      )}

      {d && (
        <Card title="Monthly review">
          <div className="grid ledger-review-grid">
            <div className="ledger-review-item">
              <strong className="num">{usd(d.totals.unallocated_usd)}</strong>
              <span>Unallocated spend</span>
              <a href={d.unallocated_top.length && d.cost_centres.length ? "#ledger-unallocated" : "#ledger-centres"}>
                {d.cost_centres.length ? "Review allocation" : "Set up cost centres"}
              </a>
            </div>
            <div className="ledger-review-item">
              <strong>{d.reconciliation.length ? invoiceDifferences : "No invoices"}</strong>
              <span>{d.reconciliation.length ? "Vendors with an invoice difference to review" : "Compare vendor bills with recorded costs"}</span>
              <a href="#ledger-invoices">{d.reconciliation.length ? "Review invoices" : "Add an invoice"}</a>
            </div>
            <div className="ledger-review-item">
              <strong className="num">{d.line_count.toLocaleString()}</strong>
              <span>Cost lines in this month’s export</span>
              <a href="#ledger-costs">Explore cost lines</a>
            </div>
          </div>
        </Card>
      )}

      {d && d.totals.total_usd > 0 && (
        <div className="dash dash-2-1">
          <Card title="Cost by cost centre" actions={<span className="muted small">{monthName(d.month)}</span>}>
            <BarChart
              label="AI cost by cost centre and kind"
              data={d.by_cost_centre.map((c) => ({ name: c.name, gateway: c.gateway, gpu: c.gpu, outside: c.outside, seats: c.seats, expenses: c.expenses }))}
              x="name"
              series={CATEGORY_SERIES}
              format={money}
              height={220}
            />
          </Card>
          <Card title="Where the money goes">
            <Donut
              label="AI cost by kind"
              format={money}
              centerLabel="this month"
              items={[
                { label: "Gateway", value: d.totals.gateway_usd, color: SERIES[0] },
                { label: "Local GPU", value: d.totals.gpu_usd, color: SERIES[2] },
                { label: "Outside Posterra", value: d.totals.outside_usd, color: SERIES[1] },
                { label: "Seats", value: d.totals.seats_usd, color: SERIES[3] },
                { label: "Cards and expenses", value: d.totals.expenses_usd, color: SERIES[4] },
              ]}
            />
          </Card>
        </div>
      )}

      {d && (
        <Card id="ledger-centres"
          className="flush ledger-section"
          title="Cost centres"
          actions={
            <Button variant="primary" onClick={() => setDialog({ kind: "centre" })}>
              Add cost centre
            </Button>
          }
        >
          {d.by_cost_centre.length === 0 ? (
            <Empty>No AI cost this month yet. Add cost centres and rules to charge use to them.</Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Cost centre</th>
                    <th className="num">Gateway</th>
                    <th className="num">Local GPU</th>
                    <th className="num">Outside Posterra</th>
                    <th className="num">Seats</th>
                    <th className="num">Cards and expenses</th>
                    <th className="num">Total</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {d.by_cost_centre.map((c) => (
                    <tr key={c.id || "unallocated"}>
                      <td>
                        {c.id ? <strong>{c.name}</strong> : <Badge tone="warn">Unallocated</Badge>}
                        <div className="muted small">{[c.code, c.owner].filter(Boolean).join(" · ")}</div>
                      </td>
                      <td className="num">{usd(c.gateway)}</td>
                      <td className="num">{usd(c.gpu)}</td>
                      <td className="num">{usd(c.outside)}</td>
                      <td className="num">{usd(c.seats)}</td>
                      <td className="num">{usd(c.expenses)}</td>
                      <td className="num">
                        <strong>{usd(c.total_usd)}</strong>
                      </td>
                      <td className="actions-cell">
                        {c.id &&
                          (removing === c.id ? (
                            <Button
                              variant="danger"
                              onClick={() => {
                                setRemoving("");
                                act(() => api.del(`/api/ledger/cost-centres/${c.id}`), `${c.name} removed, with its rules.`);
                              }}
                            >
                              Remove it and its rules
                            </Button>
                          ) : (
                            <Button variant="ghost" onClick={() => setRemoving(c.id)}>
                              Remove…
                            </Button>
                          ))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {d && d.unallocated_top.length > 0 && (
        <Card id="ledger-unallocated" className="flush ledger-section" title="Largest unallocated costs">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{"Who or what"}</th>
                  <th>Kind</th>
                  <th className="num">Cost</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {d.unallocated_top.map((s) => (
                  <tr key={`${s.match}/${s.value}`}>
                    <td className="mono">{s.value}</td>
                    <td className="small">{d.matches[s.match]}</td>
                    <td className="num">{usd(s.cost_usd)}</td>
                    <td className="actions-cell">
                      <Button
                        variant="ghost"
                        disabled={d.cost_centres.length === 0}
                        onClick={() =>
                          setDialog({
                            kind: "rule",
                            match: s.match,
                            pattern: s.value,
                          })
                        }
                      >
                        Charge to…
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {d && (
        <Card
          className="flush"
          title="Allocation rules"
          actions={
            <Button disabled={d.cost_centres.length === 0} onClick={() => setDialog({ kind: "rule" })}>
              Add rule
            </Button>
          }
        >
          {d.rules.length === 0 ? (
            <Empty>
              Rules charge use to cost centres by workspace, person, key, agent, outside key or app, usage source or seat plan. The first rule that matches
              wins.
            </Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>#</th>
                    <th>When</th>
                    <th>Matches</th>
                    <th>Charge to</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {d.rules.map((r, i) => (
                    <tr key={r.id}>
                      <td className="num">{i + 1}</td>
                      <td className="small">{d.matches[r.match]}</td>
                      <td className="mono">{r.pattern}</td>
                      <td>{centreName(r.cost_centre_id)}</td>
                      <td className="actions-cell">
                        {i > 0 && (
                          <Button
                            variant="ghost"
                            onClick={() =>
                              act(
                                () =>
                                  api.post(`/api/ledger/rules/${r.id}/move`, {
                                    position: i - 1,
                                  }),
                                "Rule moved up.",
                              )
                            }
                          >
                            Move up
                          </Button>
                        )}
                        <Button variant="ghost" onClick={() => act(() => api.del(`/api/ledger/rules/${r.id}`), "Rule removed.")}>
                          Remove
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {d && (
        <div className="stack">
          <Card className="flush" title="Seat subscriptions" actions={<Button onClick={() => setDialog({ kind: "plan" })}>Add subscription</Button>}>
            {d.seat_plans.length === 0 ? (
              <Empty>Add per-seat AI subscriptions such as ChatGPT Enterprise or Microsoft 365 Copilot.</Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Plan</th>
                      <th className="num">Seats</th>
                      <th className="num">Unused</th>
                      <th className="num">This month</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {d.seat_plans.map((p) => {
                      const s = d.seats.find((x) => x.id === p.id);
                      return (
                        <tr key={p.id}>
                          <td>
                            <strong>{p.name}</strong>
                            <div className="muted small">
                              {[p.vendor, `${usd(p.price_per_seat_usd)} a seat`, s ? centreName(s.cost_centre) : "not running this month"]
                                .filter(Boolean)
                                .join(" · ")}
                            </div>
                          </td>
                          <td className="num">{p.seats}</td>
                          <td className="num">
                            {s?.idle_seats == null ? <span className="muted">?</span> : s.idle_seats}
                            {s?.idle_cost_usd ? <div className="muted small">{usd(s.idle_cost_usd)}</div> : null}
                          </td>
                          <td className="num">{usd(s?.cost_usd ?? 0)}</td>
                          <td className="actions-cell">
                            <Button variant="ghost" onClick={() => setDialog({ kind: "plan", plan: p })}>
                              Edit
                            </Button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          <Card className="flush" title="Local GPU cost">
            {d.servers.length === 0 ? (
              <Empty>No model servers yet. Add one on the Models page.</Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Model server</th>
                      <th className="num">A month</th>
                      <th className="num">Tokens</th>
                      <th className="num">Per 1M tokens</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {d.servers.map((s) => {
                      const g = d.gpu.find((x) => x.server_id === s.id);
                      return (
                        <tr key={s.id}>
                          <td>
                            <strong>{s.name}</strong>
                            {s.notes && <div className="muted small">{s.notes}</div>}
                          </td>
                          <td className="num">{s.monthly_usd ? usd(s.monthly_usd) : <span className="muted">not set</span>}</td>
                          <td className="num">{g ? tokens(g.tokens) : "–"}</td>
                          <td className="num">
                            {g ? g.usd_per_million_tokens == null ? <Badge tone="warn">idle</Badge> : usd(g.usd_per_million_tokens) : "–"}
                          </td>
                          <td className="actions-cell">
                            <Button variant="ghost" onClick={() => setDialog({ kind: "gpu", server: s })}>
                              Set cost
                            </Button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </div>
      )}

      {d && (
        <Card id="ledger-invoices" className="flush ledger-section" title="Invoice reconciliation" actions={<Button onClick={() => setDialog({ kind: "invoice" })}>Add invoice</Button>}>
          {d.reconciliation.length === 0 ? (
            <Empty>Add what each vendor billed for {monthName(d.month)} to check it against what Posterra measured.</Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Vendor</th>
                    <th className="num">Invoiced</th>
                    <th className="num">Measured</th>
                    <th className="num">Difference</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {d.reconciliation.map((r) => (
                    <tr key={r.vendor}>
                      <td>
                        {r.vendor}
                        <div className="muted small">{r.invoices.map((i) => i.reference || usd(i.amount_usd)).join(", ")}</div>
                      </td>
                      <td className="num">{usd(r.invoiced_usd)}</td>
                      <td className="num">{usd(r.measured_usd)}</td>
                      <td className="num">
                        <Badge tone={needsInvoiceReview(r) ? "warn" : "ok"}>
                          {r.difference_usd >= 0 ? "+" : "−"}
                          {usd(Math.abs(r.difference_usd))}
                          {r.difference_pct != null && ` (${Math.round(r.difference_pct * 100)}%)`}
                        </Badge>
                      </td>
                      <td className="actions-cell">
                        {r.invoices.map((i) => (
                          <Button key={i.id} variant="ghost" onClick={() => act(() => api.del(`/api/ledger/invoices/${i.id}`), "Invoice removed.")}>
                            Remove {r.invoices.length > 1 ? i.reference || usd(i.amount_usd) : ""}
                          </Button>
                        ))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {d && (
        <Card id="ledger-costs" className="flush ledger-section" title="Cost line preview">
          {d.lines.length === 0 ? (
            <Empty>No cost lines were recorded for this month.</Empty>
          ) : (
            <>
              <div className="ledger-filters">
                <Field label="Cost category">
                  <select value={category} onChange={(e) => setCategory(e.target.value)}>
                    <option value="">All categories</option>
                    {CATEGORY_SERIES.map(({ key, label }) => <option key={key} value={key}>{label}</option>)}
                  </select>
                </Field>
                <Field label="Allocation status">
                  <select value={allocation} onChange={(e) => setAllocation(e.target.value)}>
                    <option value="">All lines</option>
                    <option value="assigned">Charged to a cost centre</option>
                    <option value="unassigned">Unallocated</option>
                  </select>
                </Field>
                <p role="status" className="muted small">
                  Showing {shownLines.length} of {matchingLines.length} matching preview lines.
                  {d.lines.length < d.line_count && ` Filters cover the ${d.lines.length.toLocaleString()} largest lines. Exports include all ${d.line_count.toLocaleString()} lines.`}
                </p>
              </div>
              {shownLines.length === 0 ? <Empty>No preview lines match these filters.</Empty> : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>What</th>
                        <th>Who</th>
                        <th className="num">Usage</th>
                        <th className="num">Cost</th>
                        <th>Charged to</th>
                      </tr>
                    </thead>
                    <tbody>
                      {shownLines.map((l, i) => (
                        <tr key={i}>
                          <td>
                            <Badge tone="info">{CATEGORY_LABEL[l.category]}</Badge> {l.description || l.service}
                            <div className="muted small">{[l.provider, l.model].filter(Boolean).join(" · ")}</div>
                          </td>
                          <td className="mono small">{[l.workspace, l.who].filter(Boolean).join(" / ")}</td>
                          <td className="num">
                            {l.unit === "seats"
                              ? `${l.quantity} seats`
                              : l.unit === "charges"
                                ? `${l.quantity} charge${l.quantity === 1 ? "" : "s"}`
                                : tokens(l.quantity)}
                          </td>
                          <td className="num">{usd(l.cost_usd)}</td>
                          <td>{centreName(l.cost_centre)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </Card>
      )}

      {d && dialog?.kind === "centre" && <CentreDialog onClose={() => setDialog(null)} onDone={done} />}
      {d && dialog?.kind === "rule" && <RuleDialog data={d} match={dialog.match} pattern={dialog.pattern} onClose={() => setDialog(null)} onDone={done} />}
      {d && dialog?.kind === "plan" && <PlanDialog data={d} plan={dialog.plan} onClose={() => setDialog(null)} onDone={done} />}
      {d && dialog?.kind === "invoice" && <InvoiceDialog month={d.month} onClose={() => setDialog(null)} onDone={done} />}
      {d && dialog?.kind === "gpu" && <GpuDialog server={dialog.server} onClose={() => setDialog(null)} onDone={done} />}
    </>
  );
}

function useSubmit(onDone: (text: string) => void) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (fn: () => Promise<string>) => {
    setBusy(true);
    setError("");
    try {
      onDone(await fn());
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return { error, busy, submit };
}

type DialogProps = { onClose: () => void; onDone: (text: string) => void };

function Footer({ onClose, busy, onSave, label = "Save" }: { onClose: () => void; busy: boolean; onSave: () => void; label?: string }) {
  return (
    <>
      <Button onClick={onClose}>Cancel</Button>
      <Button variant="primary" disabled={busy} onClick={onSave}>
        {busy ? "Saving…" : label}
      </Button>
    </>
  );
}

function CentreDialog({ onClose, onDone }: DialogProps) {
  const [f, setF] = useState({ name: "", code: "", owner: "" });
  const { error, busy, submit } = useSubmit(onDone);
  const save = () => submit(async () => (await api.post("/api/ledger/cost-centres", f), `${f.name} added.`));
  return (
    <Modal title="Add a cost centre" onClose={onClose} footer={<Footer onClose={onClose} busy={busy} onSave={save} label="Add" />}>
      <Alert>{error}</Alert>
      <Field label="Name">
        <input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Sales" />
      </Field>
      <Field label="Code" hint="The code finance uses in the ERP. It's in the exports.">
        <input value={f.code} onChange={(e) => setF({ ...f, code: e.target.value })} placeholder="CC-100" />
      </Field>
      <Field label="Owner">
        <input value={f.owner} onChange={(e) => setF({ ...f, owner: e.target.value })} />
      </Field>
    </Modal>
  );
}

function RuleDialog({ data, match, pattern, onClose, onDone }: DialogProps & { data: LedgerData; match?: LedgerMatch; pattern?: string }) {
  const [f, setF] = useState({
    match: match ?? ("workspace" as LedgerMatch),
    pattern: pattern ?? "",
    cost_centre_id: data.cost_centres[0]?.id ?? "",
  });
  const { error, busy, submit } = useSubmit(onDone);
  const save = () => submit(async () => (await api.post("/api/ledger/rules", f), "Rule added."));
  return (
    <Modal title="Charge use to a cost centre" onClose={onClose} footer={<Footer onClose={onClose} busy={busy} onSave={save} label="Add rule" />}>
      <Alert>{error}</Alert>
      <Field label="When">
        <select value={f.match} onChange={(e) => setF({ ...f, match: e.target.value as LedgerMatch })}>
          {(Object.keys(data.matches) as LedgerMatch[]).map((m) => (
            <option key={m} value={m}>
              {data.matches[m]}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Matches" hint="An exact value, or a pattern such as sales-* . Not case-sensitive.">
        <input value={f.pattern} onChange={(e) => setF({ ...f, pattern: e.target.value })} />
      </Field>
      <Field label="Charge to">
        <select value={f.cost_centre_id} onChange={(e) => setF({ ...f, cost_centre_id: e.target.value })}>
          {data.cost_centres.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </Field>
      <p className="muted small">New rules go last. The first rule that matches wins.</p>
    </Modal>
  );
}

function PlanDialog({ data, plan, onClose, onDone }: DialogProps & { data: LedgerData; plan?: SeatPlan }) {
  const [f, setF] = useState({
    name: plan?.name ?? "",
    vendor: plan?.vendor ?? "",
    estate_app_id: plan?.estate_app_id ?? "",
    seats: String(plan?.seats ?? ""),
    active_seats: plan?.active_seats == null ? "" : String(plan.active_seats),
    price_per_seat_usd: String(plan?.price_per_seat_usd ?? ""),
    cost_centre_id: plan?.cost_centre_id ?? "",
    starts_on: plan?.starts_on ?? "",
    ends_on: plan?.ends_on ?? "",
    notes: plan?.notes ?? "",
  });
  const { error, busy, submit } = useSubmit(onDone);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const body = () => ({
    ...f,
    seats: Number(f.seats || 0),
    active_seats: f.active_seats === "" ? null : Number(f.active_seats),
    price_per_seat_usd: Number(f.price_per_seat_usd || 0),
  });
  const save = () =>
    submit(async () => {
      if (plan) await api.put(`/api/ledger/seat-plans/${plan.id}`, body());
      else await api.post("/api/ledger/seat-plans", body());
      return `${f.name} saved.`;
    });
  return (
    <Modal
      title={plan ? plan.name : "Add a seat subscription"}
      onClose={onClose}
      footer={
        <>
          {plan && (
            <Button variant="ghost" onClick={() => submit(async () => (await api.del(`/api/ledger/seat-plans/${plan.id}`), `${plan.name} removed.`))}>
              Remove
            </Button>
          )}
          <span style={{ flex: 1 }} />
          <Footer onClose={onClose} busy={busy} onSave={save} />
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="form-grid">
        <Field label="Name">
          <input value={f.name} onChange={set("name")} placeholder="ChatGPT Enterprise" />
        </Field>
        <Field label="Vendor">
          <input value={f.vendor} onChange={set("vendor")} placeholder="OpenAI" />
        </Field>
        <Field label="Seats">
          <input type="number" min={0} value={f.seats} onChange={set("seats")} />
        </Field>
        <Field label="Price a seat, a month (USD)">
          <input type="number" min={0} step="0.01" value={f.price_per_seat_usd} onChange={set("price_per_seat_usd")} />
        </Field>
        <Field label="People using it" hint="Active in the last 30 days, from the vendor's admin console. Leave empty if unknown.">
          <input type="number" min={0} value={f.active_seats} onChange={set("active_seats")} />
        </Field>
        <Field label="Charge to" hint="Or leave it to a seat plan rule.">
          <select value={f.cost_centre_id} onChange={set("cost_centre_id")}>
            <option value="">By rules</option>
            {data.cost_centres.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Starts">
          <input type="date" value={f.starts_on} onChange={set("starts_on")} />
        </Field>
        <Field label="Ends">
          <input type="date" value={f.ends_on} onChange={set("ends_on")} />
        </Field>
        {data.estate_apps.length > 0 && (
          <Field label="AI estate app">
            <select value={f.estate_app_id} onChange={set("estate_app_id")}>
              <option value="">None</option>
              {data.estate_apps.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </Field>
        )}
        <Field label="Notes">
          <input value={f.notes} onChange={set("notes")} />
        </Field>
      </div>
    </Modal>
  );
}

function InvoiceDialog({ month, onClose, onDone }: DialogProps & { month: string }) {
  const [f, setF] = useState({
    vendor: "",
    month,
    amount_usd: "",
    reference: "",
  });
  const { error, busy, submit } = useSubmit(onDone);
  const save = () =>
    submit(
      async () => (
        await api.post("/api/ledger/invoices", {
          ...f,
          amount_usd: Number(f.amount_usd || 0),
        }),
        "Invoice added."
      ),
    );
  return (
    <Modal title="Add an invoice" onClose={onClose} footer={<Footer onClose={onClose} busy={busy} onSave={save} label="Add" />}>
      <Alert>{error}</Alert>
      <Field label="Vendor" hint="OpenAI, Anthropic, Azure, ... Posterra compares it with what it measured for that vendor.">
        <input value={f.vendor} onChange={(e) => setF({ ...f, vendor: e.target.value })} />
      </Field>
      <Field label="Month">
        <input type="month" value={f.month} onChange={(e) => setF({ ...f, month: e.target.value })} />
      </Field>
      <Field label="Amount (USD)">
        <input type="number" min={0} step="0.01" value={f.amount_usd} onChange={(e) => setF({ ...f, amount_usd: e.target.value })} />
      </Field>
      <Field label="Invoice number">
        <input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} />
      </Field>
    </Modal>
  );
}

function GpuDialog({ server, onClose, onDone }: DialogProps & { server: LedgerData["servers"][number] }) {
  const [cost, setCost] = useState(server.monthly_usd ? String(server.monthly_usd) : "");
  const [notes, setNotes] = useState(server.notes);
  const { error, busy, submit } = useSubmit(onDone);
  const save = () =>
    submit(
      async () => (
        await api.put(`/api/ledger/gpu-costs/${server.id}`, {
          monthly_usd: Number(cost || 0),
          notes,
        }),
        `${server.name}'s cost saved.`
      ),
    );
  return (
    <Modal title={`What ${server.name} costs`} onClose={onClose} footer={<Footer onClose={onClose} busy={busy} onSave={save} />}>
      <Alert>{error}</Alert>
      <Field
        label="A month (USD)"
        hint="Hardware spread over its life, plus power, hosting and support. For example a $60,000 server over 36 months is about $1,670."
      >
        <input type="number" min={0} step="1" value={cost} onChange={(e) => setCost(e.target.value)} />
      </Field>
      <Field label="How it's worked out">
        <input value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="$60k over 36 months + $150 power" />
      </Field>
      <p className="muted small">Posterra divides this by the tokens the server answered each month, so every local call has a cost.</p>
    </Modal>
  );
}
