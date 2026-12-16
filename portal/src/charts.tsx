// Charts for the console: plain SVG and HTML, no chart library. Colors come
// from the --chart-* and status tokens in styles.css, so light and dark mode
// each get their own validated steps. Every chart has a hover tooltip, a
// legend when it shows two or more series, and an accessible name.
import { type ReactNode, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

// Categorical slots in fixed order. Never cycle past five: fold the rest into "Other".
export const SERIES = ["var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)"];
/** The colour for the "Other" slice. */
export const OTHER = "var(--chart-other)";
/** Status colours for charts: ok, warn, bad, info and muted. */
export const STATUS = {
  ok: "var(--status-ok)",
  warn: "var(--status-warn)",
  bad: "var(--status-bad)",
  info: "var(--status-info)",
  muted: "var(--status-muted)",
};

// Fills light enough that a label inside them needs near-black ink, not white.
const LIGHT_FILLS = new Set([SERIES[1], SERIES[2], OTHER, STATUS.warn, STATUS.muted]);
/** Label colour that reads on this fill: near-black on light fills, white otherwise. */
export const inkOn = (fill: string) => (LIGHT_FILLS.has(fill) ? "#161b33" : "#fff");

/** Formats a number for an axis or label. */
export type Fmt = (n: number) => string;
/** A number shortened to k, M or B. */
export const compact: Fmt = (n) => {
  const a = Math.abs(n);
  if (a >= 1e9) return `${+(n / 1e9).toFixed(1)}B`;
  if (a >= 1e6) return `${+(n / 1e6).toFixed(1)}M`;
  if (a >= 1e4) return `${+(n / 1e3).toFixed(1)}K`;
  return n.toLocaleString(undefined, { maximumFractionDigits: a < 10 ? 1 : 0 });
};
/** Dollars shortened to k or M. */
export const money: Fmt = (n) => {
  const a = Math.abs(n);
  if (a >= 1e6) return `$${+(n / 1e6).toFixed(1)}M`;
  if (a >= 1e4) return `$${+(n / 1e3).toFixed(1)}K`;
  return `$${n.toLocaleString(undefined, { maximumFractionDigits: a < 100 ? 2 : 0 })}`;
};
/** A share as a whole percentage. */
export const pct: Fmt = (n) => `${Math.round(n * 100)}%`;

function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [w, setW] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setW(el.clientWidth);
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

// Clean axis ticks: 0 and 3-4 round steps up to the max.
function ticks(max: number, count = 4): number[] {
  if (max <= 0) return [0, 1];
  const raw = max / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? raw;
  const out = [];
  for (let v = 0; v <= max + step * 0.001; v += step) out.push(v);
  if (out[out.length - 1] < max) out.push(out[out.length - 1] + step);
  return out;
}

/** A chart legend: a swatch, label and optional value per item. */
export function Legend({ items }: { items: { label: string; color: string; value?: string }[] }) {
  return (
    <ul className="legend">
      {items.map((i) => (
        <li key={i.label}>
          <span className="swatch" style={{ background: i.color }} aria-hidden="true" />
          {i.label}
          {i.value && <span className="legend-value num">{i.value}</span>}
        </li>
      ))}
    </ul>
  );
}

type Tip = { x: number; y: number; title: string; rows: { label: string; color: string; value: string }[] } | null;

function Tooltip({ tip, width }: { tip: Tip; width: number }) {
  if (!tip) return null;
  const left = Math.min(Math.max(tip.x + 12, 0), Math.max(0, width - 200));
  return (
    <div className="chart-tip" style={{ left, top: Math.max(0, tip.y - 8) }} role="status">
      <div className="chart-tip-title">{tip.title}</div>
      {tip.rows.map((r) => (
        <div key={r.label} className="chart-tip-row">
          <span className="swatch" style={{ background: r.color }} aria-hidden="true" />
          <span>{r.label}</span>
          <span className="num">{r.value}</span>
        </div>
      ))}
    </div>
  );
}

/** One series in a chart: its data key, label and colour. */
export interface Series {
  key: string;
  label: string;
  color?: string;
}

const shortDay = (s: string) => {
  const d = new Date(s.length === 10 ? `${s}T00:00:00` : s);
  return isNaN(d.getTime()) ? s : d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
};

// Time series: lines with a light area wash, optionally stacked. One y axis.
export function AreaChart({
  data,
  x,
  series,
  stacked = false,
  format = compact,
  height = 220,
  xLabel = shortDay,
  label,
}: {
  data: Record<string, number | string>[];
  x: string;
  series: Series[];
  stacked?: boolean;
  format?: Fmt;
  height?: number;
  xLabel?: (v: string) => string;
  label: string;
}) {
  const [ref, w] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const colors = series.map((s, i) => s.color ?? SERIES[i]);
  const pad = { l: 44, r: 12, t: 10, b: 24 };
  const iw = Math.max(10, w - pad.l - pad.r);
  const ih = height - pad.t - pad.b;
  const vals = data.map((d) => series.map((s) => Number(d[s.key]) || 0));
  const tops = vals.map((v) => (stacked ? v.reduce((a, b) => a + b, 0) : Math.max(0, ...v)));
  const yt = ticks(Math.max(0, ...tops));
  const ymax = yt[yt.length - 1] || 1;
  const X = (i: number) => pad.l + (data.length < 2 ? iw / 2 : (i * iw) / (data.length - 1));
  const Y = (v: number) => pad.t + ih - (v / ymax) * ih;
  const layers = series.map((_, si) =>
    vals.map((v) => {
      const lo = stacked ? v.slice(0, si).reduce((a, b) => a + b, 0) : 0;
      return [lo, lo + v[si]];
    }),
  );
  // A stacked layer's top edge is drawn only where the layer has a value:
  // a zero layer would otherwise outline the layer below in its own colour.
  const line = (si: number) => {
    const shown = (i: number) => !stacked || si === 0 || vals[i][si] > 0 || (i > 0 && vals[i - 1][si] > 0) || (i + 1 < vals.length && vals[i + 1][si] > 0);
    let d = "";
    let open = false;
    layers[si].forEach(([, hi], i) => {
      const seg = i > 0 && open && (!stacked || si === 0 || vals[i - 1][si] > 0 || vals[i][si] > 0);
      if (!shown(i)) {
        open = false;
        return;
      }
      d += `${seg ? "L" : "M"}${X(i)},${Y(hi)}`;
      open = true;
    });
    return d;
  };
  const area = (si: number) =>
    `${line(si)}L${layers[si]
      .map(([lo], i) => [i, lo] as const)
      .reverse()
      .map(([i, lo]) => `${X(i)},${Y(lo)}`)
      .join("L")}Z`;
  const step = Math.max(1, Math.ceil(data.length / Math.max(2, Math.floor(iw / 80))));
  const tip: Tip =
    hover == null
      ? null
      : {
          x: X(hover),
          y: pad.t,
          title: xLabel(String(data[hover][x])),
          rows: series.map((s, si) => ({ label: s.label, color: colors[si], value: format(vals[hover][si]) })).reverse(),
        };
  return (
    <div className="chart" ref={ref}>
      {series.length > 1 && <Legend items={series.map((s, i) => ({ label: s.label, color: colors[i] }))} />}
      <div className="chart-plot" style={{ height }}>
        {w > 0 && (
          <svg
            width={w}
            height={height}
            role="img"
            aria-label={label}
            onMouseLeave={() => setHover(null)}
            onMouseMove={(e) => {
              const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
              const i = Math.round(((e.clientX - r.left - pad.l) / iw) * (data.length - 1));
              setHover(data.length ? Math.min(data.length - 1, Math.max(0, i)) : null);
            }}
          >
            {yt.map((t) => (
              <g key={t}>
                <line className="grid-line" x1={pad.l} x2={w - pad.r} y1={Y(t)} y2={Y(t)} />
                <text className="axis-text" x={pad.l - 8} y={Y(t)} dy="0.32em" textAnchor="end">
                  {format(t)}
                </text>
              </g>
            ))}
            {data.map((d, i) =>
              i % step === 0 || i === data.length - 1 ? (
                <text key={i} className="axis-text" x={X(i)} y={height - 6} textAnchor={i === 0 ? "start" : i === data.length - 1 ? "end" : "middle"}>
                  {i === data.length - 1 || data.length - 1 - i >= step * 0.6 ? xLabel(String(d[x])) : ""}
                </text>
              ) : null,
            )}
            {series.map((s, si) => (
              <path key={`a${s.key}`} d={area(si)} fill={colors[si]} opacity={stacked ? 0.18 : 0.1} />
            ))}
            {series.map((s, si) => (
              <path key={`l${s.key}`} d={line(si)} fill="none" stroke={colors[si]} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            ))}
            {data.length === 1 &&
              series.map((s, si) => <circle key={`p${s.key}`} cx={X(0)} cy={Y(layers[si][0][1])} r={4} fill={colors[si]} className="ringed" />)}
            {hover != null && (
              <g>
                <line className="crosshair" x1={X(hover)} x2={X(hover)} y1={pad.t} y2={pad.t + ih} />
                {series.map((s, si) => (
                  <circle key={s.key} cx={X(hover)} cy={Y(layers[si][hover][1])} r={4} fill={colors[si]} className="ringed" />
                ))}
              </g>
            )}
          </svg>
        )}
        <Tooltip tip={tip} width={w} />
      </div>
    </div>
  );
}

// Columns over categories or days, stacked when there are several series.
export function BarChart({
  data,
  x,
  series,
  format = compact,
  height = 200,
  xLabel = (v: string) => v,
  label,
}: {
  data: Record<string, number | string>[];
  x: string;
  series: Series[];
  format?: Fmt;
  height?: number;
  xLabel?: (v: string) => string;
  label: string;
}) {
  const [ref, w] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const colors = series.map((s, i) => s.color ?? SERIES[i]);
  const pad = { l: 44, r: 8, t: 10, b: 24 };
  const iw = Math.max(10, w - pad.l - pad.r);
  const ih = height - pad.t - pad.b;
  const vals = data.map((d) => series.map((s) => Number(d[s.key]) || 0));
  const yt = ticks(Math.max(0, ...vals.map((v) => v.reduce((a, b) => a + b, 0))));
  const ymax = yt[yt.length - 1] || 1;
  const band = iw / Math.max(1, data.length);
  const bw = Math.max(2, Math.min(24, band - 2));
  const Y = (v: number) => pad.t + ih - (v / ymax) * ih;
  const step = Math.max(1, Math.ceil(data.length / Math.max(2, Math.floor(iw / 70))));
  const tip: Tip =
    hover == null
      ? null
      : {
          x: pad.l + band * hover + band / 2,
          y: pad.t,
          title: xLabel(String(data[hover][x])),
          rows: series.map((s, si) => ({ label: s.label, color: colors[si], value: format(vals[hover][si]) })).reverse(),
        };
  return (
    <div className="chart" ref={ref}>
      {series.length > 1 && <Legend items={series.map((s, i) => ({ label: s.label, color: colors[i] }))} />}
      <div className="chart-plot" style={{ height }}>
        {w > 0 && (
          <svg width={w} height={height} role="img" aria-label={label} onMouseLeave={() => setHover(null)}>
            {yt.map((t) => (
              <g key={t}>
                <line className="grid-line" x1={pad.l} x2={w - pad.r} y1={Y(t)} y2={Y(t)} />
                <text className="axis-text" x={pad.l - 8} y={Y(t)} dy="0.32em" textAnchor="end">
                  {format(t)}
                </text>
              </g>
            ))}
            {data.map((d, i) => {
              const cx = pad.l + band * i + band / 2;
              let acc = 0;
              const segs = vals[i].map((v, si) => {
                const y0 = Y(acc);
                acc += v;
                const y1 = Y(acc);
                return { si, y0, y1, v };
              });
              const lastVisible = [...segs].reverse().find((s) => s.v > 0)?.si;
              return (
                <g key={i} onMouseEnter={() => setHover(i)}>
                  <rect x={pad.l + band * i} y={pad.t} width={band} height={ih} fill="transparent" />
                  {segs.map(({ si, y0, y1, v }) => {
                    if (v <= 0) return null;
                    const h = Math.max(1, y0 - y1 - (si === lastVisible ? 0 : 2));
                    const top = si === lastVisible;
                    const r = top ? Math.min(4, h, bw / 2) : 0;
                    const xL = cx - bw / 2;
                    const yb = y0;
                    const yTop = yb - h;
                    const path = `M${xL},${yb}V${yTop + r}Q${xL},${yTop} ${xL + r},${yTop}H${xL + bw - r}Q${xL + bw},${yTop} ${xL + bw},${yTop + r}V${yb}Z`;
                    return <path key={si} d={path} fill={colors[si]} opacity={hover == null || hover === i ? 1 : 0.55} />;
                  })}
                  {(i % step === 0 || i === data.length - 1) && (
                    <text className="axis-text" x={cx} y={height - 6} textAnchor="middle">
                      {data.length - 1 - i >= step * 0.6 || i === data.length - 1 ? xLabel(String(d[x])) : ""}
                    </text>
                  )}
                </g>
              );
            })}
          </svg>
        )}
        <Tooltip tip={tip} width={w} />
      </div>
    </div>
  );
}

// Ranked horizontal bars with the label and value as text, for "top N" lists.
export function BarList({
  items,
  format = compact,
  color = SERIES[0],
  max,
  onSelect,
  label,
}: {
  items: { label: ReactNode; key?: string; value: number; sub?: ReactNode; color?: string; title?: string }[];
  format?: Fmt;
  color?: string;
  max?: number;
  onSelect?: (key: string) => void;
  label: string;
}) {
  const top = max ?? Math.max(0, ...items.map((i) => i.value));
  return (
    <ul className="bar-list" aria-label={label}>
      {items.map((it, n) => {
        const inner = (
          <>
            <div className="bar-list-text">
              <span className="bar-list-label">{it.label}</span>
              {it.sub && <span className="muted small">{it.sub}</span>}
              <span className="bar-list-value num">{format(it.value)}</span>
            </div>
            <div className="bar-list-track" title={it.title}>
              <div className="bar-list-fill" style={{ width: `${top ? (100 * it.value) / top : 0}%`, background: it.color ?? color }} />
            </div>
          </>
        );
        return (
          <li key={it.key ?? n}>
            {onSelect && it.key ? (
              <button className="bar-list-btn" onClick={() => onSelect(it.key!)}>
                {inner}
              </button>
            ) : (
              inner
            )}
          </li>
        );
      })}
    </ul>
  );
}

// Parts of a whole, as a ring with the total in the middle and a legend beside it.
export function Donut({
  items,
  format = compact,
  center,
  centerLabel,
  size = 148,
  label,
}: {
  items: { label: string; value: number; color: string }[];
  format?: Fmt;
  center?: string;
  centerLabel?: string;
  size?: number;
  label: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const total = items.reduce((a, b) => a + b.value, 0);
  const r = size / 2 - 10;
  const c = 2 * Math.PI * r;
  const gap = items.filter((i) => i.value > 0).length > 1 ? 3 : 0;
  let acc = 0;
  const h = hover != null ? items[hover] : null;
  return (
    <div className="donut">
      <div className="donut-ring" style={{ width: size, height: size }}>
        <svg
          width={size}
          height={size}
          role="img"
          aria-label={`${label}: ${items.map((i) => `${i.label} ${format(i.value)}`).join(", ")}`}
          onMouseLeave={() => setHover(null)}
        >
          <circle cx={size / 2} cy={size / 2} r={r} fill="none" className="donut-track" strokeWidth={14} />
          {total > 0 &&
            items.map((it, i) => {
              if (it.value <= 0) return null;
              const len = (it.value / total) * c;
              const off = acc;
              acc += len;
              return (
                <circle
                  key={it.label}
                  cx={size / 2}
                  cy={size / 2}
                  r={r}
                  fill="none"
                  stroke={it.color}
                  strokeWidth={hover === i ? 18 : 14}
                  strokeDasharray={`${Math.max(0.5, len - gap)} ${c}`}
                  strokeDashoffset={-off}
                  transform={`rotate(-90 ${size / 2} ${size / 2})`}
                  onMouseEnter={() => setHover(i)}
                  style={{ transition: "stroke-width .12s" }}
                />
              );
            })}
        </svg>
        <div className="donut-center">
          <div className="donut-value">{h ? format(h.value) : (center ?? format(total))}</div>
          <div className="donut-label">{h ? h.label : centerLabel}</div>
        </div>
      </div>
      <Legend items={items.map((i) => ({ label: i.label, color: i.color, value: total ? `${format(i.value)} · ${pct(i.value / total)}` : format(i.value) }))} />
    </div>
  );
}

// One whole split into parts, as a tall bar with shares printed inside.
export function SegmentBar({
  parts,
  format = compact,
  label,
  thin = false,
}: {
  parts: { label: string; value: number; color: string }[];
  format?: Fmt;
  label: string;
  thin?: boolean;
}) {
  const total = parts.reduce((a, b) => a + b.value, 0);
  return (
    <div className="segment">
      <div className={`segment-bar ${thin ? "thin" : ""}`} role="img" aria-label={`${label}: ${parts.map((p) => `${p.label} ${format(p.value)}`).join(", ")}`}>
        {total > 0 &&
          parts
            .filter((p) => p.value > 0)
            .map((p) => {
              const share = p.value / total;
              return (
                <div
                  key={p.label}
                  className="segment-part"
                  style={{ flexGrow: p.value, background: p.color, color: inkOn(p.color) }}
                  title={`${p.label}: ${format(p.value)} (${pct(share)})`}
                >
                  {!thin && share >= 0.09 && <span>{pct(share)}</span>}
                </div>
              );
            })}
      </div>
      {!thin && <Legend items={parts.map((p) => ({ label: p.label, color: p.color, value: format(p.value) }))} />}
    </div>
  );
}

/** A small line chart with no axes, for a trend next to a number. */
export function Sparkline({ values, color = SERIES[0], height = 32, label }: { values: number[]; color?: string; height?: number; label?: string }) {
  const [ref, w] = useWidth<HTMLDivElement>();
  const max = Math.max(0, ...values) || 1;
  const n = values.length;
  const X = (i: number) => (n < 2 ? w / 2 : 2 + (i * (w - 4)) / (n - 1));
  const Y = (v: number) => 3 + (height - 6) * (1 - v / max);
  const d = values.map((v, i) => `${i ? "L" : "M"}${X(i)},${Y(v)}`).join("");
  return (
    <div className="spark" ref={ref} style={{ height }}>
      {w > 0 && n > 0 && (
        <svg width={w} height={height} role="img" aria-label={label ?? "Trend"}>
          <path d={`${d}L${X(n - 1)},${height}L${X(0)},${height}Z`} fill={color} opacity={0.1} />
          <path d={d} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
          <circle cx={X(n - 1)} cy={Y(values[n - 1])} r={3.5} fill={color} className="ringed" />
        </svg>
      )}
    </div>
  );
}

// A share of 0..1 as a ring. Tone picks the status color.
export function Gauge({
  value,
  label,
  sub,
  tone,
  size = 92,
}: {
  value: number | null;
  label: string;
  sub?: ReactNode;
  tone?: keyof typeof STATUS;
  size?: number;
}) {
  const r = size / 2 - 8;
  const c = 2 * Math.PI * r;
  const v = value == null ? 0 : Math.max(0, Math.min(1, value));
  const t = tone ?? (v >= 0.8 ? "ok" : v >= 0.5 ? "warn" : "bad");
  return (
    <div className="gauge">
      <div className="gauge-ring" style={{ width: size, height: size }}>
        <svg width={size} height={size} role="img" aria-label={`${label}: ${value == null ? "no data" : pct(v)}`}>
          <circle cx={size / 2} cy={size / 2} r={r} fill="none" className="donut-track" strokeWidth={9} />
          {value != null && (
            <circle
              cx={size / 2}
              cy={size / 2}
              r={r}
              fill="none"
              stroke={STATUS[t]}
              strokeWidth={9}
              strokeLinecap="round"
              strokeDasharray={`${v * c} ${c}`}
              transform={`rotate(-90 ${size / 2} ${size / 2})`}
            />
          )}
        </svg>
        <div className="donut-center">
          <div className="gauge-value">{value == null ? "–" : pct(v)}</div>
        </div>
      </div>
      <div className="gauge-text">
        <div className="gauge-label">{label}</div>
        {sub && <div className="muted small">{sub}</div>}
      </div>
    </div>
  );
}

// A headline number with optional trend and change. Up is good unless upIsBad.
export function Stat({
  label,
  value,
  sub,
  trend,
  delta,
  upIsBad = false,
  tone,
  icon,
  onClick,
}: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  trend?: number[];
  delta?: number | null;
  upIsBad?: boolean;
  tone?: "ok" | "warn" | "bad" | "info";
  icon?: ReactNode;
  onClick?: () => void;
}) {
  const good = delta == null || delta === 0 ? null : delta > 0 !== upIsBad;
  const body = (
    <>
      <div className="stat-head">
        {icon && <span className={`stat-icon ${tone ? `tone-${tone}` : ""}`}>{icon}</span>}
        <span className="stat-label">{label}</span>
      </div>
      <div className="stat-value">{value}</div>
      <div className="stat-foot">
        {delta != null && delta !== 0 && (
          <span className={`delta ${good ? "delta-good" : "delta-bad"}`}>
            {delta > 0 ? "▲" : "▼"} {pct(Math.abs(delta))}
          </span>
        )}
        {sub && <span className="muted small">{sub}</span>}
      </div>
      {trend && trend.length > 1 && <Sparkline values={trend} color={tone === "bad" ? STATUS.bad : SERIES[0]} height={30} label={`${label} trend`} />}
    </>
  );
  return onClick ? (
    <button className={`stat card stat-btn ${tone ? `stat-${tone}` : ""}`} onClick={onClick}>
      {body}
    </button>
  ) : (
    <div className={`stat card ${tone ? `stat-${tone}` : ""}`}>{body}</div>
  );
}

// Daily rows from the API list only days with data. Fill the window with empty
// days, so one busy day draws as a peak instead of a chart with nothing on it.
export function fillDays<T extends { day: string }>(rows: T[], days: number, blank: (day: string) => T): T[] {
  const have = new Map(rows.map((r) => [r.day.slice(0, 10), r]));
  const out: T[] = [];
  const now = new Date();
  for (let i = days - 1; i >= 0; i--) {
    const day = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() - i)).toISOString().slice(0, 10);
    out.push(have.get(day) ?? blank(day));
  }
  // Keep any row outside the window (clock skew) rather than drop real data.
  const seen = new Set(out.map((r) => r.day.slice(0, 10)));
  return [...rows.filter((r) => !seen.has(r.day.slice(0, 10))), ...out].sort((a, b) => a.day.localeCompare(b.day));
}

