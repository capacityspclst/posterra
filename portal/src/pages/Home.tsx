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
  type KeyEntry,
  type Ledger,
  type Me,
  type OpsOverview,
  type PoliciesOverview,
  type ReviewQueue,
  type SavingsOverview,
  type UsageOverview,
} from "../api";
import type { PageId } from "../App";
import { SetupChecklist } from "./Setup";
import { ms } from "./Operations";
import { periodLabel, usePeriod } from "../period";
import { ICONS } from "../App";
import { AreaChart, BarList, Donut, SegmentBar, OTHER, SERIES, STATUS, Stat, compact, fillDays, money, pct, perDay } from "../charts";
import { Badge, Button, Card, Empty, hasAddOn, useLoad } from "../ui";

function weekChange(values: number[]): number | null {
  if (values.length < 14) return null;
  const last = values.slice(-7).reduce((a, b) => a + b, 0);
  const prev = values.slice(-14, -7).reduce((a, b) => a + b, 0);
  return prev > 0 ? (last - prev) / prev : null;
}

const summaryMoney = (amount: number) => amount > 0 && amount < 0.01
  ? `$${amount.toLocaleString(undefined, { maximumFractionDigits: 4 })}`
  : money(amount);

const month = () => new Date().toISOString().slice(0, 7);

