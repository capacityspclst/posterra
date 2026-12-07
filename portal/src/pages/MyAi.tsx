// My AI: what Posterra records about your own AI use, for everyone who signs in.
// Your calls and spend, your keys and limits, the policies that apply to you
// and what they did on your calls, the AI apps Posterra found you using, and how
// long your prompts are kept. Metadata only, never prompt text.
import { api, type MyAi as MyAiData } from "../api";
import { Alert, Badge, Card, Empty, Meter, PageHeader, tokens, useLoad, usd, when } from "../ui";
import { AreaChart, money } from "../charts";
import { CodingTools } from "./CodingTools";

const APP_TONE: Record<string, "ok" | "warn" | "bad" | "muted"> = { onboarded: "ok", sanctioned: "ok", blocked: "bad", discovered: "warn" };
const POINTS: Record<string, string> = { gateway: "model calls", connector: "connector actions" };

export function MyAiPanel() {
  const data = useLoad(() => api.get<MyAiData>("/api/my-ai"), []);
  const d = data.data;
  if (data.error) return <Alert>{data.error}</Alert>;
  if (!d) return <p role="status" className="muted">Loading your AI activity…</p>;
  return (
    <div className="stack">
      <div className="grid grid-4">
        <div className="card kpi">
          <div className="kpi-label">Model calls, last {d.days} days</div>
          <div className="kpi-value num">{d.usage.calls.toLocaleString()}</div>
          <div className="muted small">{tokens(d.usage.tokens)} tokens</div>
        </div>
        <div className="card kpi">
          <div className="kpi-label">Spend, last {d.days} days</div>
          <div className="kpi-value num">{usd(d.usage.spend_usd)}</div>
        </div>
        <div className="card kpi">
          <div className="kpi-label">Your keys</div>
          <div className="kpi-value num">{d.keys.length}</div>
        </div>
        <div className="card kpi">
          <div className="kpi-label">Policy blocks on your calls</div>
          <div className="kpi-value num">{d.decisions.filter((x) => x.mode === "enforce" && x.action === "deny").length}</div>
        </div>
      </div>

      <Card title="Your use">
        {d.usage.calls === 0 ? (
          <Empty>No model calls through Posterra from you in the last {d.days} days.</Empty>
        ) : (
          <div className="stack">
            <AreaChart label="Your spend per day" data={d.usage.by_day} x="day" format={money} height={180} series={[{ key: "spend_usd", label: "Spend" }]} />
            <div className="grid grid-2">
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Model</th>
                      <th className="num">Calls</th>
                      <th className="num">Spend</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.usage.by_model.map((m) => (
                      <tr key={m.alias + m.provider}>
                        <td>
                          {m.alias}
                          {m.provider && <span className="muted small"> · {m.provider}</span>}
                        </td>
                        <td className="num">{m.calls.toLocaleString()}</td>
                        <td className="num">{usd(m.spend_usd)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Through</th>
                      <th className="num">Calls</th>
                      <th className="num">Spend</th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.usage.by_app.map((a) => (
                      <tr key={a.kind + a.name}>
                        <td>
                          {a.name}
                          <span className="muted small"> · {a.kind === "agent" ? "agent" : a.kind === "key" ? "key" : "no key name"}</span>
                        </td>
                        <td className="num">{a.calls.toLocaleString()}</td>
                        <td className="num">{usd(a.spend_usd)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}
      </Card>

      {d.keys.length > 0 && (
        <Card className="flush" title="Your keys and limits">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Key</th>
                  <th>Models</th>
                  <th>Spent in 30 days</th>
                  <th>Expires</th>
                </tr>
              </thead>
              <tbody>
                {d.keys.map((k) => (
                  <tr key={k.name + k.hint}>
                    <td>
                      <strong>{k.name}</strong> <span className="muted mono small">{k.hint}</span>
                      {k.status !== "active" && (
                        <>
                          {" "}
                          <Badge tone={k.status === "blocked" ? "bad" : "muted"}>{k.status}</Badge>
                        </>
                      )}
                    </td>
                    <td className="small">{k.models.length ? k.models.join(", ") : "All you're allowed"}</td>
                    <td style={{ minWidth: 200 }}>
                      {k.budget_usd > 0 ? (
                        <Meter value={k.spent_30d_usd} max={k.budget_usd} label={`${usd(k.spent_30d_usd)} of ${usd(k.budget_usd)} per ${k.budget_duration}`} />
                      ) : (
                        <span className="num">{usd(k.spent_30d_usd)}</span>
                      )}
                    </td>
                    <td className="small">{k.expires_at ? new Date(k.expires_at).toLocaleDateString() : "Never"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      <div className="grid grid-2">
        <Card title="Policies that apply to you">
          {d.policies.length === 0 ? (
            <Empty>No policies are live.</Empty>
          ) : (
            <ul className="plain-list">
              {d.policies.map((p) => (
                <li key={p.name}>
                  <strong>{p.name}</strong> <Badge tone={p.mode === "enforce" ? "info" : "muted"}>{p.mode === "enforce" ? "Enforced" : "Logged only"}</Badge>
                  <div className="muted small">
                    {p.description || "No description."} Checks {p.points.map((x) => POINTS[x] ?? x).join(" and ")}.
                  </div>
                </li>
              ))}
            </ul>
          )}
          {d.decisions.length > 0 && (
            <>
              <h3 className="small" style={{ marginTop: 16 }}>
                What they did on your calls
              </h3>
              <table>
                <tbody>
                  {d.decisions.map((x, i) => (
                    <tr key={i}>
                      <td className="small">{when(x.at)}</td>
                      <td>
                        <Badge tone={x.mode === "monitor" ? "muted" : x.action === "deny" ? "bad" : "warn"}>
                          {x.mode === "monitor" ? "Flagged" : x.action === "deny" ? "Blocked" : "Redacted"}
                        </Badge>
                      </td>
                      <td className="small">
                        <strong>{x.policy}</strong>: {x.reasons.join("; ")}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </Card>
        <Card title="AI apps Posterra found you using">
          {d.apps.length === 0 ? (
            <Empty>None outside Posterra.</Empty>
          ) : (
            <table>
              <tbody>
                {d.apps.map((a) => (
                  <tr key={a.name}>
                    <td>
                      <strong>{a.name}</strong>
                      {a.note && <div className="muted small">{a.note}</div>}
                    </td>
                    <td>
                      <Badge tone={APP_TONE[a.status] ?? "muted"}>{a.label}</Badge>
                    </td>
                    <td className="small muted">{a.last_seen ? `Last seen ${when(a.last_seen)}` : ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>

      <Card title="What Posterra keeps">
        <p className="small" style={{ margin: 0 }}>
          {d.record.enabled
            ? `Posterra keeps each model call you make, prompt and response included, for ${d.record.retention_days ? `${d.record.retention_days} days` : "as long as your organisation decides"} as a legal record. Only compliance officers can search it, and every search is in the audit log. A legal hold can keep records longer.`
            : "Posterra doesn't keep the text of your prompts and responses."}{" "}
          Admins see the usage figures on this page for everyone. This page shows you the same figures about yourself.
        </p>
      </Card>
    </div>
  );
}

export default function MyAi() {
  return (
    <div className="stack">
      <PageHeader title="My AI" lead="Your own AI use through Posterra, the limits and policies that apply to you, and what Posterra keeps about it." />
      <MyAiPanel />
      <CodingTools />
    </div>
  );
}
