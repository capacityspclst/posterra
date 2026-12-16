// Tests for the spend badge: colours, thresholds and the text it shows.

import assert from "node:assert/strict";
import { test } from "node:test";
import { budgetView, cleanThresholds, levelFor, money, period } from "../src/budget";

const b = (spent: number | null, limit: number | null, extra: Partial<{ period: string; resets_at: string | null }> = {}) => ({
  spent_usd: spent,
  limit_usd: limit,
  period: extra.period ?? "30d",
  resets_at: extra.resets_at ?? null,
});

test("the badge changes color as the budget fills", () => {
  assert.equal(budgetView(b(0, 40)).level, "ok");
  assert.equal(budgetView(b(19.99, 40)).level, "ok");
  assert.equal(budgetView(b(20, 40)).level, "notice"); // 50%
  assert.equal(budgetView(b(30, 40)).level, "warn"); // 75%
  assert.equal(budgetView(b(36, 40)).level, "critical"); // 90%
  assert.equal(budgetView(b(39.99, 40)).level, "critical");
  assert.equal(budgetView(b(40, 40)).level, "over");
  assert.equal(budgetView(b(55, 40)).level, "over");
});

test("spend this window has seen but the gateway hasn't reported yet moves the badge", () => {
  const v = budgetView(b(29, 40), 2);
  assert.equal(v.spent, 31);
  assert.equal(v.level, "warn");
  assert.equal(v.label, "$31 / $40");
});

test("custom thresholds apply, and bad ones fall back to the defaults", () => {
  assert.equal(levelFor(30, [20, 40, 60]), "notice");
  assert.equal(levelFor(65, [20, 40, 60]), "critical");
  assert.deepEqual(cleanThresholds([90, 50, 75]), [50, 75, 90]);
  assert.deepEqual(cleanThresholds([10, 20]), [50, 75, 90]);
  assert.deepEqual(cleanThresholds("x"), [50, 75, 90]);
  assert.deepEqual(cleanThresholds([0, 50, 100]), [50, 75, 90]);
});

test("without a limit the badge shows spend in a neutral color", () => {
  const v = budgetView(b(4.25, null));
  assert.equal(v.level, "none");
  assert.equal(v.label, "$4.25");
  assert.equal(v.percent, null);
  assert.match(v.detail, /no budget limit/);
});

test("when the gateway didn't report spend the badge says so", () => {
  const v = budgetView(b(null, 40));
  assert.equal(v.level, "unknown");
  assert.equal(v.label, "? / $40");
  assert.equal(budgetView(undefined).level, "unknown");
});

test("the detail says what's left, the period and the reset date", () => {
  const now = Date.parse("2026-12-12T00:00:00Z");
  const v = budgetView(b(10, 40, { resets_at: "2027-01-01T00:00:00Z" }), 0, undefined, now);
  assert.match(v.detail, /\$10 of \$40 every 30 days used \(25%\), \$30 left\./);
  assert.match(v.detail, /resets on/);
  const over = budgetView(b(41, 40), 0, undefined, now);
  assert.match(over.detail, /Budget used up/);
  // A reset in the past isn't shown
  assert.doesNotMatch(budgetView(b(1, 40, { resets_at: "2026-01-01T00:00:00Z" }), 0, undefined, now).detail, /resets/);
});

test("money and periods read naturally", () => {
  assert.equal(money(0), "$0");
  assert.equal(money(0.004), "<$0.01");
  assert.equal(money(4.256), "$4.26");
  assert.equal(money(40), "$40");
  assert.equal(money(123.4), "$123");
  assert.equal(money(1500), "$1.5k");
  assert.equal(money(25_000), "$25k");
  assert.equal(period("30d"), "30 days");
  assert.equal(period("1mo"), "month");
  assert.equal(period("7d"), "7 days");
  assert.equal(period("1d"), "day");
  assert.equal(period("weird"), "weird");
});
