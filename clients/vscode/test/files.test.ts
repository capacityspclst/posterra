// Tests for the agent's file tools: paths, listing, search, globs, reading
// and edits.

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { test } from "node:test";
import { applyEdits, diffStats, globToRegExp, listFiles, readForModel, resolvePath, searchFiles } from "../src/agent/files";

function workspace(): string {
  const root = mkdtempSync(path.join(tmpdir(), "posterra-ws-"));
  mkdirSync(path.join(root, "src/lib"), { recursive: true });
  mkdirSync(path.join(root, "node_modules/x"), { recursive: true });
  writeFileSync(path.join(root, "src/app.ts"), "export function hello() {\n  return 'hi';\n}\n");
  writeFileSync(path.join(root, "src/lib/util.py"), "def handle_thing():\n    return 1\n");
  writeFileSync(path.join(root, "README.md"), "# Demo\n");
  writeFileSync(path.join(root, "node_modules/x/index.js"), "function handle_thing(){}\n");
  return root;
}

test("paths outside the workspace are marked", () => {
  const root = "/work/proj";
  assert.deepEqual(resolvePath(root, "src/a.ts"), { abs: "/work/proj/src/a.ts", rel: "src/a.ts", outside: false });
  assert.equal(resolvePath(root, "../other/a.ts").outside, true);
  assert.equal(resolvePath(root, "/etc/passwd").outside, true);
  assert.equal(resolvePath(root, "/work/proj/x").outside, false);
  assert.equal(resolvePath(root, "/work/project2/x").outside, true);
  assert.equal(resolvePath(root, ".").rel, ".");
});

test("listing skips dependency folders, and in Git skips ignored files", async () => {
  const root = workspace();
  let r = await listFiles(root);
  assert.deepEqual(r.files, ["README.md", "src/app.ts", "src/lib/util.py"]);
  execFileSync("git", ["init", "-q"], { cwd: root });
  writeFileSync(path.join(root, ".gitignore"), "node_modules/\n*.log\n");
  writeFileSync(path.join(root, "debug.log"), "x");
  r = await listFiles(root);
  assert.deepEqual(r.files, [".gitignore", "README.md", "src/app.ts", "src/lib/util.py"]);
  r = await listFiles(root, "src");
  assert.deepEqual(r.files, ["src/app.ts", "src/lib/util.py"]);
  r = await listFiles(root, "src", false);
  assert.deepEqual(r.files, ["app.ts", "lib/"]);
});

test("search finds lines with their file and number, and filters by glob", async () => {
  const root = workspace();
  let r = await searchFiles(root, ".", "handle_|hello");
  assert.deepEqual(
    r.hits.map((h) => `${h.file}:${h.line}`),
    ["src/app.ts:1", "src/lib/util.py:1"],
  );
  r = await searchFiles(root, ".", "handle_", "*.py");
  assert.equal(r.hits.length, 1);
  await assert.rejects(searchFiles(root, ".", "("), /valid regular expression/);
});

test("globs match like the shell", () => {
  assert.ok(globToRegExp("*.ts").test("src/a.ts"));
  assert.ok(!globToRegExp("*.ts").test("src/a.tsx"));
  assert.ok(globToRegExp("src/**/*.py").test("src/lib/deep/u.py"));
  assert.ok(globToRegExp("*.{ts,tsx}").test("a/b.tsx"));
});

test("reading a long file shows a part and says how to read more", async () => {
  const root = workspace();
  const lines = Array.from({ length: 2500 }, (_, i) => `line ${i + 1}`).join("\n");
  writeFileSync(path.join(root, "big.txt"), lines);
  const first = await readForModel(path.join(root, "big.txt"));
  assert.match(first, /^line 1\n/);
  assert.match(first, /Showing lines 1-2000 of 2500/);
  const part = await readForModel(path.join(root, "big.txt"), 10, 12);
  assert.match(part, /^line 10\nline 11\nline 12\n/);
  writeFileSync(path.join(root, "bin.dat"), Buffer.from([1, 0, 2, 3]));
  assert.match(await readForModel(path.join(root, "bin.dat")), /binary file/);
  await assert.rejects(readForModel(path.join(root, "src")), /folder/);
});

test("edits replace exactly one match", () => {
  const src = "a\nfoo()\nb\nfoo()\nc\n";
  assert.equal(applyEdits("x = 1\ny = 2\n", [{ search: "y = 2", replace: "y = 3" }]), "x = 1\ny = 3\n");
  assert.throws(() => applyEdits(src, [{ search: "foo()", replace: "bar()" }]), /more than once/);
  assert.equal(applyEdits(src, [{ search: "b\nfoo()", replace: "b\nbar()" }]), "a\nfoo()\nb\nbar()\nc\n");
  assert.throws(() => applyEdits(src, [{ search: "nope", replace: "x" }]), /wasn't found/);
  assert.throws(() => applyEdits(src, [{ search: "", replace: "x" }]), /empty/);
});

test("edits apply in order and say which one failed", () => {
  const out = applyEdits("one\ntwo\nthree\n", [
    { search: "one", replace: "1" },
    { search: "three", replace: "3" },
  ]);
  assert.equal(out, "1\ntwo\n3\n");
  assert.throws(() => applyEdits("one\n", [{ search: "one", replace: "1" }, { search: "zzz", replace: "" }]), /^Error: Edit 2:/);
});

test("an edit that differs only in indentation still applies", () => {
  const src = "def f():\n    if x:\n        return 1\n";
  const out = applyEdits(src, [{ search: "if x:\n    return 1", replace: "    if y:\n        return 2" }]);
  assert.equal(out, "def f():\n    if y:\n        return 2\n");
});

test("Windows line endings are kept", () => {
  assert.equal(applyEdits("a\r\nb\r\n", [{ search: "a\nb", replace: "a\nc" }]), "a\r\nc\r\n");
});

test("diff stats count the changed lines", () => {
  assert.deepEqual(diffStats(null, "a\nb"), { added: 2, removed: 0, created: true });
  assert.deepEqual(diffStats("a\nb\nc", "a\nB\nc"), { added: 1, removed: 1, created: false });
  assert.deepEqual(diffStats("a\nc", "a\nb\nc"), { added: 1, removed: 0, created: false });
  assert.deepEqual(diffStats("a\nb\nc", "a\nc"), { added: 0, removed: 1, created: false });
});
