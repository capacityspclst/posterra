// Calls to Posterra's coding agents API (docs/ide-api.md), with the developer's
// Posterra key. No Node or VS Code imports, so tests can run it with a fake fetch.

import type { IdeConfig } from "./protocol";
import type { OrgSkillFiles } from "./skills/org";

/** How Posterra Code names itself to Posterra (X-Posterra-Client). */
export const CLIENT_NAME = "posterra-vscode";

/** The fetch function, so tests can pass a fake. */
export type Fetch = typeof fetch;

/** What went wrong talking to Posterra, in words the developer can act on. */
export class PosterraError extends Error {
  constructor(
    readonly kind: "signed-out" | "unauthorized" | "switched-off" | "offline" | "bad-response",
    message: string,
    readonly status = 0,
  ) {
    super(message);
  }
}

/** An action the agent is about to take, for Posterra's policies to check. */
export interface ActionCheck {
  kind: "command" | "read" | "write" | "mcp" | "fetch" | "browser";
  command?: string;
  path?: string;
  outside_workspace?: boolean;
  tool?: string;
  arguments?: string;
  url?: string;
  workspace?: string;
  /** Would the agent go ahead without asking the developer? The organisation's guidance level is enforced on it. */
  auto?: boolean;
}

/** What Posterra decided about an action, and why. */
export interface CheckResult {
  /** "ask": local guidance in personal mode wants the developer to approve, even if they let the agent run on its own. */
  decision: "allow" | "deny" | "ask";
  reasons: string[];
  /** True when Posterra couldn't answer and the config's fail mode decided. */
  unavailable?: boolean;
}

/** "https://gateway.example.com/" or "gateway.example.com" becomes "https://gateway.example.com". */
export function normalizeUrl(raw: string): string {
  let url = (raw || "").trim();
  if (!url) return "";
  if (!/^https?:\/\//i.test(url)) url = `https://${url}`;
  try {
    const u = new URL(url);
    if (u.username || u.password) return "";
    // People paste the OpenAI base URL (…/v1) other tools use, or the config
    // URL itself; Posterra Code wants the gateway address in front of both.
    const path = u.pathname.replace(/\/+$/, "").replace(/\/(v1|api\/ide\/config)$/i, "");
    return `${u.protocol}//${u.host}${path}`;
  } catch {
    return "";
  }
}

/** An Open in VS Code link from the Posterra console, once checked. */
export interface SignInLink {
  gateway: string;
  /** Whose key the link is for, as the link says: shown before signing in, and checked against the gateway's answer. */
  user: string;
  code: string;
}

/**
 * Reads vscode://posterra.posterra-code/sign-in?gateway=…&user=…&code=…. Any web
 * page can open such a link, so this only checks its shape: the caller names the
 * gateway and the account and asks before signing in. Returns a reason instead
 * when it isn't one.
 */
export function parseSignInLink(path: string, query: string): SignInLink | { problem: string } {
  if (path.replace(/\/+$/, "") !== "/sign-in") return { problem: "Posterra Code doesn't know this link." };
  const q = new URLSearchParams(query);
  const gateway = normalizeUrl(q.get("gateway") || "");
  const code = q.get("code") || "";
  const user = (q.get("user") || "").trim();
  if (!gateway || !/^[A-Za-z0-9_-]{20,100}$/.test(code) || !user || user.length > 200 || /[\u0000-\u001f\u007f]/.test(user)) {
    return { problem: "This sign-in link is incomplete. In Posterra, click Open in VS Code again." };
  }
  return { gateway, user, code };
}

/**
 * Swaps the one-time code from an Open in VS Code link for the developer's key, at
 * the gateway's POST /api/ide/sign-in. The code works once and for a few minutes.
 */
export async function exchangeSignInCode(
  link: SignInLink,
  version: string,
  fetcher: Fetch = fetch,
): Promise<{ key: string; user: string }> {
  let res: Response;
  try {
    res = await fetcher(`${link.gateway}/api/ide/sign-in`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json", "X-Posterra-Client": `${CLIENT_NAME}/${version}` },
      body: JSON.stringify({ code: link.code }),
      signal: AbortSignal.timeout(20_000),
    });
  } catch (err) {
    const why = err instanceof Error && err.name === "TimeoutError" ? "took too long to answer" : "couldn't be reached";
    throw new PosterraError("offline", `Posterra at ${link.gateway} ${why}. Check your network, then click Open in VS Code again.`);
  }
  if (res.status === 404 || res.status === 405) {
    throw new PosterraError(
      "bad-response",
      `Posterra at ${link.gateway} can't sign in from a link yet. Ask your admin to upgrade Posterra, or sign in with the key from Posterra's Show my key.`,
      res.status,
    );
  }
  if (!res.ok) {
    throw new PosterraError("bad-response", (await detail(res)) || `Posterra answered ${res.status}.`, res.status);
  }
  const body = (await res.json().catch(() => null)) as { key?: unknown; user?: unknown } | null;
  if (!body || typeof body.key !== "string" || !body.key) {
    throw new PosterraError("bad-response", "Posterra's answer didn't include a key.");
  }
  const user = typeof body.user === "string" ? body.user : "";
  // The link named someone else: it may be a colleague's link with their own key.
  if (user.toLowerCase() !== link.user.toLowerCase()) {
    throw new PosterraError(
      "bad-response",
      `This link signs in as ${user || "someone else"}, not ${link.user}, so Posterra Code didn't use it. Use only the Open in VS Code button on your own Access & requests page.`,
    );
  }
  return { key: body.key, user };
}

