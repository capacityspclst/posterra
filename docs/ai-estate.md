# AI estate: find shadow AI and bring it under Posterra

The **AI estate** page in the Posterra Admin Console lists every AI app people in the company use, whether IT approved it or not, and gives each one a decision. It's the first item of release 0.4 ("See everything").

## What it finds

| Source | What Posterra reads | Needs |
|---|---|---|
| **Entra ID enterprise apps** | Apps in the tenant whose names match the AI catalog, or look like AI ("Acme Notetaker AI") | `Application.Read.All` |
| **Entra ID consent grants** | Who let each AI app act for them, and which scopes (for example `Mail.Read`, `Calendars.Read`), including admin consent for everyone | `DelegatedPermissionGrant.Read.All` |
| **Entra ID sign-ins** | Who signed in to each AI app in the last 1, 7 or 30 days, and how often | `AuditLog.Read.All` and Entra ID P1 or P2 |
| **Corporate cards and expense reports** | People who paid an AI vendor (ChatGPT, Claude, Cursor, ...) on a card or an expense report, from SAP Concur, Ramp, Brex or a statement import on the AI usage page ([details](ai-usage.md#ai-on-corporate-cards-and-expense-reports)) | An expense source on AI usage |
| **Proxy, firewall or DNS logs** | Visits to known AI domains (chatgpt.com, api.openai.com, otter.ai, ...) per person, with bytes sent | An export you upload |

A complete read of enterprise apps and consent grants replaces the current consent snapshot for that Entra tenant. Removed grants drop out of the risk calculation unless another tenant still reports them. A failed or incomplete consent read preserves the previous snapshot. Sign-ins and proxy logs remain historical evidence.

The scan uses an existing **Microsoft Entra ID** connection and runs in the Connector Hub, like every other call to a business system. If a permission is missing, that part is skipped and the scan says which permission to add. Only AI apps are kept: everything else in the tenant or the log is dropped as it is read.

Log imports accept CSV (any delimiter, with a header row), JSON Lines, a JSON array, or Squid's native access log, up to 20 MB. Columns are matched by name: the person (`user`, `username`, `src_user`, `upn`, ...), where they went (`host`, `url`, `dest_host`, `sni`, ...), and optionally `bytes_out` and `timestamp`.

The catalog of about 40 AI apps (model APIs, coding assistants, chat assistants, meeting notes, writing, media and translation tools) is in `platform-api/posterra_platform/estate/catalog.py`. Add an entry to recognise a new app.

## Risk

Each app gets a score from 0 to 100 and a level (low, medium, high), with the reasons shown:

- the kind of app (a meeting bot starts higher than a translation tool),
- **+25** if people granted it scopes that read company data (mail, calendars, files, sites, chats, meetings),
- **+10** if an admin consented for the whole organisation,
- **+8** at 5 people, **+15** at 25,
- **−30** once it is sanctioned or goes through Posterra, **−40** once blocked.

The score orders the list. It is a prompt for the reviewer, not a verdict on the vendor.

## Decisions

| Decision | What happens |
|---|---|
| **Move behind Posterra** (model APIs, and tools that accept a base URL such as Cursor, Claude Code, Continue, Cline, Aider and Open WebUI) | Posterra issues a gateway key for a workspace, a team or a person, scoped to Posterra aliases, with a dollar budget and an expiry. It shows the key once, with the steps that point the tool at Posterra (`OPENAI_BASE_URL`, `ANTHROPIC_BASE_URL`, Cursor's base URL override). From then on the app's use has budgets, model routing, the audit log and the legal record. The key appears on the Keys page like any other. |
| **Sanction** | For SaaS products Posterra can't carry (ChatGPT, Otter.ai, Grammarly, ...): record that the company accepts it, usually after moving people to a company plan. Name an owner. |
| **Block** | Record the decision and, if the Entra ID connection allows changes and its **Turn off an enterprise app's sign-in** action is approved, turn off the app's sign-in in Entra ID. For apps found only in logs, block their domains on the proxy. |
| **Ignore** | Not AI after all, or not worth a decision. |

**Undo decision** returns an app to *Needs a decision*. Every scan, import and decision is in the audit log (`estate.*`), and the app's own history shows them.

## Privacy

People's sign-in names are shown only to platform admins on this page. The operations pipeline (Grafana, AIOps destinations) never receives them, and log lines that don't reach an AI app are never stored. Tell employees that AI use is monitored, as your policy requires.

## Try it with the mock tenant

`posterra-platform mock-saas` includes a fictional tenant with ChatGPT, Otter.ai, Cursor, Grammarly and an unknown "Acme Notetaker AI" (admin consent to mail and files), plus a week of sign-ins. Add an Entra ID connection pointing at the mock ([demo connections](runbooks/demo-connections.md)), then choose **Scan Entra ID** on the AI estate page.

## Not yet

- A browser extension that sees AI use in the browser (on hold: needs device management and a privacy review).
- Reading SaaS admin APIs (Microsoft 365 Copilot, ChatGPT Enterprise) for seat counts: that arrives with the AI ledger (release 0.4, item 3).
- Scheduled scans. For now an admin starts each scan.
