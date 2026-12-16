// Key governance: every gateway key checked against the key policy (expiry,
// rotation, unused keys, one identity per agent), and leaked keys found in
// prompts or reported by a secret scanner.
import { useState } from "react";
import { api, type KeyFinding, type KeyFindingCode, type KeyGovernance as Data, type KeyHygieneRow, type KeyPolicy } from "../api";
import type { PageId } from "../App";
import { Alert, Badge, Button, Card, Empty, Field, Modal, PageHeader, useLoad, when } from "../ui";

const KIND: Record<KeyHygieneRow["kind"], string> = { user: "Person", workspace: "Workspace", service: "Service", agent: "Agent" };
const TONE: Record<KeyFinding["severity"], "bad" | "warn" | "info" | "muted"> = { critical: "bad", high: "bad", medium: "warn", low: "muted" };
const FILTERS: (KeyFindingCode | "attention" | "all")[] = ["attention", "all"];

function day(iso: string | null) {
  return iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "–";
}

/** The Key governance page. */
export default function KeyGovernance({ go }: { go: (id: PageId, hash?: string) => void }) {
  const data = useLoad(() => api.get<Data>("/api/key-governance"), [], 60000);
  const [filter, setFilter] = useState<(typeof FILTERS)[number] | KeyFindingCode>("attention");
  const [open, setOpen] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [reporting, setReporting] = useState(false);
  const [note, setNote] = useState<{ tone: "ok" | "bad" | "info"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const d = data.data;

  const rows = (d?.keys ?? []).filter((k) =>
    filter === "all" ? true : filter === "attention" ? k.findings.length > 0 : k.findings.some((f) => f.code === filter),
  );
  const openLeaks = (d?.leaks ?? []).filter((l) => !l.resolved_at);

  const checkNow = async () => {
    setBusy(true);
    setNote(null);
    try {
      const r = await api.post<{ alerts: unknown[] }>("/api/key-governance/check");
      setNote({
        tone: "info",
        text: r.alerts.length ? `Sent ${r.alerts.length} alert${r.alerts.length === 1 ? "" : "s"}.` : "Scanned new prompts. Nothing new to alert on.",
      });
      data.reload();
    } catch (e) {
      setNote({ tone: "bad", text: (e as Error).message });
    }
    setBusy(false);
  };
  const extend = async (k: KeyHygieneRow, days: number) => {
    const frozen = k.findings.some((f) => f.code === "frozen");
    try {
      await api.patch(`/api/keys/${k.record_id}`, { expires_in_days: days });
      setNote({
        tone: "ok",
        text: `${k.name} ${frozen ? "restarted" : "extended"}: it now expires on ${day(new Date(Date.now() + days * 86400000).toISOString())}. Its owner keeps using the same key.`,
      });
      data.reload();
    } catch (e) {
      setNote({ tone: "bad", text: (e as Error).message });
    }
  };
  const resolve = async (id: number) => {
    try {
      await api.post(`/api/key-governance/leaks/${id}/resolve`);
      data.reload();
    } catch (e) {
      setNote({ tone: "bad", text: (e as Error).message });
    }
  };

  return (
    <div className="stack">
      <PageHeader
        title="Key governance"
        lead="Every gateway key checked against your key policy: keys that expire soon or have expired and are frozen until you restart them, keys that sit unused, or are shared between agents or borrowed from a person. Posterra also looks for keys pasted into prompts and answers, takes reports from secret scanners, and blocks a leaked key at once."
        actions={
          <>
            <Button onClick={checkNow} disabled={busy || !d}>
              {busy ? "Scanning…" : "Scan now"}
            </Button>
            <Button onClick={() => setReporting(true)} disabled={!d}>
              Report a leaked key
            </Button>
            <Button variant="primary" onClick={() => setEditing(true)} disabled={!d}>
              Key policy
            </Button>
          </>
        }
      />
      <Alert>{data.error}</Alert>
      {note && <Alert tone={note.tone}>{note.text}</Alert>}

      {d && (
        <div className="grid grid-4">
          <Card className="kpi">
            <div className="kpi-label">Live keys</div>
            <div className="kpi-value num">{d.totals.keys}</div>
            <div className="muted small">{d.totals.clean} with nothing to fix</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Need attention</div>
            <div className="kpi-value num">{d.totals.needs_attention}</div>
            <div className="muted small">
              {d.totals.by_finding.frozen} frozen, {d.totals.by_finding.expiring} expiring soon
            </div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Leaked keys</div>
            <div className={`kpi-value num ${d.totals.open_leaks ? "text-bad" : ""}`}>{d.totals.open_leaks}</div>
            <div className="muted small">{d.policy.auto_block_leaked ? "Blocked as soon as found" : "Alerted, not blocked"}</div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Agents with their own key</div>
            <div className="kpi-value num">{d.totals.agents_with_own_key}</div>
            <div className="muted small">
              {d.totals.by_finding.shared_by_agents + d.totals.by_finding.person_key_in_agent} key
              {d.totals.by_finding.shared_by_agents + d.totals.by_finding.person_key_in_agent === 1 ? "" : "s"} shared or borrowed
            </div>
          </Card>
        </div>
      )}

      {d && openLeaks.length > 0 && (
        <Card className="flush" title="Leaked keys">
          <ul className="ways">
            {openLeaks.map((l) => (
              <li key={l.id} style={{ gridTemplateColumns: "minmax(0, 1fr) auto" }}>
                <div className="ways-text">
                  <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                    <strong>{l.key_name}</strong>
                    <Badge tone={l.action === "blocked" ? "warn" : "bad"}>{l.action === "blocked" ? "Blocked" : "Still working"}</Badge>
                  </div>
                  <div className="small">
                    {l.found_in === "prompt" ? `Found in a prompt or answer (prompt record ${l.where})` : `Reported by ${l.reported_by}: ${l.where}`},{" "}
                    {when(l.found_at)}.
                  </div>
                  <div className="muted small">Rotate the key on the Gateway page to give its owner a new one. That closes this leak.</div>
                </div>
                <div className="ways-actions">
                  <Button onClick={() => go("gateway", "#keys")}>Rotate</Button>
                  <Button variant="ghost" onClick={() => resolve(l.id)}>
                    Mark handled
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        </Card>
      )}

      {d && (
        <Card
          className="flush"
          title="Keys"
          actions={
            <select value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)} style={{ width: "auto" }} aria-label="Show">
              <option value="attention">Needing attention ({d.totals.needs_attention})</option>
              <option value="all">All keys ({d.totals.keys})</option>
              {(Object.keys(d.findings) as KeyFindingCode[])
                .filter((c) => d.totals.by_finding[c])
                .map((c) => (
                  <option key={c} value={c}>
                    {d.findings[c]} ({d.totals.by_finding[c]})
                  </option>
                ))}
            </select>
          }
        >
          {rows.length === 0 ? (
            <Empty>{filter === "attention" ? "Every key meets the policy." : "No keys."}</Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Key</th>
                    <th>Findings</th>
                    <th>Last used</th>
                    <th>Expires</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((k) => (
                    <tr key={k.id} onClick={() => setOpen(open === k.id ? null : k.id)} style={{ cursor: "pointer", verticalAlign: "top" }}>
                      <td>
                        <strong>{k.name}</strong>
                        <div className="muted small">
                          {KIND[k.kind]}: {k.owner}
                          {k.key_hint && <span style={{ whiteSpace: "nowrap" }}> · {k.key_hint}</span>}
                          {k.blocked ? " · blocked" : ""}
                        </div>
                      </td>
                      <td>
                        {k.findings.length === 0 ? (
                          <Badge tone="ok">Meets the policy</Badge>
                        ) : (
                          <div className="stack" style={{ gap: 6 }}>
                            <div className="row" style={{ gap: 6, flexWrap: "wrap" }}>
                              {k.findings.map((f) => (
                                <Badge key={f.code} tone={TONE[f.severity]}>
                                  {f.label}
                                </Badge>
                              ))}
                            </div>
                            {open === k.id || k.findings.length === 1 ? (
                              k.findings.map((f) => (
                                <div key={f.code} className="muted small">
                                  {f.detail}
                                </div>
                              ))
                            ) : (
                              <div className="muted small">{k.findings[0].detail} Click for more.</div>
                            )}
                          </div>
                        )}
                      </td>
                      <td className="small">
                        {k.last_used ? when(k.last_used) : "Never"}
                        {k.calls_30d > 0 && <div className="muted">{k.calls_30d.toLocaleString()} calls in 30 days</div>}
                      </td>
                      <td className="small" style={{ whiteSpace: "nowrap" }}>
                        <span style={{ whiteSpace: "nowrap" }}>{k.kind === "agent" ? <span className="muted">With the agent</span> : day(k.expires_at)}</span>
                      </td>
                      <td className="actions-cell" onClick={(e) => e.stopPropagation()}>
                        {k.kind !== "agent" && k.findings.some((f) => f.code === "frozen" || f.code === "expiring") && (
                          <Button
                            variant={k.findings.some((f) => f.code === "frozen") ? "primary" : "ghost"}
                            onClick={() => extend(k, Math.min(90, d.policy.require_expiry ? d.policy.max_expiry_days : 90))}
                            title="Give it a new expiry, 90 days from today. The owner keeps the same key."
                          >
                            {k.findings.some((f) => f.code === "frozen") ? "Restart" : "Extend"}
                          </Button>
                        )}
                        {k.findings.length > 0 && (
                          <Button
                            variant="ghost"
                            onClick={() => go("gateway", "#keys")}
                            title="Change its models, budget, limits or expiry, rotate it, or revoke it."
                          >
                            Change
                          </Button>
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

      {d && (
        <Card title="Key policy">
          <ul className="small" style={{ margin: 0, paddingLeft: 18, lineHeight: 1.8 }}>
            <li>
              {d.policy.max_age_days
                ? `Replace every key with a new secret at least every ${d.policy.max_age_days} days.`
                : "Keys are kept and changed in place: owners keep the same key. Only a leaked key gets a new secret."}
            </li>
            <li>
              {d.policy.require_expiry
                ? `New person, workspace and service keys must expire within ${d.policy.max_expiry_days} days.`
                : "New keys may be issued without an expiry date."}
            </li>
            <li>
              Warn {d.policy.warn_days} days before a key expires. An expired key is frozen, not deleted: calls are refused until an admin restarts it with a
              new expiry, changes it, or revokes it.
            </li>
            <li>{d.policy.idle_days ? `Flag keys with no calls for ${d.policy.idle_days} days.` : "Unused keys aren't flagged."}</li>
            <li>
              {d.policy.scan_prompts ? "Look for keys pasted into prompts and answers" : "Prompts aren't scanned for keys"}
              {d.policy.auto_block_leaked ? ", and block a leaked key at once." : ". Leaked keys are alerted, not blocked."}
            </li>
          </ul>
        </Card>
      )}

      {editing && d && (
        <PolicyDialog
          policy={d.policy}
          onClose={() => setEditing(false)}
          onDone={() => {
            setEditing(false);
            data.reload();
          }}
        />
      )}
      {reporting && (
        <ReportDialog
          onClose={() => setReporting(false)}
          onDone={(text) => {
            setReporting(false);
            setNote({ tone: "ok", text });
            data.reload();
          }}
        />
      )}
    </div>
  );
}

function PolicyDialog({ policy, onClose, onDone }: { policy: KeyPolicy; onClose: () => void; onDone: () => void }) {
  const [p, setP] = useState(policy);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const num = (k: keyof KeyPolicy) => (e: React.ChangeEvent<HTMLInputElement>) => setP({ ...p, [k]: Number(e.target.value) });
  const flag = (k: keyof KeyPolicy) => (e: React.ChangeEvent<HTMLInputElement>) => setP({ ...p, [k]: e.target.checked });
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await api.put("/api/key-governance/policy", p);
      onDone();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Key policy"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} disabled={busy}>
            {busy ? "Saving…" : "Save"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="form-grid">
        <Field label="Replace keys with a new secret every (days)" hint="0 = never: keys are kept and changed in place">
          <input type="number" min={0} value={p.max_age_days} onChange={num("max_age_days")} />
        </Field>
        <Field label="Warn before expiry (days)">
          <input type="number" min={1} value={p.warn_days} onChange={num("warn_days")} />
        </Field>
      </div>
      <div className="form-grid">
        <Field label="Flag keys unused for (days)" hint="0 to never flag">
          <input type="number" min={0} value={p.idle_days} onChange={num("idle_days")} />
        </Field>
        <Field label="Longest expiry for new keys (days)">
          <input type="number" min={1} value={p.max_expiry_days} onChange={num("max_expiry_days")} disabled={!p.require_expiry} />
        </Field>
      </div>
      <div className="stack" style={{ gap: 8 }}>
        <label className="checks small" style={{ flexWrap: "nowrap", alignItems: "center" }}>
          <input type="checkbox" checked={p.require_expiry} onChange={flag("require_expiry")} />
          New person, workspace and service keys must have an expiry date
        </label>
        <label className="checks small" style={{ flexWrap: "nowrap", alignItems: "center" }}>
          <input type="checkbox" checked={p.scan_prompts} onChange={flag("scan_prompts")} />
          Look for gateway keys pasted into prompts and answers
        </label>
        <label className="checks small" style={{ flexWrap: "nowrap", alignItems: "center" }}>
          <input type="checkbox" checked={p.auto_block_leaked} onChange={flag("auto_block_leaked")} />
          Block a leaked key as soon as it is found
        </label>
      </div>
    </Modal>
  );
}

function ReportDialog({ onClose, onDone }: { onClose: () => void; onDone: (text: string) => void }) {
  const [key, setKey] = useState("");
  const [where, setWhere] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    setError("");
    const v = key.trim();
    try {
      const r = await api.post<{ key_name: string; action: string }>("/api/key-governance/leaks/report", {
        ...(/^[0-9a-f]{64}$/.test(v) ? { key_sha256: v } : { key: v }),
        where,
      });
      onDone(`${r.key_name} is recorded as leaked${r.action === "blocked" ? " and is now blocked" : ""}. Rotate it to give its owner a new key.`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Report a leaked key"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="danger" onClick={save} disabled={busy || !key.trim()}>
            {busy ? "Checking…" : "Report"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <Field label="The key, or its SHA-256" hint="Posterra hashes it and compares it with the keys it issued. The key itself isn't stored.">
        <input type="password" value={key} onChange={(e) => setKey(e.target.value)} autoComplete="off" />
      </Field>
      <Field label="Where it was found" hint="A repository and file, a ticket, a chat">
        <input value={where} onChange={(e) => setWhere(e.target.value)} />
      </Field>
    </Modal>
  );
}
