// Developers' requests for a coding-tools key, for platform admins to decide.
// Shown on Approvals. When a ServiceNow catalog approval is still
// pending, an admin can approve ahead of it with a reason that goes on the
// ticket and in the audit log. Automatic approval lets chosen groups get a new
// key at once, with the budget per person.
import { useEffect, useState } from "react";
import { type AdminKeyRequest, type AliasEntry, api, type KeyRequestQueue } from "../api";
import { Alert, Badge, Button, Card, Field, Modal, useLoad, usd, when } from "../ui";

/** The budget periods a key can have. */
export const PERIODS: [string, string][] = [
  ["1d", "Daily"],
  ["7d", "Weekly"],
  ["30d", "Monthly"],
];

/** A checkbox for each alias. */
export function AliasChecks({ all, value, onChange }: { all: string[]; value: string[]; onChange: (v: string[]) => void }) {
  return (
    <div className="checks">
      {all.map((a) => (
        <label key={a}>
          <input type="checkbox" checked={value.includes(a)} onChange={(e) => onChange(e.target.checked ? [...value, a] : value.filter((x) => x !== a))} />
          <span className="chip chip-alias">{a}</span>
        </label>
      ))}
    </div>
  );
}

const ITSM_STATE: Record<string, string> = { "1": "open", "2": "in progress", "3": "closed", "4": "closed incomplete", "7": "closed skipped" };
const OVERRIDE_MIN = 10;

