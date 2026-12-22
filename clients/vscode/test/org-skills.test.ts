// Tests for organisation skills: the folder hash, safe paths, download and
// clean-up.

import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { test } from "node:test";
import { Posterra } from "../src/posterra";
import type { OrgSkillRef } from "../src/protocol";
import { loadSkills, skillFolders } from "../src/skills/load";
import { digest, MARKER, safePath, syncOrgSkills, type OrgSkillFiles } from "../src/skills/org";

const MD = "---\nname: query-warehouse\ndescription: Answer sales questions. Use for sales numbers.\n---\n\nRun one read-only query.\n";
const YAML = "title: Query the sales warehouse\nread_only: true\n";

function served(md = MD, yaml = YAML, extra: Record<string, string> = {}): { ref: OrgSkillRef; files: OrgSkillFiles } {
  const all = new Map<string, Buffer>([["SKILL.md", Buffer.from(md)], ["posterra.yaml", Buffer.from(yaml)], ...Object.entries(extra).map(([k, v]) => [k, Buffer.from(v)] as [string, Buffer])]);
  const sha256 = digest(all);
  return {
    ref: { name: "query-warehouse", version: 1, sha256, title: "Query the sales warehouse", description: "", url: "" },
    files: { name: "query-warehouse", version: 1, sha256, files: [...all].map(([p, b]) => ({ path: p, content_b64: b.toString("base64") })) },
  };
}

test("the folder hash is the Platform API's (skills.digest)", () => {
  // Worked out by posterra_platform.skills.digest for the same two files.
  const files = new Map([
    ["SKILL.md", Buffer.from("---\nname: a\n---\nx")],
    ["scripts/run.py", Buffer.from("print(1)\n")],
  ]);
  assert.equal(digest(files), "4055695cecfaef6a9e180f4218f787659565704f2f118ca3dbe2ae109f6a0b00");
  assert.equal(digest(new Map([...files].reverse())), digest(files));
});

test("only safe paths are written", () => {
  for (const bad of ["../x", "/etc/passwd", "a/../../b", "a\\b", "", "a//b", "./x", MARKER, "c:x"]) assert.equal(safePath(bad), null, bad);
  assert.equal(safePath("scripts/run.py"), "scripts/run.py");
});

test("organisation skills are downloaded, checked, kept and removed with the list", async () => {
  const root = path.join(mkdtempSync(path.join(tmpdir(), "org-")), "org-skills");
  let fetched = 0;
  const v1 = served();
  const fetchSkill = async () => {
    fetched++;
    return v1.files;
  };
  let r = await syncOrgSkills(root, [v1.ref], fetchSkill);
  assert.deepEqual(r, { changed: true, problems: [] });
  assert.equal(readFileSync(path.join(root, "query-warehouse", "SKILL.md"), "utf8"), MD);
  // Unchanged: nothing fetched again.
  r = await syncOrgSkills(root, [v1.ref], fetchSkill);
  assert.deepEqual(r, { changed: false, problems: [] });
  assert.equal(fetched, 1);

  // They load first, ahead of a repository skill with the same name.
  const repo = mkdtempSync(path.join(tmpdir(), "repo-"));
  mkdirSync(path.join(repo, ".posterra", "skills", "query-warehouse"), { recursive: true });
  writeFileSync(path.join(repo, ".posterra", "skills", "query-warehouse", "SKILL.md"), MD.replace("Answer sales", "Repository's own: answer sales"));
  const builtIn = mkdtempSync(path.join(tmpdir(), "builtin-"));
  const { skills } = await loadSkills(skillFolders({ builtIn, root: repo, home: "", organisation: root }));
  assert.equal(skills.length, 1);
  assert.equal(skills[0].source, "organisation");
  assert.equal(skills[0].settings.title, "Query the sales warehouse");
  // The admin can turn the repository's skills off.
  const sources = skillFolders({ builtIn, root: repo, home: "/home/x", organisation: root, sources: { built_in: true, repository: false, user: false } });
  assert.deepEqual(sources.map((f) => f.source), ["organisation", "built-in"]);

  // Files that don't match their checksum, or an unsafe path, aren't written; the old version stays.
  const v2 = served(MD.replace("one read-only", "two read-only"));
  r = await syncOrgSkills(root, [v2.ref], async () => ({ ...v2.files, files: v1.files.files }));
  assert.equal(r.changed, false);
  assert.match(r.problems[0], /checksum/);
  assert.equal(readFileSync(path.join(root, "query-warehouse", "SKILL.md"), "utf8"), MD);
  const evil = served(MD, YAML, { "../evil.txt": "x" });
  r = await syncOrgSkills(root, [evil.ref], async () => evil.files);
  assert.match(r.problems[0], /unsafe file path/);
  assert.equal(existsSync(path.join(root, "evil.txt")), false);
  r = await syncOrgSkills(root, [v2.ref], async () => v2.files);
  assert.deepEqual(r, { changed: true, problems: [] });
  assert.match(readFileSync(path.join(root, "query-warehouse", "SKILL.md"), "utf8"), /two read-only/);

  // No longer listed (retired, or the developer left the group): removed.
  r = await syncOrgSkills(root, [], fetchSkill);
  assert.equal(r.changed, true);
  assert.equal(existsSync(path.join(root, "query-warehouse")), false);
});

test("the Posterra client fetches a skill with the key", async () => {
  const seen: string[] = [];
  const v1 = served();
  const fetcher = (async (url: string, init: RequestInit) => {
    seen.push(`${url} ${(init.headers as Record<string, string>).Authorization}`);
    return new Response(JSON.stringify(v1.files), { status: 200, headers: { "Content-Type": "application/json" } });
  }) as unknown as typeof fetch;
  const api = new Posterra(() => "https://gw.example.com", async () => "sk-key", "0.5.0", fetcher);
  const got = await api.skill("query-warehouse");
  assert.equal(got.sha256, v1.ref.sha256);
  assert.deepEqual(seen, ["https://gw.example.com/api/ide/skills/query-warehouse Bearer sk-key"]);
  const missing = new Posterra(() => "https://gw.example.com", async () => "sk-key", "0.5.0", (async () => new Response(JSON.stringify({ detail: "No such skill for you." }), { status: 404 })) as unknown as typeof fetch);
  await assert.rejects(missing.skill("gone"), /No such skill for you/);
});
