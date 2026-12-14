// Home: one screen that answers "are we safe, what does AI cost, is it running?"
// Every panel loads on its own, so one slow or failing area never blanks the page.
import { useMemo, useState } from "react";
import {
  api,
  emptyUsageDay,
  type ComplianceOverview,
  type EstateOverview,
  type HealthData,
  type InventoryOverview,
  type Ledger,
  type Me,
  type PoliciesOverview,
  type ReviewQueue,
  type SavingsOverview,
  type UsageOverview,
} from "../api";
import type { PageId } from "../App";
import { SetupChecklist } from "./Setup";
import { periodLabel, usePeriod } from "../period";
import { ICONS } from "../App";
import { AreaChart, BarList, Donut, SegmentBar, OTHER, SERIES, STATUS, Stat, compact, fillDays, money, pct, perDay } from "../charts";
import { Badge, Button, Card, Empty, useLoad } from "../ui";

function greeting(name: string) {
  const h = new Date().getHours();
  const part = h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  return name ? `${part}, ${name}` : part;
}

// Share of change between the last 7 days and the 7 before them.
function weekChange(values: number[]): number | null {
  if (values.length < 14) return null;
  const last = values.slice(-7).reduce((a, b) => a + b, 0);
  const prev = values.slice(-14, -7).reduce((a, b) => a + b, 0);
  return prev > 0 ? (last - prev) / prev : null;
}

const month = () => new Date().toISOString().slice(0, 7);

