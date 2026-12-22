# AI usage: every provider and gateway in one view

The **AI usage** page in the Posterra Admin Console shows what the company spends on AI across providers and gateways, including model API keys bought outside Posterra, traffic that goes through other gateways, and AI paid for on corporate cards and expense reports, next to what goes through Posterra. Its headline number is the share of AI spend (or tokens) that already goes through Posterra. It's release 0.4, item 2 ("See everything"), and it follows the [AI estate](ai-estate.md): the estate finds *who* uses AI outside Posterra, this page shows *how much*.

## Sources

| Source | How Posterra gets the data | Needs |
|---|---|---|
| **OpenAI organisation** | Posterra pulls the organisation's [usage](https://platform.openai.com/docs/api-reference/usage) report (tokens and requests by day, model and API key) and its costs report (billed USD by day and line item). | An organisation admin key (`sk-admin-…`) |
| **Anthropic organisation** | Posterra pulls the Admin API usage report (tokens by day, model and API key, cache reads and writes included) and cost report (billed amounts by day). | An Admin API key (`sk-ant-admin…`) |
| **OpenTelemetry** from another gateway or app | The gateway (Kong AI Gateway, Azure API Management, Portkey, an agent framework, ...) exports traces to Posterra. Posterra reads the [GenAI semantic conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/) on each span. | An ingest URL and token that Posterra gives you |
| **Usage export (CSV)** | Upload any gateway's or cloud's usage or billing export. | A CSV with a date column |

Pull sources sync every hour (the last 3 days, so late billing lands) and on **Sync now**. Admin keys are stored encrypted, like provider keys, and are only used to read reports.

### Sending OpenTelemetry to Posterra

Adding an OpenTelemetry source shows its ingest URL and a token, once. Set them on the gateway's or app's OTLP/HTTP trace exporter:

```bash
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=https://<console>/ingest/usage/<source>/v1/traces
OTEL_EXPORTER_OTLP_TRACES_HEADERS=Authorization=Bearer posterra_ingest_...
```

Or from an OpenTelemetry Collector, add an `otlphttp` exporter with that endpoint and header to the pipeline that carries the GenAI spans. Protobuf and JSON bodies are accepted, gzipped or not, up to 10 MB per batch.

Posterra reads these span attributes and drops everything else, including prompts and completions:

| What | Attributes, first one present wins |
|---|---|
| Provider | `gen_ai.provider.name`, `gen_ai.system`, then the source's default provider |
| Model | `gen_ai.response.model`, `gen_ai.request.model` |
| Tokens | `gen_ai.usage.input_tokens` / `output_tokens` (or the older `prompt_tokens` / `completion_tokens`) |
| Cost, if the gateway reports it | `gen_ai.usage.cost`, `gen_ai.usage.cost_usd`, `llm.usage.cost` |
| Who | `enduser.id`, `user.id`, `gen_ai.user.id`, `posterra.principal`, then the resource's `service.name` |

Spans without a model or token count (health checks, HTTP spans) are ignored. The ingest endpoint is the only Posterra URL that doesn't sign in through Keycloak: the per-source token, stored as a hash, is checked on every request. **New ingest token** on the source replaces it at once.

Each trace with a GenAI span is also an **agent run** on the AI operations page: how long it took, whether it failed, and its model and tool calls. See [docs/ai-operations.md](ai-operations.md). If the agents call their models through Posterra's gateway, tick **These agents call models through Posterra** on the source: Posterra then keeps only the runs, because the gateway already counted the calls.

### CSV exports

Columns are matched by name, case-insensitively; comma, semicolon and tab separators all work, up to 20 MB:

- date (required): `date`, `day`, `usage_date`, `timestamp`, `start_time`, ...
- `provider` or `vendor`; `model`, `deployment` or `model_id`
- who: `user`, `key`, `key_alias`, `project`, `team`, `workspace`, `application` or `app`
- `requests`, `input_tokens` / `prompt_tokens`, `output_tokens` / `completion_tokens`
- `cost_usd`, `cost`, `spend` or `amount` (a `$` and thousands separators are fine)

Imports add to what's there. Remove the source to start over.

## AI on corporate cards and expense reports

People often pay for ChatGPT Plus, Claude Pro, Cursor or API credits themselves, on a corporate card or a personal card they claim back. None of that is in the provider organisations' bills. Connect the expense or card system and Posterra finds those charges:

