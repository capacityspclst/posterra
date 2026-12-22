// AI usage: what people and apps spend on AI across every provider and
// gateway, and how much of it already goes through Posterra.
import { useState } from "react";
import { EXPENSE_PULL_KINDS, api, emptyUsageDay, type ExpenseOverview, type UsageKind, type UsageOverview, type UsageSource } from "../api";
import { Alert, Badge, Button, Card, Copy, Empty, Field, Modal, PageHeader, tokens, useLoad, usd, when } from "../ui";
import { AreaChart, BarList, Donut, SERIES, compact, fillDays, money } from "../charts";
import { periodLabel, usePeriod } from "../period";

const PERIODS = [7, 30, 90];

const CLOUD_PROVIDERS = new Set([
  "openai", "anthropic", "azure", "aws.bedrock", "gcp.vertex_ai", "gcp.gemini", "mistral_ai", "groq", "x_ai",
]);
const HOSTING = [
  { id: "local", label: "Local", color: SERIES[0] },
  { id: "cloud", label: "Cloud", color: SERIES[1] },
  { id: "unknown", label: "Unclassified", color: SERIES[2] },
] as const;
type Hosting = (typeof HOSTING)[number]["id"];

function hosting(provider: string): Hosting {
  if (provider === "local") return "local";
  return CLOUD_PROVIDERS.has(provider) ? "cloud" : "unknown";
}

function pct(x: number | null | undefined) {
  return x == null ? "n/a" : `${Math.round(x * 100)}%`;
}

