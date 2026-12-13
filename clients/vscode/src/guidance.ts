// Personal mode's action checks: local guidance, not an organisation's policy
// (ADR-0023). Nothing here is enforced or audited, and a determined agent or
// user can get around it. It asks the developer before actions that are easy
// to regret, even when they let the agent run on its own; it never blocks.
// No Node or VS Code imports, so tests can run it.

import type { ActionCheck, CheckResult } from "./posterra";

interface Rule {
  test: RegExp;
  why: string;
}

const COMMANDS: Rule[] = [
  { test: /\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r|--recursive\s+--force|--force\s+--recursive)\b/i, why: "deletes files and folders without asking" },
  { test: /\bsudo\b|\bdoas\b|\brunas\b/i, why: "runs with administrator rights" },
  { test: /\b(curl|wget|iwr|invoke-webrequest)\b[^|;&]*\|\s*(sudo\s+)?(ba|z|da|fi)?sh\b|\b(curl|wget)\b[^|;&]*\|\s*(python|node|perl|ruby|iex)\b/i, why: "runs a script straight from the internet" },
  { test: /\bgit\s+push\b[^;&|]*(\s--force\b|\s-f\b|\s--force-with-lease\b|\s\+\S)/i, why: "rewrites history on the remote" },
  { test: /\bgit\s+(reset\s+--hard|clean\s+-[a-z]*[fdx]|checkout\s+--\s+\.|restore\s+\.)/i, why: "throws away uncommitted work" },
  { test: /\bgit\s+push\b/i, why: "publishes commits to a remote" },
  { test: /\b(npm|pnpm|yarn)\s+publish\b|\bcargo\s+publish\b|\btwine\s+upload\b|\bgem\s+push\b|\bvsce\s+publish\b/i, why: "publishes a package" },
  { test: /\bmkfs\b|\bdd\b[^;&|]*\bof=\/dev\/|\bformat\s+[a-z]:/i, why: "can wipe a disk" },
  { test: /\bchmod\s+(-R\s+)?[0-7]*777\b|\bchown\s+-R\b/i, why: "changes permissions widely" },
  { test: /\b(shutdown|reboot|halt|poweroff)\b/i, why: "shuts down or restarts the computer" },
  { test: /\b(drop\s+(table|database|schema)|truncate\s+table)\b/i, why: "deletes database data" },
  { test: /\bkubectl\s+(delete|drain|apply)\b|\bhelm\s+(uninstall|delete|upgrade|install)\b|\bterraform\s+(apply|destroy)\b|\bpulumi\s+(up|destroy)\b/i, why: "changes live infrastructure" },
  { test: /\bdocker\s+(system|volume|image)\s+prune\b|\bdocker\s+rm\s+-f\b/i, why: "removes Docker data" },
  { test: /:\(\)\s*\{\s*:\|:&\s*\};:/, why: "is a fork bomb" },
];

// Files that usually hold secrets or that change how code is built and shipped.
const SECRET_PATH = /(^|[\\/])(\.env(\.[^\\/]*)?|\.ssh|\.aws|\.gnupg|\.kube|\.docker[\\/]config\.json|\.npmrc|\.pypirc|\.netrc|\.git-credentials|id_(rsa|ed25519|ecdsa)[^\\/]*|[^\\/]*\.(pem|key|p12|pfx)|credentials(\.json)?|secrets?\.(json|ya?ml|toml))($|[\\/])/i;
const PIPELINE_PATH = /(^|[\\/])(\.github[\\/]workflows|\.gitlab-ci\.yml|\.circleci|azure-pipelines\.yml|Jenkinsfile|\.git[\\/])/i;

function ask(reasons: string[]): CheckResult {
  return reasons.length ? { decision: "ask", reasons } : { decision: "allow", reasons: [] };
}

/** Local guidance on one action. */
export function guidance(action: ActionCheck): CheckResult {
  if (action.kind === "command" && action.command) {
    const hits = COMMANDS.filter((r) => r.test.test(action.command!));
    // Force-push also matches plain push; say the stronger reason once.
    const whys = [...new Set(hits.map((r) => r.why))].filter((w, _, all) => !(w === "publishes commits to a remote" && all.includes("rewrites history on the remote")));
    return ask(whys.map((w) => `Guidance: this command ${w}.`));
  }
  if ((action.kind === "read" || action.kind === "write") && action.path) {
    if (SECRET_PATH.test(action.path)) {
      return ask([`Guidance: ${action.path} may hold passwords or keys, which would go to your model provider.`]);
    }
    if (action.kind === "write" && PIPELINE_PATH.test(action.path)) {
      return ask([`Guidance: ${action.path} controls how code is built, tested or shipped.`]);
    }
  }
  return ask([]);
}
