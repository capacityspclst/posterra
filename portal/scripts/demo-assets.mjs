// After `vite build --mode demo`: copy the theme (served by the Platform API in
// a real install) next to the static demo, add Cloudflare headers, and write
// version.json so a monitor can tell which commit the hosted demo was built from.
import { execFileSync } from "node:child_process";
import { cpSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const out = join(here, "..", "dist-demo");
const theme = join(here, "..", "..", "deploy", "helm", "posterra", "theme");
for (const f of ["posterra-theme.css", "posterra-mark.svg", "posterra-mark-dark.svg"]) cpSync(join(theme, f), join(out, "theme", f));
writeFileSync(
  join(out, "_headers"),
  [
    "/*",
    "  X-Content-Type-Options: nosniff",
    "  Referrer-Policy: strict-origin-when-cross-origin",
    "  X-Frame-Options: SAMEORIGIN",
    // Cloudflare Web Analytics: a zone with automatic setup injects its beacon into every
    // page it serves, including this one; allowed so the hosted demo's visits are counted.
    "  Content-Security-Policy: default-src 'self'; script-src 'self' https://static.cloudflareinsights.com; img-src 'self' data:; style-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'self' https://cloudflareinsights.com; frame-ancestors 'self'",
    "/version.json",
    "  Cache-Control: no-store",
    "/assets/*",
    "  Cache-Control: public, max-age=31536000, immutable",
    "",
  ].join("\n"),
);
// Cloudflare Workers Builds, Cloudflare Pages and GitHub Actions each name the
// commit they build; a local build asks Git. Only a commit id counts: a build
// started by a Workers Builds deploy hook was seen passing the branch name
// ("main"), so anything else falls through to Git, which the build has cloned.
function commit() {
  const sha = /^[0-9a-f]{7,40}$/;
  const env = [process.env.WORKERS_CI_COMMIT_SHA, process.env.CF_PAGES_COMMIT_SHA, process.env.GITHUB_SHA].find((v) => sha.test(v || ""));
  if (env) return env;
  try {
    return execFileSync("git", ["rev-parse", "HEAD"], { cwd: here, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
  } catch {
    return "unknown";
  }
}
const version = { commit: commit(), built_at: new Date().toISOString() };
writeFileSync(join(out, "version.json"), JSON.stringify(version, null, 2) + "\n");
console.log(`Static demo ready in ${out} (commit ${version.commit})`);
