// Finding skills on disk: built in (shipped in the extension), the repository's
// (.posterra/skills/, and .claude/skills/ for skills written for Claude Code)
// and the developer's own (~/.posterra/skills/). Only the front matter and
// posterra.yaml load here; the instructions load when a skill runs.
//
// Node only, no VS Code, so the tests use real temp folders.

import { execFile } from "node:child_process";
import { promises as fs } from "node:fs";
import * as path from "node:path";
import { promisify } from "node:util";
import type { Level, Role, SkillCard, SkillSource } from "../protocol";
import { cardText, defaultSettings, parsePosterraYaml, parseSkillMd, validateMeta, type PosterraSettings } from "./format";

const run = promisify(execFile);
const MAX_SKILLS_PER_FOLDER = 100;
const MAX_SKILL_MD = 100_000;
const MAX_BODY = 40_000;

/** A folder skills are loaded from, and whose they are. */
export interface SkillFolder {
  source: SkillSource;
  dir: string;
  /** Written for another agent: front-matter fields outside the standard are ignored, not refused. */
  lenient?: boolean;
}

/** A skill found and checked, with its Posterra settings. */
export interface Skill {
  name: string;
  description: string;
  source: SkillSource;
  /** The skill's own folder. */
  dir: string;
  settings: PosterraSettings;
}

/** A running skill, as a task keeps it (so a reopened task runs the same way). */
export interface ActiveSkill {
  name: string;
  title: string;
  source: SkillSource;
  dir: string;
  level: Level;
  readOnly: boolean;
  roles: { plan: Role; edit: Role };
  tools: string[];
  body: string;
}

/** How each skill source is named in messages. */
export const SOURCE_LABEL: Record<SkillSource, string> = {
  organisation: "your organisation",
  repository: "this project",
  user: "your own skills",
  "built-in": "Posterra Code",
};

/**
 * Where skills come from, in precedence order: the first folder with a name
 * wins. The organisation's come first; in organisation mode the admin can
 * turn the other sources off.
 */
export function skillFolders(opts: {
  builtIn: string;
  root: string;
  home: string;
  /** The folder the organisation's skills were downloaded to (organisation mode). */
  organisation?: string;
  sources?: { built_in: boolean; repository: boolean; user: boolean };
}): SkillFolder[] {
  const on = opts.sources ?? { built_in: true, repository: true, user: true };
  const folders: SkillFolder[] = [];
  if (opts.organisation) folders.push({ source: "organisation", dir: opts.organisation });
  if (opts.root && on.repository !== false) {
    folders.push({ source: "repository", dir: path.join(opts.root, ".posterra", "skills") });
    folders.push({ source: "repository", dir: path.join(opts.root, ".claude", "skills"), lenient: true });
  }
  if (opts.home && on.user !== false) folders.push({ source: "user", dir: path.join(opts.home, ".posterra", "skills") });
  if (on.built_in !== false) folders.push({ source: "built-in", dir: opts.builtIn });
  return folders;
}

async function readSmall(abs: string, limit: number): Promise<string | null> {
  try {
    const st = await fs.stat(abs);
    if (!st.isFile()) return null;
    if (st.size > limit) throw new Error(`${path.basename(abs)} is larger than ${Math.round(limit / 1000)} KB`);
    return await fs.readFile(abs, "utf8");
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw err;
  }
}

/** Reads one skill folder. Throws with the reasons it can't be used. */
export async function readSkill(dir: string, source: SkillSource, lenient = false): Promise<Skill> {
  const text = await readSmall(path.join(dir, "SKILL.md"), MAX_SKILL_MD);
  if (text === null) throw new Error("no SKILL.md");
  const { meta } = parseSkillMd(text);
  const checked = lenient ? Object.fromEntries(Object.entries(meta).filter(([k]) => ["name", "description", "compatibility"].includes(k))) : meta;
  const errors = validateMeta(checked, path.basename(dir));
  const name = typeof meta.name === "string" ? meta.name.trim().normalize("NFKC") : path.basename(dir);
  let settings = defaultSettings(name);
  const yaml = await readSmall(path.join(dir, "posterra.yaml"), 20_000);
  if (yaml !== null) {
    const r = parsePosterraYaml(yaml, name);
    settings = r.settings;
    errors.push(...r.errors);
  }
  if (errors.length) throw new Error(errors.join("; "));
  return { name, description: String(meta.description).trim(), source, dir, settings };
}

/**
 * Every usable skill, the first of each name in folder order, and a line for
 * each one that couldn't load. Missing folders are fine.
 */
