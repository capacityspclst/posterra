// Executive report: one printable page for leaders who never open the console.
// What AI cost this month and where it went, how safe it is, and what needs a
// decision. "Print or save as PDF" uses the browser's own print, with a print
// stylesheet that leaves out the console around it.
import { useMemo, useState } from "react";
import {
  api,
  type ComplianceOverview,
  type EstateOverview,
  type FinOpsOverview,
  type InventoryOverview,
  type Ledger,
  type PoliciesOverview,
  type ReviewQueue,
  type SavingSuggestions,
  type SavingsOverview,
  type UsageOverview,
  type ValueOverview,
} from "../api";
import type { PageId } from "../App";
import { BarChart, BarList, Donut, SERIES, STATUS, OTHER, compact, money, pct } from "../charts";
import { Alert, Button, Empty, useLoad, usd } from "../ui";
import { pluralOf, roiText } from "./Value";

function monthsBack(n: number, from = new Date()): string[] {
  return Array.from({ length: n }, (_, i) => {
    const d = new Date(Date.UTC(from.getUTCFullYear(), from.getUTCMonth() - i, 1));
    return d.toISOString().slice(0, 7);
  });
}
const monthName = (m: string, short = false) =>
  new Date(`${m}-15T12:00:00Z`).toLocaleDateString(undefined, short ? { month: "short" } : { month: "long", year: "numeric" });

