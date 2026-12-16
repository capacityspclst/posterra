// AI estate: every AI app people use, found in Entra ID and in proxy logs,
// with a decision per app: sanction it, move it behind a Posterra key, or block it.
import { useState } from "react";
import {
  type AliasEntry,
  api,
  type EstateApp,
  type EstateAppDetail,
  type EstateOverview,
  type EstateScan,
  type EstateStatus,
  type EstateStep,
  type TeamEntry,
} from "../api";
import { Alert, Badge, Button, Card, Copy, Empty, Field, Modal, PageHeader, bytes, useLoad, when } from "../ui";
import { BarList, Donut, OTHER, SERIES, STATUS } from "../charts";

const STATUS_LABEL: Record<EstateStatus, string> = {
  discovered: "Needs a decision",
  sanctioned: "Sanctioned",
  onboarded: "Through Posterra",
  blocked: "Blocked",
  ignored: "Ignored",
};
const STATUS_TONE: Record<EstateStatus, "ok" | "warn" | "bad" | "info" | "muted"> = {
  discovered: "warn",
  sanctioned: "ok",
  onboarded: "ok",
  blocked: "bad",
  ignored: "muted",
};
const RISK_TONE = { high: "bad", medium: "warn", low: "muted" } as const;
const SOURCE_LABEL: Record<string, string> = {
  "entra-app": "Entra ID app",
  "entra-consent": "Entra ID consent",
  "entra-signin": "Entra ID sign-ins",
  log: "Log",
};

function sourceLabel(s: string) {
  if (s.startsWith("log:")) return `Log: ${s.slice(4)}`;
  return SOURCE_LABEL[s] ?? s;
}

