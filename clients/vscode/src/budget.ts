// The spend badge: how much of the budget is used, and which color it shows.
// Pure functions, shared by the extension (status bar) and the panel (badge).

import type { Budget } from "./protocol";

/**
 * - none: no budget limit is set, so there's nothing to near
 * - unknown: the gateway didn't say what was spent
 * - ok, notice, warn, critical: green, yellow, orange and red as the budget fills
 * - over: the budget is used up; the gateway refuses model calls until it resets
 */
export type BudgetLevel = "none" | "unknown" | "ok" | "notice" | "warn" | "critical" | "over";

/** The budget as the badge shows it. */
export interface BudgetView {
  level: BudgetLevel;
  spent: number | null;
  limit: number | null;
  /** 0 to 100 and beyond, or null without a limit. */
  percent: number | null;
  /** Short text for the badge, for example "$4.25 / $40". */
  label: string;
  /** A sentence for tooltips and screen readers. */
  detail: string;
}

/** The percentages where the badge turns yellow, orange and red. */
export const DEFAULT_THRESHOLDS: readonly [number, number, number] = [50, 75, 90];

/** Three ascending percentages between 1 and 99, or the defaults. */
export function cleanThresholds(value: unknown): [number, number, number] {
  if (!Array.isArray(value) || value.length !== 3) return [...DEFAULT_THRESHOLDS];
  const t = value.map(Number);
  const valid = t.every((n) => Number.isFinite(n) && n >= 1 && n <= 99) && t[0] < t[1] && t[1] < t[2];
  return valid ? [t[0], t[1], t[2]] : [...DEFAULT_THRESHOLDS];
}

/** The badge level for a share of the budget used. */
export function levelFor(percent: number, thresholds: readonly number[] = DEFAULT_THRESHOLDS): BudgetLevel {
  const [a, b, c] = cleanThresholds(thresholds);
  if (percent >= 100) return "over";
  if (percent >= c) return "critical";
  if (percent >= b) return "warn";
  if (percent >= a) return "notice";
  return "ok";
}

/** Dollars for the badge, shortened to k from $10,000. */
export function money(n: number): string {
  if (n > 0 && n < 0.01) return "<$0.01";
  if (n >= 10_000) return `$${(n / 1000).toFixed(0)}k`;
  if (n >= 1000) return `$${(n / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  if (n >= 100) return `$${Math.round(n)}`;
  if (Number.isInteger(n)) return `$${n}`;
  return `$${n.toFixed(2)}`;
}

const PERIODS: Record<string, string> = { d: "day", h: "hour", m: "minute", s: "second", w: "week", mo: "month" };

/** "30d" becomes "30 days", "1mo" becomes "month". */
export function period(p: string): string {
  const m = /^(\d+)\s*(mo|[smhdw])$/.exec((p || "").trim());
  if (!m) return p || "";
  const n = Number(m[1]);
  const unit = PERIODS[m[2]];
  return n === 1 ? unit : `${n} ${unit}s`;
}

function resetText(at: string | null, now: number): string {
  if (!at) return "";
  const t = Date.parse(at);
  if (!Number.isFinite(t) || t <= now) return "";
  const date = new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return ` It resets on ${date}.`;
}

/**
 * The badge for a key's budget. `pending` is spend this extension has seen since
 * the gateway last reported, worked out from token counts, so the badge moves
 * as you work instead of once a minute. `local` is personal mode: the spend is
 * this computer's own estimate against a monthly budget the developer set.
 */
export function budgetView(
  budget: Budget | null | undefined,
  pending = 0,
  thresholds: readonly number[] = DEFAULT_THRESHOLDS,
  now = Date.now(),
  local = false,
): BudgetView {
  const limit = budget?.limit_usd && budget.limit_usd > 0 ? budget.limit_usd : null;
  const reported = budget?.spent_usd;
  if (reported === null || reported === undefined || !Number.isFinite(reported)) {
    return {
      level: "unknown",
      spent: null,
      limit,
      percent: null,
      label: limit ? `? / ${money(limit)}` : "Spend ?",
      detail: limit
        ? `Posterra couldn't get your spend from the gateway just now. Your budget is ${money(limit)}.`
        : "Posterra couldn't get your spend from the gateway just now.",
    };
  }
  const spent = Math.max(0, reported + Math.max(0, pending));
  const per = budget?.period ? ` every ${period(budget.period)}` : "";
  if (!limit) {
    return {
      level: "none",
      spent,
      limit: null,
      percent: null,
      label: money(spent),
      detail: local
        ? `${money(spent)} spent this month, worked out on this computer from token counts. Set a monthly budget in Posterra Code's settings to keep an eye on it.`
        : `${money(spent)} spent. Your key has no budget limit.${resetText(budget?.resets_at ?? null, now)}`,
    };
  }
  const percent = (spent / limit) * 100;
  const level = levelFor(percent, thresholds);
  const shown = Math.floor(percent);
  const left = Math.max(0, limit - spent);
  const lead = local
    ? level === "over"
      ? `Monthly budget used up: ${money(spent)} of ${money(limit)}. Posterra Code pauses model calls until next month, or raise the budget in its settings.`
      : `${money(spent)} of your ${money(limit)} monthly budget used (${shown}%), ${money(left)} left. Worked out on this computer from token counts; your provider's bill is the final word.`
    : level === "over"
      ? `Budget used up: ${money(spent)} of ${money(limit)}${per}. Model calls are refused until it resets.`
      : `${money(spent)} of ${money(limit)}${per} used (${shown}%), ${money(left)} left.`;
  return {
    level,
    spent,
    limit,
    percent,
    label: `${money(spent)} / ${money(limit)}`,
    detail: `${lead}${resetText(budget?.resets_at ?? null, now)}`,
  };
}