// Bucket ISO timestamps into the last `days` days, oldest first.
export function perDay<T>(
  rows: T[],
  at: (r: T) => string | null | undefined,
  days: number,
  value: (r: T) => number = () => 1,
): { day: string; value: number }[] {
  const out = new Map<string, number>();
  const today = new Date();
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(today.getFullYear(), today.getMonth(), today.getDate() - i);
    out.set(d.toLocaleDateString("en-CA"), 0);
  }
  for (const r of rows) {
    const s = at(r);
    if (!s) continue;
    const k = new Date(s).toLocaleDateString("en-CA");
    if (out.has(k)) out.set(k, (out.get(k) ?? 0) + value(r));
  }
  return [...out].map(([day, value]) => ({ day, value }));
}

/** False on the first render and true after it. */
export function useMounted() {
  const [m, setM] = useState(false);
  useEffect(() => setM(true), []);
  return m;
}

/** The top n rows by value, with the rest folded into Other. Memoised. */
export function useTop<T>(rows: T[], key: (r: T) => string, value: (r: T) => number, n = 5): { label: string; value: number }[] {
  return useMemo(() => top(rows, key, value, n), [rows, key, value, n]);
}

/** The top n labels by summed value, with the rest folded into Other. */
export function top<T>(rows: T[], key: (r: T) => string, value: (r: T) => number = () => 1, n = 5): { label: string; value: number }[] {
  const m = new Map<string, number>();
  for (const r of rows) m.set(key(r), (m.get(key(r)) ?? 0) + value(r));
  const all = [...m].map(([label, value]) => ({ label, value })).sort((a, b) => b.value - a.value);
  if (all.length <= n) return all;
  const rest = all.slice(n - 1).reduce((a, b) => a + b.value, 0);
  return [...all.slice(0, n - 1), { label: "Other", value: rest }];
}
