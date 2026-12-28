// The recommended setup (S1): the settings a company of 50 to 500 people starts
// with, reviewed and applied in one click from the setup checklist. Each item
// shows whether it's already in place; applying only turns things on, and the
// admin can untick any item or change the budget first.
import { type ReactNode, useEffect, useState } from "react";
import { api, type RecommendedItem, type RecommendedSetup } from "../api";
import type { PageId } from "../App";
import { isDemo } from "../demo";
import { Alert, Button, Modal } from "../ui";

const PERIODS: [string, string][] = [
  ["7d", "per person, every week"],
  ["30d", "per person, every 30 days"],
];

const tick = (
  <svg viewBox="0 0 24 24" aria-hidden="true">
    <path d="M5 12.5l4.5 4.5L19 7.5" />
  </svg>
);

/** The dialog that reviews and applies the recommended setup. */
export function RecommendedSetupDialog({ data, onClose, onApplied, go }: {
  data: RecommendedSetup;
  onClose: () => void;
  onApplied: (next: RecommendedSetup) => void;
  go: (id: PageId) => void;
}) {
  const todo = data.items.filter((i) => i.state === "todo").map((i) => i.id);
  const [chosen, setChosen] = useState<string[]>(todo);
  const budgetItem = data.items.find((i) => i.id === "budget");
  const [usd, setUsd] = useState(String(budgetItem?.budget_usd ?? 50));
  const [period, setPeriod] = useState(budgetItem?.budget_duration ?? "30d");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [results, setResults] = useState<RecommendedSetup["results"]>();
  const [shown, setShown] = useState(data);
  useEffect(() => setShown(data), [data]);

  const amount = Number(usd);
  const badBudget = chosen.includes("budget") && !(amount > 0 && amount <= 100000);
  const apply = async () => {
    setBusy(true);
    setError("");
    try {
      const next = await api.post<RecommendedSetup>("/api/setup/recommended", {
        items: chosen,
        budget_usd: amount,
        budget_duration: period,
      });
      setResults(next.results);
      setShown(next);
      setChosen([]);
      onApplied(next);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const toggle = (id: string) => setChosen((c) => (c.includes(id) ? c.filter((x) => x !== id) : [...c, id]));
  const failed = results ? Object.values(results).filter((r) => !r.ok).length : 0;

  return (
    <Modal
      title="Recommended setup"
      onClose={onClose}
      footer={results ? (
        <Button variant="primary" onClick={onClose}>Done</Button>
      ) : (
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={busy || chosen.length === 0 || badBudget || isDemo()}
            title={isDemo() ? "Demo data can't be changed." : undefined} onClick={apply}>
            {busy ? "Turning on…" : chosen.length === 0 ? "Nothing to turn on"
              : `Turn on ${chosen.length} ${chosen.length === 1 ? "setting" : "settings"}`}
          </Button>
        </>
      )}
    >
      <p className="muted recommended-lead">
        What we recommend for {shown.audience}. It only turns settings on, and you can change each one later on its own page.
      </p>
      {results && (
        <Alert tone={failed ? "bad" : "ok"}>
          {failed ? `${failed} ${failed === 1 ? "setting" : "settings"} couldn't be turned on. The rest are on.` : "Done. These settings are on."}
        </Alert>
      )}
      <Alert>{error}</Alert>
      <ul className="recommended">
        {shown.items.map((item) => (
          <Item key={item.id} item={item} result={results?.[item.id]} chosen={chosen.includes(item.id)}
            onToggle={() => toggle(item.id)} locked={!!results || busy}
            open={item.page ? () => { onClose(); go(item.page as PageId); } : undefined}>
            {item.id === "budget" && item.state === "todo" && chosen.includes("budget") && !results && (
              <div className="row recommended-budget">
                <label className="recommended-amount">
                  <span className="sr-only">Budget in US dollars</span>
                  <span aria-hidden="true">$</span>
                  <input type="number" min={1} max={100000} step={1} inputMode="decimal" value={usd}
                    onChange={(e) => setUsd(e.target.value)} aria-invalid={badBudget} />
                </label>
                <select value={period} onChange={(e) => setPeriod(e.target.value)} aria-label="Budget period">
                  {PERIODS.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
                </select>
              </div>
            )}
          </Item>
        ))}
      </ul>
    </Modal>
  );
}

function Item({ item, result, chosen, onToggle, locked, open, children }: {
  item: RecommendedItem;
  result?: { ok: boolean; message: string };
  chosen: boolean;
  onToggle: () => void;
  locked: boolean;
  open?: () => void;
  children?: ReactNode;
}) {
  const id = `recommended-${item.id}`;
  const status = result ? (result.ok ? "done" : "failed") : item.state;
  return (
    <li className={`recommended-item recommended-${status}`}>
      {item.state === "todo" && !result ? (
        <input id={id} type="checkbox" checked={chosen} onChange={onToggle} disabled={locked} />
      ) : (
        <span className="setup-mark" aria-hidden="true">{item.state === "done" || result?.ok ? tick : null}</span>
      )}
      <div className="recommended-text">
        <label htmlFor={item.state === "todo" && !result ? id : undefined} className="recommended-title">
          {item.title}
          {item.state === "done" && <span className="sr-only"> (already on)</span>}
        </label>
        <div className="muted small">{item.what}</div>
        {result ? (
          <div className={`small ${result.ok ? "recommended-ok" : "recommended-bad"}`} role={result.ok ? undefined : "alert"}>{result.message}</div>
        ) : item.now ? (
          <div className="small recommended-now">
            {item.now}
            {item.state === "done" && open && <> <button className="link-btn" onClick={open}>Change</button></>}
          </div>
        ) : null}
        {children}
      </div>
    </li>
  );
}