async function detail(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown; error?: { message?: string } };
    if (typeof body.detail === "string") return body.detail;
    if (body.error?.message) return body.error.message;
  } catch {
    // not JSON
  }
  return "";
}

/** The coding agents API with the developer's Posterra key: config, organisation skills and action checks. */
export class Posterra {
  constructor(
    private readonly url: () => string,
    private readonly key: () => Promise<string | undefined>,
    private readonly version: string,
    private readonly fetcher: Fetch = fetch,
  ) {}

  headers(key: string): Record<string, string> {
    return {
      Authorization: `Bearer ${key}`,
      "X-Posterra-Client": `${CLIENT_NAME}/${this.version}`,
      Accept: "application/json",
    };
  }

  private async request(path: string, init: RequestInit = {}, timeoutMs = 20_000): Promise<Response> {
    const base = normalizeUrl(this.url());
    const key = await this.key();
    if (!base || !key) throw new PosterraError("signed-out", "Sign in with your Posterra key to start.");
    let res: Response;
    try {
      res = await this.fetcher(`${base}${path}`, {
        ...init,
        headers: { ...this.headers(key), ...(init.headers as Record<string, string> | undefined) },
        signal: AbortSignal.timeout(timeoutMs),
      });
    } catch (err) {
      const why = err instanceof Error && err.name === "TimeoutError" ? "took too long to answer" : "couldn't be reached";
      throw new PosterraError("offline", `Posterra at ${base} ${why}. Check the address and your network.`);
    }
    if (res.status === 401) {
      throw new PosterraError(
        "unauthorized",
        (await detail(res)) || "Posterra didn't accept this key. It may have expired or been revoked.",
        401,
      );
    }
    if (res.status === 403) {
      throw new PosterraError(
        "switched-off",
        (await detail(res)) || "Your Posterra admin has switched this key off. Ask them to switch it back on.",
        403,
      );
    }
    return res;
  }

  async config(): Promise<IdeConfig> {
    const res = await this.request("/api/ide/config");
    if (res.status === 404) {
      throw new PosterraError(
        "bad-response",
        `Posterra Code found no coding agents API at ${normalizeUrl(this.url())}. Check the gateway address (Posterra shows it under My workspace, Access & requests, Posterra Code); if it's right, ask your admin to upgrade Posterra.`,
        404,
      );
    }
    if (!res.ok) {
      throw new PosterraError("bad-response", (await detail(res)) || `Posterra answered ${res.status}.`, res.status);
    }
    const body = (await res.json()) as IdeConfig;
    if (!body || !Array.isArray(body.models) || !body.gateway) {
      throw new PosterraError("bad-response", "Posterra's answer wasn't a coding agent setup.");
    }
    return body;
  }

  /** An organisation skill's files (the live version the developer's groups may use). */
  async skill(name: string): Promise<OrgSkillFiles> {
    const res = await this.request(`/api/ide/skills/${encodeURIComponent(name)}`, {}, 30_000);
    if (!res.ok) throw new PosterraError("bad-response", (await detail(res)) || `Posterra answered ${res.status}.`, res.status);
    const body = (await res.json()) as OrgSkillFiles;
    if (!body || typeof body.sha256 !== "string" || !Array.isArray(body.files)) throw new PosterraError("bad-response", "Posterra's answer wasn't a skill.");
    return body;
  }

  /**
   * Ask Posterra's policies before acting. If Posterra can't answer, `fail`
   * decides: "open" goes ahead, "closed" doesn't.
   */
  async check(action: ActionCheck, fail: "open" | "closed"): Promise<CheckResult> {
    const unavailable = (why: string): CheckResult => ({
      decision: fail === "open" ? "allow" : "deny",
      reasons: [
        fail === "open"
          ? `Posterra couldn't check this action (${why}), and your organisation lets agents go ahead when that happens.`
          : `Posterra couldn't check this action (${why}), and your organisation stops agents when that happens.`,
      ],
      unavailable: true,
    });
    let res: Response;
    try {
      res = await this.request(
        "/api/ide/actions/check",
        { method: "POST", body: JSON.stringify(action), headers: { "Content-Type": "application/json" } },
        15_000,
      );
    } catch (err) {
      if (err instanceof PosterraError && (err.kind === "switched-off" || err.kind === "unauthorized")) throw err;
      return unavailable(err instanceof Error ? err.message : "no answer");
    }
    if (!res.ok) return unavailable((await detail(res)) || `answer ${res.status}`);
    try {
      const body = (await res.json()) as { decision?: string; reasons?: unknown };
      return {
        decision: body.decision === "deny" ? "deny" : "allow",
        reasons: Array.isArray(body.reasons) ? body.reasons.map(String) : [],
      };
    } catch {
      return unavailable("the answer wasn't readable");
    }
  }
}
