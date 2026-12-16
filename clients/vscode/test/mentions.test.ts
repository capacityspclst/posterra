// Tests for @mentions that attach files, line ranges and folders.

import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { test } from "node:test";
import { attachMentions } from "../src/agent/mentions";

function ws(): string {
  const root = mkdtempSync(path.join(tmpdir(), "posterra-mention-"));
  mkdirSync(path.join(root, "shop"));
  writeFileSync(path.join(root, "shop/calc.py"), "one\ntwo\nthree\nfour\n");
  writeFileSync(path.join(root, "README.md"), "# Shop\n");
  return root;
}

test("@file attaches the file, and a trailing full stop isn't part of the name", async () => {
  const r = await attachMentions(ws(), "Fix @shop/calc.py. Also see @README.md");
  assert.deepEqual(r.files, ["shop/calc.py", "README.md"]);
  assert.match(r.context, /<file path="shop\/calc.py">\none\ntwo\nthree\nfour\n\n<\/file>/);
  assert.match(r.context, /<file path="README.md">/);
});

test("@file:2-3 attaches those lines, and @folder lists it", async () => {
  const r = await attachMentions(ws(), "Look at @shop/calc.py:2-3 and @shop");
  assert.match(r.context, /<file path="shop\/calc.py" lines="2-3">\ntwo\nthree\n<\/file>/);
  assert.match(r.context, /<folder path="shop">\nshop\/calc.py\n<\/folder>/);
});

test("unknown names, emails and paths outside the workspace are left alone", async () => {
  const r = await attachMentions(ws(), "Mail dana@example.com about @nothing.txt and @../secret.txt");
  assert.deepEqual(r.files, []);
  assert.equal(r.context, "");
});
