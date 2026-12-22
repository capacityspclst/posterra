// Savings: shadow tests replay a sample of real calls on a cheaper or local
// model, a judge model compares the answers, and when quality holds the route
// switches in one click (with the old models kept as a fallback, and undo).
import { Fragment, useState } from "react";
import { api, type SavingSuggestion, type SavingSuggestions, type SavingsOverview, type ShadowResults, type ShadowSampleRow, type ShadowTest } from "../api";
import type { PageId } from "../App";
import { Alert, Badge, Button, Card, Empty, Field, Modal, PageHeader, useLoad, usd, when } from "../ui";
import { BarList, SegmentBar, SERIES, STATUS, money } from "../charts";

const REC: Record<ShadowResults["recommendation"], { tone: "ok" | "warn" | "bad" | "info" | "muted"; label: string }> = {
  waiting: { tone: "muted", label: "Waiting for calls" },
  collecting: { tone: "info", label: "Collecting samples" },
  switch: { tone: "ok", label: "Ready to switch" },
  no_saving: { tone: "muted", label: "Same quality, no saving" },
  keep: { tone: "warn", label: "Quality too low" },
};
const VERDICT: Record<ShadowSampleRow["verdict"], { tone: "ok" | "warn" | "bad" | "muted"; label: string }> = {
  better_or_same: { tone: "ok", label: "As good" },
  acceptable: { tone: "warn", label: "Acceptable" },
  worse: { tone: "bad", label: "Worse" },
  error: { tone: "muted", label: "Error" },
};

function pct(n: number | null | undefined) {
  return n == null ? "n/a" : `${Math.round(n * 100)}%`;
}

function cost(n: number) {
  return n >= 0.01 ? usd(n) : `$${n.toFixed(5)}`;
}

