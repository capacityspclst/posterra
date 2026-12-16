// Tests for skills: SKILL.md checks, posterra.yaml, built-in skills,
// precedence, levels, safe commands, suggestions and failing tests.

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { test } from "node:test";
import { toolSpecs, type Hub } from "../src/agent/tools";
import type { SkillCard } from "../src/protocol";
import { cardText, parsePosterraYaml, parseSkillMd, validateMeta } from "../src/skills/format";
import { allowed, isSafeCommand, mayDo, minLevel } from "../src/skills/levels";
import { activate, changedFiles, gitChanges, loadSkills, skillFolders, toCard } from "../src/skills/load";
import { failingTests, suggestSkill } from "../src/skills/match";

const BUILT_IN = path.join(__dirname, "..", "skills");

function skill(root: string, name: string, front: string, yaml?: string, body = "Do the thing.") {
  const dir = path.join(root, name);
  mkdirSync(dir, { recursive: true });
  writeFileSync(path.join(dir, "SKILL.md"), `---\n${front}\n---\n\n${body}\n`);
  if (yaml !== undefined) writeFileSync(path.join(dir, "posterra.yaml"), yaml);
  return dir;
}

test("SKILL.md front matter is checked as skills-ref validate checks it", () => {
  const ok = parseSkillMd("---\nname: fix-it\ndescription: Fixes it. Use when broken.\nlicense: MIT\n---\n\n# Steps\n1. Fix.\n");
  assert.deepEqual(validateMeta(ok.meta, "fix-it"), []);
  assert.equal(ok.body, "# Steps\n1. Fix.");
  assert.deepEqual(validateMeta({ name: "über-tool", description: "Unicode letters are allowed." }, "über-tool"), []);
  const bad = validateMeta({ name: "Fix--It-", description: "", title: "x" }, "other");
  assert.ok(bad.some((e) => /unexpected front-matter fields: title/.test(e)));
  assert.ok(bad.some((e) => /lowercase/.test(e)));
  assert.ok(bad.some((e) => /two hyphens/.test(e)));
  assert.ok(bad.some((e) => /start or end with a hyphen/.test(e)));
  assert.ok(bad.some((e) => /folder 'other'/.test(e)));
  assert.ok(bad.some((e) => /'description'/.test(e)));
  assert.ok(validateMeta({ name: "x", description: "d".repeat(1025) }, "x").some((e) => /1024/.test(e)));
  assert.ok(validateMeta({ name: "a b", description: "d" }).some((e) => /letters, digits and hyphens/.test(e)));
  assert.throws(() => parseSkillMd("# no front matter"), /front matter/);
});

