// @path and @path:10-20 in a developer's message attach those files or
// folders from the workspace, so the model sees them with the message.

import { promises as fs } from "node:fs";
import { listFiles, resolvePath } from "./files";

const MENTION = /(?:^|\s)@([\w./-][\w./@+-]*?)(?::(\d+)(?:-(\d+))?)?(?=[\s,;!?)]|\.(?:\s|$)|$)/g;
const MAX_FILE = 200_000;

/**
 * The files and folders a message @mentions, read from the workspace as context for the model, and their
 * paths for the panel.
 */
export async function attachMentions(root: string, text: string): Promise<{ context: string; files: string[] }> {
  if (!root) return { context: "", files: [] };
  const parts: string[] = [];
  const files: string[] = [];
  const seen = new Set<string>();
  for (const m of text.matchAll(MENTION)) {
    const p = resolvePath(root, m[1]);
    const tag = m[0].trim().slice(1);
    if (p.outside || seen.has(tag)) continue;
    seen.add(tag);
    try {
      const st = await fs.stat(p.abs);
      if (st.isDirectory()) {
        const { files: list } = await listFiles(root, p.abs, true, 300);
        parts.push(`<folder path="${p.rel}">\n${list.join("\n")}\n</folder>`);
      } else if (st.size > MAX_FILE) {
        parts.push(`<file path="${p.rel}">(too large to attach: ${st.size} bytes; read it in parts with read_file)</file>`);
      } else if (m[2]) {
        const lines = (await fs.readFile(p.abs, "utf8")).split("\n");
        const from = Math.max(1, Number(m[2]));
        const to = Math.min(lines.length, Math.max(from, Number(m[3] ?? m[2])));
        parts.push(`<file path="${p.rel}" lines="${from}-${to}">\n${lines.slice(from - 1, to).join("\n")}\n</file>`);
      } else {
        parts.push(`<file path="${p.rel}">\n${await fs.readFile(p.abs, "utf8")}\n</file>`);
      }
      files.push(tag);
    } catch {
      // not a file: leave the text as it is
    }
  }
  return { context: parts.length ? `Attached by the developer:\n${parts.join("\n\n")}` : "", files };
}