/** The AI estate page. */
export default function Estate() {
  const data = useLoad(() => api.get<EstateOverview>("/api/estate"), [], 30000);
  const [filter, setFilter] = useState<"all" | EstateStatus>("all");
  const [category, setCategory] = useState("all");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [scanning, setScanning] = useState(false);
  const [importing, setImporting] = useState(false);
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);

  const d = data.data;
  const apps = (d?.apps ?? []).filter(
    (a) =>
      (filter === "all" || a.status === filter) &&
      (category === "all" || a.category === category) &&
      (!q || [a.name, a.vendor, a.category_name, a.owner].join(" ").toLowerCase().includes(q.toLowerCase())),
  );
  const categories = Array.from(new Map((d?.apps ?? []).map((a) => [a.category, a.category_name])).entries());

  const scanned = (s: EstateScan) => {
    setScanning(false);
    setImporting(false);
    const failed = s.steps.filter((x) => !x.ok);
    setMessage({
      tone: s.outcome === "failed" ? "bad" : "ok",
      text: `${s.message}${failed.length ? ` Not read: ${failed.map((x) => `${x.step} (${x.message})`).join(" ")}` : ""}`,
    });
    data.reload();
  };

  return (
    <div className="stack">
      <PageHeader
        title="AI estate"
        lead="Every AI app people use, sanctioned or not. Find it in Entra ID or your proxy logs, then sanction it, move it behind a Posterra key, or block it."
        actions={
          <>
            <Button onClick={() => setImporting(true)}>Import a log</Button>
            <Button variant="primary" onClick={() => setScanning(true)}>
              Scan Entra ID
            </Button>
          </>
        }
      />
      <Alert>{data.error}</Alert>
      {message && <Alert tone={message.tone}>{message.text}</Alert>}

      {d && (
        <div className="grid grid-4">
          <Card className="kpi">
            <div className="kpi-label">AI apps found</div>
            <div className="kpi-value num">{d.summary.apps}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">People using them</div>
            <div className="kpi-value num">{d.summary.people}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">High risk, no decision yet</div>
            <div className="kpi-value num">{d.summary.undecided_high_risk}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Can move behind Posterra</div>
            <div className="kpi-value num">{d.summary.onboardable}</div>
          </Card>
        </div>
      )}

      {d && d.apps.length > 0 && (
        <div className="dash dash-3">
          <Card title="Decisions">
            <Donut
              label="AI apps by decision"
              size={116}
              format={(n) => String(n)}
              centerLabel="apps"
              items={[
                { label: "Through Posterra", value: d.summary.by_status.onboarded ?? 0, color: SERIES[0] },
                { label: "Approved", value: d.summary.by_status.sanctioned ?? 0, color: SERIES[2] },
                { label: "Not decided", value: d.summary.by_status.discovered ?? 0, color: SERIES[1] },
                { label: "Blocked", value: d.summary.by_status.blocked ?? 0, color: SERIES[4] },
                { label: "Ignored", value: d.summary.by_status.ignored ?? 0, color: OTHER },
              ]}
            />
          </Card>
          <Card title="Most used">
            <BarList
              label="AI apps with the most people"
              format={(n) => `${n} people`}
              onSelect={(id) => setOpen(id)}
              items={[...d.apps]
                .sort((a, b) => b.people - a.people)
                .slice(0, 5)
                .map((a) => ({ key: a.id, label: a.name, sub: a.vendor, value: a.people }))}
            />
          </Card>
          <Card title="Riskiest, not decided">
            {d.apps.some((a) => a.status === "discovered") ? (
              <BarList
                label="Undecided AI apps with the highest risk"
                format={(n) => String(n)}
                max={100}
                onSelect={(id) => setOpen(id)}
                items={d.apps
                  .filter((a) => a.status === "discovered")
                  .sort((a, b) => b.risk.score - a.risk.score)
                  .slice(0, 5)
                  .map((a) => ({
                    key: a.id,
                    label: a.name,
                    sub: `${a.people} people`,
                    value: a.risk.score,
                    color: a.risk.level === "high" ? STATUS.bad : a.risk.level === "medium" ? STATUS.warn : STATUS.ok,
                  }))}
              />
            ) : (
              <p className="muted">Every app has a decision.</p>
            )}
          </Card>
        </div>
      )}

      <Card
        className="flush"
        title="Apps"
        actions={
          <>
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search apps…" style={{ width: 180 }} aria-label="Search apps" />
            <select value={category} onChange={(e) => setCategory(e.target.value)} style={{ width: "auto" }} aria-label="Kind of app">
              <option value="all">All kinds</option>
              {categories.map(([id, name]) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
            <select value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)} style={{ width: "auto" }} aria-label="Decision">
              <option value="all">All decisions</option>
              {(Object.keys(STATUS_LABEL) as EstateStatus[]).map((s) => (
                <option key={s} value={s}>
                  {STATUS_LABEL[s]} ({d?.summary.by_status[s] ?? 0})
                </option>
              ))}
            </select>
          </>
        }
      >
        {d && d.apps.length === 0 && (
          <Empty>
            No AI apps found yet. Scan an Entra ID connection to see AI apps people signed in to or gave access to, or import a proxy or firewall log export.
          </Empty>
        )}
        {d && d.apps.length > 0 && apps.length === 0 && <Empty>No apps match.</Empty>}
        {apps.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>App</th>
                  <th>People</th>
                  <th>Last seen</th>
                  <th>Found in</th>
                  <th>Risk</th>
                  <th>Decision</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {apps.map((a) => (
                  <tr key={a.id}>
                    <td>
                      <strong>{a.name}</strong>
                      <div className="muted small">
                        {[a.vendor, a.category_name].filter(Boolean).join(" · ")}
                        {a.onboard === "gateway" && a.status === "discovered" && " · can move behind Posterra"}
                      </div>
                    </td>
                    <td className="num">{a.people || (a.org_consent ? "Everyone" : "0")}</td>
                    <td className="small">{when(a.last_seen)}</td>
                    <td>
                      <span className="row" style={{ gap: 4 }}>
                        {a.sources.map((s) => (
                          <span key={s} className="chip">
                            {sourceLabel(s)}
                          </span>
                        ))}
                      </span>
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      <Badge tone={RISK_TONE[a.risk.level]}>{a.risk.level}</Badge>
                      <span className="muted small num"> {a.risk.score}</span>
                    </td>
                    <td>
                      <Badge tone={STATUS_TONE[a.status]}>{STATUS_LABEL[a.status]}</Badge>
                      {a.owner && <div className="muted small">Owner: {a.owner}</div>}
                    </td>
                    <td className="actions-cell">
                      <Button variant="ghost" onClick={() => setOpen(a.id)}>
                        Review
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {d && d.scans.length > 0 && (
        <Card className="flush" title="Recent scans and imports">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Source</th>
                  <th>Result</th>
                  <th>By</th>
                </tr>
              </thead>
              <tbody>
                {d.scans.map((s) => (
                  <tr key={s.id}>
                    <td className="small">{when(s.started_at)}</td>
                    <td>
                      {s.kind === "entra" ? "Entra ID" : "Log"} · {s.source}
                    </td>
                    <td>
                      <Badge tone={s.outcome === "ok" ? "ok" : s.outcome === "partial" ? "warn" : "bad"}>{s.outcome}</Badge>{" "}
                      <span className="small">{s.message}</span>
                      {s.steps
                        .filter((x) => !x.ok)
                        .map((x) => (
                          <div key={x.step} className="muted small">
                            {x.step}: {x.message}
                          </div>
                        ))}
                    </td>
                    <td className="small">{s.by}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {scanning && d && <ScanEntra connections={d.entra_connections} onClose={() => setScanning(false)} onDone={scanned} />}
      {importing && <ImportLog onClose={() => setImporting(false)} onDone={scanned} />}
      {open && d && (
        <Review
          id={open}
          connections={d.entra_connections}
          onClose={() => setOpen(null)}
          onChanged={(text) => {
            setMessage({ tone: "ok", text });
            data.reload();
          }}
        />
      )}
    </div>
  );
}

function ScanEntra({
  connections,
  onClose,
  onDone,
}: {
  connections: EstateOverview["entra_connections"];
  onClose: () => void;
  onDone: (s: EstateScan) => void;
}) {
  const [conn, setConn] = useState(connections.find((c) => c.enabled)?.id ?? "");
  const [days, setDays] = useState("30");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    setError("");
    try {
      onDone(await api.post<EstateScan>("/api/estate/scan", { connection_id: conn, days: Number(days) }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Scan Entra ID for AI apps"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={run} disabled={busy || !conn}>
            {busy ? "Scanning…" : "Scan"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      {connections.length === 0 ? (
        <Empty>Add a Microsoft Entra ID connection on the Connections page first.</Empty>
      ) : (
        <div className="form-grid">
          <Field label="Connection">
            <select value={conn} onChange={(e) => setConn(e.target.value)}>
              {connections.map((c) => (
                <option key={c.id} value={c.id} disabled={!c.enabled}>
                  {c.name}
                  {c.enabled ? "" : " (switched off)"}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Sign-ins from the last">
            <select value={days} onChange={(e) => setDays(e.target.value)}>
              <option value="1">Day</option>
              <option value="7">7 days</option>
              <option value="30">30 days</option>
            </select>
          </Field>
          <p className="full muted small">
            Posterra reads enterprise apps and consent grants (Application.Read.All, DelegatedPermissionGrant.Read.All) and, if the tenant has Entra ID P1 or
            P2, sign-in logs (AuditLog.Read.All). It keeps only AI apps. A missing permission skips that part and says so.
          </p>
        </div>
      )}
    </Modal>
  );
}

function ImportLog({ onClose, onDone }: { onClose: () => void; onDone: (s: EstateScan) => void }) {
  const [source, setSource] = useState("Proxy log");
  const [content, setContent] = useState("");
  const [file, setFile] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const read = (f: File | undefined) => {
    if (!f) return;
    if (f.size > 20 * 1024 * 1024) {
      setError("The file is over 20 MB. Filter it to web traffic, or split it.");
      return;
    }
    setFile(f.name);
    f.text().then(setContent);
  };
  const run = async () => {
    setBusy(true);
    setError("");
    try {
      onDone(await api.post<EstateScan>("/api/estate/import", { source, content }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Import a proxy or firewall log"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={run} disabled={busy || !content || !source.trim()}>
            {busy ? "Reading…" : "Import"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="form-grid">
        <Field label="Where it's from" hint="Shown next to what it finds, for example Zscaler or Palo Alto.">
          <input value={source} onChange={(e) => setSource(e.target.value)} />
        </Field>
        <Field label="Log file" hint={file || "CSV with a header row, JSON Lines, a JSON array, or Squid's access log. Up to 20 MB."}>
          <input type="file" accept=".csv,.tsv,.txt,.log,.json,.jsonl" onChange={(e) => read(e.target.files?.[0])} />
        </Field>
        <p className="full muted small">
          Columns are matched by name: the person (user, username, src_user, upn), where they went (host, url, dest_host, sni), and optionally bytes and time.
          Lines that don't reach a known AI app are dropped as they're read and never stored.
        </p>
      </div>
    </Modal>
  );
}

function Review({
  id,
  connections,
  onClose,
  onChanged,
}: {
  id: string;
  connections: EstateOverview["entra_connections"];
  onClose: () => void;
  onChanged: (t: string) => void;
}) {
  const app = useLoad(() => api.get<EstateAppDetail>(`/api/estate/apps/${id}`), [id]);
  const steps = useLoad(() => api.get<{ onboard: boolean; steps: EstateStep[] }>(`/api/estate/apps/${id}/steps`), [id]);
  const [owner, setOwner] = useState<string | null>(null);
  const [notes, setNotes] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [onboarding, setOnboarding] = useState(false);
  const [blocking, setBlocking] = useState(false);
  const a = app.data;

  const decide = async (status: EstateStatus | null, text: string) => {
    setError("");
    try {
      await api.patch(`/api/estate/apps/${id}`, {
        ...(status ? { status } : {}),
        ...(owner !== null ? { owner } : {}),
        ...(notes !== null ? { notes } : {}),
      });
      onChanged(text);
      app.reload();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  if (onboarding && a)
    return (
      <Onboard
        app={a}
        onClose={() => setOnboarding(false)}
        onDone={(t) => {
          onChanged(t);
          app.reload();
        }}
      />
    );
  if (blocking && a)
    return (
      <Block
        app={a}
        connections={connections}
        onClose={() => setBlocking(false)}
        onDone={(t) => {
          setBlocking(false);
          onChanged(t);
          app.reload();
        }}
      />
    );

  return (
    <Modal
      title={a ? a.name : "AI app"}
      onClose={onClose}
      footer={
        a && (
          <>
            {a.status !== "discovered" && (
              <Button variant="ghost" onClick={() => decide("discovered", `${a.name} is back to needing a decision.`)}>
                Undo decision
              </Button>
            )}
            {(owner !== null || notes !== null) && <Button onClick={() => decide(null, "Saved.")}>Save owner and notes</Button>}
            {a.status !== "ignored" && (
              <Button variant="ghost" onClick={() => decide("ignored", `${a.name} ignored.`)}>
                Ignore
              </Button>
            )}
            {a.status !== "blocked" && (
              <Button variant="danger" onClick={() => setBlocking(true)}>
                Block…
              </Button>
            )}
            {a.status !== "sanctioned" && a.status !== "onboarded" && <Button onClick={() => decide("sanctioned", `${a.name} sanctioned.`)}>Sanction</Button>}
            {a.onboard === "gateway" && a.status !== "onboarded" && (
              <Button variant="primary" onClick={() => setOnboarding(true)}>
                Move behind Posterra…
              </Button>
            )}
          </>
        )
      }
    >
      <Alert>{app.error || error}</Alert>
      {a && (
        <div className="stack">
          <div className="row">
            <Badge tone={STATUS_TONE[a.status]}>{STATUS_LABEL[a.status]}</Badge>
            <Badge tone={RISK_TONE[a.risk.level]}>
              {a.risk.level} risk · {a.risk.score}
            </Badge>
            <span className="muted small">{[a.vendor, a.category_name].filter(Boolean).join(" · ")}</span>
            {a.decided_by && (
              <span className="muted small">
                Decided by {a.decided_by} {when(a.decided_at)}
              </span>
            )}
          </div>
          <ul className="steps">
            {a.risk.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
            {a.note && <li>{a.note}</li>}
          </ul>

          {a.entra_apps.length > 0 && (
            <div>
              <h3>In Entra ID</h3>
              {a.entra_apps.map((e) => (
                <div key={e.id} className="small">
                  {e.name} <span className="mono muted">{e.app_id}</span>{" "}
                  {e.enabled ? <Badge tone="info">sign-in on</Badge> : <Badge tone="bad">sign-in off</Badge>}
                </div>
              ))}
              {a.scopes.length > 0 && (
                <div className="row" style={{ gap: 4, marginTop: 6 }}>
                  {a.scopes.map((s) => (
                    <span key={s} className="chip mono">
                      {s}
                    </span>
                  ))}
                </div>
              )}
              {a.org_consent && <p className="small">An admin consented for the whole organisation.</p>}
            </div>
          )}

          <div>
            <h3>People ({a.people})</h3>
            {a.people_detail.length === 0 ? (
              <p className="muted small">No individual use recorded{a.org_consent ? "; everyone can use it through the organisation-wide consent" : ""}.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Person</th>
                      <th>Seen in</th>
                      <th>Events</th>
                      <th>Last seen</th>
                    </tr>
                  </thead>
                  <tbody>
                    {a.people_detail.slice(0, 200).map((p) => (
                      <tr key={p.user || "org"}>
                        <td>{p.user || <span className="muted">Whole organisation</span>}</td>
                        <td className="small">{p.sources.map(sourceLabel).join(", ")}</td>
                        <td className="num">
                          {p.events}
                          {p.bytes ? <span className="muted small"> · {bytes(p.bytes)}</span> : null}
                        </td>
                        <td className="small">{when(p.last_seen)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {steps.data && a.status === "discovered" && (
            <div>
              <h3>{steps.data.onboard ? "How it moves behind Posterra" : "What you can do"}</h3>
              <Steps steps={steps.data.steps} />
            </div>
          )}

          <div className="form-grid">
            <Field label="Owner" hint="Who answers for this app, for example a team lead.">
              <input value={owner ?? a.owner} onChange={(e) => setOwner(e.target.value)} placeholder="Nobody yet" />
            </Field>
            <div className="full">
              <Field label="Notes">
                <textarea rows={3} value={notes ?? a.notes} onChange={(e) => setNotes(e.target.value)} />
              </Field>
            </div>
          </div>

          {a.history.length > 0 && (
            <div>
              <h3>History</h3>
              {a.history.map((h, i) => (
                <div key={i} className="small">
                  {when(h.at)} · {h.actor} · {h.action.replace("estate.", "")} {h.outcome !== "ok" && <Badge tone="bad">{h.outcome}</Badge>}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}

function Steps({ steps }: { steps: EstateStep[] }) {
  return (
    <ol className="steps">
      {steps.map((s) => (
        <li key={s.title}>
          <strong>{s.title}</strong>
          {s.text && <div className="small">{s.text}</div>}
          {s.code && (
            <>
              <pre className="result">{s.code}</pre>
              <Copy text={s.code} />
            </>
          )}
        </li>
      ))}
    </ol>
  );
}

function Onboard({ app, onClose, onDone }: { app: EstateApp; onClose: () => void; onDone: (t: string) => void }) {
  const aliases = useLoad(() => api.get<{ aliases: AliasEntry[] }>("/api/gateway"));
  const teams = useLoad(() => api.get<TeamEntry[]>("/api/keys/teams"));
  const names = (aliases.data?.aliases ?? []).filter((x) => x.type === "chat").map((x) => x.name);
  const [ownerType, setOwnerType] = useState<"workspace" | "service" | "user">("workspace");
  const [owner, setOwner] = useState("");
  const [models, setModels] = useState<string[] | null>(null);
  const [budget, setBudget] = useState("100");
  const [duration, setDuration] = useState("30d");
  const [expires, setExpires] = useState("90");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<{ key: string; steps: EstateStep[] } | null>(null);
  const chosen = models ?? (names.includes("agent-default") ? ["agent-default"] : names.slice(0, 1));

  const run = async () => {
    setBusy(true);
    setError("");
    try {
      const r = await api.post<{ key: string; steps: EstateStep[] }>(`/api/estate/apps/${app.id}/onboard`, {
        owner_type: ownerType,
        owner: owner.trim(),
        workspace: ownerType === "workspace" ? owner : "",
        models: chosen,
        budget_usd: Number(budget || 0),
        budget_duration: duration,
        expires_in_days: expires ? Number(expires) : null,
      });
      setDone(r);
      onDone(`${app.name} now has a Posterra key. Its use shows on the Keys page.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (done)
    return (
      <Modal
        title={`${app.name} goes through Posterra`}
        onClose={onClose}
        footer={
          <Button variant="primary" onClick={onClose}>
            Done
          </Button>
        }
      >
        <Alert tone="info">Copy the key now. Posterra doesn't keep it and can't show it again.</Alert>
        <div className="row">
          <div className="secret" style={{ flex: 1 }}>
            {done.key}
          </div>
          <Copy text={done.key} />
        </div>
        <h3>Send these steps to the people who use it</h3>
        <Steps steps={done.steps} />
      </Modal>
    );

  return (
    <Modal
      title={`Move ${app.name} behind Posterra`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={run} disabled={busy || !owner.trim() || !chosen.length}>
            {busy ? "Issuing…" : "Issue key"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <p className="small">
        Posterra issues a gateway key for the {app.people || ""} {app.people === 1 ? "person" : "people"} using {app.name}. Their calls then count against a
        budget, follow your model aliases, and are kept in the legal record.
      </p>
      <div className="form-grid">
        <Field label="Key for">
          <select
            value={ownerType}
            onChange={(e) => {
              setOwnerType(e.target.value as typeof ownerType);
              setOwner("");
            }}
          >
            <option value="workspace">A workspace (shared)</option>
            <option value="service">A team or tool</option>
            <option value="user">One person</option>
          </select>
        </Field>
        <Field label={ownerType === "workspace" ? "Workspace" : ownerType === "user" ? "Username" : "Name"}>
          {ownerType === "workspace" ? (
            <select value={owner} onChange={(e) => setOwner(e.target.value)}>
              <option value="">Choose…</option>
              {(teams.data ?? []).map((t) => (
                <option key={t.workspace} value={t.workspace}>
                  {t.workspace}
                </option>
              ))}
            </select>
          ) : (
            <input value={owner} onChange={(e) => setOwner(e.target.value)} placeholder={ownerType === "user" ? "dana" : "data-science-team"} />
          )}
        </Field>
        <div className="full">
          <Field label="Models it can use" hint="Posterra aliases. People ask for these names instead of the vendor's.">
            <div className="checks">
              {names.map((n) => (
                <label key={n}>
                  <input
                    type="checkbox"
                    checked={chosen.includes(n)}
                    onChange={(e) => setModels(e.target.checked ? [...chosen, n] : chosen.filter((x) => x !== n))}
                  />
                  <span className="chip chip-alias">{n}</span>
                </label>
              ))}
            </div>
          </Field>
        </div>
        <Field label="Budget (USD)" hint="0 for no budget.">
          <input type="number" min="0" value={budget} onChange={(e) => setBudget(e.target.value)} />
        </Field>
        <Field label="Budget period">
          <select value={duration} onChange={(e) => setDuration(e.target.value)}>
            <option value="1d">Daily</option>
            <option value="7d">Weekly</option>
            <option value="30d">Monthly</option>
          </select>
        </Field>
        <Field label="Expires">
          <select value={expires} onChange={(e) => setExpires(e.target.value)}>
            <option value="30">In 30 days</option>
            <option value="90">In 90 days</option>
            <option value="365">In a year</option>
            <option value="">Never</option>
          </select>
        </Field>
      </div>
    </Modal>
  );
}

function Block({
  app,
  connections,
  onClose,
  onDone,
}: {
  app: EstateApp;
  connections: EstateOverview["entra_connections"];
  onClose: () => void;
  onDone: (t: string) => void;
}) {
  const usable = connections.filter((c) => c.can_block);
  const [reason, setReason] = useState("");
  const [conn, setConn] = useState(app.entra_apps.length && usable.length ? usable[0].id : "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    setError("");
    try {
      const r = await api.post<EstateApp & { entra_results: { entra_app: string; ok: boolean; message: string }[] }>(`/api/estate/apps/${app.id}/block`, {
        reason,
        connection_id: conn,
      });
      const failed = r.entra_results.filter((x) => !x.ok);
      if (failed.length) setError(`${app.name} is marked blocked, but Entra ID didn't change: ${failed.map((x) => x.message).join(" ")}`);
      else onDone(conn ? `${app.name} blocked, and its sign-in is off in Entra ID.` : `${app.name} marked blocked.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title={`Block ${app.name}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="danger" onClick={run} disabled={busy}>
            {busy ? "Blocking…" : "Block"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="form-grid">
        <div className="full">
          <Field label="Why" hint="Kept in the app's notes and the audit log.">
            <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Records customer calls without consent" />
          </Field>
        </div>
        {app.entra_apps.length > 0 && (
          <div className="full">
            <Field
              label="Also turn off sign-in in Entra ID"
              hint={
                usable.length
                  ? "Nobody can sign in to it with a company account until you allow it again in Entra ID."
                  : "To do this from Posterra, allow changes on an Entra ID connection and approve its Turn off an enterprise app's sign-in action (needs Application.ReadWrite.All)."
              }
            >
              <select value={conn} onChange={(e) => setConn(e.target.value)} disabled={!usable.length}>
                <option value="">No, only mark it blocked in Posterra</option>
                {usable.map((c) => (
                  <option key={c.id} value={c.id}>
                    Yes, through {c.name}
                  </option>
                ))}
              </select>
            </Field>
          </div>
        )}
        {app.entra_apps.length === 0 && (
          <p className="full muted small">
            It wasn't found in Entra ID, so Posterra can't turn it off there.{" "}
            {app.domains.length ? `Block ${app.domains.join(", ")} on your proxy or firewall.` : "Block it on your proxy or firewall."}
          </p>
        )}
      </div>
    </Modal>
  );
}