export default function Home({ me, go, accessRequests, skillRequests }: {
  me: Me | null;
  go: (id: PageId, hash?: string) => void;
  accessRequests: number;
  skillRequests: number;
}) {
  const [period, setPeriod] = usePeriod();
  const [spendScope, setSpendScope] = useState("all");
  const reviews = useLoad(() => api.get<ReviewQueue>("/api/agents/reviews"), [], 60000);
  const days = Math.min(period, 90);
  const usage = useLoad(() => api.get<UsageOverview>(`/api/usage?days=${days}`), [days], 120000);
  const inv = useLoad(() => api.get<InventoryOverview>("/api/inventory"), [], 120000);
  const pol = useLoad(() => api.get<PoliciesOverview>("/api/policies"), [], 120000);
  const comp = useLoad(() => api.get<ComplianceOverview>(`/api/compliance?days=${period}`), [period]);
  const health = useLoad(() => api.get<HealthData>("/api/health"), [], 30000);
  const ledger = useLoad(() => api.get<Ledger>(`/api/ledger?month=${month()}`));
  const savings = useLoad(() => api.get<SavingsOverview>("/api/savings"));
  const estate = useLoad(() => api.get<EstateOverview>("/api/estate"));

  const u = usage.data;
  const daily = useMemo(() => {
    if (!u) return [];
    const cards = new Map((u.expenses?.by_day ?? []).map((d) => [d.day, d.cost_usd]));
    return fillDays(u.daily, u.period.days, emptyUsageDay).map((d) => ({ ...d, expenses_usd: cards.get(d.day) ?? 0 }));
  }, [u]);
  const spendSeries = useMemo(() => daily.map((d) => d.loom_cost_usd + d.outside_cost_usd + d.expenses_usd), [daily]);
  const tokenSeries = useMemo(() => daily.map((d) => d.loom_tokens), [daily]);
  const spendChange = weekChange(spendSeries);
  const tokenChange = weekChange(tokenSeries);
  const cardSpend = u?.totals.expenses?.cost_usd ?? 0;
  const spend30 = u ? u.totals.loom.cost_usd + u.totals.outside.cost_usd + cardSpend : null;
  const share = u?.totals.share_through_loom.by_cost ?? u?.totals.share_through_loom.by_tokens ?? null;

  const decisions = pol.data?.decisions ?? [];
  const blocksByDay = useMemo(() => perDay(decisions, (d) => d.at, 14).map((d) => d.value), [decisions]);
  const policyActions7 = (pol.data?.policies ?? []).reduce((a, p) => a + Object.values(p.last_7_days ?? {}).reduce((x, y) => x + y, 0), 0);

  const services = health.data?.services ?? [];
  const healthy = services.filter((s) => s.status === "healthy").length;
  const unhealthy = services.filter((s) => s.status === "down" || s.status === "degraded" || s.status === "restarting");

  const agents = inv.data?.agents ?? [];
  const attention = agents
    .filter(
      (a) =>
        a.state !== "retired" && (a.risk_level === "high" || a.owner_status === "left" || a.owner_status === "not_found" || !a.owner || a.attestation_overdue || a.killed),
    )
    .sort((a, b) => b.risk_score - a.risk_score);

  const fws = comp.data?.frameworks ?? [];
  const compTotals = fws.reduce(
    (acc, f) => {
      acc.met += (f.summary.met ?? 0) + (f.summary.attested ?? 0);
      acc.partial += f.summary.partial ?? 0;
      acc.gap += f.summary.gap ?? 0;
      acc.manual += f.summary.manual ?? 0;
      return acc;
    },
    { met: 0, partial: 0, gap: 0, manual: 0 },
  );
  const compAll = compTotals.met + compTotals.partial + compTotals.gap + compTotals.manual;

  const status = (() => {
    const bits: string[] = [];
    if (health.data) bits.push(unhealthy.length ? `${unhealthy.length} of ${services.length} services need a look` : services.length ? "All checked services operational" : "No services reported");
    const ch = spendChange;
    if (ch != null && Math.abs(ch) >= 0.05) bits.push(`AI spend is ${ch > 0 ? "up" : "down"} ${pct(Math.abs(ch))} on last week`);
    if (attention.length) bits.push(`${attention.length} agent${attention.length === 1 ? "" : "s"} need${attention.length === 1 ? "s" : ""} attention`);
    return bits.length ? `${bits.join(". ")}.` : "Here's how AI is being used across the company.";
  })();

  const sources = u?.sources.filter((source) => source.enabled) ?? [];
  const synced = sources.filter((source) => source.last_sync_at && source.last_outcome !== "failed").length;
  const issues: { id: PageId; hash?: string; title: string; detail: string; tone: "bad" | "warn" | "info"; icon: typeof ICONS.agent }[] = [];
  const down = unhealthy.filter((service) => service.status === "down").length;
  const pending = reviews.data?.pending.filter((agent) => agent.owner !== reviews.data?.me).length ?? 0;
  if (unhealthy.length) issues.push({
    id: "health", title: down ? `${down} ${down === 1 ? "service" : "services"} down` : "Services need attention",
    detail: "Check affected services and recovery options", tone: down ? "bad" : "warn", icon: ICONS.pulse,
  });
  if (attention.length) issues.push({
    id: "inventory", title: attention.length === 1 ? "1 agent needs attention" : `${attention.length} agents need attention`,
    detail: "Review owners, risk and agent status", tone: "warn", icon: ICONS.agent,
  });
  if (pending) issues.push({
    id: "approvals", hash: "#agent-reviews", title: pending === 1 ? "1 agent awaiting review" : `${pending} agents awaiting review`,
    detail: "Review what each agent can access before publishing", tone: "info", icon: ICONS.check,
  });
  if (accessRequests) issues.push({
    id: "approvals", hash: "#key-requests", title: `${accessRequests} coding access ${accessRequests === 1 ? "request" : "requests"} ready to review`,
    detail: "Review the requested models and budget", tone: "info", icon: ICONS.check,
  });
  if (skillRequests) issues.push({
    id: "approvals", hash: "#skills", title: `${skillRequests} ${skillRequests === 1 ? "skill" : "skills"} awaiting review`,
    detail: "Review the skill files and who can use them", tone: "info", icon: ICONS.check,
  });
  if (u && (!sources.length || synced < sources.length)) issues.push({
    id: "usage", title: sources.length ? "Some usage sources need a check" : "Connect outside usage",
    detail: "Check coverage for usage that bypasses the gateway", tone: "info", icon: ICONS.share,
  });
  const checksUnavailable = [health, inv, reviews].some((source) => source.error);
  const checking = [health, inv, reviews].some((source) => source.loading && !source.data);

  const firstName = (me?.name || "").split(" ")[0];
  return (
    <div className="stack" style={{ gap: 20 }}>
      <header className="page-header">
        <div>
          <h1 className="greeting">{greeting(firstName)}</h1>
          <p className="lead">{status}</p>
        </div>
        <div className="actions">
          <select value={days} onChange={(e) => setPeriod(Number(e.target.value))} aria-label="Period" style={{ width: "auto" }}>
            {[7, 30, 90].map((n) => (
              <option key={n} value={n}>
                {periodLabel(n)}
              </option>
            ))}
          </select>
          <Button variant="primary" onClick={() => go("copilot")}>Ask Posterra</Button>
        </div>
      </header>

      <Card title="Needs your attention">
        {issues.length > 0 && <ul className="home-issue-list">
          {issues.map((issue) => <li key={issue.hash ?? issue.id}>
            <button type="button" onClick={() => go(issue.id, issue.hash)} className="home-issue">
              <span className={`home-issue-icon tone-${issue.tone}`}>{issue.icon}</span>
              <span className="grow"><strong>{issue.title}</strong><span className="muted small">{issue.detail}</span></span>
              <span aria-hidden="true">›</span>
            </button>
          </li>)}
        </ul>}
        {checksUnavailable && <p className="muted small">Some checks are unavailable. This list may be incomplete.</p>}
        {!issues.length && !checksUnavailable && <Empty>{checking ? "Checking for issues…" : "No action needed in the latest checks."}</Empty>}
      </Card>

      <SetupChecklist go={go} studioUrl={me?.studio_url} />

      <div className="stats">
        <Stat
          label={`AI spend, last ${days} days`}
          icon={ICONS.spend}
          value={spend30 == null ? "–" : money(spend30)}
          trend={spendSeries}
          delta={spendChange}
          upIsBad
          sub={
            cardSpend > 0
              ? `${money(cardSpend)} on cards and expenses`
              : spendChange != null
                ? "vs the week before"
                : days >= 14
                  ? "Too early to compare weeks"
                  : undefined
          }
          onClick={() => go("usage")}
        />
        <Stat
          label="Calls through Posterra"
          icon={ICONS.calls}
          value={u ? compact(u.totals.loom.requests) : "–"}
          trend={tokenSeries}
          delta={tokenChange}
          sub={u ? `${compact(u.totals.loom.tokens)} tokens` : undefined}
          onClick={() => go("usage")}
        />
        <Stat
          label="AI use through Posterra"
          icon={ICONS.share}
          value={share == null ? "–" : pct(share)}
          sub={share == null ? "Add a usage source to compare" : "of spend, the rest bypasses it"}
          tone={share != null && share < 0.5 ? "warn" : undefined}
          onClick={() => go("usage")}
        />
        <Stat
          label="Policy actions, 7 days"
          icon={ICONS.shield}
          value={pol.data ? compact(policyActions7) : "–"}
          trend={blocksByDay}
          sub={pol.data ? `${pol.data.policies.filter((p) => p.mode === "enforce").length} policies enforcing` : undefined}
          onClick={() => go("policies")}
        />
      </div>

      <Card
        title="Daily AI spend"
        actions={
          <div className="row">
            <select aria-label="Spend scope" value={spendScope} onChange={(event) => setSpendScope(event.target.value)}>
              <option value="all">All recorded spend</option>
              <option value="gateway">Through Posterra</option>
              <option value="outside">Outside Posterra</option>
            </select>
            <button className="link-btn" onClick={() => go("usage")}>AI usage</button>
          </div>
        }
      >
        {u && <div className="home-coverage muted small">
          {sources.length ? `${synced} of ${sources.length} outside sources have synced.` : "Gateway data only. No outside sources enabled."}
          {" "}Local inference costs are estimates when pricing is configured.
        </div>}
        {u && u.daily.length > 0 ? (
          <AreaChart
            label={`Daily AI spend, ${spendScope === "all" ? "all recorded" : spendScope === "gateway" ? "through Posterra" : "outside Posterra"}, last ${days} days`}
            data={daily}
            x="day"
            stacked
            format={money}
            series={[
              ...(spendScope !== "outside" ? [{ key: "loom_cost_usd", label: "Through Posterra", color: SERIES[0] }] : []),
              ...(spendScope !== "gateway" ? [{ key: "outside_cost_usd", label: "Outside Posterra", color: SERIES[1] }] : []),
              ...(cardSpend > 0 && spendScope !== "gateway" ? [{ key: "expenses_usd", label: "Cards and expenses" }] : []),
            ]}
            height={240}
          />
        ) : (
          <Empty>{usage.loading ? "Loading…" : `No spend recorded in the last ${days} days.`}</Empty>
        )}
      </Card>



      <div className="home-supporting">
        <Card
          title="Compliance coverage"
          actions={
            <button className="link-btn" onClick={() => go("compliance")}>
              Compliance
            </button>
          }
        >
          {compAll > 0 ? (
            <div className="stack" style={{ gap: 14 }}>
              <Donut
                label="Controls across all frameworks"
                format={(n) => String(n)}
                center={pct(compTotals.met / compAll)}
                centerLabel="met"
                size={132}
                items={[
                  { label: "Met", value: compTotals.met, color: STATUS.ok },
                  { label: "Partial", value: compTotals.partial, color: STATUS.warn },
                  { label: "Gap", value: compTotals.gap, color: STATUS.bad },
                  { label: "Needs a note", value: compTotals.manual, color: STATUS.muted },
                ]}
              />
              <BarList
                label="Controls met per framework"
                format={pct}
                max={1}
                color={STATUS.ok}
                items={fws.map((f) => {
                  const total = Object.values(f.summary).reduce((a, b) => a + b, 0) || 1;
                  return { key: f.id, label: f.short, value: ((f.summary.met ?? 0) + (f.summary.attested ?? 0)) / total };
                })}
              />
            </div>
          ) : (
            <Empty>{comp.loading ? "Loading…" : "No compliance data yet."}</Empty>
          )}
        </Card>
        <Card
          title="Agents needing attention"
          actions={
            <button className="link-btn" onClick={() => go("inventory")}>
              All agents
            </button>
          }
        >
          {attention.length ? (
            <ul className="attn-list">
              {attention.slice(0, 5).map((a) => (
                <li key={a.id}>
                  <div className="grow">
                    <div style={{ fontWeight: 600 }}>{a.name}</div>
                    <div className="muted small">{a.owner || "No owner"}</div>
                  </div>
                  {a.killed ? (
                    <Badge tone="bad">Switched off</Badge>
                  ) : a.owner_status === "left" ? (
                    <Badge tone="bad">Owner left</Badge>
                  ) : a.risk_level === "high" ? (
                    <Badge tone="warn">Risk {a.risk_score}</Badge>
                  ) : a.attestation_overdue ? (
                    <Badge tone="warn">Confirm due</Badge>
                  ) : (
                    <Badge tone="warn">Owner unknown</Badge>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <Empty>{inv.loading ? "Loading…" : agents.length ? "Every agent has an owner and an acceptable risk." : "No agents found yet."}</Empty>
          )}
        </Card>
        <Card
          title="Spend by cost centre"
          actions={
            <button className="link-btn" onClick={() => go("ledger")}>
              AI ledger
            </button>
          }
        >
          {ledger.data && ledger.data.by_cost_centre.some((c) => c.total_usd > 0) ? (
            <BarList
              label="This month's AI cost by cost centre"
              format={money}
              items={ledger.data.by_cost_centre
                .filter((c) => c.total_usd > 0)
                .sort((a, b) => b.total_usd - a.total_usd)
                .slice(0, 6)
                .map((c) => ({ key: c.id || "unallocated", label: c.name, value: c.total_usd, color: c.id ? SERIES[0] : STATUS.muted }))}
            />
          ) : (
            <Empty>{ledger.loading ? "Loading…" : "No costs charged this month yet."}</Empty>
          )}
        </Card>
        <Card
          title="Platform"
          actions={
            <button className="link-btn" onClick={() => go("health")}>
              Health
            </button>
          }
        >
          {health.data ? (
            <div className="stack" style={{ gap: 12 }}>
              <SegmentBar
                thin
                label="Services by status"
                parts={[
                  { label: "Healthy", value: healthy, color: STATUS.ok },
                  {
                    label: "Degraded or restarting",
                    value: services.filter((s) => s.status === "degraded" || s.status === "restarting").length,
                    color: STATUS.warn,
                  },
                  { label: "Down", value: services.filter((s) => s.status === "down").length, color: STATUS.bad },
                  { label: "Stopped", value: services.filter((s) => s.status === "stopped").length, color: STATUS.muted },
                ]}
              />
              <ul className="attn-list">
                <li>
                  <span className="grow">Services</span>
                  <Badge tone={unhealthy.length ? "warn" : "ok"}>
                    {healthy} of {services.length} healthy
                  </Badge>
                </li>
                {unhealthy.slice(0, 3).map((s) => (
                  <li key={s.id}>
                    <span className="grow">{s.name}</span>
                    <Badge tone={s.status === "down" ? "bad" : "warn"}>{s.reason || s.status}</Badge>
                  </li>
                ))}
                {health.data.nodes.slice(0, 1).map((n) => (
                  <li key={n.name}>
                    <span className="grow">Memory on {n.name}</span>
                    <Badge tone="muted">{n.memory_used_bytes != null && n.memory_bytes ? pct(n.memory_used_bytes / n.memory_bytes) : "n/a"}</Badge>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <Empty>{health.loading ? "Loading…" : "Health isn't available."}</Empty>
          )}
        </Card>
      </div>

      <div className="dash dash-1-1">
        <Card
          title="AI apps people use"
          actions={
            <button className="link-btn" onClick={() => go("estate")}>
              AI estate
            </button>
          }
        >
          {estate.data && estate.data.summary.apps > 0 ? (
            <div className="stack" style={{ gap: 14 }}>
              <SegmentBar
                label="AI apps by decision"
                format={(n) => String(n)}
                parts={[
                  { label: "Through Posterra", value: estate.data.summary.by_status.onboarded ?? 0, color: SERIES[0] },
                  { label: "Approved", value: estate.data.summary.by_status.sanctioned ?? 0, color: SERIES[2] },
                  { label: "Not decided", value: estate.data.summary.by_status.discovered ?? 0, color: SERIES[1] },
                  { label: "Blocked", value: estate.data.summary.by_status.blocked ?? 0, color: SERIES[4] },
                  { label: "Ignored", value: estate.data.summary.by_status.ignored ?? 0, color: OTHER },
                ]}
              />
              <BarList
                label="Most used AI apps by people"
                format={(n) => `${n} people`}
                items={[...estate.data.apps]
                  .sort((a, b) => b.people - a.people)
                  .slice(0, 5)
                  .map((a) => ({ key: a.id, label: a.name, value: a.people, sub: a.status === "discovered" ? "not decided" : undefined }))}
              />
            </div>
          ) : (
            <Empty>{estate.loading ? "Loading…" : "Scan Entra ID or import proxy logs to find AI apps."}</Empty>
          )}
        </Card>
        <Card
          title="Savings"
          actions={
            <button className="link-btn" onClick={() => go("savings")}>
              Savings
            </button>
          }
        >
          {savings.data && savings.data.tests.length > 0 ? (
            <div className="stack" style={{ gap: 14 }}>
              <div className="stats" style={{ gridTemplateColumns: "1fr 1fr" }}>
                <div>
                  <div className="stat-label">Could save per month</div>
                  <div className="stat-value">{money(savings.data.totals.projected_monthly_saving)}</div>
                </div>
                <div>
                  <div className="stat-label">Saved since switching</div>
                  <div className="stat-value">{money(savings.data.totals.saved_since_applied)}</div>
                </div>
              </div>
              <BarList
                label="Projected monthly saving per shadow test"
                format={money}
                color={SERIES[2]}
                items={savings.data.tests.map((t) => ({
                  key: t.id,
                  label: t.name,
                  value: t.results.projected_monthly_saving,
                  sub: t.results.quality != null ? `quality ${pct(t.results.quality)}` : undefined,
                }))}
              />
            </div>
          ) : (
            <Empty>{savings.loading ? "Loading…" : "Try a cheaper or local model on real calls with a shadow test."}</Empty>
          )}
        </Card>
      </div>
    </div>
  );
}
