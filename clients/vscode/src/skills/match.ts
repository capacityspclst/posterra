// Matching what the developer typed to the closest skill, and reading failing
// tests from earlier output. No Node or VS Code imports: the panel runs the
// matching as the developer types, without a model call.

import type { SkillCard } from "../protocol";

const STOP = new Set(
  "a an and are as at be but by can do does for from how i in into is it its me my of on or please so that the this to up us we what when where which why will with you your".split(
    " ",
  ),
);

/** Lowercase words, without common short words, with simple plural and -ing endings removed. */
export function words(text: string): string[] {
  return (text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [])
    .filter((w) => w.length > 1 && !STOP.has(w))
    .map((w) => w.replace(/(ing|ies|es|s)$/, (end) => (end === "ies" ? "y" : "")).replace(/(.)\1$/, "$1"))
    .filter((w) => w.length > 1);
}

/** A skill suggested for what the developer typed, and the words that matched. */
export interface Suggestion {
  skill: SkillCard;
  /** The words that matched, as the developer typed them, for "why". */
  because: string[];
}

/**
 * The skill whose name, title and description share the most words with the
 * text. Title words count double. Null when nothing is a clear match.
 */
export function suggestSkill(text: string, skills: readonly SkillCard[]): Suggestion | null {
  const typed = (text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []).filter((w) => w.length > 1 && !STOP.has(w));
  const asked = new Map<string, string>();
  for (const w of typed) {
    const [stem] = words(w);
    if (stem && !asked.has(stem)) asked.set(stem, w);
  }
  if (asked.size < 2) return null;
  let best: Suggestion | null = null;
  let bestScore = 0;
  for (const s of skills) {
    const title = new Set(words(`${s.title} ${s.name}`));
    const body = new Set(words(s.description));
    let score = 0;
    const because: string[] = [];
    for (const [stem, original] of asked) {
      const w = title.has(stem) ? 2 : body.has(stem) ? 1 : 0;
      if (w) {
        score += w;
        because.push(original);
      }
    }
    if (score > bestScore) {
      bestScore = score;
      best = { skill: s, because };
    }
  }
  // Two title words, or a title word and a description word.
  return best && bestScore >= 3 ? best : null;
}

/**
 * Failing tests named in earlier command output (pytest, unittest, Jest and
 * Vitest, Mocha, Go, Cargo, JUnit), newest output first, without repeats.
 */
export function failingTests(outputs: readonly string[], limit = 8): string[] {
  const found: string[] = [];
  const add = (t: string) => {
    const v = t.trim();
    if (v && v.length < 200 && !found.includes(v)) found.push(v);
  };
  for (const out of outputs) {
    for (const raw of out.split(/\r?\n/)) {
      const line = raw.replace(/\x1b\[[0-9;]*m/g, "");
      let m: RegExpExecArray | null;
      if ((m = /^FAILED\s+(\S+::\S+)/.exec(line))) add(m[1]); // pytest summary
      else if ((m = /^(\S+\.py::\S+)\s+FAILED\b/.exec(line))) add(m[1]); // pytest -v
      else if ((m = /^(?:FAIL|ERROR):\s+(\w+)\s+\(([\w.]+)\)/.exec(line))) add(`${m[2]}.${m[1]}`); // unittest
      else if ((m = /^\s*[●]\s+(.+?)\s*$/.exec(line)) && !/^Console/.test(m[1])) add(m[1].replace(/\s+›\s+/g, " › ")); // Jest
      else if ((m = /^\s*(?:FAIL|×|✕)\s+(\S+\.(?:test|spec)\.[jt]sx?)\s*(?:>\s*(.+?))?\s*(?:\d+ms)?$/.exec(line))) add(m[2] ? `${m[1]} > ${m[2]}` : m[1]); // Vitest, Jest files
      else if ((m = /^\s*--- FAIL:\s+(\S+)/.exec(line))) add(m[1]); // go test
      else if ((m = /^test\s+(\S+)\s+\.\.\.\s+FAILED/.exec(line))) add(m[1]); // cargo test
      else if ((m = /^\[ERROR\]\s+(\w+)\.(\w+):\d+/.exec(line))) add(`${m[1]}.${m[2]}`); // Maven Surefire
      if (found.length >= limit) return found;
    }
  }
  return found;
}