test("posterra.yaml settings, defaults and strict keys", () => {
  const none = parsePosterraYaml("", "write-docs");
  assert.deepEqual(none.errors, []);
  assert.equal(none.settings.title, "Write docs");
  assert.equal(none.settings.level, "guided");
  assert.deepEqual(none.settings.roles, { plan: "plan", edit: "act" });

  const full = parsePosterraYaml(
    `title: Query the warehouse
icon: search
level: standard
read_only: true
roles: { plan: fast, edit: act }
tools: [warehouse.query]
attach: [git-diff]
cost_hint_usd: [0.01, 0.05]
match: ["**/*.sql"]
ask:
  - id: question
    question: What do you want to know?
  - id: file
    question: Which file?
    choices: open-files
    optional: true
    placeholder: Any
  - id: style
    question: How?
    choices: [Short, Long]
`,
    "q",
  );
  assert.deepEqual(full.errors, []);
  const s = full.settings;
  assert.equal(s.title, "Query the warehouse");
  assert.equal(s.readOnly, true);
  assert.deepEqual(s.roles, { plan: "fast", edit: "act" });
  assert.deepEqual(s.tools, ["warehouse.query"]);
  assert.deepEqual(s.attach, ["git-diff"]);
  assert.deepEqual(s.costHint, [0.01, 0.05]);
  assert.deepEqual(
    s.ask.map((a) => [a.id, a.from ?? a.choices.join("/"), a.optional]),
    [
      ["question", "", false],
      ["file", "open-files", true],
      ["style", "Short/Long", false],
    ],
  );

  const bad = parsePosterraYaml("levle: expert\nlevel: root\nroles: { plan: gpt-6, review: act }\nask:\n  - id: A\n    question: ''\ncost_hint_usd: [2, 1]\n", "x");
  assert.ok(bad.errors.some((e) => /unknown keys: levle/.test(e)));
  assert.ok(bad.errors.some((e) => /level must be one of/.test(e)));
  assert.ok(bad.errors.some((e) => /roles\.plan must be one of/.test(e)));
  assert.ok(bad.errors.some((e) => /unknown steps: review/.test(e)));
  assert.ok(bad.errors.some((e) => /ask\[0\]\.id/.test(e)));
  assert.ok(bad.errors.some((e) => /cost_hint_usd/.test(e)));
  assert.match(parsePosterraYaml("a: [", "x").errors[0], /isn't valid YAML/);
});

test("the eight built-in skills load cleanly, and their instructions only when run", async () => {
  const { skills, problems } = await loadSkills([{ source: "built-in", dir: BUILT_IN }]);
  assert.deepEqual(problems, []);
  assert.deepEqual(skills.map((s) => s.name).sort(), [
    "add-small-feature",
    "clean-up-file",
    "explain-code",
    "find-where",
    "fix-failing-test",
    "review-my-changes",
    "write-commit-message",
    "write-tests",
  ]);
  const readOnly = skills.filter((s) => s.settings.readOnly).map((s) => s.name).sort();
  assert.deepEqual(readOnly, ["explain-code", "find-where", "review-my-changes", "write-commit-message"]);
  // None needs connector tools, and none goes above Guided.
  assert.ok(skills.every((s) => s.settings.tools.length === 0 && s.settings.level === "guided"));
  const card = toCard(skills.find((s) => s.name === "fix-failing-test")!, true);
  assert.equal(card.title, "Fix a failing test");
  assert.ok(!("body" in card));
  const active = await activate(skills.find((s) => s.name === "fix-failing-test")!);
  assert.match(active.body, /Fix the code, not the test/);
});

test("repository skills win over the developer's, which win over built-in ones", async () => {
  const root = mkdtempSync(path.join(tmpdir(), "posterra-repo-"));
  const home = mkdtempSync(path.join(tmpdir(), "posterra-home-"));
  const builtIn = mkdtempSync(path.join(tmpdir(), "posterra-builtin-"));
  skill(builtIn, "explain-code", "name: explain-code\ndescription: Built in.");
  skill(builtIn, "write-tests", "name: write-tests\ndescription: Built in.");
  skill(path.join(home, ".posterra", "skills"), "write-tests", "name: write-tests\ndescription: Mine.");
  skill(path.join(root, ".posterra", "skills"), "explain-code", "name: explain-code\ndescription: The project's.", "title: Explain our code\n");
  // Written for Claude Code: extra front-matter fields are ignored there.
  skill(path.join(root, ".claude", "skills"), "deploy", "name: deploy\ndescription: Deploys.\nmodel: opus\ndisable-model-invocation: true");
  skill(path.join(root, ".claude", "skills"), "explain-code", "name: explain-code\ndescription: Claude's copy.");
  // Broken ones are reported, not loaded.
  skill(path.join(root, ".posterra", "skills"), "bad", "name: bad\ndescription: Has a typo.", "levle: expert\n");
  skill(path.join(root, ".posterra", "skills"), "strict", "name: strict\ndescription: Extra field.\nmodel: opus");
  const { skills, problems } = await loadSkills(skillFolders({ builtIn, root, home }));
  const by = Object.fromEntries(skills.map((s) => [s.name, s]));
  assert.equal(by["explain-code"].description, "The project's.");
  assert.equal(by["explain-code"].source, "repository");
  assert.equal(by["explain-code"].settings.title, "Explain our code");
  assert.equal(by["write-tests"].source, "user");
  assert.equal(by.deploy.source, "repository");
  assert.equal(by.bad, undefined);
  assert.equal(by.strict, undefined);
  assert.equal(problems.length, 2);
  assert.match(problems.join("\n"), /bad \(this project\): posterra\.yaml has unknown keys: levle/);
  assert.match(problems.join("\n"), /strict \(this project\): unexpected front-matter fields: model/);
  // Without a workspace or with user skills off, those folders aren't read.
  assert.deepEqual(skillFolders({ builtIn, root: "", home, sources: { built_in: true, repository: true, user: false } }).map((f) => f.source), ["built-in"]);
});

test("levels: the lower one applies, and each allows what the design says", () => {
  assert.equal(minLevel("expert", "guided"), "guided");
  assert.equal(minLevel("standard", "expert"), "standard");
  const auto = { editFiles: true, commands: true };
  assert.deepEqual(allowed("guided", auto), { autoEdits: false, autoCommands: "none", writeTools: false, planFirst: true });
  assert.deepEqual(allowed("standard", auto), { autoEdits: false, autoCommands: "safe", writeTools: true, planFirst: false });
  assert.deepEqual(allowed("expert", auto), { autoEdits: true, autoCommands: "all", writeTools: true, planFirst: false });
  assert.deepEqual(allowed("expert", { editFiles: false, commands: false }).autoCommands, "none");
  assert.match(mayDo("guided", false, auto).join(" "), /plan before I change anything.*review each change.*won't run commands without asking/);
  assert.deepEqual(mayDo("expert", true, auto), ["I'll read your code and answer. I won't change files or run commands."]);
});

test("safe commands: tests and read-only Git, nothing chained or redirected", () => {
  for (const c of ["git status", "git diff --stat", "pytest -q tests/test_a.py", "python3 -m pytest", "npm test", "npm run test:unit", "go test ./...", "cargo test", "ls -la", "python -m unittest -q"]) {
    assert.ok(isSafeCommand(c), c);
  }
  for (const c of ["git push", "git status; rm -rf /", "npm test && npm publish", "pytest > out.txt", "cat .env", "echo $(whoami)", "npm install", "git checkout .", "rm -rf build", "grep -r key ."]) {
    assert.ok(!isSafeCommand(c), c);
  }
});

const CARDS: SkillCard[] = [
  { name: "fix-failing-test", title: "Fix a failing test", description: "Find why a test fails and fix the code.", source: "built-in", icon: "wrench", level: "guided", readOnly: false, ask: [], costHint: null, matched: false },
  { name: "write-tests", title: "Write tests", description: "Write focused tests for existing code.", source: "built-in", icon: "beaker", level: "guided", readOnly: false, ask: [], costHint: null, matched: false },
  { name: "explain-code", title: "Explain this code", description: "Explain what a piece of code does.", source: "built-in", icon: "book", level: "guided", readOnly: true, ask: [], costHint: null, matched: false },
  { name: "write-commit-message", title: "Write a commit message", description: "Write a clear commit message for the changes.", source: "built-in", icon: "commit", level: "guided", readOnly: true, ask: [], costHint: null, matched: false },
];

test("typed text suggests the closest skill, with the words that matched", () => {
  const s = suggestSkill("the discount test keeps failing, can you fix it?", CARDS);
  assert.equal(s?.skill.name, "fix-failing-test");
  assert.deepEqual(s?.because.sort(), ["discount", "failing", "fix", "test"].filter((w) => s!.because.includes(w)).sort());
  assert.equal(suggestSkill("please write a commit message for this", CARDS)?.skill.name, "write-commit-message");
  assert.equal(suggestSkill("explain how this code works", CARDS)?.skill.name, "explain-code");
  assert.equal(suggestSkill("hello", CARDS), null);
  assert.equal(suggestSkill("rename the config loader", CARDS), null);
});

test("failing tests are read from pytest, unittest, Jest, Go and Cargo output", () => {
  const out = [
    "FAILED tests/test_calc.py::test_discount - AssertionError: 21.8 != 21.6\nFAILED tests/test_calc.py::test_tax",
    "FAIL: test_discount_comes_off_before_tax (test_calc.OrderTotalTest)\n----",
    "  ● cart › applies the discount\n\n  ● Console\n",
    "--- FAIL: TestTotal (0.00s)\ntest pricing::rounds ... FAILED",
    "FAILED tests/test_calc.py::test_discount - again",
  ];
  assert.deepEqual(failingTests(out), [
    "tests/test_calc.py::test_discount",
    "tests/test_calc.py::test_tax",
    "test_calc.OrderTotalTest.test_discount_comes_off_before_tax",
    "cart › applies the discount",
    "TestTotal",
    "pricing::rounds",
  ]);
  assert.deepEqual(failingTests(["all 12 passed"]), []);
});

test("tool scope: read-only skills, Guided and a skill's own connector tools", () => {
  const hub: Hub = {
    tools: [
      { name: "jira.search", annotations: { readOnlyHint: true } },
      { name: "jira.create", annotations: { readOnlyHint: false } },
      { name: "wiki.read", annotations: { readOnlyHint: true } },
    ],
    call: async () => ({ text: "", isError: false }),
  };
  const names = (...a: Parameters<typeof toolSpecs>) => toolSpecs(...a).map((t) => t.function.name);
  const open = names("act", hub);
  assert.ok(open.includes("execute_command") && open.includes("hub__jira_create"));
  const guided = names("act", hub, { level: "guided", readOnly: false, skillTools: null });
  assert.ok(guided.includes("execute_command") && guided.includes("hub__jira_search") && !guided.includes("hub__jira_create"));
  const ro = names("act", hub, { level: "expert", readOnly: true, skillTools: null });
  assert.ok(!ro.includes("execute_command") && !ro.includes("write_to_file") && !ro.includes("present_plan") && !ro.includes("hub__jira_create"));
  const scoped = names("act", hub, { level: "expert", readOnly: false, skillTools: ["jira.search", "hub__jira_create"] });
  assert.ok(scoped.includes("hub__jira_search") && scoped.includes("hub__jira_create") && !scoped.includes("hub__wiki_read"));
  assert.ok(!names("act", hub, { level: "expert", readOnly: false, skillTools: [] }).some((n) => n.startsWith("hub__")));
});

test("uncommitted changes for the review and commit-message skills", async () => {
  const root = mkdtempSync(path.join(tmpdir(), "posterra-git-"));
  assert.match(await gitChanges(root), /isn't a Git repository/);
  execFileSync("git", ["init", "-q"], { cwd: root });
  writeFileSync(path.join(root, "a.txt"), "one\n");
  execFileSync("git", ["add", "-A"], { cwd: root });
  execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "start"], { cwd: root });
  assert.match(await gitChanges(root), /no uncommitted changes/);
  writeFileSync(path.join(root, "a.txt"), "two\n");
  writeFileSync(path.join(root, "new.txt"), "fresh\n");
  const text = await gitChanges(root);
  assert.match(text, /-one\n\+two/);
  assert.match(text, /New files Git doesn't track yet[^]*new\.txt/);
  assert.deepEqual((await changedFiles(root)).sort(), ["a.txt", "new.txt"]);
  assert.match(await gitChanges(root, 40), /\[cut at 0 KB/);
});

test("card text is the description's first sentence", () => {
  assert.equal(cardText("Find why a test fails and fix it. Use when a test fails."), "Find why a test fails and fix it.");
  assert.equal(cardText("No trigger sentence here"), "No trigger sentence here");
});

test("commands sent as an argument list (cmd) are read too", async () => {
  const { commandLine } = await import("../src/agent/tools");
  assert.equal(commandLine("pytest -q"), "pytest -q");
  assert.equal(commandLine(["bash", "-lc", "python3 -m unittest -q"]), "python3 -m unittest -q");
  assert.equal(commandLine(["/bin/sh", "-c", "ls"]), "ls");
  assert.equal(commandLine(["python3", "-m", "unittest", "-q"]), "python3 -m unittest -q");
  assert.equal(commandLine(["echo", "it's here"]), "echo 'it'\\''s here'");
  assert.equal(commandLine(undefined), "");
});