/** The Home page: the setup checklist, what needs attention and the headline numbers. */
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
  const keys = useLoad(() => api.get<{ keys: KeyEntry[]; gateway_error: string }>("/api/keys"), [], 120000);
  const operations = useLoad(() => api.get<OpsOverview>("/api/aiops?hours=168"), [], 60000);
  const inv = useLoad(() => api.get<InventoryOverview>("/api/inventory"), [], 120000);
  const pol = useLoad(() => api.get<PoliciesOverview>("/api/policies"), [], 120000);
  const comp = useLoad(() => api.get<ComplianceOverview>(`/api/compliance?days=${period}`), [period]);
  const health = useLoad(() => api.get<HealthData>("/api/health"), [], 30000);
  const ledger = useLoad(() => api.get<Ledger>(`/api/ledger?month=${month()}`));
  const savings = useLoad(() => api.get<SavingsOverview>("/api/savings"));
  const estate = useLoad(() => api.get<EstateOverview>("/api/estate"));

  const u = usage.data?.period.days === days ? usage.data : null;
  const userKeys = keys.data?.keys.filter((key) => key.kind === "user");
  const activeKeys = userKeys?.filter((key) => key.status === "active").length;
  const runs = operations.data?.totals.runs;
  const success = runs?.error_rate == null ? "—" : pct(1 - runs.error_rate);
  const latency = ms(runs?.p95_ms);
  const keySpend = userKeys?.flatMap((key) => key.spend_usd == null ? [] : [{ key, spend: key.spend_usd }])
    .sort((a, b) => b.spend - a.spend).slice(0, 5) ?? [];
  const models = [...(u?.top_models ?? [])].sort((a, b) => b.requests - a.requests || b.tokens - a.tokens);
  const modelsWithCounts = models.filter((model) => model.requests > 0);
  const gatewayModels = (operations.data?.aliases ?? []).flatMap((alias) => alias.calls?.count
    ? [{ label: alias.alias, value: alias.calls.count }]
    : []).sort((a, b) => b.value - a.value || a.label.localeCompare(b.label));
  const daily = useMemo(() => {
    if (!u) return [];
    const cards = new Map((u.expenses?.by_day ?? []).map((d) => [d.day, d.cost_usd]));
    return fillDays(u.daily, u.period.days, emptyUsageDay).map((d) => ({ ...d, expenses_usd: cards.get(d.day) ?? 0 }));
  }, [u]);
  const spendSeries = useMemo(() => daily.map((d) => d.posterra_cost_usd + d.outside_cost_usd + d.expenses_usd), [daily]);
  const tokenSeries = useMemo(() => daily.map((d) => d.posterra_tokens), [daily]);
  const spendChange = weekChange(spendSeries);
  const tokenChange = weekChange(tokenSeries);
  const cardSpend = u?.totals.expenses?.cost_usd ?? 0;
  const spend30 = u ? u.totals.posterra.cost_usd + u.totals.outside.cost_usd + cardSpend : null;
  const share = u?.totals.share_through_posterra.by_cost ?? u?.totals.share_through_posterra.by_tokens ?? null;

  const decisions = pol.data?.decisions ?? [];
  const blocksByDay = useMemo(() => perDay(decisions, (d) => d.at, 14).map((d) => d.value), [decisions]);
  const policyActions7 = (pol.data?.policies ?? []).reduce((a, p) => a + Object.values(p.last_7_days ?? {}).reduce((x, y) => x + y, 0), 0);

  const services = health.data?.services ?? [];
  const healthy = services.filter((s) => s.status === "healthy").length;
  const unhealthy = services.filter((s) => s.status === "down" || s.status === "degraded" || s.status === "restarting");

  const agents = inv.data?.agents ?? [];
  const liveAgents = agents.filter((agent) => agent.kind === "studio" && agent.state === "active");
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

  const sources = u?.sources.filter((source) => source.enabled) ?? [];
  const synced = sources.filter((source) => source.last_sync_at && source.last_outcome !== "failed").length;
  const issues: { id: PageId; hash?: string; title: string; count?: number; label?: string; context?: string; action: string; tone: "bad" | "warn" | "info"; icon: typeof ICONS.agent }[] = [];
  const down = unhealthy.filter((service) => service.status === "down");
  const affectedService = (down.length === 1 && down[0]) || (unhealthy.length === 1 && unhealthy[0]);
  const pending = reviews.data?.pending.filter((agent) => agent.owner !== reviews.data?.me).length ?? 0;
  if (unhealthy.length) issues.push({
    id: "health",
    title: affectedService ? `${affectedService.name} ${affectedService.status === "down" ? "is down" : "needs attention"}`
      : down.length ? `${down.length} services down` : "Services need attention",
    context: affectedService ? affectedService.impact : undefined,
    action: "Check services", tone: down.length ? "bad" : "warn", icon: ICONS.pulse,
  });
  if (attention.length) issues.push({
    id: "inventory", title: attention.length === 1 ? "1 agent needs attention" : `${attention.length} agents need attention`,
    count: attention.length, label: "Agent issues", action: "Review agents", tone: "warn", icon: ICONS.agent,
  });
  if (pending) issues.push({
    id: "approvals", hash: "#agent-reviews", title: pending === 1 ? "1 agent awaiting review" : `${pending} agents awaiting review`,
    count: pending, label: "Agent reviews", action: "Review submissions", tone: "info", icon: ICONS.check,
  });
  if (accessRequests) issues.push({
    id: "approvals", hash: "#key-requests", title: `${accessRequests} coding access ${accessRequests === 1 ? "request" : "requests"} ready to review`,
    count: accessRequests, label: "Access requests", action: "Review access requests", tone: "info", icon: ICONS.check,
  });
  if (skillRequests) issues.push({
    id: "approvals", hash: "#skills", title: `${skillRequests} ${skillRequests === 1 ? "skill" : "skills"} awaiting review`,
    count: skillRequests, label: "Skill reviews", action: "Review skills", tone: "info", icon: ICONS.check,
  });
  if (u && (!sources.length || synced < sources.length)) issues.push({
    id: "usage", title: sources.length ? "Some usage sources need a check" : "Connect outside usage",
    action: "Manage usage sources", tone: "info", icon: ICONS.share,
  });
  const [nextAction, ...otherActions] = issues;
  const checksUnavailable = [health, inv, reviews].some((source) => source.error);
  const checking = [health, inv, reviews].some((source) => source.loading && !source.data);

  return (
    <div className="stack" style={{ gap: 20 }}>
      <header className="page-header">
        <div>
          <h1 className="greeting">AI summary</h1>
        </div>
        <div className="actions">
          <select value={days} onChange={(e) => setPeriod(Number(e.target.value))} aria-label="Spend and model usage period" style={{ width: "auto" }}>
            {[7, 30, 90].map((n) => (
              <option key={n} value={n}>
                {periodLabel(n)}
              </option>
            ))}
          </select>
          <Button variant="primary" onClick={() => go("copilot")}>Ask Posterra</Button>
        </div>
      </header>

      <details className="overview-details" open>
        <summary>More metrics and reports</summary>
        <div className="stack">
          <div className="stats">
            <Stat
              label="Calls through Posterra"
              icon={ICONS.calls}
              value={u ? compact(u.totals.posterra.requests) : "–"}
              trend={tokenSeries}
              delta={tokenChange}
              sub={u ? `${compact(u.totals.posterra.tokens)} tokens` : undefined}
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
                        <div className="one-line" style={{ fontWeight: 600 }} title={a.name}>{a.name}</div>
                        <div className="muted small one-line" title={a.owner || undefined}>{a.owner || "No owner"}</div>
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
      </details>

      <Card title="Needs your attention">
        {nextAction ? <>
          <div className={`home-next-action home-next-${nextAction.tone}`}>
            <span className={`home-issue-icon tone-${nextAction.tone}`} aria-hidden="true">{nextAction.icon}</span>
            <div className="home-next-title">
              <span className="muted small">Start here</span>
              <strong>{nextAction.title}</strong>
              {nextAction.context && <span className="muted small">{nextAction.context}</span>}
            </div>
            <Button variant="primary" onClick={() => go(nextAction.id, nextAction.hash)}>{nextAction.action}</Button>
          </div>
          {otherActions.length > 0 && <ul className="home-issue-list">
            {otherActions.map((issue) => <li key={issue.hash ?? issue.id}>
              <button type="button" onClick={() => go(issue.id, issue.hash)} className="home-issue" aria-label={`${issue.title}. ${issue.action}`}>
                <span className={`home-issue-icon tone-${issue.tone}`} aria-hidden="true">{issue.icon}</span>
                <span className="grow"><strong>{issue.label ?? issue.title}</strong></span>
                {issue.count != null && <strong className="home-issue-count">{issue.count}</strong>}
                <span aria-hidden="true">›</span>
              </button>
            </li>)}
          </ul>}
        </> : (
          <div className="home-next-action">
            <span className="home-issue-icon tone-info" aria-hidden="true">{checking ? ICONS.pulse : ICONS.check}</span>
            <strong>{checksUnavailable ? "Some checks are unavailable" : checking ? "Checking for issues…" : "No action needed"}</strong>
          </div>
        )}
        {nextAction && checksUnavailable && <p className="muted small">Some checks are unavailable.</p>}
      </Card>

      <div className="stats">
        <Stat
          label={`AI spend, last ${days} days`}
          icon={ICONS.spend}
          value={spend30 == null ? "–" : summaryMoney(spend30)}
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
          label="Active user keys"
          icon={ICONS.check}
          value={activeKeys == null ? "—" : compact(activeKeys)}
          sub={keys.error ? "Key inventory unavailable" : userKeys ? `${compact(userKeys.length)} user keys in inventory` : "Loading key inventory"}
          onClick={() => go("gateway", "#keys")}
        />
        <Stat
          label="Live Studio agents"
          icon={ICONS.agent}
          value={inv.data ? compact(liveAgents.length) : "—"}
          sub={inv.error ? "Agent inventory unavailable" : "Published and active"}
          onClick={() => go("inventory")}
        />
        <Stat
          label="Agent run success · 7 days"
          icon={ICONS.pulse}
          value={success}
          sub={operations.error ? "Run telemetry unavailable" : runs?.count
            ? `${compact(runs.count)} traced runs · p95 ${latency}`
            : operations.loading ? "Loading run telemetry" : "No traced runs"}
          onClick={() => go("aiops")}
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
            format={summaryMoney}
            series={[
              ...(spendScope !== "outside" ? [{ key: "posterra_cost_usd", label: "Through Posterra", color: SERIES[0] }] : []),
              ...(spendScope !== "gateway" ? [{ key: "outside_cost_usd", label: "Outside Posterra", color: SERIES[1] }] : []),
              ...(cardSpend > 0 && spendScope !== "gateway" ? [{ key: "expenses_usd", label: "Cards and expenses" }] : []),
            ]}
            height={240}
          />
        ) : (
          <Empty>{usage.error ? "Spend data is unavailable." : usage.loading || usage.data && !u
            ? "Loading spend…" : `No spend recorded in the last ${days} days.`}</Empty>
        )}
      </Card>



      <div className="home-supporting">
        <Card title="Model usage" actions={<button className="link-btn" onClick={() => go("aiops")}>View gateway operations</button>}>
          <h3 className="small">Gateway model routes · 7 days</h3>
          {gatewayModels.length > 0
            ? <BarList label="Gateway calls by model route" items={gatewayModels.slice(0, 6)} />
            : <Empty>{operations.error ? "Gateway metrics are unavailable." : operations.loading ? "Loading gateway calls…" : "No recorded gateway model calls."}</Empty>}
          <h3 className="small">{`Imported model usage · ${days} days`}</h3>
          {modelsWithCounts.length > 0 ? <>
            <span className="muted small">Requests for the top models by tokens</span>
            <BarList label="Reported requests by model" items={modelsWithCounts.slice(0, 6).map((model) => ({
              key: `${model.provider}/${model.model}`,
              label: model.model,
              value: model.requests,
              sub: model.provider,
            }))} />
          </> : <Empty>{usage.error ? "Model usage is unavailable." : usage.loading || usage.data && !u
            ? "Loading model usage…" : "No model-level request counts in this period."}</Empty>}
        </Card>
        <Card title="User key spend" actions={<button className="link-btn" onClick={() => go("gateway", "#keys")}>View keys</button>}>
          {keySpend.length > 0 ? <>
            <p className="small muted">Highest spend currently reported by the gateway. Key budget periods can differ.</p>
            <BarList label="Gateway-reported spend by user key" format={summaryMoney} items={keySpend.map(({ key, spend }) => ({
              key: key.id, label: key.name || key.key_alias, sub: key.owner, value: spend,
            }))} />
          </> : <Empty>{keys.error || keys.data?.gateway_error ? "Key spend is unavailable." : keys.loading
            ? "Loading key spend…" : "No reported user key spend."}</Empty>}
        </Card>
        <Card title="Production agents" actions={<button className="link-btn" onClick={() => go("inventory")}>View agents</button>}>
          {liveAgents.length > 0 ? <>
            <h3 className="small">Model calls · 30 days</h3>
            <BarList label="Live Studio agents by model calls" items={[...liveAgents]
              .sort((a, b) => b.signals.model_calls - a.signals.model_calls || a.name.localeCompare(b.name))
              .slice(0, 6).map((agent) => ({
                key: agent.id, label: agent.name, sub: agent.owner || "No owner", value: agent.signals.model_calls,
              }))} />
          </> : <Empty>{inv.error ? "Agent inventory is unavailable." : inv.loading ? "Loading agents…" : "No live Studio agents."}</Empty>}
        </Card>
      </div>

      <SetupChecklist go={go} studioUrl={me?.studio_url} studio={hasAddOn(me, "studio")} dashboards={hasAddOn(me, "dashboards")} />
    </div>
  );
}
