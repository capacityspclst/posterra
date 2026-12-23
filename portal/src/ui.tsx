// Small building blocks. Colors come only from the theme tokens (styles.css).
import { type ReactNode, useCallback, useEffect, useId, useRef, useState } from "react";
import type { AddOn, Me } from "./api";

/**
 * Load data when the page opens or a dependency changes, and every refreshMs if set. Returns the data, an
 * error message, whether it is loading, and reload().
 */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[] = [], refreshMs = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const loader = useRef(load);
  loader.current = load;
  // Only the newest load may set state. When deps change while an older load is
  // still in flight (a period picked quickly), the older answer can arrive last;
  // it would otherwise replace the newer data with data for the old choice.
  const latest = useRef(0);
  const reload = useCallback(async () => {
    const mine = ++latest.current;
    try {
      const result = await loader.current();
      if (mine !== latest.current) return;
      setData(result);
      setError("");
    } catch (e) {
      if (mine !== latest.current) return;
      setError((e as Error).message);
    } finally {
      if (mine === latest.current) setLoading(false);
    }
  }, []);
  useEffect(() => {
    setLoading(true);
    reload();
    if (!refreshMs) return;
    const t = window.setInterval(reload, refreshMs);
    return () => window.clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { data, error, loading, reload };
}

// The intro shows its first line; long intros open with "More".
export function PageHeader({ title, lead, actions }: { title: string; lead?: string; actions?: ReactNode }) {
  const [open, setOpen] = useState(false);
  const long = !!lead && lead.length > 110;
  return (
    <header className="page-header">
      <div style={{ minWidth: 0 }}>
        <h1>{title}</h1>
        {lead && <p className={`lead ${long && !open ? "clamped" : ""}`}>{lead}</p>}
        {long && (
          <button className="lead-more" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
            {open ? "Less" : "More about this page"}
          </button>
        )}
      </div>
      {actions && <div className="actions">{actions}</div>}
    </header>
  );
}

/** A titled card with optional actions in its header. */
export function Card({ id, title, actions, children, className = "" }: { id?: string; title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section id={id} tabIndex={id ? -1 : undefined} className={`card ${className}`}>
      {(title || actions) && (
        <div className="card-head">
          {title && <h2>{title}</h2>}
          {actions && <div className="actions">{actions}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

type Tone = "ok" | "warn" | "bad" | "info" | "muted";

/** A small coloured label. */
export function Badge({ tone = "muted", children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

/** The badge tone for a status word: ok, warn, bad or muted. */
export function statusTone(status: string): Tone {
  if (["ready", "up", "published", "Running", "ok", "Serving", "active"].includes(status)) return "ok";
  if (["pulling", "deploying", "requested", "starting", "Pending"].includes(status)) return "info";
  if (["stopped", "retired", "draft", "revoked", "retiring"].includes(status)) return "muted";
  if (["failed", "down", "missing", "blocked", "expired"].includes(status)) return "bad";
  if (status === "frozen") return "info";
  return "warn";
}

/** A button in one of the console's styles. */
export function Button({
  children,
  onClick,
  variant = "secondary",
  disabled,
  type = "button",
  title,
}: {
  children: ReactNode;
  onClick?: () => void;
  variant?: "primary" | "secondary" | "ghost" | "danger";
  disabled?: boolean;
  type?: "button" | "submit";
  title?: string;
}) {
  return (
    <button type={type} className={`btn btn-${variant}`} onClick={onClick} disabled={disabled} title={title}>
      {children}
    </button>
  );
}

/** A message box. Renders nothing when there is no message. */
export function Alert({ tone = "bad", children }: { tone?: "bad" | "ok" | "info"; children: ReactNode }) {
  if (!children) return null;
  return (
    <div className={`alert alert-${tone}`} role={tone === "bad" ? "alert" : "status"}>
      {children}
    </div>
  );
}

/** The text shown where a list has nothing in it. */
export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

/** A dialog with a title, a body and an optional footer. Escape, the close button or a click outside calls onClose. */
export function Modal({ title, onClose, children, footer }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const element = dialog.current;
    const trigger = document.activeElement;
    element?.showModal();
    return () => {
      element?.close();
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus();
    };
  }, []);
  return (
    <dialog ref={dialog} className="modal" aria-labelledby={titleId}
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="modal-head">
        <h2 id={titleId}>{title}</h2>
        <button className="icon-btn" onClick={onClose} aria-label="Close" autoFocus>×</button>
      </div>
      <div className="modal-body">{children}</div>
      {footer && <div className="modal-foot">{footer}</div>}
    </dialog>
  );
}

/** A form field with its label and an optional hint. */
export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </label>
  );
}

/** A bar showing value out of max, or n/a when there is no value. */
export function Meter({ value, max, label }: { value: number | null | undefined; max: number; label?: string }) {
  if (value == null || !max) return <span className="muted">n/a</span>;
  const pct = Math.min(100, Math.round((100 * value) / max));
  const tone = pct > 90 ? "bad" : pct > 75 ? "warn" : "ok";
  return (
    <div className="meter" title={label}>
      <div className="meter-track">
        <div className={`meter-fill meter-${tone}`} style={{ width: `${pct}%` }} />
      </div>
      <span className="meter-text num">{label ?? `${pct}%`}</span>
    </div>
  );
}

/** A size in B, KB, MB, GB or TB. */
export function bytes(n: number | null | undefined): string {
  if (n == null) return "n/a";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(v >= 100 || i === 0 ? 0 : 1)} ${units[i]}`;
}

/** A token count, shortened to k or M. */
export function tokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

/**
 * How long ago something happened (just now, 5 min ago, 3 h ago), or the date when it is older or still to
 * come.
 */
export function when(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  const s = Math.round((Date.now() - d.getTime()) / 1000);
  // A date still to come (an expiry, a reset): never "just now".
  if (s < -60) return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** A button that copies text and says so. */
export function Copy({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <Button
      variant="ghost"
      onClick={() => {
        navigator.clipboard?.writeText(text);
        setDone(true);
        window.setTimeout(() => setDone(false), 1500);
      }}
    >
      {done ? "Copied" : label}
    </Button>
  );
}

/** Dollars with cents, or <$0.01 for tiny amounts. */
export function usd(n: number | null | undefined): string {
  if (n == null) return "n/a";
  if (n > 0 && n < 0.01) return "<$0.01";
  return `$${n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

/** What each add-on adds and the Helm setting that turns it on (docs/install/add-ons.md). */
export const ADD_ONS: Record<AddOn, { name: string; adds: string; setting: string }> = {
  studio: {
    name: "Studio",
    adds: "the visual agent builder. Builders make agents from approved templates, test them in the Playground and publish them, each with its own gateway key.",
    setting: "langflow.enabled",
  },
  traces: {
    name: "Traces",
    adds: "every agent run and model call, step by step, in Langfuse, with the prompts, tools and timings.",
    setting: "langfuse.enabled",
  },
  dashboards: {
    name: "Dashboards",
    adds: "metrics, alerts and logs for every Posterra service in Prometheus and Grafana, and sending telemetry and alerts to your own tools.",
    setting: "observability.enabled",
  },
};

/** Whether this installation runs an add-on. Consoles talking to an API before 0.8 see every add-on. */
export function hasAddOn(me: Pick<Me, "addons"> | null | undefined, addOn: AddOn): boolean {
  return me?.addons?.[addOn] ?? true;
}

/** Where a page needs an add-on that isn't on: what it adds and how an admin turns it on. */
export function AddOnOff({ addOn }: { addOn: AddOn }) {
  const a = ADD_ONS[addOn];
  return (
    <div className="card addon-off">
      <h3>{a.name} is an add-on, and it isn't turned on</h3>
      <p>{a.name} adds {a.adds}</p>
      <p className="muted">
        An admin turns it on by running the installer again and choosing {a.name}, or by setting <code>{a.setting}: true</code> in the Helm values.
        Nothing else changes, and you can turn it off again. <a href="/docs#add-ons">About add-ons</a>
      </p>
    </div>
  );
}
