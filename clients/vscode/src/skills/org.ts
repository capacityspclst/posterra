// The organisation's skills (organisation mode): Posterra lists the live
// version of each skill the developer's groups may use in /api/ide/config,
// and serves its files from /api/ide/skills/{name}. They're kept in the
// extension's own storage, one folder per skill, and loaded like any other
// skill folder, ahead of the repository's, the developer's and the built-in
// ones (docs/posterra-code-next.md).
//
// Node only, no VS Code, so the tests use real temp folders.

import { createHash } from "node:crypto";
import { promises as fs } from "node:fs";
import * as path from "node:path";
import type { OrgSkillRef } from "../protocol";

/** What Posterra sends for one skill. */
export interface OrgSkillFiles {
  name: string;
  version: number;
  sha256: string;
  files: { path: string; content_b64: string }[];
}

/** Written beside a skill's files: which version they are. */
export const MARKER = ".posterra-skill.json";
const NAME = /^[a-z0-9][a-z0-9-]{0,63}$/;
const MAX_FILES = 100;
const MAX_TOTAL = 1024 * 1024;

/** The same hash as the Platform API's skills.digest: each path with the hash of its bytes, in path order. */
export function digest(files: Map<string, Buffer>): string {
  const h = createHash("sha256");
  for (const p of [...files.keys()].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0))) {
    h.update(Buffer.concat([Buffer.from(p, "utf8"), Buffer.from([0]), Buffer.from(createHash("sha256").update(files.get(p)!).digest("hex")), Buffer.from("\n")]));
  }
  return h.digest("hex");
}

/** A path inside the skill's folder, or null: no absolute paths, .., backslashes or control characters. */
export function safePath(p: string): string | null {
  if (!p || p.length > 200 || p.includes("\\") || p.startsWith("/") || p === MARKER) return null;
  const parts = p.split("/");
  if (parts.some((s) => !s || s === "." || s === ".." || /[\x00-\x1f:*?"<>|]/.test(s))) return null;
  return p;
}

async function marker(dir: string): Promise<{ version?: number; sha256?: string } | null> {
  try {
    return JSON.parse(await fs.readFile(path.join(dir, MARKER), "utf8"));
  } catch {
    return null;
  }
}

/** Checks what Posterra sent and writes it as a skill folder, replacing the old one only once the new one is complete. */
export async function writeSkill(root: string, ref: OrgSkillRef, got: OrgSkillFiles): Promise<void> {
  if (got.name !== ref.name || got.sha256 !== ref.sha256) throw new Error("Posterra sent a different version than it listed");
  if (!Array.isArray(got.files) || got.files.length > MAX_FILES) throw new Error("too many files");
  const files = new Map<string, Buffer>();
  let total = 0;
  for (const f of got.files) {
    const p = safePath(String(f.path));
    if (!p) throw new Error(`unsafe file path ${JSON.stringify(String(f.path).slice(0, 80))}`);
    const data = Buffer.from(String(f.content_b64), "base64");
    total += data.length;
    if (total > MAX_TOTAL) throw new Error("the files are larger than 1 MB");
    files.set(p, data);
  }
  if (digest(files) !== ref.sha256) throw new Error("the files don't match their checksum");
  const final = path.join(root, ref.name);
  const temp = path.join(root, `.${ref.name}.${process.pid}.${Date.now()}`);
  await fs.mkdir(temp, { recursive: true });
  try {
    for (const [p, data] of files) {
      const abs = path.join(temp, ...p.split("/"));
      if (!abs.startsWith(temp + path.sep)) throw new Error("unsafe file path");
      await fs.mkdir(path.dirname(abs), { recursive: true });
      await fs.writeFile(abs, data);
    }
    await fs.writeFile(path.join(temp, MARKER), JSON.stringify({ version: ref.version, sha256: ref.sha256 }));
    await fs.rm(final, { recursive: true, force: true });
    await fs.rename(temp, final);
  } catch (err) {
    await fs.rm(temp, { recursive: true, force: true });
    throw err;
  }
}

/**
 * Brings the folder in line with the list: downloads skills that are new or
 * changed, removes those no longer listed. Returns whether anything changed
 * and a line for each skill that couldn't be fetched.
 */
export async function syncOrgSkills(
  root: string,
  refs: readonly OrgSkillRef[],
  fetchSkill: (name: string) => Promise<OrgSkillFiles>,
): Promise<{ changed: boolean; problems: string[] }> {
  await fs.mkdir(root, { recursive: true });
  const wanted = new Map(refs.filter((r) => NAME.test(r.name)).map((r) => [r.name, r]));
  const problems: string[] = [];
  let changed = false;
  for (const e of await fs.readdir(root, { withFileTypes: true })) {
    if (!e.isDirectory()) continue;
    if (e.name.startsWith(".") || !wanted.has(e.name)) {
      await fs.rm(path.join(root, e.name), { recursive: true, force: true });
      if (!e.name.startsWith(".")) changed = true;
    }
  }
  for (const ref of wanted.values()) {
    const dir = path.join(root, ref.name);
    const have = await marker(dir);
    if (have?.sha256 === ref.sha256) continue;
    try {
      await writeSkill(root, ref, await fetchSkill(ref.name));
      changed = true;
    } catch (err) {
      problems.push(`${ref.title || ref.name} (your organisation): couldn't be downloaded: ${err instanceof Error ? err.message : String(err)}`);
    }
  }
  return { changed, problems };
}

/** Removes every downloaded skill (signing out of the organisation). */
export async function clearOrgSkills(root: string): Promise<void> {
  await fs.rm(root, { recursive: true, force: true });
}
