// Approvals: agents waiting for a reviewer before they are first published,
// developers' requests for a coding-tools key (for platform admins), and
// skills waiting for review (for those who review skills).
// Reviewers see what the builder sent (description and components) and what
// publishing would give it (models and budget), then approve or say what to
// change. Admins turn the requirement on or off here.
import { useEffect, useState } from "react";
import { api, type AgentReview, type ReviewQueue } from "../api";
import { Alert, Badge, Button, Card, Empty, PageHeader, useLoad, usd, when } from "../ui";
import KeyRequests from "./KeyRequests";
import { SkillReviews } from "./Skills";

const DECISION: Record<string, { label: string; tone: "ok" | "bad" | "info" | "muted" }> = {
  approved: { label: "Approved", tone: "info" },
  published: { label: "Approved, live", tone: "ok" },
  rejected: { label: "Not approved", tone: "bad" },
};

/** The Approvals page: agents waiting to publish, key requests and skills waiting for review. */
export default function Approvals({ isAdmin = false, onChange }: { isAdmin?: boolean; onChange?: () => void }) {
  const q = useLoad(() => api.get<ReviewQueue>("/api/agents/reviews"));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const setRequired = async (required: boolean) => {
    setBusy(true);
    setError("");
    try {
      await api.put("/api/agents/approval", { required });
      await q.reload();
      onChange?.();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const d = q.data;
  useEffect(() => {
    const section = window.location.hash;
    if (section === "#skills" || section === "#agent-reviews") {
      document.getElementById(section.slice(1))?.scrollIntoView({ block: "start" });
    }
  }, [d]);
  return (
    <>
      <PageHeader
        title="Approvals"
        lead={
          isAdmin
            ? "Requests waiting for a decision: developers asking for a coding-tools key, skills for Posterra Code, and agents waiting for a reviewer before they are published."
            : "Skills and agents waiting for a reviewer. Check what each one does, who gets it and what it's built from, then approve it or say what to change. Approved agents go live when their builder selects Publish agent."
        }
      />
      {isAdmin && <KeyRequests onChange={onChange} />}
      <SkillReviews onChange={onChange} />
      <h2 id="agent-reviews" className="section-title">Agents</h2>
      <Alert>{q.error || error}</Alert>
      {d && (
        <Card
          title="Approval before publishing"
          actions={
            d.can_change && (
              <Button variant={d.required ? "secondary" : "primary"} disabled={busy} onClick={() => setRequired(!d.required)}>
                {d.required ? "Turn off" : "Turn on"}
              </Button>
            )
          }
        >
          <p className="small" style={{ margin: 0 }}>
            <Badge tone={d.required ? "ok" : "muted"}>{d.required ? "On" : "Off"}</Badge>{" "}
            {d.required
              ? "A builder's first Publish sends the agent here. It gets its key and endpoint only once someone approves it. Platform admins publish without review, and nobody can approve their own agent."
              : "Builders publish agents straight away. Turn this on to have a reviewer approve each new agent before it goes live."}
          </p>
          {!d.can_change && <p className="muted small">Only platform admins can change this.</p>}
        </Card>
      )}

      <h2 className="section-title">Waiting for review{d && d.pending.length > 0 ? ` (${d.pending.length})` : ""}</h2>
      {q.loading && !d ? (
        <Empty>Loading…</Empty>
      ) : !d ? null : d.pending.length === 0 ? (
        <Empty>
          {d.required ? "Nothing is waiting. New requests appear here as builders publish." : "Nothing is waiting. Turn approval on to review agents before they go live."}
        </Empty>
      ) : (
        <div className="stack" style={{ gap: 12 }}>
          {d.pending.map((a) => (
            <Request
              key={`${a.flow_id}:${a.revision}`}
              a={a}
              mine={a.owner === d.me}
              done={() => {
                q.reload();
                onChange?.();
              }}
            />
          ))}
        </div>
      )}

      {d && d.decided.length > 0 && (
        <Card title="Recent decisions">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Agent</th>
                  <th>Builder</th>
                  <th>Decision</th>
                  <th>By</th>
                  <th>When</th>
                  <th>Note</th>
                </tr>
              </thead>
              <tbody>
                {d.decided.map((a) => {
                  const dec = DECISION[a.status] ?? DECISION.approved;
                  return (
                    <tr key={a.flow_id}>
                      <td>{a.name}</td>
                      <td>{a.owner}</td>
                      <td>
                        <Badge tone={dec.tone}>{dec.label}</Badge>
                      </td>
                      <td>{a.reviewed_by}</td>
                      <td>{when(a.reviewed_at)}</td>
                      <td className="muted small">{a.review_note || "–"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </>
  );
}

function Request({ a, mine, done }: { a: AgentReview; mine: boolean; done: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const decide = async (approve: boolean) => {
    if (!approve && !note.trim()) {
      setError("Say what to change, so the builder knows.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await api.post(`/api/agents/${a.flow_id}/${approve ? "approve" : "reject"}`, { note, revision: a.revision });
      done();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  const budget = a.would_get.budget_usd ? `${usd(a.would_get.budget_usd)} every ${a.would_get.budget_duration}` : "No budget limit";
  return (
    <section className="card review" aria-label={`Review ${a.name}`}>
      <div className="review-head">
        <div>
          <h3>{a.name}</h3>
          <div className="muted small">
            {a.owner} · {a.workspace} workspace · asked {when(a.requested_at)}
          </div>
        </div>
        <Badge tone="warn">Waiting</Badge>
      </div>
      <p className={a.description ? "" : "muted"}>{a.description || "The builder didn't add a description."}</p>
      <div className="review-facts">
        <div>
          <div className="muted small">Built from ({a.component_count})</div>
          <div className="chips">
            {a.components.length ? a.components.map((c) => <span key={c} className="chip">{c}</span>) : <span className="muted small">No components</span>}
          </div>
        </div>
        <div>
          <div className="muted small">Publishing gives it</div>
          <div className="small">Models: {a.would_get.models.join(", ") || "none"}</div>
          <div className="small">{budget}</div>
        </div>
      </div>
      {mine ? (
        <p className="muted small">This is your own agent, so another reviewer has to decide.</p>
      ) : !a.revision ? (
        <p className="muted small">Ask the builder to send the current draft again before reviewing it.</p>
      ) : (
        <div className="review-decide">
          <textarea
            rows={2}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="Note for the builder (needed if you don't approve)"
            aria-label={`Note for the builder of ${a.name}`}
          />
          <div className="actions">
            <Button variant="danger" disabled={busy} onClick={() => decide(false)}>
              Don't approve
            </Button>
            <Button variant="primary" disabled={busy} onClick={() => decide(true)}>
              Approve
            </Button>
          </div>
        </div>
      )}
      <Alert>{error}</Alert>
    </section>
  );
}
