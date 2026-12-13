// The skill format: an Agent Skills folder (https://agentskills.io/specification)
// with SKILL.md kept strictly to the standard, and Posterra's own settings in a
// posterra.yaml beside it (ADR-0023). Other agents ignore posterra.yaml, and a
// skill without one works with safe defaults.
//
// No Node or VS Code imports, so tests can run it.

import { parse as parseYaml } from "yaml";
import type { AskSpec, ChoiceSource, Level, Role, SkillIcon } from "../protocol";

/** The front-matter fields the standard allows; skills-ref rejects any other. */
export const ALLOWED_FIELDS = new Set(["name", "description", "license", "allowed-tools", "metadata", "compatibility"]);
const MAX_NAME = 64;
const MAX_DESCRIPTION = 1024;
const MAX_COMPATIBILITY = 500;

export const LEVELS: readonly Level[] = ["guided", "standard", "expert"];
const ROLES: readonly Role[] = ["plan", "act", "fast"];
const CHOICE_SOURCES: readonly ChoiceSource[] = ["failing-tests", "open-files", "changed-files"];
const ICONS: readonly SkillIcon[] = ["book", "search", "beaker", "wrench", "plus", "sparkle", "eye", "commit"];
/** What the runner can gather and attach before the first model call. */
export const ATTACHMENTS = ["git-diff"] as const;
export type Attachment = (typeof ATTACHMENTS)[number];

export interface SkillMd {
  meta: Record<string, unknown>;
  body: string;
}

/** Splits SKILL.md into its YAML front matter and the instructions after it. */
export function parseSkillMd(text: string): SkillMd {
  const t = text.replace(/^﻿/, "");
  const m = /^---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(\r?\n|$)/.exec(t);
  if (!m) throw new Error("SKILL.md must start with YAML front matter between --- lines");
  let meta: unknown;
  try {
    meta = parseYaml(m[1]);
  } catch (err) {
    throw new Error(`SKILL.md front matter isn't valid YAML: ${err instanceof Error ? err.message.split("\n")[0] : String(err)}`);
  }
  if (!meta || typeof meta !== "object" || Array.isArray(meta)) throw new Error("SKILL.md front matter must be a YAML mapping");
  return { meta: meta as Record<string, unknown>, body: t.slice(m[0].length).trim() };
}

/**
 * The standard's checks, as skills-ref validate makes them: only the allowed
 * fields; a lowercase name of letters, digits and single hyphens that matches
 * its folder; a description of at most 1024 characters. Returns the problems.
 */
export function validateMeta(meta: Record<string, unknown>, dirName?: string): string[] {
  const errors: string[] = [];
  const extra = Object.keys(meta).filter((k) => !ALLOWED_FIELDS.has(k)).sort();
  if (extra.length) errors.push(`unexpected front-matter fields: ${extra.join(", ")} (Posterra's settings go in posterra.yaml)`);
  const rawName = meta.name;
  if (typeof rawName !== "string" || !rawName.trim()) {
    errors.push("'name' must be a non-empty string");
  } else {
    const name = rawName.trim().normalize("NFKC");
    if ([...name].length > MAX_NAME) errors.push(`name '${name}' is longer than ${MAX_NAME} characters`);
    if (name !== name.toLowerCase()) errors.push(`name '${name}' must be lowercase`);
    if (name.startsWith("-") || name.endsWith("-")) errors.push("name can't start or end with a hyphen");
    if (name.includes("--")) errors.push("name can't contain two hyphens in a row");
    if (!/^[\p{L}\p{N}-]+$/u.test(name)) errors.push(`name '${name}' may only have letters, digits and hyphens`);
    if (dirName !== undefined && dirName.normalize("NFKC") !== name) errors.push(`folder '${dirName}' must have the skill's name, '${name}'`);
  }
  const d = meta.description;
  if (typeof d !== "string" || !d.trim()) errors.push("'description' must be a non-empty string");
  else if (d.length > MAX_DESCRIPTION) errors.push(`description is longer than ${MAX_DESCRIPTION} characters`);
  if ("compatibility" in meta) {
    if (typeof meta.compatibility !== "string") errors.push("'compatibility' must be a string");
    else if (meta.compatibility.length > MAX_COMPATIBILITY) errors.push(`compatibility is longer than ${MAX_COMPATIBILITY} characters`);
  }
  return errors;
}