/** The monthly report, ready to print or save as PDF. */
export default function Report({ go }: { go: (id: PageId) => void }) {
  const choices = monthsBack(12);
  // The last full month by default: that is what a monthly report covers.
  const [month, setMonth] = useState(choices[1]);
  const trendMonths = useMemo(() => monthsBack(6, new Date(`${month}-15T12:00:00Z`)).reverse(), [month]);

  const ledgers = useLoad(() => Promise.all(trendMonths.map((m) => api.get<Ledger>(`/api/ledger?month=${m}`))), [month]);
  const usage = useLoad(() => api.get<UsageOverview>("/api/usage?days=30"));
  const inv = useLoad(() => api.get<InventoryOverview>("/api/inventory"));
  const pol = useLoad(() => api.get<PoliciesOverview>("/api/policies"));
  const comp = useLoad(() => api.get<ComplianceOverview>("/api/compliance?days=90"));
  const sav = useLoad(() => api.get<SavingsOverview>("/api/savings"));
  const ways = useLoad(() => api.get<SavingSuggestions>("/api/finops/suggestions"));
  const est = useLoad(() => api.get<EstateOverview>("/api/estate"));
  const fin = useLoad(() => api.get<FinOpsOverview>("/api/finops"));
  const val = useLoad(() => api.get<ValueOverview>(`/api/value?month=${month}`), [month]);
  const reviews = useLoad(() => api.get<ReviewQueue>("/api/agents/reviews"));

  const ledgerMonths = ledgers.data?.at(-1)?.month === month ? ledgers.data : [];
  const cur = ledgerMonths.at(-1);
  const prev = ledgerMonths.at(-2);
  const value = val.data?.month === month ? val.data : null;
  const sources = [ledgers, usage, inv, pol, comp, sav, ways, est, fin, val, reviews];
  const loading = sources.some((source) => source.loading);
  const sourceErrors = [
    ["AI ledger", ledgers.error], ["AI usage", usage.error], ["Agents", inv.error],
    ["Policies", pol.error], ["Compliance", comp.error], ["Shadow tests", sav.error],
    ["Savings suggestions", ways.error], ["AI estate", est.error], ["Budgets", fin.error],
    ["Value", val.error], ["Approvals", reviews.error],
  ].filter(([, error]) => error).map(([name]) => name);
  const change = cur && prev && prev.totals.total_usd > 0 ? (cur.totals.total_usd - prev.totals.total_usd) / prev.totals.total_usd : null;
  const share = usage.data?.totals.share_through_posterra.by_cost ?? usage.data?.totals.share_through_posterra.by_tokens ?? null;

  const inMonth = (iso: string) => iso.slice(0, 7) === month;
  const decisions = (pol.data?.decisions ?? []).filter((d) => d.mode === "enforce" && inMonth(d.at));
  const blocked = decisions.filter((d) => d.action === "deny").length;
  const redacted = decisions.filter((d) => d.action === "redact").length;

  const agents = (inv.data?.agents ?? []).filter((a) => a.state !== "retired");
  const risk = { high: 0, medium: 0, low: 0 };
  for (const a of agents) risk[a.risk_level] += 1;
  const attention = agents.filter((a) => a.risk_level === "high" || a.owner_status === "left" || a.owner_status === "not_found" || a.attestation_overdue);

  const fws = comp.data?.frameworks ?? [];
  const coverage = (f: ComplianceOverview["frameworks"][number]) => {
    const s = f.summary;
    const all = (s.met ?? 0) + (s.attested ?? 0) + (s.partial ?? 0) + (s.gap ?? 0) + (s.manual ?? 0);
    return all ? ((s.met ?? 0) + (s.attested ?? 0)) / all : 0;
  };
  const gaps = fws.reduce((a, f) => a + (f.summary.gap ?? 0), 0);

  const switchable = (sav.data?.tests ?? []).filter((t) => t.results?.recommendation === "switch" && !t.applied_at);
  const undecided = est.data?.summary.undecided_high_risk ?? 0;

  const decide: { text: string; page: PageId }[] = [];
  if (switchable.length)
    decide.push({
      text: `Switch ${switchable.length} workload${switchable.length === 1 ? "" : "s"} to a cheaper model that passed its quality test, saving about ${money(switchable.reduce((a, t) => a + (t.results?.projected_monthly_saving ?? 0), 0))} a month.`,
      page: "savings",
    });
  const otherWays = (ways.data?.suggestions ?? []).filter((x) => x.kind !== "switch_model" && (x.monthly_saving_usd ?? 0) > 0);
  if (otherWays.length)
    decide.push({
      text: `Save about ${money(otherWays.reduce((a, x) => a + (x.monthly_saving_usd ?? 0), 0))} a month in ${otherWays.length} more way${otherWays.length === 1 ? "" : "s"}: ${otherWays
        .slice(0, 3)
        .map((x) => `${x.title.charAt(0).toLowerCase()}${x.title.slice(1)} (${money(x.monthly_saving_usd ?? 0)})`)
        .join(", ")}${otherWays.length > 3 ? ", and more" : ""}.`,
      page: "savings",
    });
  if (undecided) decide.push({ text: `Decide on ${undecided} high-risk AI app${undecided === 1 ? "" : "s"} people use that nobody has approved or blocked.`, page: "estate" });
  const waiting = reviews.data?.pending.length ?? 0;
  if (waiting) decide.push({ text: `Review ${waiting} new agent${waiting === 1 ? "" : "s"} waiting for approval before ${waiting === 1 ? "it goes" : "they go"} live.`, page: "approvals" });
  if (attention.length)
    decide.push({ text: `${attention.length} agent${attention.length === 1 ? " needs" : "s need"} an owner, a review or a risk decision.`, page: "inventory" });
  if (gaps) decide.push({ text: `Close ${gaps} compliance gap${gaps === 1 ? "" : "s"} across ${fws.length} frameworks.`, page: "compliance" });
  const selfPaid = (usage.data?.expenses?.by_person ?? []).filter((p) => p.employee && !p.uses_posterra);
  if (selfPaid.length)
    decide.push({
      text: `Move ${selfPaid.length} ${selfPaid.length === 1 ? "person who pays" : "people who pay"} for AI on cards or expenses (${money(selfPaid.reduce((a, p) => a + p.cost_usd, 0))} in 30 days) onto Posterra.`,
      page: "usage",
    });
  const atRisk = (fin.data?.budgets ?? []).filter((b) => b.status === "over" || b.status === "will_exceed");
  if (atRisk.length)
    decide.push({
      text: `${atRisk.length} AI budget${atRisk.length === 1 ? " is" : "s are"} over or on course to run over this month: ${atRisk
        .map((b) => `${b.name} (${money(b.forecast_usd)} forecast against ${money(b.monthly_usd)})`)
        .join(", ")}.`,
      page: "finops",
    });
  const losing = (value?.use_cases ?? []).filter((c) => c.roi != null && c.roi < 0);
  if (losing.length)
    decide.push({ text: `${losing.map((c) => c.name).join(", ")} cost${losing.length === 1 ? "s" : ""} more than ${losing.length === 1 ? "it returns" : "they return"}: fix or stop.`, page: "value" });
  const unmeasured = (value?.use_cases ?? []).filter((c) => c.cost_usd > 0 && !c.outcomes && c.measure === "manual");
  if (unmeasured.length)
    decide.push({
      text: `Start counting outcomes for ${unmeasured.length} use case${unmeasured.length === 1 ? "" : "s"} (${money(unmeasured.reduce((x, c) => x + c.cost_usd, 0))} of spend with no measured return).`,
      page: "value",
    });
  if (cur && cur.totals.unallocated_usd > 0)
    decide.push({ text: `${money(cur.totals.unallocated_usd)} of spend isn't charged to any cost centre yet.`, page: "ledger" });

  const trend = ledgerMonths.map((l) => ({
    month: l.month,
    gateway: l.totals.gateway_usd,
    gpu: l.totals.gpu_usd,
    outside: l.totals.outside_usd,
    seats: l.totals.seats_usd,
    expenses: l.totals.expenses_usd ?? 0,
  }));

  return (
    <div className="report stack" style={{ gap: 20 }}>
      <header className="page-header report-head">
        <div>
          <div className="report-kicker">Executive report</div>
          <h1>AI across the organisation · {monthName(month)}</h1>
          <p className="lead">What AI cost and where it went, how safely it is used, and the decisions that are waiting.</p>
        </div>
        <div className="actions no-print">
          <select value={month} onChange={(e) => setMonth(e.target.value)} disabled={ledgers.loading || val.loading} aria-label="Month" style={{ width: "auto" }}>
            {choices.map((m) => (
              <option key={m} value={m}>
                {monthName(m)}
              </option>
            ))}
          </select>
          <Button variant="primary" onClick={() => window.print()} disabled={loading}>
            Print or save as PDF
          </Button>
        </div>
      </header>

      {loading && <p role="status" className="muted no-print">Loading report data…</p>}
      {sourceErrors.length > 0 && <Alert>Some report data is unavailable ({sourceErrors.join(", ")}).</Alert>}
      <section className="report-kpis">
        <div className="report-kpi">
          <div className="report-kpi-label">Total AI cost</div>
          <div className="report-kpi-value">{cur ? money(cur.totals.total_usd) : "–"}</div>
          <div className="muted small">
            {change == null ? "Monthly comparison unavailable" : `${change >= 0 ? "Up" : "Down"} ${pct(Math.abs(change))} on ${prev ? monthName(prev.month, true) : "last month"}`}
          </div>
        </div>
        <div className="report-kpi">
          <div className="report-kpi-label">Governed by Posterra</div>
          <div className="report-kpi-value">{share == null ? "–" : pct(share)}</div>
          <div className="muted small">of AI spend goes through Posterra's controls</div>
        </div>
        <div className="report-kpi">
          <div className="report-kpi-label">Enforced policy decisions</div>
          <div className="report-kpi-value">{pol.data ? compact(blocked + redacted) : "–"}</div>
          <div className="muted small">
            {compact(blocked)} blocked, {compact(redacted)} redacted
          </div>
        </div>
        <div className="report-kpi">
          <div className="report-kpi-label">Savings found</div>
          <div className="report-kpi-value">{ways.data ? money(ways.data.totals.monthly_saving_usd) : "–"}</div>
          <div className="muted small">a month, from cheaper models, idle seats and GPUs, and spend paid twice</div>
        </div>
      </section>

      {/* Decisions first: they are what the report is for, and on paper they stay on page one. */}
      <section className="card report-section">
        <h2>Decisions waiting</h2>
        {decide.length ? (
          <ol className="report-decisions">
            {decide.map((d) => (
              <li key={d.text}>
                <span>{d.text}</span>
                <button className="link-btn no-print" onClick={() => go(d.page)}>
                  Open
                </button>
              </li>
            ))}
          </ol>
        ) : (
          <p className="muted">Nothing is waiting for a decision this month.</p>
        )}
      </section>

      <div className="report-grid">
        <section className="card report-section">
          <h2>Cost over six months</h2>
          {trend.some((t) => t.gateway + t.gpu + t.outside + t.seats + t.expenses > 0) ? (
            <BarChart
              label="AI cost by month and category"
              data={trend}
              x="month"
              xLabel={(m) => monthName(m, true)}
              format={money}
              height={220}
              series={[
                { key: "gateway", label: "Through Posterra" },
                { key: "gpu", label: "Own GPUs" },
                { key: "outside", label: "Outside Posterra" },
                { key: "seats", label: "Seats and licences" },
                { key: "expenses", label: "Cards and expenses" },
              ]}
            />
          ) : (
            <Empty>{ledgers.loading ? "Loading…" : ledgers.error ? "Cost trend unavailable." : "No costs recorded yet."}</Empty>
          )}
        </section>
        <section className="card report-section">
          <h2>Where the money went</h2>
          {cur && cur.by_cost_centre.length ? (
            <BarList
              label="Cost by cost centre"
              format={money}
              items={[...cur.by_cost_centre]
                .sort((a, b) => b.total_usd - a.total_usd)
                .slice(0, 6)
                .map((c, i) => ({ label: c.name, value: c.total_usd, color: c.id === "" || /unallocated/i.test(c.name) ? OTHER : SERIES[i % SERIES.length] }))}
            />
          ) : (
            <Empty>No cost centres yet.</Empty>
          )}
        </section>
      </div>

      <section className="card report-section">
        <h2>What AI bought</h2>
        {val.data && val.data.use_cases.length ? (
          <>
            <p className="muted small" style={{ marginTop: 0 }}>
              {money(val.data.totals.value_usd)} of value and {compact(val.data.totals.hours_saved)} hours of work saved
              {val.data.totals.roi != null ? `, a ${roiText(val.data.totals.roi)} return on the ${money(val.data.totals.measured_cost_usd)} spent on measured use cases` : ""}.{" "}
              {val.data.totals.assigned_share != null && val.data.totals.assigned_share < 0.95
                ? `${pct(1 - val.data.totals.assigned_share)} of spend isn't tied to a use case yet.`
                : ""}
            </p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Use case</th>
                    <th className="num">AI cost</th>
                    <th className="num">Outcomes</th>
                    <th className="num">Cost each</th>
                    <th className="num">Value</th>
                    <th className="num">Return</th>
                  </tr>
                </thead>
                <tbody>
                  {[...val.data.use_cases]
                    .sort((a, b) => b.value_usd - a.value_usd)
                    .map((c) => (
                      <tr key={c.id}>
                        <td>
                          <strong>{c.name}</strong>
                          <div className="muted small">{c.owner}</div>
                        </td>
                        <td className="num">{money(c.cost_usd)}</td>
                        <td className="num">
                          {compact(c.outcomes)} <span className="muted small">{pluralOf(c.outcome_name, c.outcomes)}</span>
                        </td>
                        <td className="num">{c.cost_per_outcome_usd == null ? "–" : usd(c.cost_per_outcome_usd)}</td>
                        <td className="num">{money(c.value_usd)}</td>
                        <td className="num">{c.roi == null ? "Not measured" : roiText(c.roi)}</td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <Empty>{val.loading ? "Loading…" : "No use cases yet. Add them on the Value page to show what AI bought."}</Empty>
        )}
      </section>

      <div className="report-grid">
        <section className="card report-section">
          <h2>Agents and their risk</h2>
          {agents.length ? (
            <div className="report-risk">
              <Donut
                label="Agents by risk"
                size={130}
                center={String(agents.length)}
                centerLabel="agents"
                items={[
                  { label: "High risk", value: risk.high, color: STATUS.bad },
                  { label: "Medium", value: risk.medium, color: STATUS.warn },
                  { label: "Low", value: risk.low, color: STATUS.ok },
                ]}
              />
              {attention.length > 0 && (
                <div className="stack" style={{ gap: 6 }}>
                  <div className="muted small">Needing attention</div>
                  {attention.slice(0, 4).map((a) => (
                    <div key={a.id} className="small">
                      <strong>{a.name}</strong>{" "}
                      <span className="muted">
                        {a.owner_status === "left" ? "owner has left" : a.owner_status === "not_found" ? "no owner found" : a.attestation_overdue ? "review overdue" : "high risk"}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <Empty>No agents yet.</Empty>
          )}
        </section>
        <section className="card report-section">
          <h2>Compliance coverage</h2>
          {fws.length ? (
            <BarList
              label="Controls met per framework"
              format={pct}
              max={1}
              items={fws.map((f) => ({ label: f.short || f.name, value: coverage(f), color: STATUS.ok }))}
            />
          ) : (
            <Empty>No frameworks rated yet.</Empty>
          )}
        </section>
      </div>

      <footer className="muted small report-foot">
        Prepared by Posterra on {new Date().toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" })}. Costs come from the AI ledger for{" "}
        {monthName(month)}; usage share, savings, agents and compliance are as of today.
      </footer>
    </div>
  );
}
