// Central key management: every gateway key
// (people, workspaces, services, agents), workspace budgets, and the price
// local models count at.
import { useEffect, useState } from "react";
import {
  type AliasEntry,
  api,
  type IssuedKey,
  type KeyActivity,
  type KeyEntry,
  type KeyKind,
  type Me,
  type TeamEntry,
  type UserEntry,
} from "../api";
import { Alert, Badge, Button, Card, Copy, Empty, Field, Meter, Modal, statusTone, tokens, useLoad, usd, when } from "../ui";
import { AliasChecks, PERIODS } from "./KeyRequests";

const KIND_LABEL: Record<KeyKind, string> = { user: "Person", workspace: "Workspace", service: "Service", agent: "Agent" };

function period(d: string) {
  return PERIODS.find(([v]) => v === d)?.[1].toLowerCase() ?? `per ${d}`;
}

/** Gateway keys: issue, change, rotate and revoke them, set workspace budgets, and see each key's activity. */
export default function Keys({ keyRequests = 0, openApprovals }: { keyRequests?: number; openApprovals?: () => void } = {}) {
  const keys = useLoad(() => api.get<{ keys: KeyEntry[]; gateway_error: string; checked_at?: string }>("/api/keys"), [], 20000);
  const aliases = useLoad(() => api.get<{ aliases: AliasEntry[] }>("/api/gateway"));
  const me = useLoad(() => api.get<Me>("/api/me"));
  const [kind, setKind] = useState<"all" | KeyKind>("all");
  const teams = useLoad(() => api.get<TeamEntry[]>("/api/keys/teams"), [], 60000);
  const [attention, setAttention] = useState(false);
  const issues = (k: KeyEntry) => {
    const labels = new Set((k.access_reasons ?? []).map(r => r.replaceAll("_", " ")));
    if (k.status === "blocked") labels.add("blocked");
    if (k.budget_usd && k.spend_usd != null && k.spend_usd >= k.budget_usd) labels.add("key budget exhausted");
    else if (k.budget_usd && k.spend_usd != null && k.spend_usd >= k.budget_usd * 0.8) labels.add("budget above 80%");
    if (k.expires_at && Date.parse(k.expires_at) < Date.now() + 7 * 86400000) labels.add(Date.parse(k.expires_at) <= Date.now() ? "expired" : "expires within 7 days");
    const team = teams.data?.find(t => t.workspace === k.workspace);
    if (team?.budget_usd && team.spend_usd != null && team.spend_usd >= team.budget_usd) labels.add("workspace budget exhausted");
    return [...labels];
  };
  const [q, setQ] = useState("");
  const [issuing, setIssuing] = useState(false);
  const [editing, setEditing] = useState<KeyEntry | null>(null);
  const [rotating, setRotating] = useState<KeyEntry | null>(null);
  const [activity, setActivity] = useState<KeyEntry | null>(null);
  const [shown, setShown] = useState<IssuedKey | null>(null);
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);

  const aliasNames = (aliases.data?.aliases ?? []).map((a) => a.name);
  const rows = (keys.data?.keys ?? []).filter(
    (k) =>
      (!attention || issues(k).length > 0) &&
      (kind === "all" || k.kind === kind) &&
      (!q || [k.owner, k.name, k.workspace, k.key_alias, ...k.models].join(" ").toLowerCase().includes(q.toLowerCase())),
  );

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setMessage(null);
    try {
      await fn();
      setMessage({ tone: "ok", text: ok });
      keys.reload();
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    }
  };

  return (
    <div className="stack">
      <Alert>{keys.error}</Alert>
      {keys.data && !keys.data.gateway_error && keys.data.keys.some(k => k.spend_usd == null) && <Alert>Gateway spend is unavailable for some keys.</Alert>}
      {keys.data?.checked_at && <small>Key usage checked {when(keys.data.checked_at)}</small>}
      {keys.data?.gateway_error && <Alert>We couldn't read usage from the gateway: {keys.data.gateway_error}</Alert>}
      {message && <Alert tone={message.tone}>{message.text}</Alert>}
      {keyRequests > 0 && (
        <Alert tone="info">
          {keyRequests === 1 ? "A developer is" : `${keyRequests} developers are`} waiting for a coding-tools key.{" "}
          <a
            href="/approvals#key-requests"
            onClick={(e) => {
              if (!openApprovals) return;
              e.preventDefault();
              openApprovals();
            }}
          >
            Decide on Approvals
          </a>
        </Alert>
      )}
      <Card
        className="flush"
        title="Keys"
        actions={
          <>
            <label><input type="checkbox" checked={attention} onChange={e => setAttention(e.target.checked)} /> Needs attention</label>
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search owner, alias…" style={{ width: 200 }} aria-label="Search keys" />
            <select value={kind} onChange={(e) => setKind(e.target.value as typeof kind)} style={{ width: "auto" }} aria-label="Key type">
              <option value="all">All keys</option>
              <option value="user">People</option>
              <option value="workspace">Workspaces</option>
              <option value="service">Services</option>
              <option value="agent">Agents</option>
            </select>
            <Button variant="primary" onClick={() => setIssuing(true)} disabled={!aliasNames.length}>
              Issue a key
            </Button>
          </>
        }
      >
        {keys.data && rows.length === 0 && (
          <Empty>{keys.data.keys.length ? "No keys match." : "No keys yet. Issue one for a person, a workspace or a service. Agents get theirs when they are published."}</Empty>
        )}
        {rows.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Owner</th>
                  <th>Can use</th>
                  <th>Spend</th>
                  <th>Limits</th>
                  <th>Status</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rows.map((k) => (
                  <tr key={k.id}>
                    <td>
                      <strong>{k.kind === "agent" ? k.name : k.owner}</strong>
                      <div className="muted small">
                        {KIND_LABEL[k.kind]}
                        {k.kind !== "agent" && k.name && ` · ${k.name}`}
                        {k.kind === "agent" && ` · ${k.owner}`}
                        {k.workspace && k.kind !== "workspace" && ` · ${k.workspace}`}
                      </div>
                      <div className="mono small muted">{k.key_hint || k.key_alias}</div>
                    </td>
                    <td>
                      <span className="row" style={{ gap: 4 }}>
                        {k.models.map((m) => (
                          <span key={m} className="chip chip-alias">
                            {m}
                          </span>
                        ))}
                      </span>
                    </td>
                    <td>
                      {k.spend_usd == null ? "Unavailable" : k.budget_usd ? (
                        <button className="btn ghost" disabled={["revoked","retiring"].includes(k.status)} onClick={() => setEditing(k)}><Meter value={k.spend_usd} max={k.budget_usd} label={`${usd(k.spend_usd)} of ${usd(k.budget_usd)}`} /></button>
                      ) : (
                        <span className="num">{usd(k.spend_usd)}</span>
                      )}
                      <div className="muted small">{k.budget_usd ? `${period(k.budget_duration)} budget` : "No budget"}</div>
                    </td>
                    <td className="small">
                      {k.rpm_limit ? `${k.rpm_limit} req/min` : "No request limit"}
                      <br />
                      {k.tpm_limit ? `${tokens(k.tpm_limit)} tokens/min` : "No token limit"}
                    </td>
                    <td>
                      {(k.status !== "active" || !issues(k).length) && <Badge tone={statusTone(k.status)}>{k.status}</Badge>}
                      {issues(k).map(reason => <div key={reason}><Badge tone="warn">{reason}</Badge></div>)}
                      {issues(k).includes("workspace budget exhausted") && <a href={`#workspace-budget-${encodeURIComponent(k.workspace)}`} onClick={e => { e.preventDefault(); document.getElementById(`workspace-budget-${k.workspace}`)?.scrollIntoView({block:"center"}); }}>View workspace budget</a>}
                      {k.budget_resets_at && <small>Resets {when(k.budget_resets_at)}</small>}
                      <div className="muted small">
                        {k.status === "retiring" && k.revoke_at && `stops ${when(k.revoke_at)}`}
                        {k.status === "frozen" && k.expires_at && `expired ${new Date(k.expires_at).toLocaleDateString()}, calls refused`}
                        {k.status !== "retiring" && k.status !== "frozen" && k.expires_at && `expires ${new Date(k.expires_at).toLocaleDateString()}`}
                      </div>
                    </td>
                    <td className="actions-cell">
                      {k.status === "frozen" && (
                        <Button variant="primary" onClick={() => setEditing(k)} title="Extend its expiry. The owner keeps the same key and it works again.">
                          Restart
                        </Button>
                      )}
                      {(k.status === "active" || k.status === "blocked" || k.status === "frozen") && (
                        <>
                          <Button variant="ghost" onClick={() => setEditing(k)} title="Change models, budget and limits. The owner keeps the same key.">
                            {issues(k).includes("key budget exhausted") ? "Increase budget" : "Edit"}
                          </Button>
                          <Button variant="ghost" onClick={() => setRotating(k)}>
                            Rotate
                          </Button>
                          {k.status !== "frozen" && (
                            <Button
                              variant="ghost"
                              onClick={() => act(() => api.patch(`/api/keys/${k.id}`, { blocked: k.status !== "blocked" }), k.status === "blocked" ? "Key unblocked." : "Key blocked. Its calls are refused until you unblock it.")}
                            >
                              {k.status === "blocked" ? "Unblock" : "Block"}
                            </Button>
                          )}
                        </>
                      )}
                      <Button variant="ghost" onClick={() => setActivity(k)}>
                        Activity
                      </Button>
                      {k.can_revoke && k.status !== "revoked" && k.status !== "retiring" && (
                        <Button
                          variant="danger"
                          onClick={() => window.confirm(`Revoke this key for ${k.owner}? It stops working at once and cannot be restored.`) && act(() => api.post(`/api/keys/${k.id}/revoke`), "Key revoked.")}
                        >
                          Revoke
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

      <Teams aliasNames={aliasNames} teams={teams} />
      <Pricing />

      {issuing && (
        <IssueKey
          aliasNames={aliasNames}
          onClose={() => setIssuing(false)}
          onDone={(k) => {
            setIssuing(false);
            setShown(k);
            keys.reload();
          }}
        />
      )}
      {editing && (
        <EditKey
          k={editing}
          workspaceExhausted={issues(editing).includes("workspace budget exhausted")}
          aliasNames={aliasNames}
          onClose={() => setEditing(null)}
          onDone={(t) => {
            setEditing(null);
            setMessage({ tone: "ok", text: t });
            keys.reload();
          }}
        />
      )}
      {rotating && (
        <RotateKey
          k={rotating}
          onClose={() => setRotating(null)}
          onDone={(k, text) => {
            setRotating(null);
            if (k.key) setShown(k);
            else setMessage({ tone: "ok", text });
            keys.reload();
          }}
        />
      )}
      {activity && <Activity k={activity} onClose={() => setActivity(null)} />}
      {shown && <ShowOnce k={shown} gatewayUrl={me.data?.gateway_url ?? ""} onClose={() => setShown(null)} />}
    </div>
  );
}

function Limits({
  budget,
  setBudget,
  duration,
  setDuration,
  rpm,
  setRpm,
  tpm,
  setTpm,
}: {
  budget: string;
  setBudget: (v: string) => void;
  duration: string;
  setDuration: (v: string) => void;
  rpm: string;
  setRpm: (v: string) => void;
  tpm: string;
  setTpm: (v: string) => void;
}) {
  return (
    <>
      <Field label="Budget (US dollars)" hint="Leave empty for no budget. Cloud models count at their real price.">
        <input type="number" min="0" step="1" value={budget} onChange={(e) => setBudget(e.target.value)} placeholder="No budget" />
      </Field>
      <Field label="Budget period">
        <select value={duration} onChange={(e) => setDuration(e.target.value)}>
          {PERIODS.map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Requests per minute">
        <input type="number" min="0" value={rpm} onChange={(e) => setRpm(e.target.value)} placeholder="No limit" />
      </Field>
      <Field label="Tokens per minute">
        <input type="number" min="0" step="1000" value={tpm} onChange={(e) => setTpm(e.target.value)} placeholder="No limit" />
      </Field>
    </>
  );
}

function IssueKey({ aliasNames, onClose, onDone }: { aliasNames: string[]; onClose: () => void; onDone: (k: IssuedKey) => void }) {
  const users = useLoad(() => api.get<{ users: UserEntry[] }>("/api/users"));
  const teams = useLoad(() => api.get<TeamEntry[]>("/api/keys/teams"));
  const [ownerType, setOwnerType] = useState<"user" | "workspace" | "service">("user");
  const [owner, setOwner] = useState("");
  const [name, setName] = useState("");
  const [workspace, setWorkspace] = useState("");
  const [models, setModels] = useState<string[]>(aliasNames.includes("agent-default") ? ["agent-default"] : aliasNames.slice(0, 1));
  const [budget, setBudget] = useState("");
  const [duration, setDuration] = useState("30d");
  const [rpm, setRpm] = useState("");
  const [tpm, setTpm] = useState("");
  const [expires, setExpires] = useState("90");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const workspaces = (teams.data ?? []).map((t) => t.workspace);

  useEffect(() => {
    if (ownerType !== "user" || !owner) return;
    const u = users.data?.users.find((x) => x.username === owner.toLowerCase());
    if (u?.workspaces.length && !workspace) setWorkspace(u.workspaces[0]);
  }, [owner, ownerType, users.data, workspace]);

  const submit = async () => {
    setSaving(true);
    setError("");
    try {
      const k = await api.post<IssuedKey>("/api/keys", {
        owner_type: ownerType,
        owner: owner.trim(),
        name: name.trim(),
        workspace: ownerType === "workspace" ? owner : workspace,
        models,
        budget_usd: Number(budget || 0),
        budget_duration: duration,
        rpm_limit: Number(rpm || 0),
        tpm_limit: Number(tpm || 0),
        expires_in_days: expires ? Number(expires) : null,
      });
      onDone(k);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      title="Issue a key"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={submit} disabled={saving || !owner.trim() || !models.length}>
            {saving ? "Issuing…" : "Issue key"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="form-grid">
        <Field label="For">
          <select
            value={ownerType}
            onChange={(e) => {
              setOwnerType(e.target.value as typeof ownerType);
              setOwner("");
            }}
          >
            <option value="user">A person</option>
            <option value="workspace">A workspace (shared)</option>
            <option value="service">A service or app</option>
          </select>
        </Field>
        <Field label={ownerType === "user" ? "Username" : ownerType === "workspace" ? "Workspace" : "Service name"}>
          {ownerType === "workspace" ? (
            <select value={owner} onChange={(e) => setOwner(e.target.value)}>
              <option value="">Choose…</option>
              {workspaces.map((w) => (
                <option key={w} value={w}>
                  {w}
                </option>
              ))}
            </select>
          ) : (
            <>
              <input list={ownerType === "user" ? "posterra-users" : undefined} value={owner} onChange={(e) => setOwner(e.target.value)} placeholder={ownerType === "user" ? "dana" : "billing-bot"} autoFocus />
              <datalist id="posterra-users">
                {(users.data?.users ?? []).map((u) => (
                  <option key={u.id} value={u.username}>
                    {[u.first_name, u.last_name].filter(Boolean).join(" ")}
                  </option>
                ))}
              </datalist>
            </>
          )}
        </Field>
        <Field label="Key name" hint="So the owner can tell keys apart, for example laptop or ci.">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="default" />
        </Field>
        {ownerType !== "workspace" && (
          <Field label="Count spend against workspace (optional)" hint="The workspace budget also applies.">
            <select value={workspace} onChange={(e) => setWorkspace(e.target.value)}>
              <option value="">None</option>
              {workspaces.map((w) => (
                <option key={w} value={w}>
                  {w}
                </option>
              ))}
            </select>
          </Field>
        )}
        <div className="full">
          <Field label="Aliases this key can use">
            <AliasChecks all={aliasNames} value={models} onChange={setModels} />
          </Field>
        </div>
        <Limits budget={budget} setBudget={setBudget} duration={duration} setDuration={setDuration} rpm={rpm} setRpm={setRpm} tpm={tpm} setTpm={setTpm} />
        <Field label="Expires">
          <select value={expires} onChange={(e) => setExpires(e.target.value)}>
            <option value="7">In 7 days</option>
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

function EditKey({ k, workspaceExhausted, aliasNames, onClose, onDone }: { k: KeyEntry; workspaceExhausted: boolean; aliasNames: string[]; onClose: () => void; onDone: (t: string) => void }) {
  const [models, setModels] = useState(k.models);
  const [budget, setBudget] = useState(k.budget_usd ? String(k.budget_usd) : "");
  const [duration, setDuration] = useState(k.budget_duration || "30d");
  const [rpm, setRpm] = useState(k.rpm_limit ? String(k.rpm_limit) : "");
  const [tpm, setTpm] = useState(k.tpm_limit ? String(k.tpm_limit) : "");
  const frozen = k.status === "frozen";
  const [extend, setExtend] = useState(frozen ? "90" : "");
  const [error, setError] = useState("");
  const save = async () => {
    try {
      await api.patch(`/api/keys/${k.id}`, {
        models,
        budget_usd: Number(budget || 0),
        budget_duration: duration,
        rpm_limit: Number(rpm || 0),
        tpm_limit: Number(tpm || 0),
        ...(extend ? { expires_in_days: Number(extend) } : {}),
      });
      const who = k.kind === "agent" ? k.name : k.owner;
      onDone(frozen && extend ? `Key for ${who} restarted. It works again, with the same secret.` : `Key for ${who} updated.`);
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const all = Array.from(new Set([...aliasNames, ...k.models]));
  return (
    <Modal
      title={`${frozen ? "Restart key" : "Key"} for ${k.kind === "agent" ? k.name : k.owner}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save} disabled={!models.length || (frozen && !extend)}>
            {frozen ? "Restart" : "Save"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <section aria-label="Change preview">
        <strong>After saving</strong>
        {workspaceExhausted && <div>The workspace budget is exhausted. Changing this key alone will not restore access.</div>}
        {k.access_reasons?.includes("blocked") && <div>The manual block remains in effect.</div>}
        <div>Models added: {models.filter(m => !k.models.includes(m)).join(", ") || "None"} · Removed: {k.models.filter(m => !models.includes(m)).join(", ") || "None"}</div>
        <div>{Number(budget) > 0 ? k.spend_usd == null ? "Remaining allowance unavailable" : `${usd(Math.max(0, Number(budget) - k.spend_usd))} remaining based on current spend` : "No key budget limit"}</div>
        <div>Expiry: {extend ? new Date(Date.now() + Number(extend) * 86400000).toLocaleDateString() : k.expires_at ? when(k.expires_at) : "None"}</div>
      </section>
      <p className="small muted" style={{ marginTop: 0 }}>
        {frozen
          ? "This key expired and is frozen: the gateway refuses its calls. Give it a new expiry to restart it. Its owner keeps using the same key."
          : "Changes apply to this key straight away. Its owner keeps using the same key: nothing to hand out again."}
      </p>
      <div className="form-grid">
        <div className="full">
          <Field label="Aliases this key can use">
            <AliasChecks all={all} value={models} onChange={setModels} />
          </Field>
        </div>
        <Limits budget={budget} setBudget={setBudget} duration={duration} setDuration={setDuration} rpm={rpm} setRpm={setRpm} tpm={tpm} setTpm={setTpm} />
        {k.kind !== "agent" && (
          <Field label="Expiry" hint={k.expires_at ? `Now ${new Date(k.expires_at).toLocaleDateString()}` : "Never expires now"}>
            <select value={extend} onChange={(e) => setExtend(e.target.value)}>
              {!frozen && <option value="">Keep</option>}
              <option value="30">30 days from today</option>
              <option value="90">90 days from today</option>
              <option value="365">A year from today</option>
            </select>
          </Field>
        )}
      </div>
    </Modal>
  );
}

function RotateKey({ k, onClose, onDone }: { k: KeyEntry; onClose: () => void; onDone: (k: IssuedKey, text: string) => void }) {
  const [grace, setGrace] = useState(k.kind === "agent" ? "5" : "60");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true);
    try {
      const r = await api.post<IssuedKey>(`/api/keys/${k.id}/rotate`, { grace_minutes: Number(grace) });
      onDone(r, r.message ?? "Key rotated.");
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <Modal
      title={`Rotate key for ${k.kind === "agent" ? k.name : k.owner}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={go} disabled={busy}>
            Rotate
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <p style={{ marginTop: 0 }}>
        {k.kind === "agent"
          ? "The agent gets a new key right away (it fetches its key on every run, so nothing changes in Studio)."
          : "A new key with the same aliases, budget and limits is issued and shown once. Give it to the owner."}
      </p>
      <Field label="Keep the old key working for">
        <select value={grace} onChange={(e) => setGrace(e.target.value)}>
          <option value="0">No time (stop it now)</option>
          <option value="5">5 minutes</option>
          <option value="60">1 hour</option>
          <option value="1440">1 day</option>
          <option value="10080">7 days</option>
        </select>
      </Field>
    </Modal>
  );
}

function ShowOnce({ k, gatewayUrl, onClose }: { k: IssuedKey; gatewayUrl: string; onClose: () => void }) {
  const alias = k.models[0] ?? "agent-default";
  const curl = `curl ${gatewayUrl || "https://gateway"}/v1/chat/completions \\\n  -H "Authorization: Bearer ${k.key}" \\\n  -H "Content-Type: application/json" \\\n  -d '{"model": "${alias}", "messages": [{"role": "user", "content": "Hello"}]}'`;
  return (
    <Modal title="Copy this key now" onClose={onClose} footer={<Button variant="primary" onClick={onClose}>Done</Button>}>
      <Alert tone="info">This is the only time the key is shown. Posterra keeps only a fingerprint of it. If it is lost, rotate it.</Alert>
      <div className="row" style={{ marginBottom: 14 }}>
        <code className="mono" style={{ flex: 1, wordBreak: "break-all", padding: 8, background: "hsl(var(--muted))", borderRadius: 6 }}>
          {k.key}
        </code>
        <Copy text={k.key} />
      </div>
      <Field label="Try it (OpenAI-compatible)">
        <pre className="mono small" style={{ whiteSpace: "pre-wrap", margin: 0, padding: 8, background: "hsl(var(--muted))", borderRadius: 6 }}>
          {curl}
        </pre>
      </Field>
      <div style={{ marginTop: 8 }}>
        <Copy text={curl} label="Copy example" />
      </div>
    </Modal>
  );
}

function Activity({ k, onClose }: { k: KeyEntry; onClose: () => void }) {
  const { data, error } = useLoad(() => api.get<KeyActivity>(`/api/keys/${k.id}/activity`));
  return (
    <Modal title={`Activity: ${k.kind === "agent" ? k.name : `${k.owner} (${k.name})`}`} onClose={onClose}>
      <Alert>{error || data?.error}</Alert>
      <h3 className="small">Admin changes</h3>
      {data && data.history.length === 0 && <p className="muted small">None recorded.</p>}
      {data?.history.map((h, i) => (
        <div key={i} className="small" style={{ marginBottom: 4 }}>
          <span className="muted">{when(h.at)}</span> {h.actor} · <strong>{h.action.replace("keys.", "")}</strong>
          {h.outcome !== "ok" && <Badge tone="bad">failed</Badge>}
        </div>
      ))}
      <h3 className="small">Recent calls</h3>
      {data && data.calls.length === 0 && <p className="muted small">No calls yet.</p>}
      {data && data.calls.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>When</th>
              <th>Alias</th>
              <th>Tokens</th>
              <th>Cost</th>
            </tr>
          </thead>
          <tbody>
            {data.calls.map((c, i) => (
              <tr key={i}>
                <td className="small">{when(c.at)}</td>
                <td>
                  <span className="chip chip-alias">{c.alias}</span>
                </td>
                <td className="num">{c.tokens}</td>
                <td className="num">{usd(c.spend_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Modal>
  );
}

function Teams({ aliasNames, teams }: { aliasNames: string[]; teams: ReturnType<typeof useLoad<TeamEntry[]>> }) {
  const { data, error, reload } = teams;
  const [editing, setEditing] = useState<TeamEntry | null>(null);
  const [message, setMessage] = useState("");
  return (
    <Card className="flush" title="Workspace budgets">
      <div style={{ padding: "0 16px" }}>
        <Alert>{error}</Alert>
        <Alert tone="ok">{message}</Alert>
        <p className="muted small" style={{ marginTop: 0 }}>
          A cap across every key in a workspace: its people, shared keys and agents. Key budgets still apply inside it.
        </p>
      </div>
      {data && data.length === 0 && <Empty>No workspaces yet. Create them on the Users page.</Empty>}
      {data && data.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Workspace</th>
                <th>Can use</th>
                <th>Spend</th>
                <th>Limits</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.map((t) => (
                <tr key={t.workspace} id={`workspace-budget-${t.workspace}`}>
                  <td>
                    <strong>{t.workspace}</strong>
                  </td>
                  <td>{t.models.length ? <span className="row">{t.models.map((m) => <span key={m} className="chip chip-alias">{m}</span>)}</span> : <span className="muted">All aliases</span>}</td>
                  <td>
                    {t.spend_usd == null ? "Unavailable" : t.budget_usd ? <Meter value={t.spend_usd} max={t.budget_usd} label={`${usd(t.spend_usd)} of ${usd(t.budget_usd)}`} /> : <span className="num">{usd(t.spend_usd)}</span>}
                    <div className="muted small">{t.budget_usd ? `${period(t.budget_duration)} budget` : "No budget"}</div>
                  </td>
                  <td className="small">
                    {t.rpm_limit ? `${t.rpm_limit} req/min` : "No request limit"}
                    <br />
                    {t.tpm_limit ? `${tokens(t.tpm_limit)} tokens/min` : "No token limit"}
                  </td>
                  <td className="actions-cell">
                    <Button variant="ghost" onClick={() => setEditing(t)}>
                      Edit
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editing && (
        <EditTeam
          t={editing}
          aliasNames={aliasNames}
          onClose={() => setEditing(null)}
          onDone={(text) => {
            setEditing(null);
            setMessage(text);
            reload();
          }}
        />
      )}
    </Card>
  );
}

function EditTeam({ t, aliasNames, onClose, onDone }: { t: TeamEntry; aliasNames: string[]; onClose: () => void; onDone: (t: string) => void }) {
  const [models, setModels] = useState(t.models);
  const [budget, setBudget] = useState(t.budget_usd ? String(t.budget_usd) : "");
  const [duration, setDuration] = useState(t.budget_duration || "30d");
  const [rpm, setRpm] = useState(t.rpm_limit ? String(t.rpm_limit) : "");
  const [tpm, setTpm] = useState(t.tpm_limit ? String(t.tpm_limit) : "");
  const [error, setError] = useState("");
  const save = async () => {
    try {
      await api.put(`/api/keys/teams/${encodeURIComponent(t.workspace)}`, {
        models,
        budget_usd: Number(budget || 0),
        budget_duration: duration,
        rpm_limit: Number(rpm || 0),
        tpm_limit: Number(tpm || 0),
      });
      onDone(`Limits for ${t.workspace} saved.`);
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <Modal
      title={`Workspace ${t.workspace}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={save}>
            Save
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <div className="form-grid">
        <div className="full">
          <Field label="Aliases the workspace can use" hint="None ticked means every alias.">
            <AliasChecks all={aliasNames} value={models} onChange={setModels} />
          </Field>
        </div>
        <Limits budget={budget} setBudget={setBudget} duration={duration} setDuration={setDuration} rpm={rpm} setRpm={setRpm} tpm={tpm} setTpm={setTpm} />
      </div>
    </Modal>
  );
}

function Pricing() {
  const { data, reload } = useLoad(() => api.get<{ local_price_per_mtok: number; default: number }>("/api/keys/pricing"));
  const [value, setValue] = useState<string | null>(null);
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const v = value ?? (data ? String(data.local_price_per_mtok) : "");
  const save = async () => {
    try {
      await api.put("/api/keys/pricing", { local_price_per_mtok: Number(v) });
      setMessage({ tone: "ok", text: "Saved. Local model calls count at the new price from now on." });
      setValue(null);
      reload();
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    }
  };
  return (
    <Card title="Price of local models">
      {message && <Alert tone={message.tone}>{message.text}</Alert>}
      <p className="muted small" style={{ marginTop: 0 }}>
        Local models (vLLM, Ollama) cost nothing per call, but budgets are in dollars. They count at this price so budgets still limit how much of the GPU a key can use.
      </p>
      <div className="row">
        <Field label="Dollars per million tokens">
          <input type="number" min="0" step="0.1" value={v} onChange={(e) => setValue(e.target.value)} style={{ width: 160 }} />
        </Field>
        <Button onClick={save} disabled={value === null}>
          Save
        </Button>
      </div>
    </Card>
  );
}