/** Posterra's settings for a skill, from posterra.yaml or the defaults. */
export interface PosterraSettings {
  title: string;
  icon: SkillIcon;
  ask: AskSpec[];
  attach: Attachment[];
  /** The role for each step: planning, and the step that edits. */
  roles: { plan: Role; edit: Role };
  /** Connector tools it needs, by name. Others are hidden while it runs. */
  tools: string[];
  /** The most it may do alone. */
  level: Level;
  /** Never edits or runs commands: reads and answers. */
  readOnly: boolean;
  costHint: [number, number] | null;
  match: string[];
}

/** "fix-failing-test" as "Fix failing test". */
export function titleFromName(name: string): string {
  const words = name.replace(/-/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : name;
}

export function defaultSettings(name: string): PosterraSettings {
  return {
    title: titleFromName(name),
    icon: "sparkle",
    ask: [],
    attach: [],
    roles: { plan: "plan", edit: "act" },
    tools: [],
    level: "guided",
    readOnly: false,
    costHint: null,
    match: [],
  };
}

const POSTERRA_KEYS = new Set(["title", "icon", "ask", "attach", "roles", "tools", "level", "read_only", "cost_hint_usd", "match"]);
const ASK_KEYS = new Set(["id", "question", "choices", "optional", "placeholder"]);

function oneOf<T extends string>(v: unknown, allowed: readonly T[], what: string, errors: string[]): T | undefined {
  if (v === undefined) return undefined;
  if (typeof v === "string" && (allowed as readonly string[]).includes(v)) return v as T;
  errors.push(`${what} must be one of ${allowed.join(", ")}`);
  return undefined;
}

function strings(v: unknown, what: string, errors: string[], limit = 50): string[] {
  if (v === undefined || v === null) return [];
  if (!Array.isArray(v) || v.some((x) => typeof x !== "string" || !x.trim())) {
    errors.push(`${what} must be a list of text`);
    return [];
  }
  return (v as string[]).map((x) => x.trim()).slice(0, limit);
}

/**
 * Reads posterra.yaml. Unknown keys are errors, so a typo can't silently
 * fall back to a default. Returns the settings and the problems found.
 */
export function parsePosterraYaml(text: string, name: string): { settings: PosterraSettings; errors: string[] } {
  const settings = defaultSettings(name);
  const errors: string[] = [];
  let raw: unknown;
  try {
    raw = parseYaml(text);
  } catch (err) {
    return { settings, errors: [`posterra.yaml isn't valid YAML: ${err instanceof Error ? err.message.split("\n")[0] : String(err)}`] };
  }
  if (raw === null || raw === undefined) return { settings, errors };
  if (typeof raw !== "object" || Array.isArray(raw)) return { settings, errors: ["posterra.yaml must be a YAML mapping"] };
  const y = raw as Record<string, unknown>;
  const unknown = Object.keys(y).filter((k) => !POSTERRA_KEYS.has(k)).sort();
  if (unknown.length) errors.push(`posterra.yaml has unknown keys: ${unknown.join(", ")}`);

  if (y.title !== undefined) {
    if (typeof y.title === "string" && y.title.trim() && y.title.length <= 60) settings.title = y.title.trim();
    else errors.push("title must be text of at most 60 characters");
  }
  settings.icon = oneOf(y.icon, ICONS, "icon", errors) ?? settings.icon;
  settings.level = oneOf(y.level, LEVELS, "level", errors) ?? settings.level;
  if (y.read_only !== undefined) {
    if (typeof y.read_only === "boolean") settings.readOnly = y.read_only;
    else errors.push("read_only must be true or false");
  }
  if (y.roles !== undefined) {
    if (!y.roles || typeof y.roles !== "object" || Array.isArray(y.roles)) errors.push("roles must be a mapping such as { plan: plan, edit: act }");
    else {
      const r = y.roles as Record<string, unknown>;
      const bad = Object.keys(r).filter((k) => k !== "plan" && k !== "edit");
      if (bad.length) errors.push(`roles has unknown steps: ${bad.join(", ")} (use plan and edit)`);
      settings.roles.plan = oneOf(r.plan, ROLES, "roles.plan", errors) ?? settings.roles.plan;
      settings.roles.edit = oneOf(r.edit, ROLES, "roles.edit", errors) ?? settings.roles.edit;
    }
  }
  settings.tools = strings(y.tools, "tools", errors);
  settings.match = strings(y.match, "match", errors);
  for (const a of strings(y.attach, "attach", errors)) {
    if ((ATTACHMENTS as readonly string[]).includes(a)) settings.attach.push(a as Attachment);
    else errors.push(`attach: '${a}' isn't one of ${ATTACHMENTS.join(", ")}`);
  }
  if (y.cost_hint_usd !== undefined) {
    const c = y.cost_hint_usd;
    if (Array.isArray(c) && c.length === 2 && c.every((x) => typeof x === "number" && x >= 0) && c[0] <= c[1]) settings.costHint = [c[0], c[1]];
    else errors.push("cost_hint_usd must be [low, high] in US dollars");
  }
  if (y.ask !== undefined) {
    if (!Array.isArray(y.ask)) errors.push("ask must be a list of questions");
    else {
      const ids = new Set<string>();
      for (const [i, q] of y.ask.slice(0, 5).entries()) {
        const where = `ask[${i}]`;
        if (!q || typeof q !== "object" || Array.isArray(q)) {
          errors.push(`${where} must be a mapping with id and question`);
          continue;
        }
        const a = q as Record<string, unknown>;
        const extra = Object.keys(a).filter((k) => !ASK_KEYS.has(k));
        if (extra.length) errors.push(`${where} has unknown keys: ${extra.join(", ")}`);
        const id = typeof a.id === "string" && /^[a-z][a-z0-9_-]{0,31}$/.test(a.id) ? a.id : "";
        if (!id) errors.push(`${where}.id must be a short lowercase word`);
        else if (ids.has(id)) errors.push(`${where}.id '${id}' is used twice`);
        const question = typeof a.question === "string" ? a.question.trim() : "";
        if (!question || question.length > 200) errors.push(`${where}.question must be text of at most 200 characters`);
        const spec: AskSpec = { id, question, choices: [], optional: a.optional === true };
        if (a.optional !== undefined && typeof a.optional !== "boolean") errors.push(`${where}.optional must be true or false`);
        if (typeof a.choices === "string") spec.from = oneOf(a.choices, CHOICE_SOURCES, `${where}.choices`, errors);
        else if (a.choices !== undefined) spec.choices = strings(a.choices, `${where}.choices`, errors, 8);
        if (a.placeholder !== undefined) {
          if (typeof a.placeholder === "string") spec.placeholder = a.placeholder.slice(0, 120);
          else errors.push(`${where}.placeholder must be text`);
        }
        if (id) ids.add(id);
        if (id && question) settings.ask.push(spec);
      }
      if (y.ask.length > 5) errors.push("ask may have at most 5 questions");
    }
  }
  return { settings, errors };
}

/** Prefer the level lower in the order guided < standard < expert. */
export function minLevel(a: Level, b: Level): Level {
  return LEVELS[Math.min(LEVELS.indexOf(a), LEVELS.indexOf(b))];
}

/** The first sentence of a description, for a card. */
export function cardText(description: string): string {
  const d = description.replace(/\s+/g, " ").trim();
  const cut = d.search(/(?<=[.!?])\s+(Use when|Use it when|Use this when)\b/i);
  const first = cut > 0 ? d.slice(0, cut) : d;
  return first.length > 140 ? `${first.slice(0, 137)}…` : first;
}
