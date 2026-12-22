# Public demo

A copy of the Posterra Admin Console that anyone can click around, with no install behind it. It shows a sample organisation, Acme (90 days of usage and spend, agents, policies, compliance, connections, key requests and alerts), as **demo mode** does in a real install, but:

- it is plain static files: no Platform API, database, sign-in, gateway or models, so there is nothing to break and nothing that costs money to run;
- it is always in demo mode, signed in as a sample platform admin who sees every page;
- nothing can be changed: every save, approval or delete says it's a demo, and downloads are stopped;
- it makes no network calls besides loading its own files and, where the host adds it, Cloudflare Web Analytics' cookieless beacon (its security policy allows `static.cloudflareinsights.com` and `cloudflareinsights.com`, nothing else);
- **Studio** (the agent builder) isn't included, because it is a real application. Its links say so.

## Build it

```bash
cd portal
npm ci
npm run build:demo     # writes portal/dist-demo/
```

`build:demo` builds the console with `VITE_DEMO_ONLY=1` (`portal/.env.demo`), copies the theme from `deploy/helm/posterra/theme/`, and adds a `_headers` file for Cloudflare Pages (security headers, long caching for hashed assets). The release notes on its Releases page come from `CHANGELOG.md` at build time. A normal `npm run build` contains none of this.

CI builds it on every pull request, so it can't silently break.

## Which version is live

Every demo build writes `version.json` next to `index.html`:

```json
{ "commit": "621ff55…", "built_at": "2026-12-12T20:15:00.000Z" }
```

The commit comes from the build service (`WORKERS_CI_COMMIT_SHA` on Cloudflare Workers Builds, `CF_PAGES_COMMIT_SHA` on Pages, `GITHUB_SHA` in Actions) or, for a local build, from `git rev-parse HEAD`. A value from the build service that isn't a commit id (a deploy-hook build on Workers Builds can pass the branch name) is ignored in favour of `git rev-parse HEAD`. The file is served with `Cache-Control: no-store`, so it always names the build being served. Check a hosted demo with `curl https://demo.thebayesgroup.com/version.json`.

A demo uploaded by hand stays on the commit it was built from. Connecting the Worker to the repository (below) is what keeps it current. A monitor that compares `version.json` with `main` catches a demo that has fallen behind, whether the build broke or was never connected.

## The guided tour

The **Organization tour** starts on a first visit. Its nine steps cover AI estate, spending, governance, and the executive report. Link to it with `?tour`.

The **First-agent tour** follows a sample business builder from an approved template through testing, review, and publishing. Link to it with `?tour=builder`. The walkthrough uses sample data. Creating, testing, and publishing an agent require a live Studio installation.

Both tours can be restarted from the demo banner.

**View as** in the demo banner shows Posterra as one of three sample people. **Admin** (Alex Morgan, the default) sees the admin console and My workspace. **Builder** (Priya Shah, procurement) and **Employee** (Casey Okafor, HR) see only My workspace, exactly as people with those roles do: their own agents and publishing requests, coding-tool access and requests, and their own usage and the policies that apply to them. Link to a view with `?as=builder` or `?as=employee`. The browser keeps the choice; the tours always run as the admin.

## Host it on Cloudflare Workers

Cloudflare's current **Workers & Pages → Create → Workers → Import a repository** flow. Pick the `capacityspclst/posterra` repository, then:

| Setting | Value |
|---|---|
| Project name | `posterra-demo` (must match `name` in `portal/wrangler.jsonc`) |
| Build command | `npm ci && npm run build:demo` |
| Deploy command | `npx wrangler deploy` |
| Non-production branch deploy command | `npx wrangler versions upload` |
| Path | `portal` |
| Build variable | `NODE_VERSION` = `22` |

`portal/wrangler.jsonc` serves `dist-demo/` as static assets, with `index.html` for any page address. The `_headers` file applies too. Then **Settings → Domains & Routes → Add → Custom domain**: `demo.thebayesgroup.com`.

## Or on Cloudflare Pages

Done once, in the Cloudflare dashboard (choose **Looking to deploy Pages?** on the create screen):

1. **Workers & Pages → Create → Pages → Connect to Git**, and pick the `capacityspclst/posterra` repository.
2. Build settings:

   | Setting | Value |
   |---|---|
   | Production branch | `main` |
   | Framework preset | None |
   | Root directory | `portal` |
   | Build command | `npm ci && npm run build:demo` |
   | Build output directory | `dist-demo` |
   | Environment variable | `NODE_VERSION` = `22` |

3. Save and deploy. Cloudflare gives it a `*.pages.dev` address.
4. **Custom domains → Set up a custom domain**: `demo.thebayesgroup.com` (or another subdomain). Because thebayesgroup.com's DNS is already on Cloudflare, it adds the record for you.

From then on every merge to `main` updates the demo. Pages serves `index.html` for any page address (such as `/gateway`), so links to a page work.

Host it on its own subdomain, not under a path such as `thebayesgroup.com/posterra`: the console expects to sit at the root of its address.

Optional: to keep search engines out, add `X-Robots-Tag: noindex` under `/*` in `portal/scripts/demo-assets.mjs`.
