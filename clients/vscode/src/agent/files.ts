// Workspace files for the agent's tools: paths, listing, search, reading and
// exact text edits. Node only, no VS Code, so the tests use real temp folders.

import { execFile } from "node:child_process";
import { promises as fs } from "node:fs";
import * as path from "node:path";

/** Folders the agent never lists or searches: version control, dependencies and build output. */
export const SKIP_DIRS = new Set([
  ".git",
  "node_modules",
  ".venv",
  "venv",
  "__pycache__",
  "dist",
  "out",
  "build",
  ".next",
  "target",
  ".cache",
  ".turbo",
  ".pytest_cache",
  ".mypy_cache",
  ".ruff_cache",
  "coverage",
]);

/** A path the agent gave, resolved against the workspace. */
export interface Resolved {
  abs: string;
  /** The path relative to the workspace, with forward slashes, or the absolute path if outside. */
  rel: string;
  outside: boolean;
}

/** Resolve a path against the workspace, and say whether it is outside it. */
export function resolvePath(root: string, p: string): Resolved {
  const raw = (p || "").trim().replace(/^["']|["']$/g, "");
  const abs = path.resolve(root || process.cwd(), raw || ".");
  const relative = path.relative(root, abs);
  const outside = !root || relative.startsWith("..") || path.isAbsolute(relative);
  return { abs, rel: outside ? abs : relative.split(path.sep).join("/") || ".", outside };
}

function git(root: string, args: string[]): Promise<string | null> {
  return new Promise((resolve) => {
    execFile("git", args, { cwd: root, maxBuffer: 64 * 1024 * 1024, timeout: 15_000 }, (err, stdout) =>
      resolve(err ? null : stdout),
    );
  });
}

async function walk(root: string, dir: string, out: string[], limit: number, depth: number, maxDepth: number): Promise<void> {
  if (out.length >= limit || depth > maxDepth) return;
  let entries: import("node:fs").Dirent[];
  try {
    entries = await fs.readdir(dir, { withFileTypes: true });
  } catch {
    return;
  }
  entries.sort((a, b) => a.name.localeCompare(b.name));
  for (const e of entries) {
    if (out.length >= limit) return;
    const full = path.join(dir, e.name);
    if (e.isDirectory()) {
      if (SKIP_DIRS.has(e.name)) continue;
      await walk(root, full, out, limit, depth + 1, maxDepth);
    } else if (e.isFile()) {
      out.push(path.relative(root, full).split(path.sep).join("/"));
    }
  }
}

/**
 * Files under `dir` (relative to root, forward slashes). In a Git repository
 * it uses Git's list, so ignored files stay out; elsewhere it walks the folder.
 */
export async function listFiles(root: string, dir = ".", recursive = true, limit = 2000): Promise<{ files: string[]; truncated: boolean }> {
  const base = resolvePath(root, dir);
  if (!recursive) {
    const entries = await fs.readdir(base.abs, { withFileTypes: true });
    const files = entries
      .filter((e) => !(e.isDirectory() && SKIP_DIRS.has(e.name)))
      .map((e) => (e.isDirectory() ? `${e.name}/` : e.name))
      .sort();
    return { files: files.slice(0, limit), truncated: files.length > limit };
  }
  if (!base.outside) {
    const out = await git(base.abs, ["ls-files", "--cached", "--others", "--exclude-standard", "-z"]);
    if (out !== null) {
      const prefix = base.rel === "." ? "" : `${base.rel}/`;
      const files = out
        .split("\0")
        .filter(Boolean)
        .map((f) => prefix + f)
        .sort();
      const existing = [];
      for (const f of files) {
        if (existing.length > limit) break;
        // ls-files lists deleted-but-tracked files too
        if (await exists(path.join(root, f))) existing.push(f);
      }
      return { files: existing.slice(0, limit), truncated: existing.length > limit };
    }
  }
  const files: string[] = [];
  await walk(base.outside ? base.abs : root, base.abs, files, limit + 1, 0, 12);
  return { files: files.slice(0, limit), truncated: files.length > limit };
}

/** Whether a file or folder exists. */
export async function exists(p: string): Promise<boolean> {
  try {
    await fs.access(p);
    return true;
  } catch {
    return false;
  }
}

/** A file's text, or null when it doesn't exist. */
export async function readText(abs: string): Promise<string | null> {
  try {
    return await fs.readFile(abs, "utf8");
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw err;
  }
}

function looksBinary(buf: Buffer): boolean {
  const n = Math.min(buf.length, 8000);
  for (let i = 0; i < n; i++) if (buf[i] === 0) return true;
  return false;
}

/** The most lines read_file returns at once. */
export const READ_LIMIT_LINES = 2000;
/** The most bytes read_file returns at once. */
export const READ_LIMIT_BYTES = 400_000;

/**
 * A file's text for the model: a range of lines, cut at the limits, with a note saying how to read the
 * rest. Binary files are described, not shown.
 */
export async function readForModel(abs: string, start?: number, end?: number): Promise<string> {
  const stat = await fs.stat(abs);
  if (stat.isDirectory()) throw new Error("That's a folder. Use list_files to see what's in it.");
  const buf = await fs.readFile(abs);
  if (looksBinary(buf)) return `(binary file, ${stat.size} bytes, not shown)`;
  const lines = buf.toString("utf8").split("\n");
  const total = lines.length;
  const from = Math.max(1, Math.floor(start ?? 1));
  let to = Math.min(total, Math.floor(end ?? total));
  if (to - from + 1 > READ_LIMIT_LINES) to = from + READ_LIMIT_LINES - 1;
  let text = lines.slice(from - 1, to).join("\n");
  let cut = false;
  if (text.length > READ_LIMIT_BYTES) {
    text = text.slice(0, READ_LIMIT_BYTES);
    cut = true;
  }
  const partial = from > 1 || to < total || cut;
  if (!partial) return text;
  return `${text}\n\n[Showing lines ${from}-${to} of ${total}${cut ? ", cut at 400 KB" : ""}. Use start_line and end_line to read more.]`;
}

/** "*.ts" or "src/**\/*.py" as a regular expression over relative paths. */
export function globToRegExp(glob: string): RegExp {
  let re = "";
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i];
    if (c === "*") {
      if (glob[i + 1] === "*") {
        re += ".*";
        i++;
        if (glob[i + 1] === "/") i++;
      } else re += "[^/]*";
    } else if (c === "?") re += "[^/]";
    else if (c === "{") {
      const close = glob.indexOf("}", i);
      if (close > i) {
        re += `(${glob
          .slice(i + 1, close)
          .split(",")
          .map((s) => s.replace(/[.+^${}()|[\]\\]/g, "\\$&"))
          .join("|")})`;
        i = close;
      } else re += "\\{";
    } else re += c.replace(/[.+^${}()|[\]\\]/g, "\\$&");
  }
  // A bare pattern like "*.ts" matches in any folder.
  return glob.includes("/") ? new RegExp(`^${re}$`) : new RegExp(`(^|/)${re}$`);
}