| Source | How Posterra reads it | Needs |
|---|---|---|
| **SAP Concur** | Expense reports changed in the period (`GET /api/v3.0/expense/reports?user=ALL&modifiedDateAfter=…`), then each report's lines (`GET /api/v3.0/expense/entries?reportID=…`). A line with a `CompanyCardTransactionID` was paid on a company card; the rest were claimed on the report. | An app with the Web Services Admin role and the `EXPRPT` scope: its client ID and secret, and a company refresh token. Concur may hand back a new refresh token, which Posterra saves. |
| **Ramp** | Card transactions (`GET /developer/v1/transactions?from_date=…`) and each card holder's email (`GET /developer/v1/users/{id}`). | A client ID and secret for the client credentials grant, with `transactions:read` and `users:read` |
| **Brex** | Primary card account transactions (`GET /v2/transactions/card/primary?posted_at_start=…`; amounts are in cents), and each card's owner through `GET /v2/cards/{id}` and `GET /v2/users/{id}`. | A user token that can read card transactions, cards and users |
| **Card or expense export (CSV)** | Upload a card statement or expense export from any system: Expensify, Navan, Emburse, Amex, your bank, or a Concur, Ramp or Brex report. | A CSV with date, merchant (or description) and amount columns |

**What's kept.** Each line's merchant (and, for Concur, its expense type and description) is matched against the AI vendors in `platform-api/posterra_platform/expenses/vendors.py`: OpenAI, ChatGPT, Anthropic, Claude, Cursor, GitHub Copilot, Microsoft Copilot Pro, Perplexity, Midjourney, Otter.ai, ElevenLabs and about 25 more. Only matching lines are stored, with the date, merchant, amount, currency, who paid, whether it was a card or an expense claim, and the report name. Every other line in the export (flights, hotels, meals) is dropped as it is read. Patterns avoid common words, so a cafe called Runway or the Gemini crypto exchange isn't counted. Add a rule to recognise another vendor.

**Where it shows.**
- **AI usage**: an *On cards and expenses* total, its share in the donut, *Who pays for AI on cards and expense reports* (with whether each person has used Posterra in the period), the vendors by spend, and the recent charges.
- **AI estate**: a person who paid an AI vendor counts as a user of that app (source `expense`), so ChatGPT or Cursor show up with their payers even when Entra ID and proxy logs don't see them.
- The *Through Posterra* share counts card and expense spend as spend outside Posterra.

**Syncing.** Concur, Ramp and Brex are read every 6 hours and on **Sync now**: the last 30 days (90 the first time), because expense reports are often filed weeks after the charge. Ramp and Brex lines that disappear from their window are removed; Concur lines are kept, since Concur is read by report changes. CSV imports are idempotent: importing the same file again doesn't add its lines twice.

**Currency.** Totals are in US dollars. Charges in other currencies are listed and counted apart; Concur's posted amount in the report currency is used when there is one.

**Field names.** The Concur, Ramp and Brex calls follow each vendor's published API. Ramp's card holder email and Brex's card owner lookups need the read scopes above; without them a charge keeps the card holder's name only (Ramp) or shows as *Card with no owner found* (Brex). Try a source with **Sync now** and read its message before relying on it.

### Card statement and expense export columns

Columns are matched by name, case-insensitively, up to 20 MB:

- date (required): `date`, `transaction date`, `posted date`, `purchase date`, `expense date`, `timestamp`. ISO dates and `MM/DD/YYYY` (or `DD/MM/YYYY` when the day is over 12) both work.
- merchant (required): `merchant`, `merchant name`, `vendor`, `payee`, `description`
- amount (required): `amount`, `transaction amount`, `total`, `debit`. `$`, thousands separators and `(20.00)` work. A statement that shows purchases as negative numbers is flipped.
- who paid: `email`, `employee email`, `cardholder email`, or a name in `employee`, `cardholder`, `card member`, `user`
- optional: `currency`, `report name`, `reimbursable`, an id (`transaction id`, `reference`), and a description or purpose that helps the match

## Counting once

- **Posterra's own use** comes from the gateway's prompt record, the same data as legal discovery and the Keys page.
- **Provider pulls** keep tokens and cost as separate rows, because providers report them separately (cost is per line item, not per key). Nothing is added twice.
- **An organisation that also holds Posterra's gateway key** reports Posterra's traffic too. Tick *This organisation also holds the key Posterra's gateway uses*, and Posterra takes its own tokens and cost for that provider back out of the organisation's totals. The page says when it did.
- A source that's switched off stays in the database but isn't counted.
- **Card and expense charges** are a separate total from the provider bills. A personal ChatGPT or Claude plan isn't in the company's OpenAI or Anthropic organisation, so they don't overlap. If someone pays the company organisation's API bill on a card, leave that card's lines out of the export, or switch off the source, to avoid counting it twice.

## Access and audit

Only platform admins see the page. Adding, changing, syncing, importing and removing sources are in the audit log (`usage.source.*`). Key, user and app names from other gateways are shown only to admins and never sent to the operations pipeline.

## Not yet

- Azure OpenAI, Bedrock and Vertex AI billing APIs. Until then, use their cost exports through the CSV source, or their gateways' OpenTelemetry.
- SaaS seats (ChatGPT Enterprise, Microsoft 365 Copilot), provider invoices, local GPU cost and FOCUS export: the AI ledger (release 0.4, item 3).
- Budgets and alerts on outside spend: they follow the ledger.