export async function loadSkills(folders: readonly SkillFolder[]): Promise<{ skills: Skill[]; problems: string[] }> {
  const byName = new Map<string, Skill>();
  const problems: string[] = [];
  for (const f of folders) {
    let entries: import("node:fs").Dirent[];
    try {
      entries = await fs.readdir(f.dir, { withFileTypes: true });
    } catch {
      continue;
    }
    const dirs = entries.filter((e) => e.isDirectory() && !e.name.startsWith(".")).sort((a, b) => a.name.localeCompare(b.name));
    for (const e of dirs.slice(0, MAX_SKILLS_PER_FOLDER)) {
      const dir = path.join(f.dir, e.name);
      try {
        const skill = await readSkill(dir, f.source, f.lenient);
        if (!byName.has(skill.name)) byName.set(skill.name, skill);
      } catch (err) {
        if (err instanceof Error && err.message === "no SKILL.md") continue;
        problems.push(`${e.name} (${SOURCE_LABEL[f.source]}): ${err instanceof Error ? err.message : String(err)}`);
      }
    }
  }
  return { skills: [...byName.values()], problems };
}

/** A skill as the panel's card shows it, without its instructions. */
export function toCard(s: Skill, matched: boolean): SkillCard {
  return {
    name: s.name,
    title: s.settings.title,
    description: cardText(s.description),
    source: s.source,
    icon: s.settings.icon,
    level: s.settings.level,
    readOnly: s.settings.readOnly,
    ask: s.settings.ask,
    costHint: s.settings.costHint,
    matched,
  };
}

/** The skill's instructions, read when it runs. */
export async function activate(s: Skill): Promise<ActiveSkill> {
  const text = await readSmall(path.join(s.dir, "SKILL.md"), MAX_SKILL_MD);
  if (text === null) throw new Error(`The ${s.settings.title} skill's SKILL.md is gone.`);
  let body = parseSkillMd(text).body;
  if (body.length > MAX_BODY) body = `${body.slice(0, MAX_BODY)}\n[cut at 40,000 characters]`;
  return {
    name: s.name,
    title: s.settings.title,
    source: s.source,
    dir: s.dir,
    level: s.settings.level,
    readOnly: s.settings.readOnly,
    roles: s.settings.roles,
    tools: s.settings.tools,
    body,
  };
}

async function git(root: string, args: string[]): Promise<string> {
  const { stdout } = await run("git", ["-c", "core.quotepath=off", ...args], { cwd: root, maxBuffer: 8 * 1024 * 1024, timeout: 20_000 });
  return stdout;
}

/** Files Git sees as changed or new, from `git status`. Empty outside a repository. */
export async function changedFiles(root: string): Promise<string[]> {
  if (!root) return [];
  try {
    const out = await git(root, ["status", "--porcelain=v1", "-uall"]);
    return out
      .split("\n")
      .filter((l) => l.length > 3)
      .map((l) => l.slice(3).replace(/^.* -> /, "").replace(/^"|"$/g, ""))
      .slice(0, 200);
  } catch {
    return [];
  }
}

/**
 * The working tree's uncommitted changes for the model: status, then the diff
 * against HEAD (or the staged diff in a repository with no commits yet).
 */
export async function gitChanges(root: string, limit = 60_000): Promise<string> {
  if (!root) return "There's no folder open, so there are no changes to read.";
  let status: string;
  try {
    status = await git(root, ["status", "--porcelain=v1", "-uall"]);
  } catch {
    return "This folder isn't a Git repository, so there are no uncommitted changes to read.";
  }
  if (!status.trim()) return "Git reports no uncommitted changes in this repository.";
  let diff: string;
  try {
    diff = await git(root, ["diff", "HEAD", "--no-color", "--no-ext-diff"]);
  } catch {
    diff = await git(root, ["diff", "--cached", "--no-color", "--no-ext-diff"]).catch(() => "");
  }
  const untracked = status
    .split("\n")
    .filter((l) => l.startsWith("??"))
    .map((l) => l.slice(3));
  let text = `git status --porcelain:\n${status.trimEnd()}\n\ngit diff HEAD:\n${diff.trimEnd() || "(no changes to tracked files)"}`;
  if (untracked.length) text += `\n\nNew files Git doesn't track yet (read them with read_file if you need their content):\n${untracked.join("\n")}`;
  return text.length > limit ? `${text.slice(0, limit)}\n[cut at ${Math.round(limit / 1000)} KB: read the files or run git diff on one path for the rest]` : text;
}