/** One line that matched a search. */
export interface SearchHit {
  file: string;
  line: number;
  text: string;
}

/**
 * Search the workspace's text files for a regular expression (case ignored), optionally only files
 * matching a glob. Files over 1 MB are skipped.
 */
export async function searchFiles(
  root: string,
  dir: string,
  pattern: string,
  glob?: string,
  limit = 200,
): Promise<{ hits: SearchHit[]; truncated: boolean; filesSearched: number }> {
  let re: RegExp;
  try {
    re = new RegExp(pattern, "i");
  } catch (err) {
    throw new Error(`That isn't a valid regular expression: ${err instanceof Error ? err.message : String(err)}`);
  }
  const { files } = await listFiles(root, dir, true, 20_000);
  const only = glob ? globToRegExp(glob) : null;
  const hits: SearchHit[] = [];
  let searched = 0;
  for (const f of files) {
    if (only && !only.test(f)) continue;
    const abs = path.join(root, f);
    let buf: Buffer;
    try {
      const st = await fs.stat(abs);
      if (st.size > 1_000_000) continue;
      buf = await fs.readFile(abs);
    } catch {
      continue;
    }
    if (looksBinary(buf)) continue;
    searched++;
    const lines = buf.toString("utf8").split("\n");
    for (let i = 0; i < lines.length; i++) {
      if (re.test(lines[i])) {
        hits.push({ file: f, line: i + 1, text: lines[i].trim().slice(0, 300) });
        if (hits.length > limit) return { hits: hits.slice(0, limit), truncated: true, filesSearched: searched };
      }
    }
  }
  return { hits, truncated: false, filesSearched: searched };
}

/** One search-and-replace edit. */
export interface Edit {
  search: string;
  replace: string;
}

/**
 * Applies search-and-replace edits in order. Each search must match exactly
 * once. If it doesn't match exactly, a match that differs only in the
 * whitespace at line ends or the indentation is accepted.
 */
export function applyEdits(content: string, edits: Edit[]): string {
  let out = content;
  const crlf = content.includes("\r\n");
  if (crlf) out = out.replace(/\r\n/g, "\n");
  edits.forEach((e, n) => {
    const which = edits.length > 1 ? `Edit ${n + 1}: ` : "";
    const search = (e.search ?? "").replace(/\r\n/g, "\n");
    const replace = (e.replace ?? "").replace(/\r\n/g, "\n");
    if (!search) throw new Error(`${which}the search text is empty. Use write_to_file to create a file.`);
    const first = out.indexOf(search);
    if (first >= 0) {
      if (out.indexOf(search, first + 1) >= 0) {
        throw new Error(`${which}the search text matches more than once. Add a few lines around it so it matches only one place.`);
      }
      out = out.slice(0, first) + replace + out.slice(first + search.length);
      return;
    }
    // Loose match: compare lines with their whitespace trimmed.
    const hay = out.split("\n");
    const needle = search.replace(/\n$/, "").split("\n");
    const norm = (s: string) => s.trim();
    const matches: number[] = [];
    for (let i = 0; i + needle.length <= hay.length; i++) {
      let ok = true;
      for (let j = 0; j < needle.length; j++) {
        if (norm(hay[i + j]) !== norm(needle[j])) {
          ok = false;
          break;
        }
      }
      if (ok) matches.push(i);
    }
    if (matches.length === 0) {
      throw new Error(`${which}the search text wasn't found. Read the file again and copy the lines exactly as they are now.`);
    }
    if (matches.length > 1) {
      throw new Error(`${which}the search text matches more than once. Add a few lines around it so it matches only one place.`);
    }
    const at = matches[0];
    const rep = replace.replace(/\n$/, "");
    hay.splice(at, needle.length, ...(rep === "" && replace === "" ? [] : rep.split("\n")));
    out = hay.join("\n");
  });
  return crlf ? out.replace(/\n/g, "\r\n") : out;
}

/** Lines added and removed, from the changed middle between a common start and end. */
export function diffStats(before: string | null, after: string): { added: number; removed: number; created: boolean } {
  if (before === null) return { added: after === "" ? 0 : after.split("\n").length, removed: 0, created: true };
  const a = before.split("\n");
  const b = after.split("\n");
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let endA = a.length - 1;
  let endB = b.length - 1;
  while (endA >= start && endB >= start && a[endA] === b[endB]) {
    endA--;
    endB--;
  }
  return { added: endB - start + 1, removed: endA - start + 1, created: false };
}
