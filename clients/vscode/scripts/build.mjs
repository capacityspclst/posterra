// Builds the extension (Node), the agent panel (browser) and, with --tests, the unit tests.
import * as esbuild from "esbuild";
import { readdirSync } from "node:fs";

const watch = process.argv.includes("--watch");
const tests = process.argv.includes("--tests");
const prod = !watch && !tests;

const builds = tests
  ? [
      {
        entryPoints: [
          ...readdirSync("test").filter((f) => f.endsWith(".test.ts")).map((f) => `test/${f}`),
          { in: "e2e/agent.ts", out: "e2e-agent" },
        ],
        outdir: "out-test",
        outExtension: { ".js": ".cjs" },
        bundle: true,
        platform: "node",
        format: "cjs",
        target: "node20",
        external: ["vscode"],
        sourcemap: "inline",
      },
    ]
  : [
      {
        entryPoints: ["src/extension.ts"],
        outfile: "dist/extension.js",
        bundle: true,
        platform: "node",
        format: "cjs",
        target: "node20",
        external: ["vscode"],
        minify: prod,
        sourcemap: !prod,
      },
      {
        entryPoints: { webview: "webview/main.tsx" },
        outdir: "dist",
        bundle: true,
        platform: "browser",
        format: "iife",
        target: "es2022",
        jsx: "automatic",
        minify: prod,
        sourcemap: !prod,
        define: { "process.env.NODE_ENV": prod ? '"production"' : '"development"' },
      },
    ];

for (const options of builds) {
  if (watch) {
    const ctx = await esbuild.context(options);
    await ctx.watch();
  } else {
    await esbuild.build({ logLevel: "warning", ...options });
  }
}
if (watch) console.log("watching for changes");