/** Key requests waiting for an admin, and recent decisions. */
export default function KeyRequests({ onChange }: { onChange?: () => void }) {
  const q = useLoad(() => api.get<KeyRequestQueue>("/api/key-requests"), [], 30000);
  const aliases = useLoad(() => api.get<{ aliases: AliasEntry[] }>("/api/gateway"));
  const [settings, setSettings] = useState(false);
  const [autoOpen, setAutoOpen] = useState(false);
  const [message, setMessage] = useState("");
  const d = q.data;
  // /approvals#key-requests (the link on each ServiceNow ticket) lands here
  useEffect(() => {
    if (d && window.location.hash === "#key-requests") document.getElementById("key-requests")?.scrollIntoView({ block: "start" });
  }, [!!d]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!d) return q.error ? <Alert>{q.error}</Alert> : null;
  const aliasNames = (aliases.data?.aliases ?? []).map((a) => a.name);
  const itsm = d.itsm;
  const where = itsm.kind ? `${itsm.connection_name} (${itsm.kind === "catalog" ? `catalog item ${itsm.catalog_item}` : "incidents"})` : "Posterra only: no ITSM connected, so you approve here";
  return (
    <>
      <Card
        id="key-requests"
        title={`Coding-tools keys${d.pending.length ? ` (${d.pending.length})` : ""}`}
        actions={
          <>
            <Button variant="ghost" onClick={() => setAutoOpen(true)}>
              Automatic approval
            </Button>
            <Button variant="ghost" onClick={() => setSettings(true)}>
              ITSM settings
            </Button>
          </>
        }
      >
        <p className="small muted" style={{ marginTop: 0 }}>
          Approval workflow · {where} ·{" "}
          {d.auto.groups.length
            ? `Automatic for ${d.auto.groups.join(", ")}, up to ${usd(d.defaults.budget_usd)} ${periodWords(d.defaults.budget_duration)}`
            : "No automatic approval"}
        </p>
        {message && <Alert tone="ok">{message}</Alert>}
        {itsm.problem && <Alert>Key requests can't reach ITSM: {itsm.problem}</Alert>}
        {d.pending.length === 0 ? (
          <p className="small muted" style={{ margin: 0 }}>
            Nothing is waiting. Developers request coding-tools keys in Access & requests
            {itsm.kind ? `; each request is also a ${itsm.kind === "catalog" ? "catalog request" : "incident"} in ${itsm.connection_name}` : ""}. Only platform admins approve them, here.
          </p>
        ) : (
          <div className="stack" style={{ gap: 12 }}>
            {d.pending.map((r) => (
              <PendingRequest
                key={r.id}
                r={r}
                all={Array.from(new Set([...aliasNames, ...r.models]))}
                defaults={d.defaults}
                itsmName={itsm.connection_name || "ServiceNow"}
                done={(t) => {
                  setMessage(t);
                  q.reload();
                  onChange?.();
                }}
              />
            ))}
          </div>
        )}
        {d.recent.length > 0 && (
          <details className="small" style={{ marginTop: 12 }}>
            <summary>Recent decisions ({d.recent.length})</summary>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Developer</th>
                    <th>Ticket</th>
                    <th>Outcome</th>
                    <th>By</th>
                    <th>When</th>
                    <th>Note</th>
                  </tr>
                </thead>
                <tbody>
                  {d.recent.map((r) => (
                    <tr key={r.id}>
                      <td>{r.requester}</td>
                      <td>{r.ticket ? r.ticket_link ? <a href={r.ticket_link} target="_blank" rel="noreferrer">{r.ticket}</a> : r.ticket : "–"}</td>
                      <td>
                        <Badge tone={r.status === "collected" || r.status === "approved" ? "ok" : r.status === "rejected" || r.status === "expired" ? "bad" : "muted"}>{r.status}</Badge>
                      </td>
                      <td>{r.auto_group ? `Automatic (${r.auto_group})` : r.decided_by || "–"}</td>
                      <td>{when(r.decided_at)}</td>
                      <td className="muted">{r.ticket_error || r.note || "–"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        )}
      </Card>
      {autoOpen && (
        <AutoApprovalModal
          d={d}
          onClose={() => setAutoOpen(false)}
          onDone={(t) => {
            setAutoOpen(false);
            setMessage(t);
            q.reload();
          }}
        />
      )}
      {settings && (
        <ItsmSettingsModal
          d={d}
          onClose={() => setSettings(false)}
          onDone={() => {
            setSettings(false);
            q.reload();
          }}
        />
      )}
    </>
  );
}

function PendingRequest({
  r,
  all,
  defaults,
  itsmName,
  done,
}: {
  r: AdminKeyRequest;
  all: string[];
  defaults: KeyRequestQueue["defaults"];
  itsmName: string;
  done: (text: string) => void;
}) {
  const [models, setModels] = useState(r.models);
  const [budget, setBudget] = useState(String(r.change_request ? r.budget_usd : r.budget_usd || defaults.budget_usd || ""));
  const [duration, setDuration] = useState((r.change_request && r.current_key?.budget_duration) || defaults.budget_duration || "30d");
  const [days, setDays] = useState(r.change_request ? "0" : String(defaults.days));
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [ahead, setAhead] = useState(false);
  const [reason, setReason] = useState("");
  const waiting = r.waiting_on_itsm;
  const decide = async (approve: boolean) => {
    if (!approve && !note.trim()) {
      setError("Say why, so the developer knows.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      if (approve) {
        await api.post(`/api/key-requests/${r.id}/approve`, {
          models,
          budget_usd: Number(budget || 0),
          budget_duration: duration,
          expires_in_days: Number(days),
          note,
          ...(waiting ? { override_reason: reason.trim() } : {}),
        });
        const ticket = r.ticket ? ` ${r.ticket} is closed${waiting ? ", with your reason for not waiting" : ""}.` : "";
        done(r.change_request ? `Existing key updated for ${r.requester}.${ticket}` : `Key issued to ${r.requester}. They collect it once in Access & requests within ${defaults.collect_days} days.${ticket}`);
      } else {
        await api.post(`/api/key-requests/${r.id}/reject`, { note });
        done(`Request from ${r.requester} not approved.${r.ticket ? ` ${r.ticket} is closed.` : ""}`);
      }
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  const approval = r.ticket_kind === "catalog" ? r.ticket_approval || "requested" : "";
  const approveLabel = r.change_request ? "Approve changes" : "Approve and issue key";
  return (
    <section className="card review" aria-label={`Key request from ${r.requester}`}>
      <div className="review-head">
        <div>
          <h3>{r.requester_name || r.requester}</h3>
          <div className="muted small">
            {r.requester} · {r.tool || "coding tools"} · asked {when(r.created_at)}
            {r.ticket && (
              <>
                {" · "}
                {r.ticket_link ? (
                  <a href={r.ticket_link} target="_blank" rel="noreferrer">
                    {r.ticket}
                  </a>
                ) : (
                  r.ticket
                )}
                {r.ticket_state && ` (${ITSM_STATE[r.ticket_state] ?? r.ticket_state})`}
              </>
            )}
          </div>
        </div>
        {approval ? (
          <Badge tone={approval === "approved" ? "ok" : "warn"}>{approval === "approved" ? `Approved in ${itsmName}` : `Waiting in ${itsmName}`}</Badge>
        ) : (
          <Badge tone="warn">Waiting</Badge>
        )}
      </div>
      <p>{r.purpose}</p>
      {r.current_key && (
        <p className="small muted">
          Has key <code>{r.current_key.hint}</code> ({r.current_key.status}) for {r.current_key.models.join(", ")}. {r.change_request ? `Current cap: ${usd(r.current_key.budget_usd ?? 0)} per ${r.current_key.budget_duration}. Expiry: ${r.current_key.expires_at ? when(r.current_key.expires_at) : "none"}. Approval updates this key in place.` : "Approval replaces this key."}
        </p>
      )}
      {r.ticket_error && <Alert tone="info">{r.ticket_error}</Alert>}
      <div className="form-grid">
        <div className="full">
          <Field label={`Models (asked for ${r.models.join(", ")})`}>
            <AliasChecks all={all} value={models} onChange={setModels} />
          </Field>
        </div>
        <Field label="Budget (US$)" hint={r.budget_usd ? `Asked for ${usd(r.budget_usd)} a month` : "0 = no limit"}>
          <input type="number" min={0} value={budget} onChange={(e) => setBudget(e.target.value)} />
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
        <Field label="Key lasts">
          <select value={days} onChange={(e) => setDays(e.target.value)}>
            {Array.from(new Set([30, 90, 180, 365, defaults.days])).sort((a, b) => a - b).map((n) => (
              <option key={n} value={n}>
                {n} days
              </option>
            ))}
            <option value="0">{r.change_request ? "Keep current expiry" : "No expiry"}</option>
          </select>
        </Field>
      </div>
      <div className="review-decide" style={{ marginTop: 10 }}>
        <textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Note for the developer (needed if you don't approve)" aria-label={`Note for ${r.requester}`} />
        <div className="actions">
          <Button variant="danger" disabled={busy} onClick={() => decide(false)}>
            Don't approve
          </Button>
          {!waiting ? (
            <Button variant="primary" disabled={busy || !r.can_approve || !models.length} onClick={() => decide(true)}>
              {approveLabel}
            </Button>
          ) : r.can_override && !ahead ? (
            <Button variant="secondary" disabled={busy} onClick={() => setAhead(true)}>
              Approve without waiting…
            </Button>
          ) : null}
        </div>
      </div>
      {waiting && !ahead && (
        <p className="small muted">
          {r.ticket} is waiting for its approval in {itsmName}; Posterra checks it every couple of minutes and you can approve here once it's through.
          {r.can_override && " If it can't wait, approve without waiting and say why."}
        </p>
      )}
      {waiting && ahead && (
        <div className="override">
          <Field label={`Why approve before ${r.ticket} is approved in ${itsmName}?`} hint={`At least ${OVERRIDE_MIN} characters. Posterra adds it to ${r.ticket} and to the audit log.`}>
            <textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} autoFocus placeholder="For example: the service desk approved it by phone; ticket catches up tomorrow" />
          </Field>
          <div className="actions">
            <Button
              variant="ghost"
              disabled={busy}
              onClick={() => {
                setAhead(false);
                setReason("");
              }}
            >
              Cancel
            </Button>
            <Button variant="primary" disabled={busy || reason.trim().length < OVERRIDE_MIN || !models.length} onClick={() => decide(true)}>
              {approveLabel} now
            </Button>
          </div>
        </div>
      )}
      <Alert>{error}</Alert>
    </section>
  );
}

function periodWords(duration: string) {
  return { "1d": "a day", "7d": "a week", "30d": "every 30 days" }[duration] ?? `every ${duration}`;
}

/** Choose the groups whose new-key requests are approved at once, and the budget per person their keys start with. */
function AutoApprovalModal({ d, onClose, onDone }: { d: KeyRequestQueue; onClose: () => void; onDone: (message: string) => void }) {
  const [groups, setGroups] = useState<string[]>(d.auto.groups);
  const [adding, setAdding] = useState("");
  const [amount, setAmount] = useState(String(d.defaults.budget_usd || 50));
  const [period, setPeriod] = useState(d.defaults.budget_duration || "30d");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const all = Array.from(new Set([...d.auto.groups, ...d.auto.groups_seen, ...groups])).sort();
  const periods = PERIODS.some(([v]) => v === period) ? PERIODS : [...PERIODS, [period, `Every ${period}`] as [string, string]];
  const usdValue = Number(amount);
  const badBudget = !(usdValue > 0 && usdValue <= 100000);
  const toggle = (g: string) => setGroups((cur) => (cur.includes(g) ? cur.filter((x) => x !== g) : [...cur, g]));
  const add = () => {
    const g = adding.trim().replace(/^\/+/, "");
    if (g && !groups.includes(g)) setGroups([...groups, g]);
    setAdding("");
  };
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await api.put("/api/key-requests/auto", { groups, budget_usd: usdValue, budget_duration: period });
      onDone(groups.length ? `Requests from ${groups.join(", ")} are now approved automatically.` : "Automatic approval is off. An admin approves every request.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Automatic approval"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy || badBudget} onClick={save}>
            Save
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <p className="small" style={{ marginTop: 0 }}>
        When someone in these groups asks for a new coding-tools key, and for no more than the budget below, Posterra approves it at once, with no admin needed.
        {d.itsm.kind ? ` It doesn't wait for ${d.itsm.connection_name}'s approval; the ticket is still opened and closed for the record.` : ""} Everything else still comes here: changes to a key, requests for more, and anyone outside these groups.
      </p>
      <fieldset className="field" style={{ border: 0, padding: 0, margin: "0 0 12px" }}>
        <legend className="field-label">Groups</legend>
        <div className="auto-groups">
          {all.map((g) => (
            <label key={g} className="small row" style={{ gap: 8 }}>
              <input type="checkbox" checked={groups.includes(g)} onChange={() => toggle(g)} style={{ width: "auto" }} />
              {g}
            </label>
          ))}
          <div className="row" style={{ gap: 8, flexWrap: "nowrap" }}>
            <input style={{ flex: 1, minWidth: 0 }} value={adding} onChange={(e) => setAdding(e.target.value)} onKeyDown={(e) => e.key === "Enter" && add()} placeholder="Add a group" aria-label="Add a group" />
            <Button disabled={!adding.trim()} onClick={add}>
              Add
            </Button>
          </div>
        </div>
        <span className="field-hint">
          {all.length ? "Groups seen on key requests and keys. Add another by its name or path in Keycloak." : "No groups seen yet. Add one by its name or path in Keycloak, for example engineering or workspaces/payments."}
        </span>
      </fieldset>
      <fieldset className="field" style={{ border: 0, padding: 0, margin: 0 }}>
        <legend className="field-label">Budget per person</legend>
        <div className="row recommended-budget">
          <label className="recommended-amount">
            <span className="sr-only">Budget in US dollars</span>
            <span aria-hidden="true">$</span>
            <input type="number" min={1} max={100000} step={1} inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} aria-invalid={badBudget} />
          </label>
          <select value={period} onChange={(e) => setPeriod(e.target.value)} aria-label="Budget period">
            {periods.map(([v, label]) => (
              <option key={v} value={v}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <span className="field-hint">Every new coding-tools key starts with this, whoever approves it. Existing keys keep theirs. The recommended setup sets the same budget.</span>
      </fieldset>
    </Modal>
  );
}

function ItsmSettingsModal({ d, onClose, onDone }: { d: KeyRequestQueue; onClose: () => void; onDone: () => void }) {
  const [conn, setConn] = useState(d.itsm.connection_id);
  const [item, setItem] = useState(d.itsm.catalog_item);
  const [wait, setWait] = useState(d.itsm.wait_for_approval);
  const [error, setError] = useState("");
  const save = async () => {
    try {
      await api.put("/api/key-requests/itsm", { connection: conn, catalog_item: item.trim(), wait_for_approval: wait });
      onDone();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <Modal
      title="Where key requests go"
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
      <p className="small" style={{ marginTop: 0 }}>
        Each request from Access & requests can also be a ServiceNow ticket that Posterra keeps up to date and closes. Posterra uses the connection as itself, so its actions don't need to be turned on for agents. The key itself never goes into the ticket.
      </p>
      <div className="form-grid">
        <div className="full">
          <Field label="ServiceNow connection" hint={d.itsm.connections.length ? "" : "Add a ServiceNow connection on the Connections page first."}>
            <select value={conn} onChange={(e) => setConn(e.target.value)}>
              <option value="">None: requests stay in Posterra</option>
              {d.itsm.connections.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                  {c.enabled ? "" : " (switched off)"}
                </option>
              ))}
            </select>
          </Field>
        </div>
        {conn && (
          <>
            <div className="full">
              <Field label="Catalog item (sys_id)" hint="Each request orders this item, so its own approvals run in ServiceNow. Leave empty to open an incident instead.">
                <input value={item} onChange={(e) => setItem(e.target.value)} placeholder="For example 4f2c… (the Posterra AI key item)" />
              </Field>
            </div>
            {item.trim() && (
              <label className="full small row" style={{ gap: 8 }}>
                <input type="checkbox" checked={wait} onChange={(e) => setWait(e.target.checked)} style={{ width: "auto" }} />
                Wait for the item's approval in ServiceNow before an admin can approve here
              </label>
            )}
          </>
        )}
      </div>
    </Modal>
  );
}