/** The Savings page. */
export default function Savings({ go }: { go: (id: PageId) => void }) {
  const data = useLoad(() => api.get<SavingsOverview>("/api/savings"), [], 30000);
  const [showDismissed, setShowDismissed] = useState(false);
  const ways = useLoad(() => api.get<SavingSuggestions>(`/api/finops/suggestions${showDismissed ? "?include_dismissed=true" : ""}`), [showDismissed]);
  const [creating, setCreating] = useState<false | string>(false);
  const [open, setOpen] = useState<string | null>(null);
  const [readyOnly, setReadyOnly] = useState(false);
  const d = data.data;
  const shownTests = d?.tests.filter((t) => !readyOnly || (!t.applied_at && t.results.recommendation === "switch")) ?? [];

  if (open) return <TestDetail id={open} onBack={() => (setOpen(null), data.reload())} />;

  return (
    <div className="stack">
      <PageHeader
        title="Savings"
        lead="Find ways to cut AI costs and compare cheaper models on sampled calls before switching."
        actions={
          <Button variant="primary" onClick={() => setCreating("")} disabled={!d}>
            New shadow test
          </Button>
        }
      />
      <Alert>{data.error}</Alert>
      {data.loading && <p role="status" className="muted">Loading shadow tests…</p>}
      {d && (
        <div className="grid grid-4">
          <Card className="kpi">
            <div className="kpi-label">Ways to save per month</div>
            <div className="kpi-value num">{ways.data ? usd(ways.data.totals.monthly_saving_usd) : "–"}</div>
            <div className="muted small">
              {ways.data
                ? `${ways.data.totals.count} suggestion${ways.data.totals.count === 1 ? "" : "s"}, ${usd(ways.data.totals.measured_usd)} of it measured`
                : "Looking at the last 30 days"}
            </div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Saved since switching</div>
            <div className="kpi-value num">{usd(d.totals.saved_since_applied)}</div>
            <div className="muted small">
              {d.totals.applied} route{d.totals.applied === 1 ? "" : "s"} switched
            </div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Shadow tests ready to switch</div>
            <div className="kpi-value num">{usd(d.totals.projected_monthly_saving)}</div>
            <div className="muted small">
              a month, {d.totals.running} test{d.totals.running === 1 ? "" : "s"} running
            </div>
          </Card>
          <Card className="kpi">
            <div className="kpi-label">Model spend, last 30 days</div>
            <div className="kpi-value num">{usd(d.aliases.reduce((a, x) => a + x.cost_30d, 0))}</div>
          </Card>
        </div>
      )}
      <Alert>{ways.error}</Alert>
      {ways.data && (
        <WaysToSave
          data={ways.data}
          showDismissed={showDismissed}
          setShowDismissed={setShowDismissed}
          reload={ways.reload}
          act={(x) => {
            if (x.kind === "switch_model") setOpen(x.id.slice("switch:".length));
            else if (x.kind === "test_model") setCreating(x.id.slice("test:".length));
            else go(x.page as PageId);
          }}
        />
      )}
      {d && d.tests.length > 0 && (
        <div className="dash dash-1-1">
          <Card title="Projected saving per month">
            <BarList
              label="Projected monthly saving for each shadow test"
              format={money}
              color={SERIES[2]}
              items={d.tests.map((t) => ({
                key: t.id,
                label: t.name,
                sub: `${t.source_alias} → ${t.candidate_alias}`,
                value: t.results.projected_monthly_saving,
              }))}
            />
          </Card>
          <Card title="How the candidate answers compared">
            <div className="stack" style={{ gap: 16 }}>
              {d.tests.map((t) => (
                <div key={t.id}>
                  <div className="row spread small" style={{ marginBottom: 6 }}>
                    <strong>{t.name}</strong>
                    <span className="muted">
                      quality {t.results.quality == null ? "n/a" : pct(t.results.quality)} · target {pct(t.quality_bar)}
                    </span>
                  </div>
                  <SegmentBar
                    thin
                    label={`${t.name}: judge verdicts`}
                    parts={[
                      { label: "As good or better", value: t.results.verdicts.better_or_same, color: STATUS.ok },
                      { label: "Acceptable", value: t.results.verdicts.acceptable, color: STATUS.warn },
                      { label: "Worse", value: t.results.verdicts.worse, color: STATUS.bad },
                    ]}
                  />
                </div>
              ))}
              <div className="legend" style={{ marginTop: 4 }}>
                <li>
                  <span className="swatch" style={{ background: STATUS.ok }} />
                  As good or better
                </li>
                <li>
                  <span className="swatch" style={{ background: STATUS.warn }} />
                  Acceptable
                </li>
                <li>
                  <span className="swatch" style={{ background: STATUS.bad }} />
                  Worse
                </li>
              </div>
            </div>
          </Card>
        </div>
      )}
      {d && (
        <Card className="flush" title="Shadow tests" actions={d.tests.length > 0 && (
          <select aria-label="Shadow test status" value={readyOnly ? "ready" : "all"} onChange={(e) => setReadyOnly(e.target.value === "ready")}>
            <option value="all">All tests</option>
            <option value="ready">Ready to switch</option>
          </select>
        )}>
          {d.tests.length === 0 ? (
            <Empty>No shadow tests yet. Start one on your busiest cloud alias, with a local or cheaper alias as the candidate.</Empty>
          ) : shownTests.length === 0 ? (
            <Empty>No tests are ready to switch.</Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Test</th>
                    <th>Samples</th>
                    <th>Quality</th>
                    <th>Cost per call</th>
                    <th>Projected monthly savings</th>
                    <th>Status</th>
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {shownTests.map((t) => (
                    <tr key={t.id}>
                      <td>
                        <strong>{t.name}</strong>
                        {t.name !== `${t.source_alias} → ${t.candidate_alias}` && (
                          <div className="muted small mono">
                            {t.source_alias} → {t.candidate_alias}
                          </div>
                        )}
                      </td>
                      <td className="num">{t.results.scored}</td>
                      <td>
                        {pct(t.results.quality)} <span className="muted small">target {pct(t.quality_bar)}</span>
                      </td>
                      <td className="small">
                        {cost(t.results.avg_cost_current)} → {cost(t.results.avg_cost_candidate)}
                      </td>
                      <td className="num">{t.applied_at ? <span className="small">Switched</span> : usd(t.results.projected_monthly_saving)}</td>
                      <td>
                        {t.applied_at ? (
                          <Badge tone="ok">Switched</Badge>
                        ) : (
                          <Badge tone={REC[t.results.recommendation].tone}>{REC[t.results.recommendation].label}</Badge>
                        )}
                        {t.status === "paused" && <div className="muted small">Paused</div>}
                      </td>
                      <td className="actions-cell">
                        <Button variant="ghost" onClick={() => setOpen(t.id)}>
                          View results
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
      {creating !== false && d && (
        <NewTest
          aliases={d.aliases}
          source={creating}
          onClose={() => setCreating(false)}
          onDone={(id) => {
            setCreating(false);
            setOpen(id);
          }}
        />
      )}
    </div>
  );
}

const WAY_LABEL: Record<SavingSuggestion["kind"], string> = {
  switch_model: "Cheaper model",
  test_model: "Cheaper model",
  idle_seats: "Seats",
  paid_twice: "Cards and expenses",
  team_plan: "Cards and expenses",
  idle_gpu: "GPU",
  repeated_calls: "Calls",
  failed_calls: "Calls",
};

function WaysToSave({
  data,
  showDismissed,
  setShowDismissed,
  reload,
  act,
}: {
  data: SavingSuggestions;
  showDismissed: boolean;
  setShowDismissed: (v: boolean) => void;
  reload: () => void;
  act: (x: SavingSuggestion) => void;
}) {
  const [error, setError] = useState("");
  const dismiss = async (x: SavingSuggestion) => {
    setError("");
    try {
      await api.post(`/api/finops/suggestions/${encodeURIComponent(x.id)}/dismiss`, { dismissed: !x.dismissed });
      reload();
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <Card
      className="flush"
      title="Ways to save"
      actions={
        data.totals.dismissed > 0 || showDismissed ? (
          <Button variant="ghost" onClick={() => setShowDismissed(!showDismissed)}>
            {showDismissed ? "Hide dismissed" : `Show ${data.totals.dismissed} dismissed`}
          </Button>
        ) : undefined
      }
    >
      <Alert>{error}</Alert>
      {data.suggestions.length === 0 ? (
        <Empty>
          Nothing to suggest right now. Posterra looks for idle seats and GPUs, people paying twice, cheaper models, and repeated or failed calls over the last
          30 days.
        </Empty>
      ) : (
        <ul className="ways">
          {data.suggestions.map((x) => (
            <li key={x.id} className={x.dismissed ? "dismissed" : ""}>
              <div className="ways-text">
                <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
                  <strong>{x.title}</strong>
                  <Badge tone="muted">{WAY_LABEL[x.kind]}</Badge>
                </div>
                <div className="muted small">{x.detail}</div>
              </div>
              <div className="ways-amount">
                {x.monthly_saving_usd != null ? (
                  <>
                    <div className="num" style={{ fontWeight: 600 }}>
                      {usd(x.monthly_saving_usd)}
                    </div>
                    <div className="muted small">a month{x.confidence === "estimated" ? ", estimated" : ""}</div>
                  </>
                ) : (
                  <>
                    <div className="num">{usd(x.spend_usd)}</div>
                    <div className="muted small">spend at stake</div>
                  </>
                )}
              </div>
              <div className="ways-actions">
                {x.page && (
                  <Button onClick={() => act(x)} disabled={x.dismissed}>
                    {x.action}
                  </Button>
                )}
                <Button variant="ghost" onClick={() => dismiss(x)}>
                  {x.dismissed ? "Restore" : "Dismiss"}
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function NewTest({
  aliases,
  source: preset,
  onClose,
  onDone,
}: {
  aliases: SavingsOverview["aliases"];
  source?: string;
  onClose: () => void;
  onDone: (id: string) => void;
}) {
  const busiest = preset || ([...aliases].sort((a, b) => b.cost_30d - a.cost_30d)[0]?.name ?? "");
  const [source, setSource] = useState(busiest);
  const [candidate, setCandidate] = useState(aliases.find((a) => a.location === "local" && a.name !== busiest)?.name ?? "");
  const [judge, setJudge] = useState(busiest);
  const [rate, setRate] = useState(10);
  const [max, setMax] = useState(200);
  const [bar, setBar] = useState(90);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const label = (a: SavingsOverview["aliases"][number]) =>
    `${a.name} (${a.location === "local" ? "local" : a.location === "cloud" ? a.providers.join(", ") || "cloud" : "no models"}${a.calls_30d ? `, ${a.calls_30d} calls` : ""})`;
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const t = await api.post<ShadowTest>("/api/savings/tests", {
        source_alias: source,
        candidate_alias: candidate,
        judge_alias: judge,
        sample_rate: rate / 100,
        max_samples: max,
        quality_bar: bar / 100,
      });
      onDone(t.id);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  const validSample = rate > 0 && rate <= 100 && Number.isInteger(max) && max >= 10 && max <= 5000;
  const validQuality = bar >= 50 && bar <= 100;
  const canStart = source && candidate && source !== candidate && judge && validSample && validQuality;
  const pick = (value: string, set: (v: string) => void, aria: string, exclude?: string) => (
    <select value={value} onChange={(e) => set(e.target.value)} aria-label={aria}>
      <option value="">Choose…</option>
      {aliases.filter((a) => a.name !== exclude).map((a) => (
        <option key={a.name} value={a.name}>
          {label(a)}
        </option>
      ))}
    </select>
  );
  return (
    <Modal
      title="New shadow test"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy || !canStart} onClick={save}>
            {busy ? "Starting…" : "Start test"}
          </Button>
        </>
      }
    >
      <Alert>{error}</Alert>
      <Field label="Calls to this alias" hint="Real calls are read from the legal record after they happen. Callers are never slowed down or affected.">
        {pick(source, (next) => {
          setSource(next);
          if (candidate === next) setCandidate("");
        }, "Source alias")}
      </Field>
      <Field label="Try them on" hint="A cheaper or local alias. It may only reach providers the first alias already uses, so data never goes somewhere new.">
        {pick(candidate, setCandidate, "Candidate alias", source)}
      </Field>
      <Field label="Judge" hint="A strong model that compares the two answers. Same rule: no new providers.">
        {pick(judge, setJudge, "Judge alias")}
      </Field>
      <div className="form-grid">
        <Field label="Share of calls (%)" hint="Enter a percentage above 0, up to 100.">
          <input type="number" min={0} max={100} step="any" value={rate} onChange={(e) => setRate(Number(e.target.value))} />
        </Field>
        <Field label="Stop after (samples)" hint="Enter a whole number from 10 to 5,000.">
          <input type="number" min={10} max={5000} value={max} onChange={(e) => setMax(Number(e.target.value))} />
        </Field>
        <Field label="Quality bar (%)" hint="Enter 50–100%. This is the minimum average judge score for recommending a switch.">
          <input type="number" min={50} max={100} step="any" value={bar} onChange={(e) => setBar(Number(e.target.value))} />
        </Field>
      </div>
      <p className="muted small">Shadow calls and judge calls are tagged posterra-shadow and don&apos;t count as usage. Their cost shows on your provider bill.</p>
    </Modal>
  );
}

function TestDetail({ id, onBack }: { id: string; onBack: () => void }) {
  const data = useLoad(() => api.get<ShadowTest & { samples: ShadowSampleRow[] }>(`/api/savings/tests/${id}`), [id], 30000);
  const [message, setMessage] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [busy, setBusy] = useState("");
  const [anyway, setAnyway] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [shown, setShown] = useState<number | null>(null);
  const t = data.data;
  const r = t?.results;
  const act = async (key: string, fn: () => Promise<unknown>, ok: string, onSuccess?: () => void) => {
    setBusy(key);
    setMessage(null);
    try {
      await fn();
      if (onSuccess) {
        onSuccess();
        return;
      }
      setMessage({ tone: "ok", text: ok });
    } catch (e) {
      setMessage({ tone: "bad", text: (e as Error).message });
    } finally {
      setBusy("");
    }
    data.reload();
  };
  return (
    <div className="stack">
      <PageHeader
        title={t?.name ?? "Shadow test"}
        lead={
          t
            ? `Real calls to ${t.source_alias}, replayed on ${t.candidate_alias} and judged by ${t.judge_alias}. ${Math.round(t.sample_rate * 100)}% of calls, up to ${t.max_samples}.`
            : ""
        }
        actions={<Button onClick={onBack}>Back to savings</Button>}
      />
      <Alert>{data.error}</Alert>
      {data.loading && <p role="status" className="muted">Loading test results…</p>}
      {message && !confirmDelete && <Alert tone={message.tone}>{message.text}</Alert>}
      {t && r && (
        <>
          <div className="grid grid-4">
            <Card className="kpi">
              <div className="kpi-label">Quality</div>
              <div className="kpi-value num">{pct(r.quality)}</div>
              <div className="muted small">
                {r.verdicts.better_or_same} as good, {r.verdicts.acceptable} acceptable, {r.verdicts.worse} worse
                {r.errors ? `, ${r.errors} errors` : ""}
              </div>
            </Card>
            <Card className="kpi">
              <div className="kpi-label">Cost per call</div>
              <div className="kpi-value num">{cost(r.avg_cost_candidate)}</div>
              <div className="muted small">
                vs {cost(r.avg_cost_current)} today{r.cost_change != null && ` (${r.cost_change > 0 ? "+" : ""}${Math.round(r.cost_change * 100)}%)`}
              </div>
            </Card>
            <Card className="kpi">
              <div className="kpi-label">{t.applied_at ? "Saved since switching" : "Saving per month"}</div>
              <div className="kpi-value num">{usd(t.applied_at ? r.estimated_saved_since_applied : r.projected_monthly_saving)}</div>
              <div className="muted small">
                {t.applied_at ? `${r.calls_since_applied} calls since ${when(t.applied_at)}` : `At ${r.monthly_calls} calls in the last 30 days`}
              </div>
            </Card>
            <Card className="kpi">
              <div className="kpi-label">Median latency</div>
              <div className="kpi-value num">{(r.p50_ms_candidate / 1000).toFixed(1)} s</div>
              <div className="muted small">vs {(r.p50_ms_current / 1000).toFixed(1)} s today</div>
            </Card>
          </div>

          <Card
            title="Decision"
            actions={
              <span className="row" style={{ gap: 6 }}>
                {t.status === "running" && (
                  <Button disabled={busy !== ""} onClick={() => act("run", () => api.post(`/api/savings/tests/${id}/run`), "Ran the next sampled calls.")}>
                    Run now
                  </Button>
                )}
                {t.status !== "done" && (
                  <Button
                    disabled={busy !== ""}
                    onClick={() =>
                      act(
                        "status",
                        () => api.post(`/api/savings/tests/${id}/status`, { status: t.status === "running" ? "paused" : "running" }),
                        t.status === "running" ? "Paused." : "Running.",
                      )
                    }
                  >
                    {t.status === "running" ? "Pause" : "Resume"}
                  </Button>
                )}
                {!t.applied_at && (
                  <Button
                    variant="ghost"
                    disabled={busy !== ""}
                    onClick={() => { setMessage(null); setConfirmDelete(true); }}
                  >
                    Delete test…
                  </Button>
                )}
              </span>
            }
          >
            {confirmDelete && (
              <Modal
                title="Delete shadow test?"
                onClose={() => { if (!busy) setConfirmDelete(false); }}
                footer={
                  <>
                    <Button disabled={!!busy} onClick={() => setConfirmDelete(false)}>Cancel</Button>
                    <Button variant="danger" disabled={!!busy} onClick={() => act("delete", () => api.del(`/api/savings/tests/${id}`), "Deleted.", onBack)}>
                      {busy === "delete" ? "Deleting…" : "Delete test"}
                    </Button>
                  </>
                }
              >
                {message && <Alert tone={message.tone}>{message.text}</Alert>}
                <p>Delete {t.name} and its test results?</p>
              </Modal>
            )}
            {t.applied_at ? (
              <>
                <p className="small">
                  Switched {when(t.applied_at)} by {t.applied_by}. {t.source_alias} now uses {t.candidate_alias}&apos;s models, and falls back to its old models
                  ({t.source_alias}
                  -previous) if they fail.
                </p>
                <Button
                  disabled={busy !== ""}
                  onClick={() => act("undo", () => api.post(`/api/savings/tests/${id}/undo`), `${t.source_alias} is back on its old models.`)}
                >
                  Undo the switch
                </Button>
              </>
            ) : (
              <>
                <p className="small">
                  <Badge tone={REC[r.recommendation].tone}>{REC[r.recommendation].label}</Badge>{" "}
                  {r.recommendation === "switch"
                    ? `${t.candidate_alias} matched ${pct(r.quality)} of ${t.source_alias}'s quality on ${r.scored} real calls, above the ${pct(t.quality_bar)} bar.`
                    : r.recommendation === "keep"
                      ? `${t.candidate_alias} scored ${pct(r.quality)}, below the ${pct(t.quality_bar)} bar. Look at the worse answers below before deciding.`
                      : r.recommendation === "collecting"
                        ? `Posterra recommends a switch after at least 20 judged calls (${r.scored} so far).`
                        : r.recommendation === "no_saving"
                          ? "Quality holds, but the candidate isn't cheaper."
                          : "No calls to this alias have been sampled yet."}
                  {t.message && ` ${t.message}`}
                </p>
                {r.recommendation !== "switch" && (
                  <label className="checks small">
                    <input type="checkbox" checked={anyway} onChange={(e) => setAnyway(e.target.checked)} /> Switch anyway (recorded in the audit log)
                  </label>
                )}
                <Button
                  variant="primary"
                  disabled={busy !== "" || (r.recommendation !== "switch" && !anyway)}
                  onClick={() =>
                    act("apply", () => api.post(`/api/savings/tests/${id}/apply`, { anyway }), `${t.source_alias} now uses ${t.candidate_alias}'s models.`)
                  }
                >
                  Switch {t.source_alias} to {t.candidate_alias}
                </Button>
                <p className="muted small">The old models stay as a fallback alias, and you can undo the switch here.</p>
              </>
            )}
          </Card>

          <Card className="flush" title="Judged calls">
            {t.samples.length === 0 ? (
              <Empty>Nothing yet. Posterra checks for new calls every minute.</Empty>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Call</th>
                      <th>When</th>
                      <th>Verdict</th>
                      <th>Why</th>
                      <th>Cost</th>
                      <th>Latency</th>
                    </tr>
                  </thead>
                  <tbody>
                    {t.samples.map((s) => (
                      <Fragment key={s.id}>
                        <tr onClick={() => setShown(shown === s.id ? null : s.id)} style={{ cursor: "pointer" }}>
                          <td className="mono small">{s.record_id}</td>
                          <td className="small">{when(s.at)}</td>
                          <td>
                            <Badge tone={VERDICT[s.verdict].tone}>{VERDICT[s.verdict].label}</Badge>
                          </td>
                          <td className="small">{s.error || s.reason}</td>
                          <td className="small">
                            {cost(s.cost_current)} → {cost(s.cost_candidate)}
                          </td>
                          <td className="small">
                            {(s.ms_current / 1000).toFixed(1)} → {(s.ms_candidate / 1000).toFixed(1)} s
                          </td>
                        </tr>
                        {shown === s.id && (
                          <tr>
                            <td colSpan={6}>
                              <div className="muted small">Candidate&apos;s answer (the original is in Legal discovery under {s.record_id}):</div>
                              <pre className="mono small" style={{ whiteSpace: "pre-wrap" }}>
                                {s.candidate_answer || "(none)"}
                              </pre>
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
