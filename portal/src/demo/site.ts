// The public demo's answers for the two things a real install supplies: who is
// signed in (a sample admin who sees every page, or the builder or employee
// the visitor chose to view as) and the release notes, read
// from CHANGELOG.md at build time.
import type { Me } from "../api";
import { demoRole } from ".";

const REPOSITORY = "https://github.com/capacityspclst/posterra";
const RELEASE = /^##\s+\[?(Unreleased|\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)\]?(?:\s+-\s+(\d{4}-\d{2}-\d{2}))?(?:\s+·\s+(.+?))?\s*$/i;
const SECTION = /^###\s+(.+?)\s*$/;
const BULLET = /^\s*[-*]\s+(.+)$/;

interface Release {
  version: string;
  date: string;
  title: string;
  summary: string;
  sections: { name: string; items: string[] }[];
}

// Same rules as the Platform API's releases.parse.
function parse(text: string): Release[] {
  const out: Release[] = [];
  let rel: Release | null = null;
  let sec: Release["sections"][number] | null = null;
  let summary: string[] = [];
  const close = () => {
    if (rel && summary.length && !rel.summary) rel.summary = summary.join(" ");
    summary = [];
  };
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trimEnd();
    const m = RELEASE.exec(line);
    if (m) {
      close();
      rel = { version: m[1].toLowerCase() === "unreleased" ? "Unreleased" : m[1], date: m[2] ?? "", title: (m[3] ?? "").trim(), summary: "", sections: [] };
      out.push(rel);
      sec = null;
      continue;
    }
    if (!rel) continue;
    if (line.startsWith("## ")) {
      close();
      rel = null;
      continue;
    }
    const s = SECTION.exec(line);
    if (s) {
      close();
      sec = { name: s[1], items: [] };
      rel.sections.push(sec);
      continue;
    }
    if (!sec) {
      if (line.trim()) summary.push(line.trim());
      else if (summary.length) close();
      continue;
    }
    const b = BULLET.exec(line);
    if (b) sec.items.push(b[1].trim());
    else if (line.trim() && sec.items.length && /^[ \t]/.test(raw)) sec.items[sec.items.length - 1] += " " + line.trim();
  }
  close();
  return out.filter((r) => r.version !== "Unreleased" || r.sections.length || r.summary);
}

// A glob, not a plain import, so builds without the repository root (the
// Platform API image copies only portal/) still work: it is then empty.
const files = import.meta.glob<string>("../../../CHANGELOG.md", { query: "?raw", import: "default", eager: true });
const all = parse(Object.values(files)[0] ?? "");
const current = all.find((r) => r.version !== "Unreleased")?.version ?? "";

/** The release notes for the public demo, built from CHANGELOG.md at build time. */
export function releases() {
  return { current, repository: REPOSITORY, releases: all };
}

const PEOPLE = {
  builder: { username: "priya.shah", name: "Priya Shah", roles: ["posterra-builder"], is_builder: true },
  employee: { username: "casey.okafor", name: "Casey Okafor", roles: [], is_builder: false },
};

/** Who the public demo is signed in as, for the role it shows. */
export function me(): Me {
  const role = demoRole();
  if (role !== "admin") {
    return {
      ...PEOPLE[role],
      is_admin: false,
      is_compliance: false,
      is_reviewer: false,
      console_url: "",
      studio_url: "#studio",
      tools: [],
      gateway_url: "https://gateway.acme.example",
      version: current,
    };
  }
  return {
    username: "alex.morgan",
    name: "Alex Morgan",
    roles: ["posterra-platform-admin", "posterra-compliance", "posterra-reviewer", "posterra-builder"],
    is_admin: true,
    is_compliance: true,
    is_reviewer: true,
    is_builder: true,
    console_url: "",
    studio_url: "#studio",
    tools: [],
    gateway_url: "https://gateway.acme.example",
    version: current,
  };
}
