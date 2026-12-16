// One reporting period for the console. Changing it on Home, AI usage or
// Compliance carries to the others, and the choice is kept in this browser.
import { useEffect, useState } from "react";

const KEY = "posterra.period";
const EVENT = "posterra:period";
/** The default reporting period in days. */
export const DEFAULT_PERIOD = 30;

function read(): number {
  try {
    const v = Number(window.localStorage.getItem(KEY));
    return Number.isFinite(v) && v > 0 ? v : DEFAULT_PERIOD;
  } catch {
    return DEFAULT_PERIOD;
  }
}

/** The reporting period shared by Home, AI usage and Compliance, and a setter that updates them all. */
export function usePeriod(): [number, (days: number) => void] {
  const [days, setDays] = useState(read);
  useEffect(() => {
    const sync = () => setDays(read());
    window.addEventListener(EVENT, sync);
    return () => window.removeEventListener(EVENT, sync);
  }, []);
  const set = (d: number) => {
    try {
      window.localStorage.setItem(KEY, String(d));
    } catch {
      /* kept for this page only */
    }
    setDays(d);
    window.dispatchEvent(new Event(EVENT));
  };
  return [days, set];
}

/** A period's name, like Last 30 days. */
export const periodLabel = (days: number) => (days === 365 ? "Last 12 months" : `Last ${days} days`);