/** The AI usage page. */
export default function Usage() {
  const [period, setDays] = usePeriod();
  // The usage API covers up to 90 days.
  const days = Math.min(period, 90);
  const [by, setBy] = useState<"cost" | "tokens">("cost");
  const data = useLoad(() => api.get<UsageOverview>(`/api/usage?days=${days}`), [days], 60000);
  const [hostingFilter, setHostingFilter] = useState<Hosting | "">("");
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<UsageSource | null>(null);
  const [token, setToken] = useState<UsageSource | null>(null);
  const [message, setMessage] = useState<{
    tone: "ok" | "bad";
    text: string;
  } | null>(null);
  const [busy, setBusy] = useState("");

  const d = data.data;
  const share = d ? (by === "cost" ? d.totals.share_through_posterra.by_cost : d.totals.share_through_posterra.by_tokens) : null;
  const fmt = (n: number) => (by === "cost" ? usd(n) : tokens(n));

  const providerRows = d?.by_provider ?? [];
  const hostingTotals = HOSTING.map((group) => ({
    ...group,
    value: providerRows.filter((row) => hosting(row.provider) === group.id).reduce(
      (total, row) => total + (by === "cost" ? row.posterra_cost_usd + row.outside_cost_usd : row.posterra_tokens + row.outside_tokens), 0,
    ),
  }));
  const providerFilter = providerRows.filter((row) => !hostingFilter || hosting(row.provider) === hostingFilter);
  const enabledSources = d?.sources.filter((source) => source.enabled) ?? [];
  const ready = enabledSources.filter((source) => source.last_outcome === "ok").length;
  const failed = enabledSources.filter((source) => source.last_outcome === "failed").length;
  const unsynced = enabledSources.length - ready - failed;

  const sync = async (s: UsageSource) => {
    setBusy(s.id);
    try {
      const r = await api.post<UsageSource>(`/api/usage/sources/${s.id}/sync`, {
        days: Math.max(days, 7),
      });
      setMessage({ tone: "ok", text: `${s.name}: ${r.last_message}` });
    } catch (e) {
      setMessage({ tone: "bad", text: `${s.name}: ${(e as Error).message}` });
    }
    setBusy("");
    data.reload();
  };

  return (
    <div className="stack usage-page">
      <PageHeader
        title="AI usage"
        lead="All AI use and spend across providers, gateways, corporate cards and expense reports, and how much of it already goes through Posterra."
        actions={
          <>
            <select value={days} onChange={(e) => setDays(Number(e.target.value))} style={{ width: "auto" }} aria-label="Period">
              {PERIODS.map((p) => (
                <option key={p} value={p}>
                  {periodLabel(p)}
                </option>
              ))}
            </select>
            <select value={by} onChange={(e) => setBy(e.target.value as typeof by)} style={{ width: "auto" }} aria-label="Measure">
              <option value="cost">By cost</option>
              <option value="tokens">By tokens</option>
            </select>
            <Button variant="primary" onClick={() => setAdding(true)}>
              Add a source
            </Button>
          </>
        }
      />
      <Alert>{data.error}</Alert>
      {message && <Alert tone={message.tone}>{message.text}</Alert>}

      {d && (
        <div className="grid grid-4">
          <Card className="kpi">
            <div className="kpi-label">Through Posterra</div>
            <div className="kpi-value num">{pct(share)}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Posterra gateway</div>
            <div className="kpi-value num">{by === "cost" ? usd(d.totals.posterra.cost_usd) : tokens(d.totals.posterra.tokens)}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Outside Posterra</div>
            <div className="kpi-value num">{by === "cost" ? usd(d.totals.outside.cost_usd) : tokens(d.totals.outside.tokens)}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">On cards and expenses</div>
            <div className="kpi-value num">{by === "cost" ? usd(d.totals.expenses.cost_usd) : `${d.totals.expenses.charges} charges`}</div>
          </Card>
        </div>
      )}

      {d && <div className="dash dash-2-1">
        <Card title={by === "cost" ? "Recorded spend by hosting" : "Recorded tokens by hosting"}>
          {providerRows.length ? (
            <BarList
              label="Local, cloud and unclassified usage totals"
              format={fmt}
              items={hostingTotals.map((group) => ({ key: group.id, label: group.label, value: group.value, color: group.color }))}
            />
          ) : <Empty>No provider usage in this period.</Empty>}
          <p className="muted small">
            Totals cover the selected period. Local cost is estimated when pricing is configured.
            Cloud totals can include gateway estimates and provider-reported charges.
          </p>
        </Card>
        <Card title="Source coverage" actions={d.sources.length > 0 && <a href="#usage-sources" className="link-btn">Manage sources</a>}>
          <div className="row">
            <Badge tone="ok">{ready} reporting</Badge>
            <Badge tone={failed ? "bad" : "muted"}>{failed} failed</Badge>
            <Badge tone={unsynced ? "warn" : "muted"}>{unsynced} awaiting data</Badge>
          </div>
          <p className="muted small">
            {enabledSources.length
              ? "Outside usage is limited to enabled sources. Reporting reflects the last successful import or sync."
              : "Gateway data only. Add a source to see usage outside Posterra."}
          </p>
          {!enabledSources.length && <Button onClick={() => setAdding(true)}>Connect outside usage</Button>}
        </Card>
      </div>}

      {d && d.daily.length > 0 && (
        <div className="dash dash-2-1">
          <Card title={`Daily ${by === "cost" ? "spend" : "tokens"}`}>
            {d.period.days > 1 ? (
              <AreaChart
                label={`Daily ${by === "cost" ? "spend" : "tokens"}, through Posterra and outside it`}
                data={fillDays(d.daily, d.period.days, emptyUsageDay)}
                x="day"
                stacked
                format={by === "cost" ? money : compact}
                height={240}
                series={[
                  {
                    key: by === "cost" ? "posterra_cost_usd" : "posterra_tokens",
                    label: "Through Posterra",
                  },
                  {
                    key: by === "cost" ? "outside_cost_usd" : "outside_tokens",
                    label: "Outside Posterra",
                  },
                ]}
              />
            ) : (
              <Daily daily={d.daily} by={by} />
            )}
          </Card>
          <Card title="Top models">
            <div className="stack" style={{ gap: 16 }}>
              <Donut
                label={`Share of ${by === "cost" ? "spend" : "tokens"} through Posterra`}
                size={120}
                format={by === "cost" ? money : compact}
                center={pct(share)}
                centerLabel="through Posterra"
                items={[
                  {
                    label: "Through Posterra",
                    value: by === "cost" ? d.totals.posterra.cost_usd : d.totals.posterra.tokens,
                    color: SERIES[0],
                  },
                  {
                    label: "Outside Posterra",
                    value: by === "cost" ? d.totals.outside.cost_usd : d.totals.outside.tokens,
                    color: SERIES[1],
                  },
                  ...(by === "cost" && d.totals.expenses.cost_usd > 0
                    ? [
                        {
                          label: "Cards and expenses",
                          value: d.totals.expenses.cost_usd,
                          color: SERIES[2],
                        },
                      ]
                    : []),
                ]}
              />
              <BarList
                label="Models with the most use"
                format={by === "cost" ? money : compact}
                items={[...d.top_models]
                  .sort((a, b) => (by === "cost" ? b.cost_usd - a.cost_usd : b.tokens - a.tokens))
                  .slice(0, 5)
                  .map((m) => ({
                    key: `${m.provider}/${m.model}`,
                    label: m.model,
                    sub: m.provider,
                    value: by === "cost" ? m.cost_usd : m.tokens,
                  }))}
              />
            </div>
          </Card>
        </div>
      )}

      {d && d.overlap_providers.length > 0 && (
        <Alert tone="info">
          Posterra's gateway tokens and cost are deducted from the matching daily totals for {d.overlap_providers.join(", ")} organisations that hold its
          key. Model and key rankings show the figures reported by each source.
        </Alert>
      )}

      {d && (
        <div className="grid grid-2">
          <Card className="flush" title="By provider" actions={
            <select aria-label="Hosting filter" value={hostingFilter} onChange={(event) => setHostingFilter(event.target.value as Hosting | "")}>
              <option value="">All hosting</option>
              {HOSTING.map((group) => <option key={group.id} value={group.id}>{group.label}</option>)}
            </select>
          }>
            {providerFilter.length === 0 ? (
              <Empty>No usage in this period.</Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Provider</th>
                      <th className="num">Posterra</th>
                      <th className="num">Outside</th>
                      <th className="num">Through Posterra</th>
                    </tr>
                  </thead>
                  <tbody>
                    {providerFilter.map((p) => {
                      const posterra = by === "cost" ? p.posterra_cost_usd : p.posterra_tokens;
                      const out = by === "cost" ? p.outside_cost_usd : p.outside_tokens;
                      return (
                        <tr key={p.provider}>
                          <td>{p.provider}</td>
                          <td className="num">{fmt(posterra)}</td>
                          <td className="num">{fmt(out)}</td>
                          <td className="num">{pct(posterra + out > 0 ? posterra / (posterra + out) : null)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <Card className="flush" title="Biggest users outside Posterra">
            {d.top_principals.length === 0 ? (
              <Empty>Sources that report keys, users or apps show here.</Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Key, user or app</th>
                      <th>Source</th>
                      <th className="num">Tokens</th>
                      <th className="num">Cost</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.top_principals.map((p) => (
                      <tr key={`${p.source}/${p.provider}/${p.principal}`}>
                        <td className="mono">{p.principal}</td>
                        <td className="small">
                          {p.source} · {p.provider}
                        </td>
                        <td className="num">{tokens(p.tokens)}</td>
                        <td className="num">{p.cost_usd ? usd(p.cost_usd) : <span className="muted">billed per org</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </div>
      )}

      {d && <Expenses data={d.expenses} hasSources={d.sources.some((s) => s.category === "expenses")} onAdd={() => setAdding(true)} />}

      {d && d.sources.length > 0 && (
        <section id="usage-sources" className="usage-source-anchor" aria-label="Usage sources">
        <Card className="flush" title="Sources">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Source</th>
                  <th className="num">Tokens</th>
                  <th className="num">Cost</th>
                  <th>Last data</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {d.sources.map((s) => {
                  const t = d.by_source.find((x) => x.id === s.id);
                  const ex = d.expenses.by_source.find((x) => x.id === s.id);
                  return (
                    <tr key={s.id}>
                      <td>
                        <strong>{s.name}</strong> {!s.enabled && <Badge>off</Badge>}
                        <div className="muted small">
                          {s.kind_name}
                          {s.includes_posterra && (s.kind === "otlp" ? " · runs only" : " · holds Posterra's key")}
                        </div>
                      </td>
                      {s.category === "expenses" ? (
                        <>
                          <td className="num muted">{ex ? `${ex.charges} AI charges` : "no AI charges"}</td>
                          <td className="num">{usd(ex?.cost_usd ?? 0)}</td>
                        </>
                      ) : (
                        <>
                          <td className="num">{t ? tokens(t.tokens) : "0"}</td>
                          <td className="num">{t?.cost_known ? usd(t.cost_usd) : <span className="muted">not reported</span>}</td>
                        </>
                      )}
                      <td className="small">
                        {s.last_outcome && <Badge tone={s.last_outcome === "ok" ? "ok" : "bad"}>{s.last_outcome}</Badge>} {when(s.last_sync_at)}
                        {s.last_message && <div className="muted small">{s.last_message}</div>}
                      </td>
                      <td className="actions-cell">
                        {(s.kind === "openai" || s.kind === "anthropic" || EXPENSE_PULL_KINDS.includes(s.kind)) && (
                          <Button variant="ghost" disabled={busy === s.id} onClick={() => sync(s)}>
                            {busy === s.id ? "Syncing…" : "Sync now"}
                          </Button>
                        )}
                        <Button variant="ghost" onClick={() => setEditing(s)}>
                          {s.kind === "csv" || s.kind === "expenses_csv" ? "Import" : "Settings"}
                        </Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
        </section>
      )}

      {adding && d && (
        <AddSource
          kinds={d.kinds}
          onClose={() => setAdding(false)}
          onDone={(s) => {
            setAdding(false);
            if (s.ingest_token) setToken(s);
            else if (s.kind === "csv" || s.kind === "expenses_csv") setEditing(s);
            else sync(s);
            data.reload();
          }}
        />
      )}
      {editing && (
        <EditSource
          source={editing}
          onClose={() => setEditing(null)}
          onToken={(s) => {
            setEditing(null);
            setToken(s);
          }}
          onDone={(text) => {
            setEditing(null);
            setMessage({ tone: "ok", text });
            data.reload();
          }}
        />
      )}
      {token && <TokenShown source={token} onClose={() => setToken(null)} />}
    </div>
  );
}

function Daily({ daily, by }: { daily: UsageOverview["daily"]; by: "cost" | "tokens" }) {
  const vals = daily.map((x) => (by === "cost" ? [x.posterra_cost_usd, x.outside_cost_usd] : [x.posterra_tokens, x.outside_tokens]));
  const max = Math.max(...vals.map(([a, b]) => a + b), 0) || 1;
  const h = 140;
  const w = 100 / daily.length;
  return (
    <div>
      <svg
        viewBox={`0 0 100 ${h}`}
        preserveAspectRatio="none"
        style={{ width: "100%", height: h, display: "block" }}
        role="img"
        aria-label="Daily usage, Posterra and outside Posterra"
      >
        {daily.map((x, i) => {
          const [posterra, out] = vals[i];
          const hl = (posterra / max) * (h - 4);
          const ho = (out / max) * (h - 4);
          const label = `${x.day}: Posterra ${by === "cost" ? usd(posterra) : tokens(posterra)}, outside ${by === "cost" ? usd(out) : tokens(out)}`;
          return (
            <g key={x.day}>
              <title>{label}</title>
              <rect x={i * w + w * 0.15} width={w * 0.7} y={h - hl} height={hl} style={{ fill: "hsl(var(--primary))" }} />
              <rect x={i * w + w * 0.15} width={w * 0.7} y={h - hl - ho} height={ho} style={{ fill: "hsl(var(--muted-foreground) / 0.45)" }} />
            </g>
          );
        })}
      </svg>
      <div className="row small muted" style={{ justifyContent: "space-between", marginTop: 6 }}>
        <span>{daily[0].day}</span>
        <span className="row" style={{ gap: 12 }}>
          <span>
            <span
              style={{
                display: "inline-block",
                width: 10,
                height: 10,
                background: "hsl(var(--primary))",
                borderRadius: 2,
              }}
            />{" "}
            Posterra
          </span>
          <span>
            <span
              style={{
                display: "inline-block",
                width: 10,
                height: 10,
                background: "hsl(var(--muted-foreground) / 0.45)",
                borderRadius: 2,
              }}
            />{" "}
            Outside Posterra
          </span>
        </span>
        <span>{daily[daily.length - 1].day}</span>
      </div>
    </div>
  );
}

function paidWith(p: string) {
  return p === "card" ? "Card" : p === "expense" ? "Expense report" : "";
}

function Expenses({ data, hasSources, onAdd }: { data: ExpenseOverview; hasSources: boolean; onAdd: () => void }) {
  if (!hasSources) {
    return (
      <Card title="AI on corporate cards and expense reports">
        <div className="stack" style={{ gap: 10 }}>
          <p className="small" style={{ margin: 0 }}>
            People often pay for ChatGPT, Claude, Cursor and API credits on a corporate card or claim them on an expense report. Connect SAP Concur, Ramp or
            Brex, or import a card statement, and Posterra finds the AI vendors in it, shows who paid for what, and adds those people to AI estate. Everything
            else in the export is dropped.
          </p>
          <div>
            <Button onClick={onAdd}>Connect an expense system</Button>
          </div>
        </div>
      </Card>
    );
  }
  const others = Object.entries(data.other_currencies);
  const notOnPosterra = data.by_person.filter((p) => p.employee && !p.uses_posterra).length;
  return (
    <>
      <div className="dash dash-2-1">
        <Card className="flush" title="Who pays for AI on cards and expense reports">
          {data.by_person.length === 0 ? (
            <Empty>No AI charges in this period.</Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Person</th>
                    <th>Paid for</th>
                    <th className="num">Charges</th>
                    <th className="num">Spend</th>
                  </tr>
                </thead>
                <tbody>
                  {data.by_person.map((p) => (
                    <tr key={p.employee || "unassigned"}>
                      <td>
                        {p.employee ? (
                          <>
                            <strong>{p.name || p.employee}</strong>
                            {p.name && <div className="muted small">{p.employee}</div>}
                          </>
                        ) : (
                          <span className="muted">Card with no owner found</span>
                        )}
                      </td>
                      <td className="small">
                        {p.apps.join(", ")}{" "}
                        {p.employee && (p.uses_posterra ? <Badge tone="ok">also on Posterra</Badge> : <Badge tone="warn">not on Posterra</Badge>)}
                      </td>
                      <td className="num">{p.charges}</td>
                      <td className="num">{usd(p.cost_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
        <Card title="AI vendors on cards and expenses">
          <div className="stack" style={{ gap: 12 }}>
            <BarList
              label="AI vendors by spend on cards and expense reports"
              format={money}
              items={data.by_vendor.slice(0, 8).map((v) => ({
                key: v.app_id,
                label: v.name,
                sub: `${v.people} ${v.people === 1 ? "person" : "people"}`,
                value: v.cost_usd,
              }))}
            />
            <p className="muted small" style={{ margin: 0 }}>
              {data.people} people paid AI vendors {data.charges} times
              {notOnPosterra > 0 && `; ${notOnPosterra} of them haven't used Posterra in this period`}.
              {others.length > 0 && ` Charges in ${others.map(([c, v]) => `${c} (${v.toLocaleString()})`).join(", ")} aren't in the dollar totals.`}
            </p>
          </div>
        </Card>
      </div>
      {data.recent.length > 0 && (
        <Card className="flush" title="Recent AI charges">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Merchant</th>
                  <th>App</th>
                  <th>Who</th>
                  <th>Paid with</th>
                  <th className="num">Amount</th>
                </tr>
              </thead>
              <tbody>
                {data.recent.slice(0, 25).map((c) => (
                  <tr key={c.id}>
                    <td className="num">{c.day}</td>
                    <td className="mono small">{c.merchant}</td>
                    <td>{c.app_name}</td>
                    <td className="small">{c.employee_name || c.employee || <span className="muted">unknown</span>}</td>
                    <td className="small">
                      {paidWith(c.paid_with)}
                      <div className="muted small">{c.report ? `${c.source} · ${c.report}` : c.source}</div>
                    </td>
                    <td className="num">{c.currency === "USD" ? usd(c.amount) : `${c.amount.toLocaleString()} ${c.currency}`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </>
  );
}

const KIND_HINT: Record<UsageKind, string> = {
  openai: "Reads every API key's tokens and the billed cost from OpenAI's organisation usage and costs reports. Needs an organisation admin key (sk-admin-…).",
  anthropic: "Reads every API key's tokens and the billed cost from Anthropic's usage and cost reports. Needs an Admin API key (sk-ant-admin…).",
  otlp: "Another AI gateway or app (Kong, Azure APIM, Portkey, an agent framework) sends OpenTelemetry GenAI spans to Posterra. Posterra keeps the counts, never the prompts.",
  csv: "Upload a usage or billing export from any gateway or cloud: a date column, plus any of model, provider, user or app, tokens, requests and cost.",
  concur:
    "Reads expense reports and their lines through SAP Concur's API and keeps the ones paid to AI vendors. Needs an app with the Web Services Admin role, the EXPRPT scope and a company refresh token.",
  ramp: "Reads card transactions through Ramp's developer API and keeps the ones paid to AI vendors. Needs a client ID and secret with transactions:read and users:read.",
  brex: "Reads card transactions through Brex's API and keeps the ones paid to AI vendors. Needs a user token with card transactions, cards and users read access.",
  expenses_csv:
    "Upload a card statement or expense export from any system (Expensify, Navan, Amex, your bank): date, merchant or description, amount, and the employee's email or name. Only AI vendors' lines are kept.",
};

// What each expense system signs in with
const EXPENSE_FIELDS: Partial<
  Record<
    UsageKind,
    {
      key: "client_id" | "client_secret" | "refresh_token" | "admin_key";
      label: string;
      secret: boolean;
    }[]
  >
> = {
  concur: [
    { key: "client_id", label: "Client ID", secret: false },
    { key: "client_secret", label: "Client secret", secret: true },
    { key: "refresh_token", label: "Company refresh token", secret: true },
  ],
  ramp: [
    { key: "client_id", label: "Client ID", secret: false },
    { key: "client_secret", label: "Client secret", secret: true },
  ],
  brex: [{ key: "admin_key", label: "User token", secret: true }],
};

function AddSource({ kinds, onClose, onDone }: { kinds: Record<UsageKind, string>; onClose: () => void; onDone: (s: UsageSource) => void }) {
  const [kind, setKind] = useState<UsageKind>("openai");
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [provider, setProvider] = useState("");
  const [includesPosterra, setIncludesPosterra] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [creds, setCreds] = useState<Record<string, string>>({});
  const [baseUrl, setBaseUrl] = useState("");
  const pulls = kind === "openai" || kind === "anthropic";
  const fields = EXPENSE_FIELDS[kind] ?? [];
  const expense = kind === "expenses_csv" || fields.length > 0;
  const ready = pulls ? !!key : fields.every((f) => creds[f.key]);
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const s = await api.post<UsageSource>("/api/usage/sources", {
        kind,
        name: name || kinds[kind],
        admin_key: pulls ? key : (creds.admin_key ?? ""),
        provider: pulls || expense ? "" : provider,
        includes_posterra: (pulls || kind === "otlp") && includesPosterra,
        client_id: creds.client_id ?? "",
        client_secret: creds.client_secret ?? "",
        refresh_token: creds.refresh_token ?? "",
        base_url: kind === "concur" ? baseUrl : "",
      });
      onDone(s);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Add a source"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy || !ready} onClick={save}>
            {busy ? "Adding…" : pulls || fields.length ? "Add and sync" : "Add"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <Field label="Where the usage or spend comes from" hint={KIND_HINT[kind]}>
        <select value={kind} onChange={(e) => setKind(e.target.value as UsageKind)}>
          {(Object.keys(kinds) as UsageKind[]).map((k) => (
            <option key={k} value={k}>
              {kinds[k]}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Name">
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder={kinds[kind]} />
      </Field>
      {pulls ? (
        <>
          <Field label="Admin key" hint="Stored encrypted. Read-only use: Posterra only reads the usage and cost reports.">
            <input type="password" value={key} onChange={(e) => setKey(e.target.value)} autoComplete="off" />
          </Field>
          <label className="checks small" style={{ flexWrap: "nowrap", alignItems: "center" }}>
            <input type="checkbox" checked={includesPosterra} onChange={(e) => setIncludesPosterra(e.target.checked)} />
            This organisation also holds the key Posterra's gateway uses (Posterra takes its own traffic back out, so nothing is counted twice)
          </label>
        </>
      ) : fields.length ? (
        <>
          {fields.map((f) => (
            <Field key={f.key} label={f.label} hint={f.secret ? "Stored encrypted. Posterra only reads." : undefined}>
              <input
                type={f.secret ? "password" : "text"}
                autoComplete="off"
                value={creds[f.key] ?? ""}
                onChange={(e) => setCreds({ ...creds, [f.key]: e.target.value })}
              />
            </Field>
          ))}
          {kind === "concur" && (
            <Field
              label="API address"
              hint="Leave empty for the US data centre (us.api.concursolutions.com). Concur moves to your company's own address after sign-in."
            >
              <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://us.api.concursolutions.com" />
            </Field>
          )}
        </>
      ) : expense ? null : (
        <Field label="Provider, when the data doesn't say" hint="For example azure, openai, aws.bedrock. Leave empty if each span or row names it.">
          <input value={provider} onChange={(e) => setProvider(e.target.value)} />
        </Field>
      )}
      {kind === "otlp" && (
        <label className="checks small" style={{ flexWrap: "nowrap", alignItems: "center" }}>
          <input type="checkbox" checked={includesPosterra} onChange={(e) => setIncludesPosterra(e.target.checked)} />
          These agents call models through Posterra (keep only their runs for AI operations, so their spend isn&apos;t counted twice)
        </label>
      )}
    </Modal>
  );
}

function EditSource({
  source,
  onClose,
  onToken,
  onDone,
}: {
  source: UsageSource;
  onClose: () => void;
  onToken: (s: UsageSource) => void;
  onDone: (text: string) => void;
}) {
  const [name, setName] = useState(source.name);
  const [enabled, setEnabled] = useState(source.enabled);
  const [key, setKey] = useState("");
  const [includesPosterra, setIncludesPosterra] = useState(source.includes_posterra);
  const [content, setContent] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const pulls = source.kind === "openai" || source.kind === "anthropic";
  const fields = EXPENSE_FIELDS[source.kind] ?? [];
  const [creds, setCreds] = useState<Record<string, string>>({});

  const run = async (fn: () => Promise<string>) => {
    setBusy(true);
    setError("");
    try {
      onDone(await fn());
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  const save = () =>
    run(async () => {
      await api.patch(`/api/usage/sources/${source.id}`, {
        name,
        enabled,
        includes_posterra: includesPosterra,
        ...(key ? { admin_key: key } : {}),
        ...Object.fromEntries(Object.entries(creds).filter(([, v]) => v)),
      });
      if (content) {
        const r = await api.post<UsageSource>(`/api/usage/sources/${source.id}/import`, { content });
        return `${source.name}: ${r.last_message}`;
      }
      return `${name} saved.`;
    });
  const readFile = (f: File | undefined) => {
    if (!f) return;
    f.text().then(setContent, () => setError("Couldn't read that file."));
  };

  return (
    <Modal
      title={source.name}
      onClose={onClose}
      footer={
        <>
          {confirmDelete ? (
            <Button
              variant="danger"
              disabled={busy}
              onClick={() => run(async () => (await api.del(`/api/usage/sources/${source.id}`), `${source.name} and what it brought in were removed.`))}
            >
              {source.category === "expenses" ? "Remove source and its charges" : "Remove source and its usage"}
            </Button>
          ) : (
            <Button variant="ghost" onClick={() => setConfirmDelete(true)}>
              Remove…
            </Button>
          )}
          <span style={{ flex: 1 }} />
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy} onClick={save}>
            {busy ? "Saving…" : content ? "Save and import" : "Save"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <p className="muted small">{source.kind_name}</p>
      <Field label="Name">
        <input value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <label className="checks small" style={{ flexWrap: "nowrap", alignItems: "center" }}>
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
        {source.category === "expenses" ? "Count this source's AI charges" : "Count this source's usage"}
      </label>
      {fields.length > 0 && (
        <>
          {fields.map((f) => (
            <Field
              key={f.key}
              label={`New ${f.label.toLowerCase()}`}
              hint={f.key === "client_id" ? `Now ${source.client_id || "not set"}.` : "Leave empty to keep the one saved."}
            >
              <input
                type={f.secret ? "password" : "text"}
                autoComplete="off"
                value={creds[f.key] ?? ""}
                onChange={(e) => setCreds({ ...creds, [f.key]: e.target.value })}
              />
            </Field>
          ))}
        </>
      )}
      {pulls && (
        <>
          <Field label="New admin key" hint={source.secret_hint ? `Current key ends ${source.secret_hint}. Leave empty to keep it.` : undefined}>
            <input type="password" value={key} onChange={(e) => setKey(e.target.value)} autoComplete="off" />
          </Field>
          <label className="checks small" style={{ flexWrap: "nowrap", alignItems: "center" }}>
            <input type="checkbox" checked={includesPosterra} onChange={(e) => setIncludesPosterra(e.target.checked)} />
            This organisation also holds the key Posterra's gateway uses
          </label>
        </>
      )}
      {source.kind === "otlp" && (
        <>
          <label className="checks small" style={{ flexWrap: "nowrap", alignItems: "center" }}>
            <input type="checkbox" checked={includesPosterra} onChange={(e) => setIncludesPosterra(e.target.checked)} />
            These agents call models through Posterra (keep only their runs)
          </label>
          <Setup source={source} />
          <Button
            disabled={busy}
            onClick={async () => {
              try {
                onToken(await api.post<UsageSource>(`/api/usage/sources/${source.id}/token`));
              } catch (e) {
                setError((e as Error).message);
              }
            }}
          >
            New ingest token
          </Button>
          <p className="muted small">A new token stops the old one at once.</p>
        </>
      )}
      {source.kind === "expenses_csv" && (
        <Field
          label="Import a card statement or expense export"
          hint="CSV with a header row: date, merchant or description, amount, and the employee's email or name. Importing the same file again doesn't add it twice."
        >
          <input type="file" accept=".csv,.tsv,.txt,text/csv" onChange={(e) => readFile(e.target.files?.[0])} />
        </Field>
      )}
      {source.kind === "csv" && (
        <Field label="Import a usage export" hint="CSV with a header row. Comma, semicolon or tab separated. Rows add to what's already here.">
          <input type="file" accept=".csv,.tsv,.txt,text/csv" onChange={(e) => readFile(e.target.files?.[0])} />
        </Field>
      )}
    </Modal>
  );
}

function Setup({ source, token }: { source: UsageSource; token?: string }) {
  const env = `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=${source.ingest_url}/v1/traces\nOTEL_EXPORTER_OTLP_TRACES_HEADERS=Authorization=Bearer ${token ?? "<ingest token>"}`;
  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="small">
        Point the gateway's or app's OpenTelemetry trace exporter at Posterra. Posterra reads the <code>gen_ai.*</code> attributes (provider, model, token
        counts) and the user or service name, and drops everything else.
      </div>
      <pre className="mono small" style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}>
        {env}
      </pre>
      <div>
        <Copy text={env} label="Copy settings" />
      </div>
    </div>
  );
}

function TokenShown({ source, onClose }: { source: UsageSource; onClose: () => void }) {
  return (
    <Modal
      title={`Send usage from ${source.name}`}
      onClose={onClose}
      footer={
        <Button variant="primary" onClick={onClose}>
          Done
        </Button>
      }
    >
      <Alert tone="info">Copy the token now. Posterra only keeps a hash of it and can't show it again.</Alert>
      <Setup source={source} token={source.ingest_token} />
    </Modal>
  );
}
